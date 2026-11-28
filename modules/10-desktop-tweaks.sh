#!/bin/bash
# 10 (optional, run by name): desktop tweaks that used to be live-only.
#
#   ./install.sh 10-desktop-tweaks
#
# Installs whatever templates/desktop-tweaks/MANIFEST lists and the repo
# actually contains:
#   - MATE polkit duplicate-agent popup suppression (always shipped)
#   - matchbox on-screen keyboard toggle + its lxpanel button
#   - Turkish QWERTY layout for matchbox-keyboard
# The last two only existed on the Pi they were built on: run
# tools/capture-live-tweaks.sh there once and commit the result, and from
# then on a clean install reproduces them.
. "$(dirname "$0")/../lib/common.sh"
PROJECT_ROOT="${PROJECT_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
require_sudo

step "10 — Desktop tweaks (optional)"

DIR="$PROJECT_ROOT/templates/desktop-tweaks"
installed=0
skipped=()

if [[ -f "$DIR/matchbox-keyboard-toggle" || -f "$DIR/keyboard-tr.xml" ]]; then
  log "Installing matchbox-keyboard + xdotool"
  sudo apt-get install -y matchbox-keyboard xdotool
fi

while read -r src dest mode; do
  [[ -z "$src" || "$src" == \#* ]] && continue
  if [[ ! -f "$DIR/$src" ]]; then
    skipped+=("$src")
    continue
  fi
  dest="${dest/#\~/$HOME}"
  if [[ "$dest" == "$HOME"/* ]]; then
    install -D -m "$mode" "$DIR/$src" "$dest"
  else
    sudo install -D -m "$mode" "$DIR/$src" "$dest"
  fi
  log "  $src → $dest"
  installed=$((installed + 1))
done < "$DIR/MANIFEST"

ok "$installed desktop tweak(s) installed."
if (( ${#skipped[@]} )); then
  warn "Not in the repo yet: ${skipped[*]}"
  warn "Capture them on the Pi that has them: tools/capture-live-tweaks.sh"
fi
echo "Log out of the desktop session (or reboot) for autostart/panel changes to apply."
