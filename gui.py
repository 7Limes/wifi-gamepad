#!/usr/bin/env python3
"""Desktop window for running the gamepad server and managing connected devices."""
import asyncio
import html
import io
import signal
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import segno
from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from shiboken6 import isValid

import hotspot
from server import GamepadServer

PLAYER_COUNT = 4
ROW_HEIGHT = 52
BLINK_MS = 120
CLIENT_ROLE = Qt.ItemDataRole.UserRole


class ServerThread(QObject):
    """Runs the server on its own thread, so a busy window can't delay controller input.

    The signals are emitted from that thread; Qt delivers them on the GUI thread.
    """

    started = Signal()
    failed = Signal(str)
    stopped = Signal()
    players_changed = Signal(object)  # list of DeviceInfo or None, one per player
    input_received = Signal(str)  # client id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.server = GamepadServer(
            PLAYER_COUNT,
            on_change=self.players_changed.emit,
            on_input=self.input_received.emit,
        )
        self._thread = self._loop = self._stop = None

    def start(self):
        self._loop = asyncio.new_event_loop()
        self._stop = asyncio.Event()
        self._thread = threading.Thread(target=self._run, name="gamepad-server")
        self._thread.start()

    def _run(self):
        try:
            with asyncio.Runner(loop_factory=lambda: self._loop) as runner:
                runner.run(self._serve())
        except Exception as error:
            self.failed.emit(str(error))
        self.stopped.emit()

    async def _serve(self):
        await self.server.start()
        try:
            self.started.emit()
            await self._stop.wait()
        finally:
            await self.server.stop()

    def _call(self, function, *args):
        try:
            self._loop.call_soon_threadsafe(function, *args)
        except RuntimeError:
            pass  # the server has just stopped

    def stop(self):
        self._call(self._stop.set)

    def stop_and_wait(self):
        if self._thread and self._thread.is_alive():
            self.stop()
            self._thread.join()

    def kick(self, client):
        self._call(self._if_running, "kick", client)

    def move(self, client, index):
        self._call(self._if_running, "move", client, index)

    def _if_running(self, method, *args):
        if self.server.players:
            getattr(self.server.players, method)(*args)


class HotspotThread(QObject):
    """Runs hotspot commands one at a time on their own thread, since they can take a while."""

    status_read = Signal(object)  # hotspot.Status
    failed = Signal(str)
    finished = Signal()  # a command from run() is done, whether or not it worked

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hotspot = hotspot.Hotspot()
        self._executor = ThreadPoolExecutor(1, "hotspot")

    def refresh(self):
        self._executor.submit(self._read_status)

    def run(self, method, *args):
        self._executor.submit(self._run, method, args)

    def _run(self, method, args):
        try:
            getattr(self._hotspot, method)(*args)
        except hotspot.HotspotError as error:
            self.failed.emit(str(error))
        self._read_status()
        self.finished.emit()

    def _read_status(self):
        try:
            status = self._hotspot.status()
        except hotspot.HotspotError:
            status = hotspot.Status()  # NetworkManager isn't running
        self.status_read.emit(status)

    def finish(self):
        """Wait for everything that was asked for."""
        self._executor.shutdown()


def qr_pixmap(code, scale):
    image = io.BytesIO()
    code.save(image, kind="png", scale=scale, border=3)
    pixmap = QPixmap()
    pixmap.loadFromData(image.getvalue())
    return pixmap


class HotspotPanel(QWidget):
    """Turns the hotspot on and off, and shows how to join it."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self.status = hotspot.Status()
        self.busy = False
        self.started_here = False

        self.label = QLabel()
        self.password = QPushButton("Password…")
        self.password.clicked.connect(self.change_password)
        self.toggle = QPushButton()
        self.toggle.setMinimumWidth(130)
        self.toggle.clicked.connect(self.toggle_hotspot)
        top = QHBoxLayout()
        top.addWidget(self.label, 1)
        top.addWidget(self.password)
        top.addWidget(self.toggle)

        self.qr = QLabel()
        self.details = QLabel()
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.join = QWidget()
        join = QHBoxLayout(self.join)
        join.setContentsMargins(0, 0, 0, 0)
        join.setSpacing(16)
        join.addWidget(self.qr)
        join.addWidget(self.details, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addLayout(top)
        layout.addWidget(self.join)

        self.thread = HotspotThread(self)
        self.thread.status_read.connect(self.on_status)
        self.thread.failed.connect(self.on_failed)
        self.thread.finished.connect(self.on_finished)
        self.show_status()
        # The hotspot can also be changed from hotspot.sh or the system's network menu.
        self.timer = QTimer(self, interval=3000)
        self.timer.timeout.connect(self.thread.refresh)
        if hotspot.supported():
            self.thread.refresh()
            self.timer.start()
        else:
            self.hide()

    def toggle_hotspot(self):
        if self.status.active:
            self.started_here = False
            self.run("Turning off, then reconnecting Wi-Fi…", "stop")
        elif self.status.wired or self.confirm_going_offline():
            self.started_here = True
            self.run("Turning on…", "start")

    def confirm_going_offline(self):
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            "Turn on hotspot",
            "This laptop will lose its internet connection.",
            parent=self,
        )
        box.setInformativeText(
            "The hotspot takes over the Wi-Fi adapter. Your normal Wi-Fi reconnects when you turn "
            "the hotspot off or close this window."
        )
        turn_on = box.addButton("Turn on hotspot", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(turn_on)
        box.exec()
        return box.clickedButton() is turn_on

    def change_password(self):
        prompt = "Hotspot password (8 to 63 characters):"
        if self.status.active:
            prompt = "The hotspot will restart, and devices will have to join again.\n\n" + prompt
        password = self.status.password
        while True:
            password, accepted = QInputDialog.getText(
                self, "Hotspot password", prompt, QLineEdit.EchoMode.Normal, password
            )
            if not accepted or password == self.status.password:
                return
            if hotspot.PASSWORD.fullmatch(password):
                break
            QMessageBox.warning(self, "Hotspot password", hotspot.PASSWORD_RULES)
        self.run("Changing the password…", "set_password", password)

    def run(self, message, method, *args):
        self.busy = True
        self.label.setText(message)
        self.toggle.setEnabled(False)
        self.password.setEnabled(False)
        self.thread.run(method, *args)

    def on_status(self, status):
        changed, self.status = status != self.status, status
        if changed and not self.busy:
            self.show_status()

    def on_failed(self, message):
        QMessageBox.critical(self, "Hotspot", f"That didn't work.\n\n{message}")

    def on_finished(self):
        self.busy = False
        self.show_status()

    def show_status(self):
        status = self.status
        if not status.available:
            self.label.setText("Hotspot needs a Wi-Fi adapter")
        else:
            self.label.setText("Hotspot is on" if status.active else "Hotspot is off")
        self.toggle.setText("Turn off hotspot" if status.active else "Turn on hotspot")
        self.toggle.setEnabled(status.available)
        self.password.setEnabled(status.available)
        self.join.setVisible(status.active)
        if status.active:
            self.qr.setPixmap(qr_pixmap(hotspot.join_code(status), 4))
            self.details.setText(
                "Scan to join the hotspot, or connect to<br>"
                f"<b>{html.escape(status.ssid)}</b><br><br>Password<br>"
                f"<b style='white-space: pre-wrap'>{html.escape(status.password)}</b>"
            )
        self.changed.emit()

    def close_down(self):
        """Put Wi-Fi back if this window turned the hotspot on, and wait until that's done."""
        self.timer.stop()
        self.thread.failed.disconnect()  # it may already be off, and nobody is left to tell
        if self.started_here:
            self.thread.run("stop")
        self.thread.finish()


class InputLight(QWidget):
    """A small light: hollow when idle, briefly filled when the device sends input."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(14, 14)
        self.setToolTip("Blinks when this device sends input")
        self._off = QTimer(self, interval=BLINK_MS, singleShot=True)
        self._off.timeout.connect(self.update)

    def is_lit(self):
        return self._off.isActive()

    def blink(self):
        self._off.start()  # more input while lit keeps it lit
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.is_lit():
            painter.setPen(QPen(QColor("#1e9e50"), 1.5))
            painter.setBrush(QColor("#2ecc71"))
        else:
            painter.setPen(QPen(self.palette().color(QPalette.ColorRole.PlaceholderText), 1.5))
        painter.drawEllipse(self.rect().adjusted(2, 2, -2, -2))


class PlayerList(QListWidget):
    """One row per player. Dragging a device to another row changes its player number."""

    moved = Signal(str, int)  # client id, new row
    kicked = Signal(str)

    def __init__(self):
        super().__init__()
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAccessibleName("Players")
        self._players = [None] * PLAYER_COUNT
        self._dragging = False
        self._lights = {}  # client id -> InputLight
        self._rebuild()

    def set_players(self, players):
        self._players = players
        if not self._dragging:  # replacing rows mid-drag would pull the item from under Qt
            self._rebuild()

    def show_input(self, client):
        light = self._lights.get(client)
        if light and isValid(light):  # Qt deletes a row's widgets when it is dropped elsewhere
            light.blink()

    def _rebuild(self):
        self._lights.clear()
        self.clear()
        for number, device in enumerate(self._players, 1):
            item = QListWidgetItem(self)
            item.setSizeHint(QSize(0, ROW_HEIGHT))
            flags = Qt.ItemFlag.ItemIsEnabled
            if device:
                item.setData(CLIENT_ROLE, device.id)
                flags |= Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
            item.setFlags(flags)
            self.setItemWidget(item, self._row(number, device))
        self.setFixedHeight(ROW_HEIGHT * len(self._players) + 2 * self.frameWidth())

    def _row(self, number, device):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(12, 4, 8, 4)
        layout.setSpacing(12)
        layout.addWidget(QLabel(f"<b>Player {number}</b>"))
        layout.addLayout(self._details(device), 1)
        if device:
            row.setCursor(Qt.CursorShape.OpenHandCursor)
            row.setToolTip(html.escape(device.name))
            remove = QToolButton()
            remove.setText("✕")
            remove.setAutoRaise(True)
            remove.setCursor(Qt.CursorShape.ArrowCursor)
            remove.setToolTip("Disconnect this device")
            remove.setAccessibleName(f"Disconnect {device.name}, player {number}")
            remove.clicked.connect(lambda: self.kicked.emit(device.id))
            if device.active:
                self._lights[device.id] = light = InputLight()
                layout.addWidget(light)
            layout.addWidget(remove)
        return row

    def _details(self, device):
        lines = QVBoxLayout()
        lines.setSpacing(0)
        lines.addStretch()
        if device is None:
            texts = ["No device"]
        else:
            texts = [device.name, device.address if device.active else "Lost connection"]
        for index, text in enumerate(texts):
            label = QLabel(text)
            # Nicknames come from other people, so never treat them as HTML.
            label.setTextFormat(Qt.TextFormat.PlainText)
            # Let a long nickname be cut off instead of widening the window.
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            label.setEnabled(bool(device and device.active and index == 0))
            lines.addWidget(label)
        lines.addStretch()
        return lines

    def startDrag(self, actions):
        item = self.currentItem()
        client, before = item.data(CLIENT_ROLE), self.row(item)
        self._dragging = True
        try:
            super().startDrag(actions)  # returns once the item is dropped
        finally:
            self._dragging = False
        order = [self.item(row).data(CLIENT_ROLE) for row in range(self.count())]
        if client in order and order.index(client) != before:
            self.moved.emit(client, order.index(client))
        # Rows carry their old numbers after a drop, so redraw from the real state. If the
        # move goes through, the server reports the new order straight away.
        QTimer.singleShot(0, lambda: self.set_players(self._players))


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Wi-Fi Gamepad")
        self.setMinimumWidth(440)
        self.running = False

        self.status = QLabel()
        self.toggle = QPushButton()
        self.toggle.setMinimumWidth(130)
        self.toggle.clicked.connect(self.toggle_server)
        top = QHBoxLayout()
        top.addWidget(self.status, 1)
        top.addWidget(self.toggle)

        self.qr = QLabel()
        self.address = QLabel()
        self.address.setWordWrap(True)
        self.address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.join = QFrame()
        join = QHBoxLayout(self.join)
        join.setContentsMargins(0, 0, 0, 0)
        join.setSpacing(16)
        join.addWidget(self.qr)
        join.addWidget(self.address, 1)

        self.hotspot = HotspotPanel()
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        line.setVisible(hotspot.supported())

        self.players = PlayerList()
        self.hint = QLabel("Drag a device to change which player it is.")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(self.hotspot)
        layout.addWidget(line)
        layout.addLayout(top)
        layout.addWidget(self.join)
        layout.addWidget(self.players)
        layout.addWidget(self.hint)
        layout.addStretch()

        self.server = ServerThread(self)
        self.server.started.connect(self.on_started)
        self.server.failed.connect(self.on_failed)
        self.server.stopped.connect(self.on_stopped)
        self.server.players_changed.connect(self.players.set_players)
        self.server.input_received.connect(self.players.show_input)
        self.players.kicked.connect(self.server.kick)
        self.players.moved.connect(self.server.move)

        # Turning the hotspot on or off changes the address while the server is running.
        self.urls = None
        self.address_timer = QTimer(self, interval=3000)
        self.address_timer.timeout.connect(self.update_address)
        self.on_stopped()
        self.hotspot.changed.connect(self.on_hotspot_changed)

    def toggle_server(self):
        self.toggle.setEnabled(False)
        if self.running:
            self.status.setText("Stopping…")
            self.server.stop()
        else:
            self.status.setText("Starting…")
            self.server.start()

    def on_started(self):
        self.running = True
        self.status.setText("Server is running")
        self.toggle.setText("Stop server")
        self.toggle.setEnabled(True)
        self.update_address()
        self.address_timer.start()
        self.join.show()

    def on_stopped(self):
        self.running = False
        self.address_timer.stop()
        self.urls = None
        self.status.setText("Server is stopped")
        self.toggle.setText("Start server")
        self.toggle.setEnabled(True)
        self.join.hide()
        self.players.set_players([None] * PLAYER_COUNT)
        self.shrink()

    def shrink(self):
        # Wait for the layout to notice what was hidden, or the old size is used.
        QTimer.singleShot(0, self.adjustSize)

    def on_hotspot_changed(self):
        if self.running:
            self.update_address()
        self.shrink()

    def on_failed(self, message):
        QMessageBox.critical(self, "Wi-Fi Gamepad", f"The server couldn't run.\n\n{message}")

    def update_address(self):
        status = self.hotspot.status
        # Devices on the hotspot can only be counted on to reach its own address, so show it first.
        urls = sorted(
            self.server.server.urls(),
            key=lambda url: not (status.active and url.startswith(f"http://{status.address}:")),
        )
        if urls == self.urls:
            return
        self.urls = urls
        self.qr.setVisible(bool(urls))
        if not urls:
            self.address.setText("This laptop isn't on a network. Turn on the hotspot or join Wi-Fi.")
            return
        self.qr.setPixmap(qr_pixmap(segno.make(urls[0]), 5))
        text = f"Scan with a device on the same Wi-Fi, or open<br><b>{urls[0]}</b>"
        if urls[1:]:
            text += "<br><br>Also at<br>" + "<br>".join(urls[1:])
        self.address.setText(text)

    def closeEvent(self, event):
        self.hide()  # reconnecting Wi-Fi can take a few seconds
        self.server.stop_and_wait()
        self.hotspot.close_down()
        event.accept()


def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)  # let Ctrl+C in a terminal quit
    app = QApplication(sys.argv)
    app.setApplicationName("Wi-Fi Gamepad")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
