#!/usr/bin/env python3
"""Sync media/ to the Railway volume, with an upload estimate and a progress bar.

Used by scripts/deploy.sh (run `scripts/build_media.py` first). Uploads exactly what
media/manifest.json references: resized copies, video transcodes and posters, and route
lines, or the originals when no resized copy / transcode exists. RAW files and unreferenced
originals never leave this machine.

Plan:
  * a file is uploaded when it is missing from the volume, its size differs, or the local
    copy is newer than the volume's copy
  * a directory that does not exist on the volume yet is uploaded in one call (much faster
    than one call per file; the CLI has ~5 s of connection overhead per call)
  * the manifest is uploaded last, only if everything else succeeded, so the live page never
    references a missing file
  * volume files under the directories the manifest uses that are no longer referenced are
    deleted afterwards; nothing outside those directories is touched

Usage: deploy_media.py --service atlas --volume atlas-volume [--parallel 6] [--dry-run] [--no-bulk]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MEDIA = ROOT / "media"
sys.stdout.reconfigure(line_buffering=True)  # keep stdout and the stderr progress bar in order when piped
NOISE = ("warning: Config as Code", "→ Migrate", "Existing files keep", "Select a volume")


# --------------------------------------------------------------------------- railway CLI

def railway(args: list[str], *, service: str, volume: str) -> subprocess.CompletedProcess:
    cmd = ["railway", "volume", "--service", service, "files", "--volume", volume, *args]
    return subprocess.run(cmd, capture_output=True, text=True)


def cli_error(r: subprocess.CompletedProcess) -> str:
    lines = [l for l in (r.stdout + r.stderr).splitlines() if l.strip() and not any(n in l for n in NOISE)]
    return lines[-1].strip() if lines else f"exit {r.returncode}"


def remote_listing(directory: str, **cli) -> dict[str, dict] | None:
    """{name: entry} for files directly inside /<directory>; None if the directory does not exist."""
    r = railway(["list", "/" + directory, "--json"], **cli)
    if r.returncode != 0:
        return None
    try:
        data = json.loads(r.stdout[r.stdout.index("{"):])
    except (ValueError, json.JSONDecodeError):
        return None
    return {e["name"]: e for e in data.get("files", []) if e.get("type") != "directory"}


# --------------------------------------------------------------------------- plan

@dataclass
class Plan:
    files: list[tuple[str, int]] = field(default_factory=list)          # single uploads (rel, bytes)
    dirs: dict[str, list[tuple[str, int]]] = field(default_factory=dict)  # new dir -> [(rel, bytes)]
    deletes: list[str] = field(default_factory=list)

    @property
    def dir_files(self) -> int:
        return sum(len(v) for v in self.dirs.values())

    @property
    def dir_bytes(self) -> int:
        return sum(b for v in self.dirs.values() for _, b in v)

    @property
    def file_bytes(self) -> int:
        return sum(b for _, b in self.files)

    @property
    def total_files(self) -> int:
        return len(self.files) + self.dir_files

    @property
    def total_bytes(self) -> int:
        return self.file_bytes + self.dir_bytes


def wanted() -> dict[str, int]:
    """{path relative to media/: size in bytes} for everything the manifest references."""
    m = json.loads((MEDIA / "manifest.json").read_text())
    refs = {"manifest.json"}
    for p in m.get("photos", []):
        refs.add(p["src"])
        for key in ("thumb", "poster"):  # videos may lack both when no frame could be extracted
            if p.get(key):
                refs.add(p[key])
    for r in m.get("routes", []):
        refs.add(r["data"])
    out = {}
    for f in refs:
        rel = f[len("media/"):] if f.startswith("media/") else f
        path = MEDIA / rel
        if not path.is_file():
            sys.exit(f"manifest references a missing file: media/{rel}")
        out[rel] = path.stat().st_size
    return out


def needs_upload(rel: str, entry: dict | None) -> bool:
    if entry is None:
        return True
    st = (MEDIA / rel).stat()
    if entry.get("size") != st.st_size:
        return True
    try:
        remote_mtime = datetime.fromisoformat(entry["modifiedAt"].replace("Z", "+00:00"))
        return datetime.fromtimestamp(st.st_mtime, tz=timezone.utc) > remote_mtime
    except (KeyError, ValueError):
        return False


def make_plan(files: dict[str, int], *, bulk: bool, parallel: int, **cli) -> Plan:
    by_dir: dict[str, dict[str, int]] = {}
    for rel, size in files.items():
        d, _, name = rel.rpartition("/")
        by_dir.setdefault(d, {})[name] = size

    with ThreadPoolExecutor(max_workers=max(1, min(parallel, len(by_dir)))) as pool:
        listings = dict(zip(by_dir, pool.map(lambda d: remote_listing(d, **cli), by_dir)))

    plan = Plan()
    for d in sorted(by_dir):
        remote = listings[d]
        if d and remote is None and bulk:
            plan.dirs[d] = [(f"{d}/{n}", s) for n, s in sorted(by_dir[d].items())]
            continue
        remote = remote or {}
        for name, size in sorted(by_dir[d].items()):
            rel = f"{d}/{name}" if d else name
            if needs_upload(rel, remote.get(name)):
                plan.files.append((rel, size))
        if d:  # never prune the volume root, only the directories the manifest uses
            plan.deletes += [f"{d}/{n}" for n in sorted(set(remote) - set(by_dir[d]))]
    return plan


def fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def fmt_secs(s: float) -> str:
    s = int(s)
    return f"{s // 60}m{s % 60:02d}s" if s >= 60 else f"{s}s"


def print_estimate(plan: Plan, wanted_bytes: int) -> None:
    print("==> Upload estimate")
    if plan.dirs:
        print(f"    new directories : {len(plan.dirs)} ({plan.dir_files} files, {fmt_bytes(plan.dir_bytes)}), one upload call each")
        for d, entries in plan.dirs.items():
            print(f"                      {d}/  {len(entries)} files, {fmt_bytes(sum(b for _, b in entries))}")
    print(f"    changed files   : {len(plan.files)} ({fmt_bytes(plan.file_bytes)})")
    print(f"    to delete       : {len(plan.deletes)}")
    if plan.total_files:
        print(f"    total to upload : {plan.total_files} files, {fmt_bytes(plan.total_bytes)} (site media is {fmt_bytes(wanted_bytes)})")
    else:
        print(f"    total to upload : nothing; the volume already has all {fmt_bytes(wanted_bytes)} of site media")


# --------------------------------------------------------------------------- progress bar

class Progress:
    def __init__(self, total_files: int, total_bytes: int):
        self.total_files, self.total_bytes = total_files, total_bytes
        self.files = self.bytes = 0
        self.start = time.monotonic()
        self.lock = threading.Lock()
        self.tty = sys.stderr.isatty()
        self.current: str = ""
        self.last_line_len = 0
        self.last_plain = -1.0
        self.stop = threading.Event()
        self.ticker = threading.Thread(target=self._tick, daemon=True)

    def __enter__(self):
        self.ticker.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.ticker.join()
        self.draw(final=True)

    def _tick(self):
        while not self.stop.wait(0.5):
            self.draw()

    def advance(self, files: int, nbytes: int, label: str):
        with self.lock:
            self.files += files
            self.bytes += nbytes
            self.current = label
        self.draw()

    def working(self, label: str):
        with self.lock:
            self.current = label
        self.draw()

    def draw(self, final: bool = False):
        with self.lock:
            elapsed = time.monotonic() - self.start
            fb = self.bytes / self.total_bytes if self.total_bytes else 1.0
            ff = self.files / self.total_files if self.total_files else 1.0
            frac = min(1.0, (fb + ff) / 2)  # blend: per-call overhead makes file count matter as much as bytes
            eta = (elapsed / frac - elapsed) if 0 < frac < 1 else 0.0
            width = 28
            filled = int(width * frac)
            bar = "█" * filled + "░" * (width - filled)
            if final:
                tail = "done" if self.files >= self.total_files else "stopped"
            else:
                tail = f"ETA {fmt_secs(eta)}" if frac > 0.02 else "ETA …"
            line = (f"[{bar}] {frac * 100:3.0f}%  {self.files}/{self.total_files} files  "
                    f"{fmt_bytes(self.bytes)}/{fmt_bytes(self.total_bytes)}  {fmt_secs(elapsed)}  {tail}")
            if not final and self.current:
                line += f"  {self.current}"
            if self.tty:
                cols = shutil.get_terminal_size((100, 20)).columns
                line = line[:cols - 1]
                pad = " " * max(0, self.last_line_len - len(line))
                sys.stderr.write("\r" + line + pad + ("\n" if final else ""))
                sys.stderr.flush()
                self.last_line_len = len(line)
            elif final or elapsed - self.last_plain >= 5:
                self.last_plain = elapsed
                print("    " + line, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- upload

def upload_file(rel: str, **cli) -> str | None:
    r = railway(["upload", str(MEDIA / rel), "/" + rel, "--overwrite"], **cli)
    return None if r.returncode == 0 else cli_error(r)


def upload_dir(d: str, entries: list[tuple[str, int]], stage: Path, **cli) -> str | None:
    """Upload the referenced files of a directory that does not exist on the volume yet.

    The CLI copies a local directory *to* the remote path when it is new, but *into* it
    when it already exists, so this must only be used for directories that are absent.
    """
    local = stage / d
    for rel, _ in entries:
        (local / Path(rel).name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(MEDIA / rel, local / Path(rel).name)
    r = railway(["upload", str(local), "/" + d], **cli)
    if r.returncode != 0:
        return cli_error(r)
    remote = remote_listing(d, **cli) or {}
    missing = [rel for rel, _ in entries if Path(rel).name not in remote]
    return f"{len(missing)} file(s) missing after upload (e.g. {missing[0]})" if missing else None


def run(plan: Plan, *, parallel: int, **cli) -> int:
    manifest = next(((rel, b) for rel, b in plan.files if rel == "manifest.json"), None)
    singles = [(rel, b) for rel, b in plan.files if rel != "manifest.json"]
    failures: list[tuple[str, str]] = []

    if singles or plan.dirs:
        print(f"==> Uploading with {parallel} parallel upload(s)")
        with tempfile.TemporaryDirectory(prefix="atlas-sync-") as tmp, \
                Progress(plan.total_files - (1 if manifest else 0), plan.total_bytes - (manifest[1] if manifest else 0)) as bar, \
                ThreadPoolExecutor(max_workers=parallel) as pool:
            stage = Path(tmp)
            jobs = {}
            for d, entries in plan.dirs.items():  # biggest jobs first
                label = f"{d}/ ({len(entries)} files, {fmt_bytes(sum(b for _, b in entries))}, one call)"
                jobs[pool.submit(lambda d=d, e=entries, l=label: (bar.working(l), upload_dir(d, e, stage, **cli))[1])] = (d + "/", len(entries), sum(b for _, b in entries))
            for rel, b in singles:
                jobs[pool.submit(lambda rel=rel: (bar.working(rel), upload_file(rel, **cli))[1])] = (rel, 1, b)
            for fut in as_completed(jobs):
                label, nfiles, nbytes = jobs[fut]
                err = fut.result()
                if err:
                    failures.append((label, err))
                    bar.working(f"FAILED {label}")
                else:
                    bar.advance(nfiles, nbytes, label)
        for label, err in failures:
            print(f"    ! failed: {label}: {err}", file=sys.stderr)

    if manifest:
        if failures:
            print("==> Not uploading manifest.json because uploads failed; the live site keeps the previous manifest.")
        else:
            err = upload_file("manifest.json", **cli)
            if err:
                failures.append(("manifest.json", err))
                print(f"    ! failed: manifest.json: {err}", file=sys.stderr)
            else:
                print("==> manifest.json uploaded; the new media is live")

    if plan.deletes and not failures:
        print(f"==> Removing {len(plan.deletes)} file(s) no longer referenced")
        for rel in plan.deletes:
            r = railway(["delete", "/" + rel, "--yes"], **cli)
            print(f"    - {rel}" if r.returncode == 0 else f"    ! could not delete {rel}: {cli_error(r)}")
    elif plan.deletes:
        print("==> Skipping deletes because uploads failed")

    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--service", default=os.environ.get("RAILWAY_SERVICE", "atlas"))
    ap.add_argument("--volume", default=os.environ.get("RAILWAY_VOLUME", "atlas-volume"))
    ap.add_argument("--parallel", type=int, default=int(os.environ.get("DEPLOY_PARALLEL", "6")))
    ap.add_argument("--dry-run", action="store_true", help="print the estimate and exit")
    ap.add_argument("--no-bulk", action="store_true", help="never upload whole directories; one call per file (exact progress, slower)")
    a = ap.parse_args()
    cli = {"service": a.service, "volume": a.volume}

    files = wanted()
    print(f"==> Comparing {len(files)} referenced files with volume '{a.volume}'")
    plan = make_plan(files, bulk=not a.no_bulk, parallel=a.parallel, **cli)
    print_estimate(plan, sum(files.values()))
    if a.dry_run:
        return 0
    if plan.total_files == 0 and not plan.deletes:
        return 0
    return run(plan, parallel=a.parallel, **cli)


if __name__ == "__main__":
    sys.exit(main())
