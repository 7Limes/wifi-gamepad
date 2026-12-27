#!/usr/bin/env bash
# Add "Phone Gamepad 1-4" profiles to Dolphin, for both an emulated Wii Remote with
# Classic Controller and a GameCube controller.
# Only writes those files; your current controller setup is left alone.
set -euo pipefail
flatpak_dir="$HOME/.var/app/org.DolphinEmu.dolphin-emu/config/dolphin-emu"
config="${1:-$flatpak_dir}"
[[ -d "$config" ]] || config="${XDG_CONFIG_HOME:-$HOME/.config}/dolphin-emu"
[[ -d "$config" ]] || { echo "Dolphin config folder not found. Pass it as an argument." >&2; exit 1; }
mkdir -p "$config/Profiles/GCPad" "$config/Profiles/Wiimote"
for n in 1 2 3 4; do
  cat > "$config/Profiles/GCPad/Phone Gamepad $n.ini" <<EOF
[Profile]
Device = evdev/0/Phone Gamepad $n
Buttons/A = \`SOUTH\`
Buttons/B = \`EAST\`
Buttons/X = \`NORTH\`
Buttons/Y = \`WEST\`
Buttons/Z = \`TR2\`
Buttons/Start = \`START\`
Main Stick/Up = \`Axis 1-\`
Main Stick/Down = \`Axis 1+\`
Main Stick/Left = \`Axis 0-\`
Main Stick/Right = \`Axis 0+\`
Triggers/L = \`TL\`
Triggers/R = \`TR\`
Triggers/L-Analog = \`TL\`
Triggers/R-Analog = \`TR\`
D-Pad/Up = \`DPAD_UP\`
D-Pad/Down = \`DPAD_DOWN\`
D-Pad/Left = \`DPAD_LEFT\`
D-Pad/Right = \`DPAD_RIGHT\`
EOF
  cat > "$config/Profiles/Wiimote/Phone Gamepad $n.ini" <<EOF
[Profile]
Device = SDL/0/Phone Gamepad $n
Extension = Classic
Classic/Buttons/A = \`Button S\`
Classic/Buttons/B = \`Button E\`
Classic/Buttons/X = \`Button W\`
Classic/Buttons/Y = \`Button N\`
Classic/Buttons/ZR = \`Trigger R\`
Classic/Buttons/+ = \`Start\`
Classic/Triggers/L = \`Shoulder L\`
Classic/Triggers/R = \`Shoulder R\`
Classic/Left Stick/Up = \`Axis 1-\`
Classic/Left Stick/Down = \`Axis 1+\`
Classic/Left Stick/Left = \`Axis 0-\`
Classic/Left Stick/Right = \`Axis 0+\`
Classic/D-Pad/Up = \`Pad N\`
Classic/D-Pad/Down = \`Pad S\`
Classic/D-Pad/Left = \`Pad W\`
Classic/D-Pad/Right = \`Pad E\`
EOF
done
echo "Installed Wii Remote and GameCube profiles for 4 devices in $config/Profiles"
