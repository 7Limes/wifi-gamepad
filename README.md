# Wi-Fi Gamepad

Turns up to four devices into gamepads for this laptop. Devices open a web page; each one
becomes a separate Linux gamepad named `Phone Gamepad 1` to `4`. Tilt steering drives the
analog stick, so Mario Kart Wii sees an ordinary Classic (or GameCube) Controller.

## One-time setup

1. Let devices through the firewall (replace `wlp2s0` if your Wi-Fi adapter differs):

   ```sh
   sudo ufw allow in on wlp2s0 to any port 8080,8443 proto tcp   # the gamepad page
   sudo ufw allow in on wlp2s0 to any port 67 proto udp          # hotspot: addresses
   sudo ufw allow in on wlp2s0 to any port 53                    # hotspot: DNS
   ```

2. Add the controller profiles to Dolphin: `./install-dolphin-profiles.sh`

3. Start the server (`uv run gui.py`, then *Start server*), **then** open Dolphin → Controllers. For each player,
   set Wii Remote N to *Emulated Wii Remote*, click *Configure*, and load the matching
   `Phone Gamepad N` profile. (GameCube ports work too: *Standard Controller* has the same profiles.)

## Playing

```sh
./hotspot.sh start     # skip this if the devices share your normal Wi-Fi
uv run gui.py          # click Start server before opening Dolphin
./hotspot.sh stop      # reconnects your normal Wi-Fi
```

Each device can set a nickname on its start page, which is shown in the window. Reload the page to
change it later.

The light on each row blinks when that device presses a button or moves its stick.

In the window, drag a device to change which player it is, or click its ✕ to disconnect it. A
disconnected device stays out until its user taps a start button again. To run without a window, use
`uv run server.py`.

Scan the first code to join the hotspot and the second to open the gamepad. The hotspot takes
over the Wi-Fi adapter, so the laptop has no internet while it runs unless it's on Ethernet.

## Device tips

- **Tilt** needs the secure page, so accept the certificate warning once per device.
- **iPhone:** turn on Portrait Orientation Lock. The pad stays landscape by itself.
- If a device says the hotspot has no internet, choose to stay connected.
- Tilt also moves menu selections until you touch the D-pad. That pauses steering (the bar dims)
  until you hold A, B or R for a moment.
- **Auto A** holds the accelerator. Turn it off in menus.
- A thumb placed between A and R presses both.
- Steering too twitchy or too slow? Settings → *Full tilt at*.
- Settings → *Tilt forward and back* adds the stick's up/down axis. Center is however you were holding
  the device when you closed Settings; tap **Recenter** to reset it.
- Can't see the hotspot? Try 2.4 GHz: `BAND=bg ./hotspot.sh start`

A device that locks or loses signal has its buttons released within 1.5 seconds, and it gets the same
player number when it returns. After 10 seconds its slot can go to a new device if all are taken.
