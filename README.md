# Wi-Fi Gamepad

Turns up to four phones into gamepads for this laptop. Phones open a web page; each one
becomes a separate Linux gamepad named `Phone Gamepad 1` to `4`. Tilt steering drives the
analog stick, so Mario Kart Wii sees an ordinary Classic (or GameCube) Controller.

## One-time setup

1. Let phones through the firewall (replace `wlp2s0` if your Wi-Fi adapter differs):

   ```sh
   sudo ufw allow in on wlp2s0 to any port 8080,8443 proto tcp   # the gamepad page
   sudo ufw allow in on wlp2s0 to any port 67 proto udp          # hotspot: addresses
   sudo ufw allow in on wlp2s0 to any port 53                    # hotspot: DNS
   ```

2. Add the controller profiles to Dolphin: `./install-dolphin-profiles.sh`

3. Start the server (`uv run server.py`), **then** open Dolphin → Controllers. For each player,
   set Wii Remote N to *Emulated Wii Remote*, click *Configure*, and load the matching
   `Phone Gamepad N` profile. (GameCube ports work too: *Standard Controller* has the same profiles.)

## Playing

```sh
./hotspot.sh start     # skip this if the phones share your normal Wi-Fi
uv run server.py       # start before Dolphin; Ctrl+C to stop
./hotspot.sh stop      # reconnects your normal Wi-Fi
```

Scan the first code to join the hotspot and the second to open the gamepad. The hotspot takes
over the Wi-Fi adapter, so the laptop has no internet while it runs unless it's on Ethernet.

## Phone tips

- **Tilt** needs the secure page, so accept the certificate warning once per phone.
- **iPhone:** turn on Portrait Orientation Lock. The pad stays landscape by itself.
- If a phone says the hotspot has no internet, choose to stay connected.
- Tilt also moves menu selections until you touch the D-pad. That pauses steering (the bar dims)
  until you hold A, B or R for a moment.
- **Auto A** holds the accelerator. Turn it off in menus.
- A thumb placed between A and R presses both.
- Steering too twitchy or too slow? Settings → *Full tilt at*.
- Settings → *Tilt forward and back* adds the stick's up/down axis. Center is however you were holding
  the phone when you closed Settings; tap **Recenter** to reset it.
- Can't see the hotspot? Try 2.4 GHz: `BAND=bg ./hotspot.sh start`

A phone that locks or loses signal has its buttons released within 1.5 seconds, and it gets the same
player number when it returns. After 10 seconds its slot can go to a new phone if all are taken.
