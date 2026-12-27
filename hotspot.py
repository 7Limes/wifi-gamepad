#!/usr/bin/env python3
"""Runs this laptop's Wi-Fi hotspot through NetworkManager. Used by the GUI and hotspot.sh."""
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass

import segno.helpers

PROFILE = "wifi-gamepad"
SSID = "Phone Gamepads"
CHANNELS = {"a": "36", "bg": "6"}  # 5 GHz and 2.4 GHz
PASSWORD = re.compile(r"[ -~]{8,63}")  # what WPA2 allows
PASSWORD_RULES = (
    "The password must be 8 to 63 characters: letters without accents, numbers, spaces and symbols."
)


class HotspotError(Exception):
    pass


@dataclass
class Status:
    available: bool = False  # there is a Wi-Fi adapter to use
    active: bool = False
    ssid: str = SSID
    password: str = ""  # empty until the hotspot has been set up
    address: str = ""  # this laptop's address on the hotspot
    wired: bool = False  # Ethernet keeps working while the hotspot is on


@dataclass
class Device:
    name: str
    type: str
    state: str
    connection: str  # uuid of the active connection, if any


def supported():
    return shutil.which("nmcli") is not None


def nmcli(*args):
    # A fixed locale keeps states like "activated" untranslated.
    env = {**os.environ, "LC_ALL": "C.UTF-8"}
    result = subprocess.run(
        ["nmcli", *args], capture_output=True, encoding="utf-8", errors="replace", env=env
    )
    if result.returncode:
        message = (result.stderr.strip() or "nmcli failed").splitlines()[0]
        raise HotspotError(message.removeprefix("Error: "))
    return result.stdout


def devices():
    lines = nmcli("-e", "no", "-g", "DEVICE,TYPE,STATE,CON-UUID", "device").splitlines()
    return [Device(*line.split(":", 3)) for line in lines if line.count(":") >= 3]


def wifi_device():
    device = next((d for d in devices() if d.type == "wifi"), None)
    if not device:
        raise HotspotError("No Wi-Fi adapter found.")
    return device


def read_profile():
    """The saved hotspot's settings, or an empty dict if it hasn't been set up."""
    names = nmcli("-e", "no", "-g", "NAME", "connection", "show").splitlines()
    if PROFILE not in names:
        return {}
    fields = ("connection.uuid,802-11-wireless.ssid,802-11-wireless.band,"
              "802-11-wireless-security.psk,GENERAL.STATE,IP4.ADDRESS")
    output = nmcli("-e", "no", "-s", "-t", "-f", fields, "connection", "show", PROFILE)
    return dict(line.split(":", 1) for line in output.splitlines() if ":" in line)


def modify(*settings):
    nmcli("connection", "modify", PROFILE, *settings)


def set_band(band):
    modify("802-11-wireless.band", band, "802-11-wireless.channel", CHANNELS[band])


def ensure_profile():
    profile = read_profile()
    if profile:
        return profile
    nmcli(
        "connection", "add", "type", "wifi", "ifname", wifi_device().name, "con-name", PROFILE,
        "autoconnect", "no", "ssid", SSID, "802-11-wireless.mode", "ap",
        "802-11-wireless.band", "a", "802-11-wireless.channel", CHANNELS["a"],
        "ipv4.method", "shared", "ipv6.method", "disabled",
        "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.proto", "rsn", "wifi-sec.pairwise", "ccmp",
        "wifi-sec.group", "ccmp", "wifi-sec.pmf", "disable", "wifi-sec.psk", secrets.token_hex(5),
    )
    return read_profile()


def connect(connection):
    nmcli("-w", "25", "connection", "up", connection)


def join_code(status):
    """A QR code that joins the hotspot when scanned."""
    return segno.helpers.make_wifi(ssid=status.ssid, password=status.password, security="WPA")


class Hotspot:
    def __init__(self):
        self.previous = None  # uuid of the Wi-Fi connection the hotspot replaced

    def status(self):
        found = devices()
        profile = read_profile()
        return Status(
            available=any(d.type == "wifi" for d in found),
            active=profile.get("GENERAL.STATE") == "activated",
            ssid=profile.get("802-11-wireless.ssid", SSID),
            password=profile.get("802-11-wireless-security.psk", ""),
            address=profile.get("IP4.ADDRESS[1]", "").split("/")[0],
            wired=any(d.type == "ethernet" and d.state == "connected" for d in found),
        )

    def start(self, band=None, ssid=None):
        """Start the hotspot. Without a band, use the last one, or 2.4 GHz if 5 GHz fails."""
        profile = ensure_profile()
        if ssid:
            modify("802-11-wireless.ssid", ssid)
        if band:
            set_band(band)
        nmcli("radio", "wifi", "on")
        device = self._wait_until_ready()
        if device.connection and device.connection != profile["connection.uuid"]:
            self.previous = device.connection
        try:
            try:
                connect(PROFILE)
            except HotspotError:
                if band or profile.get("802-11-wireless.band") == "bg":
                    raise
                set_band("bg")
                connect(PROFILE)
        except HotspotError:
            self._reconnect()
            raise

    def stop(self):
        nmcli("connection", "down", PROFILE)
        self._reconnect()

    def set_password(self, password):
        """Change the password, restarting the hotspot if it's on so the change takes effect."""
        if not PASSWORD.fullmatch(password):
            raise HotspotError(PASSWORD_RULES)
        profile = ensure_profile()
        modify("wifi-sec.psk", password)
        if profile.get("GENERAL.STATE") == "activated":
            self.start()

    def _wait_until_ready(self):
        for _ in range(50):  # an adapter that was just switched on takes a moment
            device = wifi_device()
            if device.state != "unavailable":
                break
            time.sleep(0.1)
        return device

    def _reconnect(self):
        # NetworkManager also rejoins known networks by itself, so this is only to make sure
        # it's the same one as before. That network may be out of range by now.
        previous, self.previous = self.previous, None
        if previous:
            try:
                connect(previous)
            except HotspotError:
                pass


def main():
    command = sys.argv[1] if len(sys.argv) == 2 else None
    band = os.environ.get("BAND")
    if command not in ("start", "stop"):
        sys.exit("Usage: ./hotspot.sh start|stop")
    if band and band not in CHANNELS:
        sys.exit("BAND must be a or bg")
    if not supported():
        sys.exit("The hotspot needs NetworkManager (nmcli).")
    hotspot = Hotspot()
    try:
        if command == "stop":
            hotspot.stop()
            return
        hotspot.start(band, os.environ.get("SSID"))
        status = hotspot.status()
    except HotspotError as error:
        sys.exit(str(error))
    join_code(status).terminal(compact=True)
    print(f"Network: {status.ssid}   Password: {status.password}")
    print("Scan to join, then run: uv run gui.py")


if __name__ == "__main__":
    main()
