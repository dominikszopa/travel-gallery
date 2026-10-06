#!/usr/bin/env bash
# Interactive menu for the project's scripts, so you don't have to remember them.
#
#   ./menu.sh        show the menu
#   ./menu.sh 5      run menu item 5 directly and exit
#
# Anything that writes to your files or the live site asks for confirmation first.
set -uo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8765}"

if [ -t 1 ]; then
  B=$'\033[1m'; D=$'\033[2m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'
else
  B=; D=; G=; Y=; R=; N=
fi

confirm() {
  local reply
  read -r -p "${Y}$1 [y/N] ${N}" reply
  [[ "$reply" =~ ^[Yy]$ ]]
}

run() {
  echo "${D}\$ $*${N}"
  "$@"
  local status=$?
  if [ $status -eq 0 ]; then echo "${G}✓ done${N}"; else echo "${R}✗ exited with status $status${N}"; fi
  return $status
}

# Each entry: "section|label|command". Commands run via eval in the repo root;
# a leading "!" means ask for confirmation first.
ITEMS=(
  "Metadata|Preview exif.csv pre-population (dry run)|python3 scripts/populate_exif_csv.py"
  "Metadata|Pre-populate media/exif.csv from file metadata|!python3 scripts/populate_exif_csv.py --write"
  "Metadata|Preview writing exif.csv into the files (dry run)|python3 scripts/update_exif.py"
  "Metadata|Write exif.csv into photo EXIF / video tags|!python3 scripts/update_exif.py --write"
  "Build|Build media (resize, posters, transcodes, routes, manifest)|python3 scripts/build_media.py"
  "Build|Rebuild all media from scratch (--force, slow)|!python3 scripts/build_media.py --force"
  "Build|Serve locally at http://localhost:$PORT (Ctrl-C to stop)|open_and_serve"
  "Deploy|Estimate what a media sync would upload (plan)|scripts/deploy.sh plan"
  "Deploy|Deploy only the page (index.html, support.js, Caddyfile)|!scripts/deploy.sh code"
  "Deploy|Rebuild and sync media to the live volume|!scripts/deploy.sh media"
  "Deploy|Full deploy: page + media|!scripts/deploy.sh"
  "Deploy|Show live URL and volume status|scripts/deploy.sh status"
  "Setup|Install Python requirements|pip install -r requirements.txt"
  "Setup|Railway infrastructure: plan changes|railway config plan"
  "Setup|Railway infrastructure: apply changes|!railway config apply"
)

open_and_serve() {
  (sleep 1 && command -v open >/dev/null && open "http://localhost:$PORT/") &
  python3 scripts/serve.py "$PORT" --bind 127.0.0.1
}

show_menu() {
  echo
  echo "${B}Overland Atlas${N}"
  local i section last=""
  for i in "${!ITEMS[@]}"; do
    IFS='|' read -r section label _ <<<"${ITEMS[$i]}"
    if [ "$section" != "$last" ]; then echo; echo "  ${B}$section${N}"; last=$section; fi
    printf "  %3d) %s\n" $((i + 1)) "$label"
  done
  echo
  echo "    q) Quit"
  echo
}

run_item() {
  local n=$1 section label cmd
  if ! [[ "$n" =~ ^[0-9]+$ ]] || [ "$n" -lt 1 ] || [ "$n" -gt "${#ITEMS[@]}" ]; then
    echo "${R}No such option: $n${N}"
    return 2
  fi
  IFS='|' read -r section label cmd <<<"${ITEMS[$((n - 1))]}"
  echo
  echo "${B}==> $label${N}"
  if [ "${cmd:0:1}" = "!" ]; then
    cmd=${cmd:1}
    confirm "This changes files or the live site. Continue?" || { echo "Skipped."; return 0; }
  fi
  run eval "$cmd"
}

if [ $# -gt 0 ]; then
  run_item "$1"
  exit $?
fi

# Ctrl-C stops the running command and returns to the menu instead of quitting it.
trap 'echo' INT

while true; do
  show_menu
  read -r -p "Choose an option: " choice || { echo; exit 0; }
  case "$choice" in
    q|Q|quit|exit) exit 0 ;;
    "") continue ;;
    *) run_item "$choice"; read -r -p "${D}Press Enter to return to the menu...${N}" _ || exit 0 ;;
  esac
done
