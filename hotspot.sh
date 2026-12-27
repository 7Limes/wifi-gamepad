#!/usr/bin/env bash
# Usage: ./hotspot.sh start|stop
# Starting replaces this laptop's current Wi-Fi connection until you stop it.
# BAND=bg ./hotspot.sh start   uses 2.4 GHz if a phone can't see the 5 GHz network.
set -euo pipefail
cd "$(dirname "$0")"
name=wifi-gamepad
ssid="${SSID:-Phone Gamepads}"

case "${1:-}" in
  start)
    case "${BAND:-a}" in
      a) band=a channel=36 ;;
      bg) band=bg channel=6 ;;
      *) echo "BAND must be a or bg" >&2; exit 1 ;;
    esac
    if ! nmcli -g connection.id connection show "$name" >/dev/null 2>&1; then
      iface=$(nmcli -g DEVICE,TYPE device | awk -F: '$2 == "wifi" { print $1; exit }')
      [[ -n "$iface" ]] || { echo "No Wi-Fi adapter found" >&2; exit 1; }
      nmcli connection add type wifi ifname "$iface" con-name "$name" autoconnect no ssid "$ssid" \
        802-11-wireless.mode ap ipv4.method shared ipv6.method disabled \
        wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp \
        wifi-sec.pmf disable wifi-sec.psk "$(openssl rand -hex 5)" >/dev/null
    fi
    nmcli connection modify "$name" 802-11-wireless.ssid "$ssid" \
      802-11-wireless.band "$band" 802-11-wireless.channel "$channel"
    nmcli connection up "$name"
    psk=$(nmcli -s -g 802-11-wireless-security.psk connection show "$name")
    uv run python -c 'import segno, sys; segno.make(f"WIFI:T:WPA;S:{sys.argv[1]};P:{sys.argv[2]};;").terminal(compact=True)' "$ssid" "$psk"
    echo "Network: $ssid   Password: $psk"
    echo "Scan to join, then run: uv run server.py"
    ;;
  stop)
    nmcli connection down "$name"
    ;;
  *)
    echo "Usage: $0 start|stop" >&2; exit 1 ;;
esac
