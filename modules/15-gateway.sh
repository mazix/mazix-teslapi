#!/bin/bash
# 15: web gateway + home launcher + Settings page.
#
# nginx on :8442 terminates TLS with the same Let's Encrypt cert KasmVNC
# uses and becomes the thing :443 points at (via mazix-443). It serves the
# touch-friendly home launcher at https://$DOMAIN/ (→ /mx/), proxies the
# direct media streams (modules 16/17) and hands every other path to the
# active remote desktop, so KasmVNC / noVNC keep working exactly as before
# behind it ("Desktop" tile).
#
# The launcher's Settings tile (mazix-settings, 127.0.0.1:8093) replaces the
# Tk "maziX TeslaPI Settings" window of the old module 14: Bluetooth, sound
# output, desktop backend, CarPlay/HDMI options and restart/power off, from
# the car's screen, behind the desktop (KasmVNC) password.
#
# If nginx is ever broken, mazix-443 notices ('nginx -t' / not running) and
# points :443 straight back at the desktop backend.
. "$(dirname "$0")/../lib/common.sh"
load_config
require_sudo

step "15 — Web gateway (nginx :8442) + home launcher + Settings"

CERT_FILE="$HOME/.vnc/cert.pem"
KEY_FILE="$HOME/.vnc/key.pem"
WEB_ROOT="/usr/local/share/mazix/www"
export DOMAIN CERT_FILE KEY_FILE WEB_ROOT

if [[ ! -x /usr/local/sbin/mazix-443 ]]; then
  err "mazix-443 missing — run module 05 first (./install.sh 05-port-redirect)."
  exit 1
fi
if [[ ! -f "$CERT_FILE" || ! -f "$KEY_FILE" ]]; then
  err "No cert at $CERT_FILE — run modules 06 + 07 first."
  exit 1
fi

log "Installing packages: nginx, python3-aiohttp (Settings backend)"
sudo apt-get install -y nginx python3-aiohttp

# Debian's default site listens on :80, where http-redirect.py (module 05)
# already lives. Ours only listens on :8442 (+ 127.0.0.1:8440).
if [[ -e /etc/nginx/sites-enabled/default ]]; then
  log "Disabling nginx default site (it would fight http-redirect on :80)"
  sudo rm -f /etc/nginx/sites-enabled/default
fi

log "Deploying launcher + Settings page → $WEB_ROOT"
sudo install -d -m 0755 "$WEB_ROOT" "$WEB_ROOT/tiles" "$WEB_ROOT/icons"
# vendor/ = third-party files served locally (three.js, Inter font): the car
# may have no internet, so nothing comes from a CDN.
sudo rm -rf "$WEB_ROOT/common" "$WEB_ROOT/settings" "$WEB_ROOT/vendor"
sudo cp -r "$PROJECT_ROOT/web/common" "$WEB_ROOT/common"
sudo cp -r "$PROJECT_ROOT/web/settings" "$WEB_ROOT/settings"
sudo cp -r "$PROJECT_ROOT/web/vendor" "$WEB_ROOT/vendor"
# Every file of web/launcher/ (page, scripts, styles, hero photo) goes to the
# web root itself: the launcher is /mx/.
for f in "$PROJECT_ROOT"/web/launcher/*; do
  [[ -f "$f" ]] || continue
  sudo install -m 0644 "$f" "$WEB_ROOT/$(basename "$f")"
done
for icon in desktop mazix mazix-logo mazix-glyph settings; do
  sudo install -m 0644 "$PROJECT_ROOT/web/icons/$icon.svg" "$WEB_ROOT/icons/$icon.svg"
done
sudo tee "$WEB_ROOT/tiles/95-settings.json" >/dev/null <<'EOF'
{
  "id": "settings",
  "title": "Settings",
  "title_tr": "Ayarlar",
  "subtitle": "Bluetooth, sound, desktop, system",
  "subtitle_tr": "Bluetooth, ses, masaüstü, sistem",
  "href": "/mx/settings/",
  "icon": "/mx/icons/settings.svg",
  "order": 95,
  "status": "/mx/svc/settings/status"
}
EOF
sudo chmod -R a+rX "$WEB_ROOT"

log "Writing nginx site + snippets"
sudo install -d -m 0755 /etc/nginx/snippets /etc/nginx/conf.d
envsubst '${DOMAIN} ${CERT_FILE} ${KEY_FILE} ${WEB_ROOT}' \
  < "$PROJECT_ROOT/templates/nginx-mazix-gateway.conf.tmpl" \
  | sudo tee /etc/nginx/sites-available/mazix-gateway >/dev/null
envsubst '${WEB_ROOT}' \
  < "$PROJECT_ROOT/templates/nginx-mazix-app.conf.tmpl" \
  | sudo tee /etc/nginx/snippets/mazix-app.conf >/dev/null
envsubst '${DOMAIN}' \
  < "$PROJECT_ROOT/templates/nginx-mazix-desktop-proxy.conf.tmpl" \
  | sudo tee /etc/nginx/snippets/mazix-desktop-proxy.conf >/dev/null
sudo install -m 0644 "$PROJECT_ROOT/templates/nginx-mazix-ws-proxy.conf" \
  /etc/nginx/snippets/mazix-ws-proxy.conf
sudo ln -sf ../sites-available/mazix-gateway /etc/nginx/sites-enabled/mazix-gateway

log "Reloading nginx on certificate renewal (systemd path unit)"
envsubst '${CERT_FILE}' < "$PROJECT_ROOT/templates/mazix-gateway-cert.path.tmpl" \
  | sudo tee /etc/systemd/system/mazix-gateway-cert.path >/dev/null
sudo install -m 0644 "$PROJECT_ROOT/templates/mazix-gateway-cert.service" \
  /etc/systemd/system/mazix-gateway-cert.service
sudo systemctl daemon-reload
sudo systemctl enable --now mazix-gateway-cert.path

# --------------------------------------------------------------------------
# Settings backend
# --------------------------------------------------------------------------

log "Settings backend (mazix-settings, 127.0.0.1:8093)"
SETTINGS_LIB="$HOME/.local/lib/mazix/settings"
SETTINGS_ENV="$HOME/.config/mazix/settings.env"
install -d "$SETTINGS_LIB" "$(dirname "$SETTINGS_ENV")" "$HOME/.config/systemd/user"
install -m 0755 "$PROJECT_ROOT/services/settings/mazix_settings.py" "$SETTINGS_LIB/"

MAZIX_VERSION="$(grep -m1 -oE '\(v[0-9][^)]*\)' "$PROJECT_ROOT/CHANGELOG.md" 2>/dev/null | tr -d '()' || true)"
GIT_REV="$(git -C "$PROJECT_ROOT" rev-parse --short HEAD 2>/dev/null || true)"
[[ -n "$GIT_REV" ]] && MAZIX_VERSION="${MAZIX_VERSION:-dev} ($GIT_REV)"
SYSTEMCTL_BIN="$(command -v systemctl)"
# systemd EnvironmentFile quoting: wrap in "…", escape \ and ".
envq() { local v="${1//\\/\\\\}"; printf '"%s"' "${v//\"/\\\"}"; }

{
  echo "# Generated by modules/15-gateway.sh — change config.env and re-run the module."
  echo "SETTINGS_AUTH=${SETTINGS_AUTH:-kasm}"
  echo "SETTINGS_SESSION_DAYS=${SETTINGS_SESSION_DAYS:-30}"
  echo "MAZIX_CONFIG_ENV=$(envq "$PROJECT_ROOT/config.env")"
  echo "MAZIX_VERSION=$(envq "${MAZIX_VERSION:-dev}")"
  echo "HOTSPOT_SSID=$(envq "${HOTSPOT_SSID:-}")"
  echo "WIFI_IFACE=${WIFI_IFACE:-wlan0}"
  echo "SYSTEMCTL_PATH=$SYSTEMCTL_BIN"
} > "$SETTINGS_ENV"
chmod 0600 "$SETTINGS_ENV"
install -m 0644 "$PROJECT_ROOT/templates/mazix-settings.service" \
  "$HOME/.config/systemd/user/mazix-settings.service"

# Restart / Power off buttons: exactly these two commands, nothing else.
log "sudo rule for the Restart / Power off buttons (/etc/sudoers.d/mazix-settings)"
SUDOERS_TMP="$(mktemp)"
cat > "$SUDOERS_TMP" <<EOF
# maziX TeslaPI Settings page (module 15): "Restart Pi" and "Power off".
$PI_USER ALL=(root) NOPASSWD: $SYSTEMCTL_BIN reboot, $SYSTEMCTL_BIN poweroff
EOF
if sudo visudo -cq -f "$SUDOERS_TMP"; then
  sudo install -m 0440 -o root -g root "$SUDOERS_TMP" /etc/sudoers.d/mazix-settings
else
  warn "visudo rejected the rule — the Restart / Power off buttons will say 'not allowed'."
fi
rm -f "$SUDOERS_TMP"

# bluetoothctl talks to bluetoothd over D-Bus; Debian lets the 'bluetooth'
# group do that without a desktop session (bt-agent already relies on it).
if getent group bluetooth >/dev/null; then
  sudo usermod -aG bluetooth "$PI_USER" || true
fi

if [[ ! -s "$HOME/.kasmpasswd" && "${SETTINGS_AUTH:-kasm}" != "off" ]]; then
  warn "No ~/.kasmpasswd yet — the Settings page can't be unlocked until module 06 sets the desktop password."
fi

log "Replacing the Tk Settings window (old module 14) with a desktop shortcut to the page"
rm -rf "$HOME/teslapi-settings"
rm -f "$HOME/Desktop/teslapi-settings.desktop"
mkdir -p "$HOME/Desktop"
install -m 0755 "$PROJECT_ROOT/templates/mazix-settings.desktop" "$HOME/Desktop/mazix-settings.desktop"
DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus" \
  gio set "$HOME/Desktop/mazix-settings.desktop" "metadata::trusted" true 2>/dev/null || true

systemctl --user daemon-reload
systemctl --user enable mazix-settings.service
systemctl --user restart mazix-settings.service

# --------------------------------------------------------------------------
# Go live
# --------------------------------------------------------------------------

log "Enabling gateway and re-pointing :443"
sudo install -d -m 0755 /etc/mazix
echo "enabled $(date -Iseconds)" | sudo tee /etc/mazix/gateway.enabled >/dev/null
sudo systemctl enable nginx.service >/dev/null 2>&1 || true
# mazix-443 writes conf.d/mazix-desktop-upstream.conf (needed before
# 'nginx -t' can pass) and the Desktop tile, (re)starts nginx, and only
# moves :443 over to :8442 once nginx is actually running.
sudo /usr/local/sbin/mazix-443 apply

if sudo nginx -t -q 2>/dev/null && systemctl is-active --quiet nginx.service; then
  ok "Gateway up: https://$DOMAIN/ → launcher, Desktop tile → $(cat /etc/tesla-display/active 2>/dev/null || echo kasmvnc)."
else
  err "nginx is not healthy; :443 still points at the desktop directly."
  err "Check: sudo nginx -t   and   journalctl -u nginx -n 30"
  exit 1
fi

sleep 1
if systemctl --user is-active --quiet mazix-settings.service; then
  ok "Settings page: https://$DOMAIN/mx/settings/ (unlock with the desktop password)."
else
  err "mazix-settings failed to start. See: journalctl --user -u mazix-settings -n 30"
  exit 1
fi
echo
echo "On the Pi itself: desktop icon 'maziX Settings' (http://127.0.0.1:8440/mx/settings/)."
echo "Media tiles appear once their modules are installed:"
echo "  ./install.sh 16-hdmi-stream      # HDMI capture → Tesla, no VNC"
echo "  ./install.sh 17-carplay-bridge   # CarPlay dongle → Tesla, WebCodecs"
