#!/bin/bash
# 15: share the tether uplink out over the wired port (eth0).
#
# The scenario this exists for: the house modem dies. You unplug it from the
# switch, plug eth0 into that same switch, and every device in the house keeps
# internet through the iPhone tether.
#
# Mechanism is exactly module 03's: NetworkManager `shared` mode. NM spawns a
# *separate* dnsmasq instance and a *separate* nft table per shared connection,
# so this module is additive — it does not touch pi-hotspot, the `ttlfix`
# table, or the `portfwd` 443→8443 redirect.
#
# Three properties fall out of the existing setup for free:
#   * `ttlfix` rewrites TTL on `oifname <tether>` at postrouting, so traffic
#     forwarded from the LAN gets the same carrier-detection bypass the
#     hotspot clients get.
#   * `portfwd` is gated on `fib daddr type local`, so LAN clients browsing the
#     internet are not redirected into KasmVNC — only requests aimed at the Pi
#     itself are.
#   * `shared` never installs a default route, so module 04's metric ordering
#     (tether wins) is untouched.
#
# The LAN subnet (default 10.0.1.0/24, Pi at .1) is a plain RFC 1918 block, not
# the TEST-NET range the hotspot uses — PNA doesn't apply on this side, there is
# no Tesla browser here.
#
# It is deliberately a *different* block from the house modem's rather than a
# drop-in clone of it. Cloning would let devices with an unexpired lease or a
# static address carry on untouched; a distinct block instead means no duplicate
# gateway address if the modem ever ends up on the same switch by accident, at
# the cost of every client needing a fresh lease (and statics needing a manual
# change). Set LAN_SHARE_IP to the modem's own LAN IP if you'd rather have the
# drop-in behaviour.
. "$(dirname "$0")/../lib/common.sh"

SELF_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [[ -f "$SELF_ROOT/config.env" ]]; then
  load_config
else
  # Every setting this module needs has a built-in default, and the only
  # pre-existing value it reads (HOTSPOT_IP) is just a sanity check — so it
  # stays runnable on a Pi where config.env was never created.
  export PROJECT_ROOT="$SELF_ROOT"
  warn "config.env not found — using built-in defaults for this module."
fi
require_sudo

LAN_IFACE="${LAN_SHARE_IFACE:-eth0}"
LAN_IP="${LAN_SHARE_IP:-10.0.1.1}"
LAN_PREFIX="${LAN_SHARE_PREFIX:-24}"
CON_NAME="${LAN_SHARE_CON:-eth-lan-share}"
LAN_CIDR="${LAN_IP}/${LAN_PREFIX}"

step "15 — LAN share ($LAN_IFACE → $LAN_CIDR, NAT'd to the tether)"

# Re-run safety: the install below arms share mode. If the user has since
# flipped the port back to its DHCP-client role (tesla-eth / Settings GUI),
# remember that and restore it at the end instead of overriding their choice.
KEEP_NORMAL=0
if [[ -x /usr/local/bin/tesla-eth ]] && \
   [[ "$(/usr/local/bin/tesla-eth mode 2>/dev/null)" == "normal" ]]; then
  KEEP_NORMAL=1
  log "Port is currently in 'normal' mode by choice — will restore it after install."
fi

if [[ ! -e "/sys/class/net/$LAN_IFACE" ]]; then
  err "No such interface: $LAN_IFACE (set LAN_SHARE_IFACE in config.env)"
  exit 1
fi

# --- subnet collision guard --------------------------------------------------
# Two shared networks on one /24, or a LAN overlapping the tether's own subnet,
# route into each other and fail in confusing ways. Catch it before it ships.
net24() { echo "${1%.*}"; }

if [[ -n "${HOTSPOT_IP:-}" && "$(net24 "$LAN_IP")" == "$(net24 "$HOTSPOT_IP")" ]]; then
  err "$LAN_IP collides with the hotspot subnet ($HOTSPOT_IP). Pick another range."
  exit 1
fi

if tether=$(detect_tether_iface); then
  tether_ip=$(ip -o -4 addr show "$tether" 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -1)
  if [[ -n "$tether_ip" && "$(net24 "$tether_ip")" == "$(net24 "$LAN_IP")" ]]; then
    err "$LAN_IP collides with the tether subnet ($tether_ip on $tether)."
    exit 1
  fi
  log "Uplink detected: $tether ($tether_ip)"
else
  warn "No tether interface detected. Sharing will still be configured, but"
  warn "there is nothing to NAT to until the iPhone is plugged in."
fi

# --- stand down any other profile that claims the port -----------------------
# NM auto-creates a "Wired connection N" (ipv4 auto) profile for a wired port
# that has none. Left on autoconnect it races ours every time a cable goes in.
# Disable autoconnect rather than delete — the DHCP-client role is one
# `nmcli connection up` away if it's ever wanted back.
while read -r name; do
  name="${name//\\:/:}"                       # nmcli -t escapes colons in names
  [[ -z "$name" || "$name" == "$CON_NAME" ]] && continue
  [[ "$(nmcli -g connection.type connection show "$name" 2>/dev/null)" == "802-3-ethernet" ]] || continue
  [[ "$(nmcli -g connection.interface-name connection show "$name" 2>/dev/null)" == "$LAN_IFACE" ]] || continue
  log "Disabling autoconnect on competing profile: $name"
  sudo nmcli connection modify "$name" connection.autoconnect no || true
done < <(nmcli -t -f NAME connection show)

# --- the shared profile ------------------------------------------------------
if nmcli -t -f NAME connection show | sed 's/\\:/:/g' | grep -qx "$CON_NAME"; then
  log "Connection $CON_NAME exists; updating settings"
  sudo nmcli connection modify "$CON_NAME" \
    connection.interface-name "$LAN_IFACE" \
    connection.autoconnect yes \
    connection.autoconnect-priority 10 \
    ipv4.method shared \
    ipv4.addresses "$LAN_CIDR" \
    ipv4.never-default yes \
    ipv6.method ignore
else
  log "Creating connection $CON_NAME"
  sudo nmcli connection add type ethernet ifname "$LAN_IFACE" \
    con-name "$CON_NAME" autoconnect yes \
    -- \
    connection.autoconnect-priority 10 \
    ipv4.method shared \
    ipv4.addresses "$LAN_CIDR" \
    ipv4.never-default yes \
    ipv6.method ignore
fi

# --- activate (or arm) -------------------------------------------------------
carrier=$(cat "/sys/class/net/$LAN_IFACE/carrier" 2>/dev/null || echo 0)
if [[ "$carrier" == "1" ]]; then
  log "Cable present on $LAN_IFACE — activating now"
  sudo nmcli connection up "$CON_NAME"
  sleep 2
  ip -br addr show "$LAN_IFACE"
  log "Shared-mode nft tables now loaded:"
  sudo nft list tables | grep -i shared || true
else
  ok "No cable in $LAN_IFACE — the profile will activate by itself when one goes in."
fi

log "ip_forward: $(sysctl -n net.ipv4.ip_forward)  (NM sets this when a shared connection is up)"

# --- tesla-eth: reboot-free role switch (CLI + Settings GUI) ----------------
log "Deploying tesla-eth switcher CLI"
sudo install -m 0755 "$PROJECT_ROOT/templates/tesla-eth" /usr/local/bin/tesla-eth
sudo tee /etc/default/tesla-eth >/dev/null <<EOF
# Written by modules/15-lan-share.sh — read by /usr/local/bin/tesla-eth.
LAN_IFACE="$LAN_IFACE"
SHARE_CON="$CON_NAME"
EOF

log "Granting pi NOPASSWD sudo for tesla-eth only (Settings GUI needs it)"
sudo tee /etc/sudoers.d/tesla-eth >/dev/null <<'EOF'
# Allow the Settings GUI to flip the wired port's role without prompting.
# Scope is locked to this single command; no other sudo privileges.
pi ALL=(ALL) NOPASSWD: /usr/local/bin/tesla-eth
EOF
sudo chmod 0440 /etc/sudoers.d/tesla-eth
sudo visudo -c -f /etc/sudoers.d/tesla-eth

if (( KEEP_NORMAL )); then
  log "Restoring the port's 'normal' (DHCP client) role as it was before this re-run"
  sudo /usr/local/bin/tesla-eth switch normal
fi

cat <<MSG

  Emergency procedure — modem replacement
    1. UNPLUG THE MODEM from the switch first.
    2. Plug $LAN_IFACE into the switch.
    3. Devices renew onto ${LAN_IP%.*}.x with the Pi (${LAN_IP}) as gateway + DNS.
       Devices holding an old lease or a static IP just keep working.

  Never leave the modem and $LAN_IFACE on the same switch at the same time:
  two DHCP servers handing out the same range, and two hosts claiming $LAN_IP.

  Verify, once a client is attached:
    ip -br addr show $LAN_IFACE
    journalctl -u NetworkManager -g dnsmasq --since -5min
    sudo nft list ruleset | grep -A5 'nm-shared'

  Flip the port's role any time, no reboot (also in Settings → Network):
    tesla-eth switch normal     # back to DHCP client — the cable feeds the Pi
    tesla-eth switch share      # the Pi feeds the cable
    tesla-eth status

MSG
ok "Module done. Wired LAN share is armed on $LAN_IFACE."
