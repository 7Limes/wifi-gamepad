#!/usr/bin/env bash
# Usage: ./hotspot.sh start|stop
# Starting replaces this laptop's current Wi-Fi connection until you stop it.
# BAND=bg ./hotspot.sh start   uses 2.4 GHz from then on, if a device can't see the 5 GHz network.
# BAND=a ./hotspot.sh start    goes back to 5 GHz.
set -euo pipefail
cd "$(dirname "$0")"
exec uv run --quiet hotspot.py "$@"
