#!/usr/bin/env bash
# Set up Dolphin for "Phone Gamepad 1-4". Each one is an emulated Wii Remote that the web page
# can plug a Classic Controller into: the Mario Kart layouts do, the Wii Remote layout doesn't.
#
# This adds a controller profile for each. Players in Dolphin's settings that already use one of
# these gamepads are updated too, after saving a backup. Everything else is left alone.
set -euo pipefail
flatpak_dir="$HOME/.var/app/org.DolphinEmu.dolphin-emu/config/dolphin-emu"
config="${1:-$flatpak_dir}"
[[ -d "$config" ]] || config="${XDG_CONFIG_HOME:-$HOME/.config}/dolphin-emu"
[[ -d "$config" ]] || { echo "Dolphin config folder not found. Pass it as an argument." >&2; exit 1; }
# Dolphin would overwrite the changes when it closes.
if pgrep -x dolphin-emu > /dev/null; then echo "Close Dolphin first." >&2; exit 1; fi

python3 - "$config" <<'EOF'
import re
import shutil
import sys
import time
from pathlib import Path

# server.py holds this button while a Mario Kart layout is in use.
CLASSIC = "`Thumb L`"

# Extension 2 is the Classic Controller and 0 is none. Dolphin keeps checking it while playing.
PROFILE = {"Extension": f"{CLASSIC} * 2", "IR/Hide": "1", "Tilt/Angle": "90."}

# Dolphin still reads the remote's own controls while something is plugged into it, so these
# have to be switched off then. Shake is up and down only (Z), because other directions
# disturb Mario Kart's steering.
REMOTE = {
    "Buttons/A": "Button S", "Buttons/B": "Button E", "Buttons/1": "Button W", "Buttons/2": "Button N",
    "Buttons/+": "Start", "Buttons/-": "Back", "Buttons/Home": "Shoulder R", "Shake/Z": "Shoulder L",
    "D-Pad/Up": "Pad N", "D-Pad/Down": "Pad S", "D-Pad/Left": "Pad W", "D-Pad/Right": "Pad E",
    "Tilt/Forward": "Axis 1-", "Tilt/Backward": "Axis 1+", "Tilt/Left": "Axis 0-", "Tilt/Right": "Axis 0+",
}
PROFILE |= {key: f"`{control}` & !{CLASSIC}" for key, control in REMOTE.items()}

PROFILE |= {f"Classic/{key}": f"`{control}`" for key, control in {
    "Buttons/A": "Button S", "Buttons/B": "Button E", "Buttons/X": "Button W",
    "Buttons/+": "Start", "Buttons/Home": "Back", "Triggers/L": "Shoulder L", "Triggers/R": "Shoulder R",
    "Left Stick/Up": "Axis 1-", "Left Stick/Down": "Axis 1+",
    "Left Stick/Left": "Axis 0-", "Left Stick/Right": "Axis 0+",
    "D-Pad/Up": "Pad N", "D-Pad/Down": "Pad S", "D-Pad/Left": "Pad W", "D-Pad/Right": "Pad E",
}.items()}
# Old settings in these groups are cleared so that they can't get in the way.
REPLACED = re.compile(r"(Device|Extension|(Buttons|D-Pad|IR|Shake|Tilt|Classic)/.*) *=")


def lines(number):
    settings = {"Device": f"SDL/0/Phone Gamepad {number}"} | PROFILE
    return [f"{key} = {value}" for key, value in settings.items()]


config = Path(sys.argv[1])
profiles = config / "Profiles" / "Wiimote"
profiles.mkdir(parents=True, exist_ok=True)
for number in range(1, 5):
    text = "\n".join(["[Profile]", *lines(number)]) + "\n"
    (profiles / f"Phone Gamepad {number}.ini").write_text(text)
print(f"Added Phone Gamepad profiles to {profiles}")

live = config / "WiimoteNew.ini"
old = live.read_text() if live.exists() else ""
updated = []


def update(section):
    device = re.search(r"^Device *= *SDL/\d+/Phone Gamepad (\d)$", section[0], re.M)
    if not device:
        return section[0]
    header, *rest = section[0].rstrip("\n").split("\n")
    updated.append(header.strip("[]"))
    kept = [line for line in rest if not REPLACED.match(line)]
    return "\n".join([header, *lines(device[1]), *kept]) + "\n"


new = re.sub(r"^\[Wiimote[1-4]\]\n(?:(?!\[).*\n?)*", update, old, flags=re.M)
if new != old:
    backup = live.with_name(f"WiimoteNew.ini.{time.strftime('%Y%m%d-%H%M%S')}.bak")
    shutil.copy2(live, backup)
    live.write_text(new)
    print(f"Updated {', '.join(updated)} in Dolphin's settings. The old ones are in {backup.name}")
elif updated:
    print("Dolphin's settings are already up to date")
else:
    print("No player uses a Phone Gamepad yet. Load the profiles in Dolphin's Controllers window.")
EOF
