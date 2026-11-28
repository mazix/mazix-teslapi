#!/bin/bash
# 15: web gateway + home launcher.
#
# nginx on :8442 terminates TLS with the same Let's Encrypt cert KasmVNC
# uses and becomes the thing :443 points at (via mazix-443). It serves the
# touch-friendly home launcher at https://$DOMAIN/ (→ /mx/), proxies the
# direct media streams (modules 16/17) and hands every other path to the
# active remote desktop, so KasmVNC / noVNC keep working exactly as before
# behind it ("Desktop" tile).
#
# If nginx is ever broken, mazix-443 notices ('nginx -t' / not running) and
# points :443 straight back at the desktop backend.
. "$(dirname "$0")/../lib/common.sh"
load_config
require_sudo

step "15 — Web gateway (nginx :8442) + home launcher"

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

log "Installing nginx"
sudo apt-get install -y nginx

# Debian's default site listens on :80, where http-redirect.py (module 05)
# already lives. Ours only listens on :8442.
if [[ -e /etc/nginx/sites-enabled/default ]]; then
  log "Disabling nginx default site (it would fight http-redirect on :80)"
  sudo rm -f /etc/nginx/sites-enabled/default
fi

log "Deploying launcher → $WEB_ROOT"
sudo install -d -m 0755 "$WEB_ROOT" "$WEB_ROOT/tiles" "$WEB_ROOT/icons"
sudo rm -rf "$WEB_ROOT/common"
sudo cp -r "$PROJECT_ROOT/web/common" "$WEB_ROOT/common"
sudo install -m 0644 "$PROJECT_ROOT/web/launcher/index.html" "$WEB_ROOT/index.html"
sudo install -m 0644 "$PROJECT_ROOT/web/launcher/launcher.js" "$WEB_ROOT/launcher.js"
sudo install -m 0644 "$PROJECT_ROOT/web/icons/desktop.svg" "$WEB_ROOT/icons/desktop.svg"
sudo install -m 0644 "$PROJECT_ROOT/web/icons/mazix.svg" "$WEB_ROOT/icons/mazix.svg"
sudo chmod -R a+rX "$WEB_ROOT"

log "Writing nginx site + snippets"
sudo install -d -m 0755 /etc/nginx/snippets /etc/nginx/conf.d
envsubst '${DOMAIN} ${CERT_FILE} ${KEY_FILE} ${WEB_ROOT}' \
  < "$PROJECT_ROOT/templates/nginx-mazix-gateway.conf.tmpl" \
  | sudo tee /etc/nginx/sites-available/mazix-gateway >/dev/null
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
echo
echo "Media tiles appear once their modules are installed:"
echo "  ./install.sh 16-hdmi-stream      # HDMI capture → Tesla, no VNC"
echo "  ./install.sh 17-carplay-bridge   # CarPlay dongle → Tesla, WebCodecs"
