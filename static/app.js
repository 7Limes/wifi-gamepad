"use strict";

const HTTPS_PORT = 8443;
// Bit order of the button mask. Must match BUTTONS in server.py.
const BUTTONS = ["a", "b", "x", "y", "z", "l", "r", "start", "up", "down", "left", "right"];
const AXIS_MAX = 32767;
const TILT_DEADZONE = 2; // degrees
const SHAKE_THRESHOLD = 14; // m/s², gravity excluded
const KICKED = -1; // must match KICKED in server.py
const HEARTBEAT_MS = 250;
const RESUME_STEERING_MS = 400;

const $ = (id) => document.getElementById(id);
const stage = $("stage");
const params = new URLSearchParams(location.search);

// ---- Saved settings ----
const settings = { range: 35, pitch: false, shake: false, invert: false };
try { Object.assign(settings, JSON.parse(localStorage.settings || "{}")); } catch {}
const saveSettings = () => { localStorage.settings = JSON.stringify(settings); };

// The id keeps a device on the same player slot. It is handed over in the URL when
// moving from http to https, because those pages don't share storage.
const validId = (id) => /^[A-Za-z0-9]{8,64}$/.test(id || "");
const clientId = [params.get("id"), localStorage.clientId].find(validId)
  || Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join("");
localStorage.clientId = clientId;

// ---- Nickname ----
// Browsers don't reveal the name people give their device. The best starting point is the
// model, which only some Android browsers share, or else the kind of device.
async function deviceName() {
  try {
    const { model } = await navigator.userAgentData.getHighEntropyValues(["model"]);
    if (model) return model;
  } catch {}
  const agent = navigator.userAgent;
  if (/iPhone/.test(agent)) return "iPhone";
  // iPads claim to be Macs, but Macs don't have touchscreens.
  if (/iPad/.test(agent) || (/Macintosh/.test(agent) && navigator.maxTouchPoints > 1)) return "iPad";
  return /Android/.test(agent) ? "Android" : "Computer";
}

// Only a name the user typed is saved. Like the id, it is handed over in the URL, then
// removed from there so that reloading doesn't undo a later change.
if (params.has("name")) {
  localStorage.nickname = params.get("name");
  params.delete("name");
  history.replaceState(null, "", `?${params}`);
}
let generatedName = "";
const nickname = () => $("nickname").value.trim() || generatedName;

function updateSecureLink() {
  const link = new URLSearchParams({ id: clientId });
  if (localStorage.nickname) link.set("name", localStorage.nickname);
  $("secure-link").href = `https://${location.hostname}:${HTTPS_PORT}/?${link}`;
}

$("nickname").value = localStorage.nickname || "";
deviceName().then((name) => {
  generatedName = name.slice(0, $("nickname").maxLength);
  $("nickname").placeholder = generatedName;
  if (!$("nickname").value && document.activeElement !== $("nickname")) $("nickname").value = generatedName;
});
$("nickname").oninput = () => {
  const typed = $("nickname").value.trim();
  if (typed && typed !== generatedName) localStorage.nickname = typed;
  else delete localStorage.nickname;
  updateSecureLink();
};
$("nickname").onkeydown = (event) => { if (event.key === "Enter") event.target.blur(); };

// ---- Input state ----
let tilt = false, tiltX = 0, tiltY = 0, stickX = 0, stickY = 0;
let levelPitch = null; // forward/back angle that counts as centred; null = use the next reading
let gasLock = false, shakeUntil = 0;
let pressed = new Set();
// Tilt almost never leaves the stick perfectly centred, which gets in the D-pad's way in
// menus. So using the D-pad while not driving centres the stick until driving resumes.
let menuMode = false, drivingSince = null;

function updateMenuMode(dpadStarted = false) {
  const now = performance.now();
  const driving = gasLock || ["a", "b", "r"].some((name) => pressed.has(name));
  drivingSince = driving ? drivingSince ?? now : null;
  if (!tilt) menuMode = false;
  else if (!driving && dpadStarted) menuMode = true;
  // A short press is a menu choice; a longer one means the race is on.
  else if (driving && now - drivingSince > RESUME_STEERING_MS) menuMode = false;
  stage.classList.toggle("menu", menuMode);
}

function currentState() {
  let mask = 0;
  BUTTONS.forEach((name, bit) => {
    const on = pressed.has(name) || (name === "a" && gasLock)
      || (name === "up" && performance.now() < shakeUntil);
    if (on) mask |= 1 << bit;
  });
  const [x, y] = !tilt ? [stickX, stickY] : menuMode ? [0, 0] : [tiltX, tiltY];
  return `${mask},${Math.round(x * AXIS_MAX)},${Math.round(y * AXIS_MAX)}`;
}

// ---- Connection: WebSocket, or POST requests where the browser refuses it ----
let ws = null, mode = "none", lastSent = "", lastSentAt = 0, lastReply = 0, posting = false;

// "join" tells the server the user asked to play, which lets a removed device back in.
// Automatic reconnects leave it out.
let playing = false, joining = false, ticker = null;
const query = () => `?${new URLSearchParams({ id: clientId, name: nickname(), ...(joining && { join: 1 }) })}`;

function showPlayer(number) {
  if (!playing) return;
  if (number === KICKED) return leave("You were disconnected from the laptop.");
  joining = false;
  lastReply = performance.now();
  $("player").textContent = number > 0 ? `Player ${number}` : "All slots taken";
  $("player").classList.toggle("bad", number <= 0);
}

function showOffline() {
  $("player").textContent = "Reconnecting";
  $("player").classList.add("bad");
}

function connect() {
  if (!playing) return;
  mode = "connecting";
  if (params.get("transport") === "post") return startPosting();
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  let socket, opened = false, done = false;
  const finish = () => {
    if (done) return;
    done = true;
    clearTimeout(timer);
    ws = null;
    if (!playing) return;
    if (opened) { showOffline(); mode = "none"; setTimeout(connect, 500); }
    else startPosting();
  };
  const timer = setTimeout(() => { finish(); socket?.close(); }, 4000);
  try { socket = new WebSocket(`${scheme}://${location.host}/ws${query()}`); }
  catch { return finish(); }
  socket.onopen = () => {
    if (done) return socket.close();
    clearTimeout(timer);
    opened = true; ws = socket; ws.drop = finish; mode = "ws"; lastReply = performance.now();
    send(true);
  };
  socket.onmessage = (event) => showPlayer(Number(event.data));
  socket.onclose = finish;
}

function startPosting() {
  mode = "post";
  send(true);
}

async function post(state) {
  posting = true;
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 2000);
  try {
    const reply = await fetch(`/input${query()}`, { method: "POST", body: state, signal: abort.signal });
    if (!reply.ok) throw new Error(reply.status);
    showPlayer(Number(await reply.text()));
  } catch {
    if (!playing) return;
    showOffline();
    mode = "none";
    setTimeout(connect, 1000);
  } finally {
    clearTimeout(timer);
    posting = false;
  }
  if (mode === "post") send(); // anything that changed while this was in flight
}

function send(force = false) {
  const state = currentState();
  if (!force && state === lastSent) return;
  if (mode === "ws") {
    if (ws.bufferedAmount > 200) return; // congested: the ticker sends the newest state later
    ws.send(state);
  } else if (mode === "post" && !posting) {
    post(state);
  } else return;
  lastSent = state;
  lastSentAt = performance.now();
}

function tick() {
  const now = performance.now();
  updateMenuMode();
  // Devices can leave a dead socket looking open after sleeping.
  if (mode === "ws" && now - lastReply > 3000) { const old = ws; old.drop(); old.close(); return; }
  send(now - lastSentAt > HEARTBEAT_MS);
}

// ---- Layout: keep the pad physically landscape even if the browser rotates ----
let heldAngle = 0, turn = 0, hitAreas = [];
const mod360 = (n) => ((n % 360) + 360) % 360;
const screenAngle = () => mod360(window.orientation ?? screen.orientation?.angle ?? 0);

function layout() {
  turn = mod360(heldAngle - screenAngle());
  const sideways = turn % 180 !== 0;
  const width = sideways ? innerHeight : innerWidth, height = sideways ? innerWidth : innerHeight;
  // Cap the unit by width so controls never overlap on squarer screens.
  stage.style.width = `${width}px`;
  stage.style.height = `${height}px`;
  stage.style.transform = `translate(-50%,-50%) rotate(${turn}deg)`;
  const unit = Math.min(height / 100, width / 178);
  stage.style.setProperty("--u", `${unit}px`);
  hitAreas = [...document.querySelectorAll(".btn"), $("dpad")].map((el) => {
    const box = el.getBoundingClientRect(), r = box.width / 2;
    // Areas are larger than they look, so a thumb between two buttons presses both. The
    // extra is capped so the big A button doesn't reach into B.
    const reach = r + Math.min(r * 0.3, 4.5 * unit);
    return { name: el.dataset.btn, x: box.x + r, y: box.y + r, r, reach };
  });
}

/** Convert an on-screen offset to stage coordinates. */
function toStage(dx, dy) {
  const a = turn * Math.PI / 180;
  return [dx * Math.cos(a) + dy * Math.sin(a), -dx * Math.sin(a) + dy * Math.cos(a)];
}

// ---- Touch ----
const pointers = new Map();

function updateTouches() {
  const next = new Set();
  stickX = stickY = 0;
  for (const p of pointers.values()) {
    if (p.stick) {
      const radius = $("stick").offsetWidth / 2;
      let [x, y] = toStage(p.x - p.startX, p.y - p.startY).map((v) => v / radius);
      const length = Math.hypot(x, y);
      if (length > 1) { x /= length; y /= length; }
      [stickX, stickY] = [x, y];
      continue;
    }
    for (const area of hitAreas) {
      const distance = Math.hypot(p.x - area.x, p.y - area.y);
      if (area.name) {
        if (distance < area.reach) next.add(area.name);
      } else if (distance < area.r * 1.3 && distance > area.r * 0.2) {
        const [x, y] = toStage(p.x - area.x, p.y - area.y).map((v) => v / distance);
        if (x > 0.5) next.add("right");
        if (x < -0.5) next.add("left");
        if (y > 0.5) next.add("down");
        if (y < -0.5) next.add("up");
      }
    }
  }
  if ([...next].some((name) => !pressed.has(name))) navigator.vibrate?.(8);
  // Only a new press counts: letting go of A just before the D-pad mustn't stop steering.
  const dpadStarted = ["up", "down", "left", "right"].some((name) => next.has(name) && !pressed.has(name));
  pressed = next;
  updateMenuMode(dpadStarted);
  for (const el of document.querySelectorAll("[data-btn],[data-dir]")) {
    el.classList.toggle("on", pressed.has(el.dataset.btn || el.dataset.dir));
  }
  $("knob").style.transform = `translate(${stickX * 60}%,${stickY * 60}%)`;
  send();
}

function moveStickTo(clientX, clientY) {
  const stick = $("stick");
  stick.style.transform = "";
  if (clientX === undefined) return;
  const box = stick.getBoundingClientRect();
  const [x, y] = toStage(clientX - box.x - box.width / 2, clientY - box.y - box.height / 2);
  stick.style.transform = `translate(${x}px,${y}px)`;
}

const isControl = (target) => target.closest?.("button,dialog");

stage.addEventListener("pointerdown", (event) => {
  if (isControl(event.target)) return;
  const stickBusy = [...pointers.values()].some((p) => p.stick);
  const stick = !tilt && !stickBusy && !!event.target.closest("#stick-zone");
  if (stick) moveStickTo(event.clientX, event.clientY);
  pointers.set(event.pointerId, {
    x: event.clientX, y: event.clientY, startX: event.clientX, startY: event.clientY, stick,
  });
  updateTouches();
});
addEventListener("pointermove", (event) => {
  const p = pointers.get(event.pointerId);
  if (!p) return;
  p.x = event.clientX;
  p.y = event.clientY;
  updateTouches();
});
function endPointer(event) {
  const p = pointers.get(event.pointerId);
  if (!p) return;
  pointers.delete(event.pointerId);
  if (p.stick) moveStickTo();
  updateTouches();
}
addEventListener("pointerup", endPointer);
addEventListener("pointercancel", endPointer);

function releaseAll() {
  pointers.clear();
  moveStickTo();
  updateTouches();
}

// Stop iOS zoom, scroll, text selection and the magnifier.
for (const type of ["touchstart", "touchmove", "touchend"]) {
  stage.addEventListener(type, (event) => {
    if (!isControl(event.target)) event.preventDefault();
    if (type === "touchend" && event.touches.length === 0 && pointers.size) releaseAll();
  }, { passive: false });
}
for (const type of ["gesturestart", "contextmenu"]) {
  stage.addEventListener(type, (event) => event.preventDefault());
}

// ---- Tilt ----
let gotOrientation = false;

/** Turn an angle into a stick position: 0 near level, 1 at the "full steering" angle. */
function tiltAmount(degrees) {
  const amount = Math.max(0, Math.abs(degrees) - TILT_DEADZONE) / (settings.range - TILT_DEADZONE);
  return Math.sign(degrees) * Math.min(1, amount);
}

function onOrientation({ beta, gamma }) {
  if (beta === null || gamma === null) return;
  gotOrientation = true;
  if (!tilt) return;
  const rad = Math.PI / 180;
  // Which way is up, in the device's own axes (x right, y toward the top edge).
  const upX = -Math.cos(beta * rad) * Math.sin(gamma * rad);
  const upY = Math.sin(beta * rad);
  // How far the pad's right-hand side dips below level. This works whether the device
  // is held upright like a wheel or lying flat.
  const held = heldAngle * rad;
  const rise = Math.cos(held) * upX - Math.sin(held) * upY;
  const degrees = -Math.asin(Math.max(-1, Math.min(1, rise))) / rad * (settings.invert ? -1 : 1);
  tiltX = tiltAmount(degrees);

  if (settings.pitch) {
    // Lean of the pad's top edge: 0 lying flat, 90 upright. On its side the device has no
    // meaningful lean, so keep the last value there.
    const lift = Math.sin(held) * upX + Math.cos(held) * upY;
    const facing = Math.cos(beta * rad) * Math.cos(gamma * rad);
    if (Math.hypot(lift, facing) > 0.2) {
      const pitch = Math.atan2(lift, facing) / rad;
      levelPitch ??= pitch;
      // Top edge away from you pushes the stick up (negative), toward you pulls it down.
      tiltY = tiltAmount(mod360(pitch - levelPitch + 180) - 180);
    }
    const length = Math.hypot(tiltX, tiltY);
    if (length > 1) { tiltX /= length; tiltY /= length; }
  }
  $("wheel-mark").style.left = `${50 + tiltX * 50}%`;
  $("wheel-mark").style.transform = `translateY(${tiltY * 100}%)`;
  send();
}

function onMotion({ acceleration: a }) {
  if (!settings.shake || !a || a.x === null) return;
  const now = performance.now();
  if (Math.hypot(a.x, a.y, a.z) > SHAKE_THRESHOLD && now > shakeUntil + 300) {
    shakeUntil = now + 150;
    send();
  }
}

/** iOS shows a permission prompt, so this must run directly inside a tap. */
async function requestMotion() {
  if (!isSecureContext) return false;
  try {
    const answers = await Promise.all([window.DeviceOrientationEvent, window.DeviceMotionEvent]
      .map((type) => type?.requestPermission?.() ?? "granted"));
    return answers.every((answer) => answer === "granted");
  } catch { return false; }
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, 5000);
}

/** Make the device's current forward/back lean the centre position. */
function recenter() {
  levelPitch = null;
  tiltY = 0;
  $("recenter").hidden = !(tilt && settings.pitch);
}

function setTilt(on) {
  tilt = on;
  tiltX = 0;
  recenter();
  stage.classList.toggle("tilt", on);
  $("toggle-tilt").setAttribute("aria-pressed", on);
  layout();
  releaseAll();
}

async function enableTilt(permission) {
  if (!isSecureContext) return toast("Reload and choose “Set up tilt steering” to use tilt.");
  const granted = await permission;
  gotOrientation = false;
  removeEventListener("deviceorientation", onOrientation);
  removeEventListener("devicemotion", onMotion);
  addEventListener("deviceorientation", onOrientation);
  addEventListener("devicemotion", onMotion);
  setTilt(true);
  // Browsers differ in what they answer, so judge by whether data actually arrives.
  setTimeout(() => {
    if (!tilt || gotOrientation) return;
    setTilt(false);
    toast(granted ? "This device isn't sending motion data."
      : "Motion access was denied. Close this tab, reopen it, and allow motion.");
  }, 2000);
}

// ---- Start ----
let wakeLock = null;
async function keepAwake() {
  try { wakeLock = await navigator.wakeLock?.request("screen"); } catch {}
}

async function lockLandscape() {
  if (!screen.orientation?.lock) return; // iPhones: layout() compensates instead
  try {
    await document.documentElement.requestFullscreen({ navigationUI: "hide" });
    const type = screen.orientation.type;
    await screen.orientation.lock(type.startsWith("landscape") ? type : "landscape-primary");
  } catch {}
}

async function start(withTilt) {
  // Both need the tap that started this, so begin them before awaiting anything.
  const permission = withTilt ? requestMotion() : null;
  const locked = lockLandscape();
  keepAwake();
  await locked;
  $("start").hidden = true;
  $("notice").hidden = true;
  stage.hidden = false;
  document.body.classList.add("playing");
  scrollTo(0, 0);
  // The window size can lag behind while entering fullscreen or rotating, so prefer
  // the reported orientation.
  const type = screen.orientation?.type;
  const landscape = type ? type.startsWith("landscape") : innerWidth > innerHeight;
  heldAngle = mod360(screenAngle() + (landscape ? 0 : 90));
  setTilt(false);
  playing = joining = true;
  connect();
  ticker = setInterval(tick, 50);
  if (withTilt) enableTilt(permission);
}

/** Stop playing and go back to the start screen. */
function leave(message) {
  playing = false;
  mode = "none";
  clearInterval(ticker);
  ws?.close();
  setGasLock(false);
  setTilt(false);
  $("settings").close();
  stage.hidden = true;
  document.body.classList.remove("playing");
  $("notice").textContent = message;
  $("notice").hidden = false;
  $("start").hidden = false;
  if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
  wakeLock?.release().catch(() => {});
}

addEventListener("resize", () => { if (!stage.hidden) { layout(); releaseAll(); } });
addEventListener("orientationchange", () => setTimeout(() => { if (!stage.hidden) layout(); }, 300));
document.addEventListener("visibilitychange", () => {
  if (stage.hidden) return;
  if (document.hidden) { releaseAll(); setGasLock(false); tiltX = tiltY = 0; send(true); }
  else keepAwake();
});

function setGasLock(on) {
  gasLock = on;
  $("toggle-gas").setAttribute("aria-pressed", on);
  send();
}

$("toggle-tilt").onclick = () => { if (tilt) setTilt(false); else enableTilt(requestMotion()); };
$("toggle-gas").onclick = () => setGasLock(!gasLock);
$("open-settings").onclick = () => $("settings").show();
// Settings are often changed with the device held differently, so recentre afterwards.
$("close-settings").onclick = () => { $("settings").close(); recenter(); };
$("recenter").onclick = recenter;
$("range").value = settings.range;
$("range-value").textContent = `${settings.range}°`;
$("range").oninput = (event) => {
  settings.range = Number(event.target.value);
  $("range-value").textContent = `${settings.range}°`;
  saveSettings();
};
for (const name of ["pitch", "shake", "invert"]) {
  $(name).checked = settings[name];
  $(name).onchange = (event) => { settings[name] = event.target.checked; saveSettings(); recenter(); };
}

$("start-tilt").hidden = !isSecureContext;
$("tilt-setup").hidden = isSecureContext;
$("iphone-tip").hidden = !/iPhone/.test(navigator.userAgent);
updateSecureLink();
$("start-tilt").onclick = () => start(true);
$("start-touch").onclick = () => start(false);
