#!/bin/bash
# 05: install the :443 redirect, plus an HTTP/80 -> HTTPS 301 redirector
# for browsers (e.g. Tesla's Chromium) that try http:// before https://.
#
# The redirect itself is owned by /usr/local/sbin/mazix-443: it points :443
# at KasmVNC (:8443) by default, at the hwaccel backend (:8444) when module
# 11 says so, and at the web gateway (:8442) once module 15 is installed.
. "$(dirname "$0")/../lib/common.sh"
load_config
require_sudo

step "05 — :443 redirect (mazix-443)"

sudo install -m 0755 "$PROJECT_ROOT/templates/mazix-443" /usr/local/sbin/mazix-443
sudo mkdir -p /etc/nftables.d
sudo /usr/local/sbin/mazix-443 apply

step "05 — HTTP/80 → HTTPS 301 redirector"

sudo install -m 0755 "$PROJECT_ROOT/templates/http-redirect.py" /usr/local/sbin/http-redirect.py
sudo install -m 0644 "$PROJECT_ROOT/templates/http-redirect.service" /etc/systemd/system/http-redirect.service
sudo systemctl daemon-reload
sudo systemctl enable --now http-redirect.service

ok "Port redirect installed. https://${DOMAIN} → $(sudo /usr/local/sbin/mazix-443 status | awk -F' : ' '/:443 redirect/ {print $2}')  (http:// also redirected)"
