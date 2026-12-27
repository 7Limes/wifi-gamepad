#!/usr/bin/env bash
# Builds dist/wifi-gamepad-linux-x86_64.tar.gz. It only runs on systems with the same or a newer
# glibc than this one, so releases are built on an old Ubuntu (see .github/workflows/build.yml).
set -euo pipefail
cd "$(dirname "$0")/.."
uv run --locked --group build pyinstaller --noconfirm --log-level WARN packaging/wifi-gamepad.spec
cp README.md install-dolphin-profiles.sh dist/wifi-gamepad/
tar -C dist -czf "dist/wifi-gamepad-linux-$(uname -m).tar.gz" wifi-gamepad
