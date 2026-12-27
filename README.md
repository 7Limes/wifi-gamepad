# Wi-Fi Gamepad

Turns up to four devices into gamepads for this laptop. Devices open a web page; each one
becomes a separate Linux gamepad named `Phone Gamepad 1` to `4`, which Dolphin uses as a
Wii Remote. There are three layouts:

- **Mario Kart: tilt to steer** and **Mario Kart: thumbstick** act as a Classic Controller.
- **Wii Remote** looks like the real thing and has nothing plugged into it, for other games. Turn the device sideways for games that
  want the remote sideways. B sits beside A instead of on the back. It can't point at the screen.

Choosing a layout plugs in or unplugs the Classic Controller by itself, even while a game is running,
so nothing needs changing in Dolphin. Mario Kart Wii doesn't allow that during a race, though.

## One-time setup

1. Let devices through the firewall (replace `wlp2s0` if your Wi-Fi adapter differs):

   ```sh
   sudo ufw allow in on wlp2s0 to any port 8080,8443 proto tcp   # the gamepad page
   sudo ufw allow in on wlp2s0 to any port 67 proto udp          # hotspot: addresses
   sudo ufw allow in on wlp2s0 to any port 53                    # hotspot: DNS
   ```

2. With Dolphin closed, run `./install-dolphin-profiles.sh`. It adds a controller profile for each
   gamepad and updates any players that already use one. Run it again after updating this app.

3. The first time only: start the server (`uv run gui.py`, then *Start server*), **then** open
   Dolphin → Controllers. For each player, set Wii Remote N to *Emulated Wii Remote*, click
   *Configure*, and load the matching `Phone Gamepad N` profile.

## Playing

```sh
uv run gui.py
```

1. Click **Turn on hotspot**, or skip this if the devices share your normal Wi-Fi. Scan the code to
   join it.
2. Click **Start server** before opening Dolphin. Scan its code to open the gamepad.

The hotspot takes over the Wi-Fi adapter, so the laptop has no internet while it runs unless it's on
Ethernet. Turning it off, or closing the window, reconnects your normal Wi-Fi. **Password…** changes
the hotspot's password; devices that saved the old one may have to forget the network first.

Each device can set a nickname on its start page, which is shown in the window. Reload the page to
change it later.

The light on each row blinks when that device presses a button or moves its stick.

In the window, drag a device to change which player it is, or click its ✕ to disconnect it. A
disconnected device stays out until its user taps a start button again.

To run without a window, use `./hotspot.sh start`, `uv run server.py` and `./hotspot.sh stop`.

## Device tips

- **Tilt** needs the secure page, so accept the certificate warning once per device.
- **iPhone:** turn on Portrait Orientation Lock. The pad stays landscape by itself.
- If a device says the hotspot has no internet, choose to stay connected.
- In Mario Kart menus, **Go** chooses and **Brake** goes back.
- Tilt also moves menu selections until you touch the D-pad. That pauses steering (the bar dims)
  until you hold Go, Brake or Drift for a moment.
- **Auto go** holds the accelerator. Turn it off in menus.
- A thumb placed between Go and Drift presses both.
- The D-pad does tricks and wheelies. Settings → *Flick device to do tricks* does too.
- Steering too twitchy or too slow? Settings → *Full tilt at*.
- To tilt a bike in midair or aim items while steering with tilt, turn on Settings → *Lean forward and
  back*. Center is however you were holding the device when you closed Settings; tap **Recenter** to
  reset it.
- In the Wii Remote layout, **Motion** sends the device's real tilt and shakes. It also needs the secure page.
- Can't see the hotspot? Turn it off, then run `BAND=bg ./hotspot.sh start` to switch it to 2.4 GHz. The window
  keeps using that until you run it with `BAND=a`.

A device that locks or loses signal has its buttons released within 1.5 seconds, and it gets the same
player number when it returns. After 10 seconds its slot can go to a new device if all are taken.
