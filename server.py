#!/usr/bin/env python3
"""Serve a gamepad web page and expose each connected phone as a virtual gamepad."""
import argparse
import asyncio
import json
import re
import signal
import ssl
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

import segno
from aiohttp import WSMsgType, web
from evdev import AbsInfo, UInput, ecodes as e

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
CERTS = ROOT / "certs"

# Bit order of the button mask. Must match BUTTONS in static/app.js.
BUTTONS = [
    e.BTN_SOUTH,  # A
    e.BTN_EAST,  # B
    e.BTN_NORTH,  # X
    e.BTN_WEST,  # Y
    e.BTN_TR2,  # Z
    e.BTN_TL,  # L
    e.BTN_TR,  # R
    e.BTN_START,
    e.BTN_DPAD_UP,
    e.BTN_DPAD_DOWN,
    e.BTN_DPAD_LEFT,
    e.BTN_DPAD_RIGHT,
]
AXIS_MAX = 32767
NEUTRAL = (0, 0, 0)

INPUT_TIMEOUT = 1.5  # seconds of silence before everything is released
RECLAIM_AFTER = 10  # seconds a disconnected phone keeps its slot if others are waiting
ACK_INTERVAL = 0.5

CLIENT_ID = re.compile(r"[A-Za-z0-9]{8,64}")
STATE = re.compile(r"(\d{1,5}),(-?\d{1,5}),(-?\d{1,5})")


def parse_state(text):
    match = STATE.fullmatch(text)
    if not match:
        raise ValueError(f"bad input message: {text[:40]!r}")
    mask, x, y = map(int, match.groups())
    clamp = lambda v: max(-AXIS_MAX, min(AXIS_MAX, v))
    return mask & ((1 << len(BUTTONS)) - 1), clamp(x), clamp(y)


class Slot:
    """One player: a virtual gamepad plus the phone currently using it."""

    def __init__(self, number):
        self.number = number
        axis = AbsInfo(value=0, min=-AXIS_MAX, max=AXIS_MAX, fuzz=0, flat=0, resolution=0)
        self.device = UInput(
            {e.EV_KEY: BUTTONS, e.EV_ABS: [(e.ABS_X, axis), (e.ABS_Y, axis)]},
            name=f"Phone Gamepad {number}",
            bustype=e.BUS_VIRTUAL,
            vendor=0x1209,
            product=0x0001,
        )
        self.state = NEUTRAL
        self.client = None
        self.active = False
        self.last_seen = 0.0

    def apply(self, state):
        if state == self.state:
            return
        mask, x, y = state
        changed = mask ^ self.state[0]
        for bit, code in enumerate(BUTTONS):
            if changed >> bit & 1:
                self.device.write(e.EV_KEY, code, mask >> bit & 1)
        self.device.write(e.EV_ABS, e.ABS_X, x)
        self.device.write(e.EV_ABS, e.ABS_Y, y)
        self.device.syn()
        self.state = state

    def disconnect(self):
        self.apply(NEUTRAL)
        if self.active:
            self.active = False
            print(f"Player {self.number} disconnected", flush=True)


class Players:
    def __init__(self, count):
        self.slots = [Slot(n) for n in range(1, count + 1)]

    def find(self, client):
        return next((s for s in self.slots if s.client == client), None)

    def claim(self, client):
        """Return the phone's slot, assigning one if needed. None when full."""
        slot = self.find(client) or self.find(None)
        if slot is None:
            stale = [
                s
                for s in self.slots
                if not s.active and time.monotonic() - s.last_seen > RECLAIM_AFTER
            ]
            slot = min(stale, key=lambda s: s.last_seen, default=None)
        if slot:
            slot.client = client
        return slot

    def input(self, client, state):
        """Apply a phone's state. Returns its player number, or 0 when full."""
        slot = self.claim(client)
        if slot is None:
            return 0
        slot.last_seen = time.monotonic()
        if not slot.active:
            slot.active = True
            print(f"Player {slot.number} connected", flush=True)
        slot.apply(state)
        return slot.number

    async def watchdog(self):
        while True:
            await asyncio.sleep(0.25)
            now = time.monotonic()
            for slot in self.slots:
                if slot.active and now - slot.last_seen > INPUT_TIMEOUT:
                    slot.disconnect()

    def close(self):
        for slot in self.slots:
            slot.disconnect()
            slot.device.close()


PLAYERS = web.AppKey("players", Players)
CONNECTIONS = web.AppKey("connections", dict)  # client id -> its newest WebSocket


def check_client(request):
    """Reject other websites' requests and return the phone's id."""
    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc != request.host:
        raise web.HTTPForbidden(text="cross-origin request")
    client = request.query.get("id", "")
    if not CLIENT_ID.fullmatch(client):
        raise web.HTTPBadRequest(text="bad client id")
    return client


async def ws_handler(request):
    client = check_client(request)
    players, connections = request.app[PLAYERS], request.app[CONNECTIONS]
    ws = web.WebSocketResponse(max_msg_size=1024)
    await ws.prepare(request)
    connections[client] = ws
    last_ack = 0.0
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                break
            try:
                state = parse_state(msg.data)
            except ValueError:
                break
            number = players.input(client, state)
            if time.monotonic() - last_ack > ACK_INTERVAL:
                last_ack = time.monotonic()
                await ws.send_str(str(number))
    except ConnectionError:
        pass
    finally:
        # A reconnecting phone may already have replaced this socket.
        if connections.get(client) is ws:
            del connections[client]
            if slot := players.find(client):
                slot.disconnect()
    return ws


async def post_handler(request):
    """Fallback for browsers that refuse secure WebSockets on self-signed certs."""
    client = check_client(request)
    try:
        state = parse_state(await request.text())
    except ValueError as err:
        raise web.HTTPBadRequest(text=str(err))
    return web.Response(text=str(request.app[PLAYERS].input(client, state)))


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
    CERTS.mkdir(mode=0o700, exist_ok=True)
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


async def main(args):
    app = web.Application()
    app[PLAYERS] = players = Players(args.players)
    app[CONNECTIONS] = {}
    app.on_response_prepare.append(no_cache)
    app.router.add_get("/", index)
    app.router.add_get("/ws", ws_handler)
    app.router.add_post("/input", post_handler)
    app.router.add_static("/static", STATIC)

    runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
    watchdog = asyncio.create_task(players.watchdog())
    try:
        await runner.setup()
        tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        tls.load_cert_chain(*ensure_cert())
        await web.TCPSite(runner, port=args.port).start()
        await web.TCPSite(runner, port=args.https_port, ssl_context=tls).start()

        addresses = lan_addresses()
        if addresses:
            url = f"http://{addresses[0]}:{args.port}"
            segno.make(url).terminal(compact=True)
            print(f"Scan the code or open {url}")
            for other in addresses[1:]:
                print(f"  also at http://{other}:{args.port}")
        else:
            print("No Wi-Fi or Ethernet address found. Start the hotspot, then restart this.")
        print(f"{args.players} virtual gamepads ready. Ctrl+C to stop.\n", flush=True)

        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        await stop.wait()
    finally:
        watchdog.cancel()
        await runner.cleanup()
        players.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--players", type=int, choices=range(1, 5), default=4)
    parser.add_argument("--port", type=int, default=8080)
    # The page links to this port, so change HTTPS_PORT in static/app.js too.
    parser.add_argument("--https-port", type=int, default=8443)
    asyncio.run(main(parser.parse_args()))
