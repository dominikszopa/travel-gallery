#!/usr/bin/env bash
# Update the live site on Railway.
#
#   scripts/deploy.sh          rebuild media, deploy the page, then sync media to the volume
#   scripts/deploy.sh code     deploy only the page (index.html, support.js, Caddyfile, Dockerfile)
#   scripts/deploy.sh media    rebuild media locally and sync it to the volume (no code deploy)
#   scripts/deploy.sh plan     rebuild media and estimate what a sync would upload, without uploading
#   scripts/deploy.sh status   show the live URL and what is on the volume
#
# Env: DEPLOY_PARALLEL (default 6) concurrent uploads; RAILWAY_SERVICE / RAILWAY_VOLUME to override names.
#
# Needs the Railway CLI, logged in (`railway login`) and linked to the project (`railway link`).
# Media sync (scripts/deploy_media.py) uploads exactly what media/manifest.json references
# (resized copies, video transcodes/posters and route lines, or the originals when no derived
# copy exists), so RAW files and unused originals never leave this machine. It prints an estimate first
# and shows a progress bar; only new or changed files are uploaded, the manifest goes last,
# and files no longer referenced are deleted once the new manifest is live.
set -euo pipefail
cd "$(dirname "$0")/.."

SERVICE="${RAILWAY_SERVICE:-atlas}"
VOLUME="${RAILWAY_VOLUME:-atlas-volume}"
PARALLEL="${DEPLOY_PARALLEL:-6}"

quiet() { grep -v "warning: Config as Code\|→ Migrate\|Existing files keep" || true; }

vol() { railway volume --service "$SERVICE" files --volume "$VOLUME" "$@"; }

deploy_code() {
  echo "==> Deploying page to Railway service '$SERVICE'"
  railway up --service "$SERVICE" -c -m "deploy.sh $(git rev-parse --short HEAD 2>/dev/null || date +%F)" 2>&1 | quiet
}

sync_media() {
  echo "==> Building media"
  python3 scripts/build_media.py | tail -3
  python3 scripts/deploy_media.py --service "$SERVICE" --volume "$VOLUME" --parallel "$PARALLEL" "$@"
}

show_status() {
  railway domain list --service "$SERVICE" 2>&1 | quiet
  railway volume list 2>&1 | quiet
}

case "${1:-all}" in
  all)    deploy_code; sync_media ;;
  code)   deploy_code ;;
  media)  sync_media ;;
  plan)   sync_media --dry-run ;;
  status) show_status ;;
  *) echo "usage: $0 [all|code|media|plan|status]" >&2; exit 2 ;;
esac
echo "==> Done: https://$(railway domain list --service "$SERVICE" --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["domains"][0]["domain"])' 2>/dev/null || echo '<see: railway domain list>')"
