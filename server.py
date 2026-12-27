#!/usr/bin/env python3
"""Serve a gamepad web page and expose each connected device as a virtual gamepad."""
import argparse
import asyncio
import json
import os
import re
import signal
import ssl
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import segno
from aiohttp import WSMsgType, web
from evdev import AbsInfo, UInput, ecodes as e

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
if getattr(sys, "frozen", False):
    # The packaged app's folder is replaced by updates, and a new certificate would make every
    # device show its warning again.
    CERTS = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "wifi-gamepad/certs"
else:
    CERTS = ROOT / "certs"

# Bit order of the button mask. Must match BUTTONS in static/app.js, which decides what each
# one does. install-dolphin-profiles.sh connects them to Dolphin's emulated Wii Remote.
BUTTONS = [
    e.BTN_SOUTH,
    e.BTN_EAST,
    e.BTN_NORTH,
    e.BTN_WEST,
    e.BTN_START,
    e.BTN_SELECT,  # not BTN_MODE as well, because Steam reacts to that
    e.BTN_TL,
    e.BTN_TR,
    e.BTN_DPAD_UP,
    e.BTN_DPAD_DOWN,
    e.BTN_DPAD_LEFT,
    e.BTN_DPAD_RIGHT,
    e.BTN_THUMBL,  # held while the layout needs a Classic Controller plugged into the remote
]
CLASSIC = 1 << BUTTONS.index(e.BTN_THUMBL)
AXIS_MAX = 32767
NEUTRAL = (0, 0, 0)
NOTICEABLE = AXIS_MAX * 0.05  # smaller stick changes, like a hand's tremor, aren't reported

INPUT_TIMEOUT = 1.5  # seconds of silence before everything is released
RECLAIM_AFTER = 10  # seconds a disconnected device keeps its slot if others are waiting
ACK_INTERVAL = 0.5

# Replies to a device that isn't playing. Anything above zero is its player number.
FULL = 0
KICKED = -1  # must match KICKED in static/app.js

MAX_NAME = 24  # must match the nickname field in static/index.html
CLIENT_ID = re.compile(r"[A-Za-z0-9]{8,64}")
STATE = re.compile(r"(\d{1,5}),(-?\d{1,5}),(-?\d{1,5})")


def parse_state(text):
    match = STATE.fullmatch(text)
    if not match:
        raise ValueError(f"bad input message: {text[:40]!r}")
    mask, x, y = map(int, match.groups())
    clamp = lambda v: max(-AXIS_MAX, min(AXIS_MAX, v))
    return mask & ((1 << len(BUTTONS)) - 1), clamp(x), clamp(y)


@dataclass
class Device:
    id: str
    name: str
    address: str
    active: bool = False
    last_seen: float = 0.0


@dataclass(frozen=True)
class DeviceInfo:
    """A read-only copy of a device's details that is safe to hand to another thread."""

    id: str
    name: str
    address: str
    active: bool


class Slot:
    """One player: a virtual gamepad plus the device currently using it."""

    def __init__(self, number):
        self.number = number
        axis = AbsInfo(value=0, min=-AXIS_MAX, max=AXIS_MAX, fuzz=0, flat=0, resolution=0)
        self.gamepad = UInput(
            {e.EV_KEY: BUTTONS, e.EV_ABS: [(e.ABS_X, axis), (e.ABS_Y, axis)]},
            name=f"Phone Gamepad {number}",
            bustype=e.BUS_VIRTUAL,
            vendor=0x1209,
            product=0x0001,
        )
        self.state = NEUTRAL
        self.reported = NEUTRAL  # the state when input was last reported
        self.device = None

    def apply(self, state):
        if state == self.state:
            return
        mask, x, y = state
        changed = mask ^ self.state[0]
        for bit, code in enumerate(BUTTONS):
            if changed >> bit & 1:
                self.gamepad.write(e.EV_KEY, code, mask >> bit & 1)
        self.gamepad.write(e.EV_ABS, e.ABS_X, x)
        self.gamepad.write(e.EV_ABS, e.ABS_Y, y)
        self.gamepad.syn()
        self.state = state

    def release(self):
        """Let go of everything, but don't unplug the Classic Controller in the middle of a game."""
        self.apply((self.state[0] & CLASSIC, 0, 0))
        self.reported = self.state

    def has_news(self):
        """Whether a button or the stick has noticeably changed since this last said so."""
        (mask, x, y), (old_mask, old_x, old_y) = self.state, self.reported
        if mask == old_mask and max(abs(x - old_x), abs(y - old_y)) < NOTICEABLE:
            return False
        self.reported = self.state
        return True

    def assign(self, device):
        """Give this gamepad to a device (or None), releasing whatever was held."""
        self.release()
        self.device = device


class Players:
    """Which device is which player. Only touch this from the server's event loop."""

    def __init__(self, count, on_change, on_input):
        self.slots = []
        self.kicked = set()
        self.on_change = on_change
        self.on_input = on_input
        try:
            for number in range(1, count + 1):
                self.slots.append(Slot(number))
        except BaseException:
            self.close()
            raise

    def snapshot(self):
        """One entry per player: a DeviceInfo, or None for an empty slot."""
        devices = [slot.device for slot in self.slots]
        return [p and DeviceInfo(p.id, p.name, p.address, p.active) for p in devices]

    def changed(self):
        self.on_change(self.snapshot())

    def find(self, client):
        return next((s for s in self.slots if s.device and s.device.id == client), None)

    def claim(self, client, name, address):
        """Return the device's slot, assigning one if needed. None when full."""
        if slot := self.find(client):
            return slot
        slot = next((s for s in self.slots if s.device is None), None)
        if slot is None:
            stale = [
                s
                for s in self.slots
                if not s.device.active and time.monotonic() - s.device.last_seen > RECLAIM_AFTER
            ]
            slot = min(stale, key=lambda s: s.device.last_seen, default=None)
        if slot:
            slot.assign(Device(client, name, address))
        return slot

    def input(self, client, name, address, state):
        """Apply a device's state. Returns its player number, FULL or KICKED."""
        if client in self.kicked:
            return KICKED
        slot = self.claim(client, name, address)
        if slot is None:
            return FULL
        device = slot.device
        device.last_seen = time.monotonic()
        if (device.active, device.name, device.address) != (True, name, address):
            device.active, device.name, device.address = True, name, address
            self.changed()
        slot.apply(state)
        if slot.has_news():
            self.on_input(client)
        return slot.number

    def disconnect(self, client):
        """The device went quiet. It keeps its slot so it can come back."""
        slot = self.find(client)
        if slot and slot.device.active:
            slot.release()
            slot.device.active = False
            self.changed()

    def kick(self, client):
        """Remove a device and ignore it until its user chooses to join again."""
        if slot := self.find(client):
            slot.assign(None)
            self.kicked.add(client)
            self.changed()

    def move(self, client, index):
        """Move a device to another place in the player order, shifting the others."""
        slot = self.find(client)
        if slot is None or not 0 <= index < len(self.slots):
            return
        devices = [s.device for s in self.slots]
        devices.insert(index, devices.pop(slot.number - 1))
        for slot, device in zip(self.slots, devices):
            if slot.device is not device:
                slot.assign(device)
        self.changed()

    async def watchdog(self):
        while True:
            await asyncio.sleep(0.25)
            now = time.monotonic()
            for slot in self.slots:
                device = slot.device
                if device and device.active and now - device.last_seen > INPUT_TIMEOUT:
                    self.disconnect(device.id)

    def close(self):
        for slot in self.slots:
            slot.apply(NEUTRAL)
            slot.gamepad.close()


PLAYERS = web.AppKey("players", Players)
CONNECTIONS = web.AppKey("connections", dict)  # client id -> its newest WebSocket


def check_client(request):
    """Reject other websites' requests and return the device's id."""
    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc != request.host:
        raise web.HTTPForbidden(text="cross-origin request")
    client = request.query.get("id", "")
    if not CLIENT_ID.fullmatch(client):
        raise web.HTTPBadRequest(text="bad client id")
    if "join" in request.query:  # sent only after the user taps a start button
        request.app[PLAYERS].kicked.discard(client)
    return client


def clean_name(text):
    """Make a nickname safe to display: one short line without control characters."""
    joiner = "\u200d"  # invisible, but holds some emoji together
    text = "".join(
        c for c in " ".join(text.split()) if c == joiner or unicodedata.category(c)[0] != "C"
    )
    return text[:MAX_NAME].strip(" " + joiner)


def client_name(request):
    if name := clean_name(request.query.get("name", "")):
        return name
    agent = request.headers.get("User-Agent", "")
    return next((name for name in ("iPhone", "iPad", "Android") if name in agent), "Browser")


async def ws_handler(request):
    client = check_client(request)
    players, connections = request.app[PLAYERS], request.app[CONNECTIONS]
    ws = web.WebSocketResponse(max_msg_size=1024)
    await ws.prepare(request)
    connections[client] = ws
    name = client_name(request)
    last_ack = 0.0
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                break
            try:
                state = parse_state(msg.data)
            except ValueError:
                break
            number = players.input(client, name, request.remote, state)
            if number == KICKED:
                await ws.send_str(str(number))
                break
            if time.monotonic() - last_ack > ACK_INTERVAL:
                last_ack = time.monotonic()
                await ws.send_str(str(number))
    except ConnectionError:
        pass
    finally:
        # A reconnecting device may already have replaced this socket.
        if connections.get(client) is ws:
            del connections[client]
            players.disconnect(client)
    return ws


async def post_handler(request):
    """Fallback for browsers that refuse secure WebSockets on self-signed certs."""
    client = check_client(request)
    try:
        state = parse_state(await request.text())
    except ValueError as err:
        raise web.HTTPBadRequest(text=str(err))
    number = request.app[PLAYERS].input(client, client_name(request), request.remote, state)
    return web.Response(text=str(number))


async def index(_request):
    return web.FileResponse(STATIC / "index.html")


async def no_cache(_request, response):
    response.headers["Cache-Control"] = "no-cache"


def ensure_cert():
    """Create (or renew) the self-signed certificate that motion sensors require."""
    cert, key = CERTS / "cert.pem", CERTS / "key.pem"
    if cert.exists() and key.exists():
        check = ["openssl", "x509", "-checkend", "86400", "-noout", "-in", str(cert)]
        if subprocess.run(check, capture_output=True).returncode == 0:
            return cert, key
    CERTS.mkdir(mode=0o700, parents=True, exist_ok=True)
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
         "-nodes", "-days", "800", "-subj", "/CN=Wi-Fi Gamepad",
         "-addext", "subjectAltName=IP:10.42.0.1",
         "-addext", "extendedKeyUsage=serverAuth",
         "-keyout", str(key), "-out", str(cert)],
        check=True, capture_output=True,
    )
    key.chmod(0o600)
    return cert, key


def lan_addresses():
    skip = ("lo", "docker", "br-", "veth", "virbr", "tailscale", "tun", "wg")
    output = subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True, check=True)
    return [
        info["local"]
        for link in json.loads(output.stdout)
        if not link["ifname"].startswith(skip)
        for info in link["addr_info"]
    ]


class GamepadServer:
    """The web server and its virtual gamepads. Used by both the terminal and the GUI."""

    def __init__(
        self,
        players=4,
        port=8080,
        https_port=8443,
        on_change=lambda snapshot: None,
        on_input=lambda client: None,
    ):
        self.count = players
        self.port = port
        self.https_port = https_port
        # Both are called in the server's event loop.
        self.on_change = on_change  # gets a new snapshot when devices come, go or move
        self.on_input = on_input  # gets a client id when that device presses or moves something
        self.players = self.runner = self.watchdog = None

    async def start(self):
        try:
            await self._start()
        except BaseException:
            await self.stop()
            raise

    async def _start(self):
        self.players = Players(self.count, self.on_change, self.on_input)
        app = web.Application()
        app[PLAYERS] = self.players
        app[CONNECTIONS] = {}
        app.on_response_prepare.append(no_cache)
        app.router.add_get("/", index)
        app.router.add_get("/ws", ws_handler)
        app.router.add_post("/input", post_handler)
        app.router.add_static("/static", STATIC)

        self.runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        await self.runner.setup()
        tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        tls.load_cert_chain(*ensure_cert())
        await web.TCPSite(self.runner, port=self.port).start()
        await web.TCPSite(self.runner, port=self.https_port, ssl_context=tls).start()
        self.watchdog = asyncio.create_task(self.players.watchdog())

    async def stop(self):
        if self.watchdog:
            self.watchdog.cancel()
        if self.runner:
            await self.runner.cleanup()
        if self.players:
            self.players.close()
        self.players = self.runner = self.watchdog = None

    def urls(self):
        return [f"http://{address}:{self.port}" for address in lan_addresses()]


def print_players(snapshot):
    names = [f"{n}: {p.name} {p.address}" for n, p in enumerate(snapshot, 1) if p and p.active]
    print("Players:", ", ".join(names) or "none", flush=True)


async def main(args):
    server = GamepadServer(args.players, args.port, args.https_port, print_players)
    await server.start()
    try:
        if urls := server.urls():
            segno.make(urls[0]).terminal(compact=True)
            print(f"Scan the code or open {urls[0]}")
            for other in urls[1:]:
                print(f"  also at {other}")
        else:
            print("No Wi-Fi or Ethernet address found. Start the hotspot, then restart this.")
        print(f"{args.players} virtual gamepads ready. Ctrl+C to stop.\n", flush=True)

        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await stop.wait()
    finally:
        await server.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--players", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--port", type=int, default=8080)
    # The page links to this port, so change HTTPS_PORT in static/app.js too.
    parser.add_argument("--https-port", type=int, default=8443)
    asyncio.run(main(parser.parse_args()))
