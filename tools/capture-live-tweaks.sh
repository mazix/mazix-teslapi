#!/bin/bash
# Copy the live-only desktop tweaks (see CHANGELOG "Live-only adjustments")
# from this Pi into templates/desktop-tweaks/ so module 10 can reinstall
# them on a clean system. Run it on the Pi that has them, from the repo:
#
#   tools/capture-live-tweaks.sh && git status templates/desktop-tweaks
#
# It only reads the files listed below and never touches anything else.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/templates/desktop-tweaks"

declare -A FILES=(
  [matchbox-keyboard-toggle]="$HOME/.local/bin/matchbox-keyboard-toggle"
  [keyboard-tr.xml]="/usr/share/matchbox-keyboard/keyboard-tr.xml"
  [lxpanel-panel]="$HOME/.config/lxpanel-pi/panels/panel"
)

mkdir -p "$DEST"
for name in "${!FILES[@]}"; do
  src="${FILES[$name]}"
  if [[ -f "$src" ]]; then
    cp "$src" "$DEST/$name"
    echo "[+] $src → templates/desktop-tweaks/$name"
  else
    echo "[!] not found: $src"
  fi
done

echo
echo "Review, then commit:"
echo "  git add templates/desktop-tweaks && git commit -m 'Capture live desktop tweaks'"
