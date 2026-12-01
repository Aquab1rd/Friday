from __future__ import annotations
from PySide6.QtGui import QIcon

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QThread, Signal, QPointF, QUrl
from PySide6.QtGui import QColor, QPainter, QPen, QRadialGradient, QBrush, QTextCursor, QPixmap, QTextDocument, QIcon
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFrame, QLabel, QPushButton, QLineEdit,
    QTextBrowser, QTextEdit, QVBoxLayout, QHBoxLayout, QGridLayout, QStackedWidget,
    QScrollArea, QMessageBox, QSizePolicy, QProgressBar
)

if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent.parent
else:
    ROOT = Path(__file__).resolve().parent

CONFIG_PATH = ROOT / "config.toml"
DATA_DIR = ROOT / "data"
REMOTE_TOKEN = DATA_DIR / "remote_token.txt"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

COLORS = {
    "bg": "#07111e",
    "sidebar": "#091827",
    "panel": "#0d2032",
    "panel2": "#10283d",
    "line": "#1c3d56",
    "text": "#e6f5ff",
    "muted": "#83a8bd",
    "cyan": "#48dfff",
    "blue": "#438bff",
    "violet": "#9b82ff",
    "green": "#5ce6b0",
    "red": "#ff657d",
    "amber": "#ffc66d",
}

FILE_GROUPS = [
    ("MAIN CONFIGURATION", [
        ("Assistant settings", "config.toml", "Wake phrase, microphone threshold, silence timing, voice, models and feature switches."),
        ("Instant voice commands", "routes.toml", "Phrases and actions for commands that bypass the language model."),
    ]),
    ("PERSONAL DATA & TASKS", [
        ("Custom tasks", "data/custom_tasks.json", "Your saved PC routines and their actions."),
        ("Friday personality", "data/personality/friday.json", "Personality state and interaction preferences."),
        ("Proactive speech", "data/proactive.json", "Whether Friday may initiate conversations."),
        ("Reminders", "data/reminders.json", "Saved reminders."),
    ]),
    ("VOICE & ASSISTANT CODE", [
        ("Main assistant flow", "agentd/app.py", "Wake, listen, respond, tools and speech orchestration."),
        ("Language model agent", "agentd/agent.py", "Prompting, tool selection and response generation."),
        ("Microphone listening", "agentd/listen.py", "Volume threshold, silence detection and utterance capture."),
        ("Wake word detection", "agentd/wake.py", "Wake phrase detection."),
        ("Speech output", "agentd/speak.py", "Sentence streaming and audio playback."),
        ("Inference connection", "agentd/kit.py", "Connection to llama-swap-kit and model requests."),
        ("Screen awareness", "agentd/sight.py", "Visual checks and screen-understanding decisions."),
        ("Microphone device", "agentd/mic.py", "Audio input device handling."),
        ("Voice/personality", "agentd/personality.py", "Personality and interaction-state logic."),
        ("Custom task engine", "agentd/custom_tasks.py", "How saved natural-language routines are stored and executed."),
        ("Remote interface", "agentd/remote.py", "Local API used by the phone interface and desktop chat."),
        ("Tool registry", "agentd/tools/registry.py", "How Friday's tools are registered and validated."),
    ]),
    ("INTEGRATIONS & STARTUP", [
        ("Application controls", "agentd/tools/apps.py", "Opening and closing Windows applications."),
        ("Spotify integration", "agentd/tools/spotify.py", "Spotify connection and playback controls."),
        ("Clipboard tools", "agentd/tools/clipboard.py", "Copying, reading and pasting selected text."),
        ("File tools", "agentd/tools/files.py", "Finding, reading and writing files."),
        ("Startup script", "run.ps1", "Starts the inference kit when needed and launches Friday."),
        ("Setup script", "setup-kit.ps1", "Configures the inference kit models and roles."),
    ]),
]

def load_config():
    try:
        return tomllib.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}

def kit_url():
    return load_config().get("kit", {}).get("url", "http://127.0.0.1:8080").rstrip("/")

def remote_url():
    cfg = load_config().get("remote", {})
    return f"http://127.0.0.1:{int(cfg.get('port', 8765))}"

def read_token():
    try:
        return REMOTE_TOKEN.read_text(encoding="utf-8").strip()
    except OSError:
        return ""

def request_json(url, token="", payload=None, timeout=1.5):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method="GET" if payload is None else "POST")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
        return json.loads(raw.decode("utf-8")) if raw else {}

class ApiWorker(QThread):
    finished = Signal(str, bytes, str)

    def __init__(self, message, token, parent=None):
        super().__init__(parent)
        self.message = message
        self.token = token

    def run(self):
        try:
            result = request_json(
                remote_url() + "/api/chat", self.token,
                {"text": self.message}, timeout=180
            )
            shot = b""
            if result.get("screenshot"):
                req = urllib.request.Request(
                    remote_url() + "/api/screenshot",
                    headers={"Authorization": "Bearer " + self.token}
                )
                with urllib.request.urlopen(req, timeout=15) as response:
                    shot = response.read()
            self.finished.emit(result.get("reply", "Done."), shot, "")
        except Exception as exc:
            self.finished.emit("", b"", f"{type(exc).__name__}: {exc}")

class GpuWorker(QThread):
    """Poll NVIDIA telemetry away from the GUI thread without flashing a console."""
    result_ready = Signal(object)

    def run(self):
        try:
            result = subprocess.run(
                ["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=1.5,
                creationflags=CREATE_NO_WINDOW
            )
            if result.returncode != 0 or not result.stdout.strip():
                self.result_ready.emit(None)
                return
            parts = [x.strip() for x in result.stdout.splitlines()[0].split(",")]
            self.result_ready.emit((int(parts[0]), int(parts[1]), int(parts[2])))
        except Exception:
            self.result_ready.emit(None)


class StatusWorker(QThread):
    """Collect status and resource data without blocking the Qt interface."""
    result_ready = Signal(object)

    def run(self):
        data = {"remote": False, "kit": False, "models": "Unavailable",
                "cpu": None, "ram_percent": None, "ram_used_gb": None}
        try:
            token = read_token()
            if token:
                request_json(remote_url() + "/api/status", token, timeout=0.4)
                data["remote"] = True
        except Exception:
            pass
        try:
            with urllib.request.urlopen(kit_url() + "/health", timeout=0.4) as response:
                data["kit"] = response.status == 200
        except Exception:
            pass
        try:
            with urllib.request.urlopen(kit_url() + "/v1/models", timeout=0.5) as response:
                model_data = json.loads(response.read().decode("utf-8"))
            models = [m.get("id", "?") for m in model_data.get("data", [])]
            data["models"] = ", ".join(models[:4]) if models else "No model loaded"
        except Exception:
            pass
        try:
            import psutil
            data["cpu"] = psutil.cpu_percent(interval=None)
            ram = psutil.virtual_memory()
            data["ram_percent"] = ram.percent
            data["ram_used_gb"] = ram.used / (1024 ** 3)
        except Exception:
            pass
        self.result_ready.emit(data)


class NeuralCanvas(QWidget):
    """Lightweight animated neural-network visual, painted locally with QPainter."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.phase = 0.0
        self.state = "OFFLINE"
        self.nodes = []
        import random
        rng = random.Random(19)
        for i in range(26):
            self.nodes.append({
                "x": rng.uniform(-1, 1),
                "y": rng.uniform(-0.75, 0.75),
                "r": rng.uniform(0.7, 2.4),
                "p": rng.uniform(0, 6.28),
                "speed": rng.uniform(0.25, 1.0),
            })
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.animate)
        # 20 FPS is smooth enough for the ambient neural animation and lighter on CPU.
        self.timer.start(100)

    def set_state(self, state):
        self.state = state.upper()
        self.update()

    def set_animation_enabled(self, enabled):
        if enabled and not self.timer.isActive():
            self.timer.start(100)
        elif not enabled and self.timer.isActive():
            self.timer.stop()

    def animate(self):
        self.phase += 0.035
        self.update()

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        if w < 5 or h < 5:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(COLORS["bg"]))
        cx, cy = w / 2, h / 2
        scale = min(w * 0.43, h * 0.48)
        active = self.state not in ("OFFLINE", "STOPPED", "ERROR")
        main = QColor(COLORS["cyan"] if active else "#42677f")

        glow = QRadialGradient(QPointF(cx, cy), scale * 1.05)
        glow.setColorAt(0.0, QColor(35, 155, 210, 45 if active else 18))
        glow.setColorAt(0.55, QColor(18, 82, 130, 23))
        glow.setColorAt(1.0, QColor(7, 17, 30, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(glow))
        painter.drawEllipse(QPointF(cx, cy), scale * 1.05, scale * 0.82)

        points = []
        for n in self.nodes:
            wobble = self.phase * n["speed"] + n["p"]
            x = cx + (n["x"] * 0.78 + 0.055 * __import__("math").sin(wobble)) * scale
            y = cy + (n["y"] * 0.78 + 0.045 * __import__("math").cos(wobble * 0.83)) * scale
            points.append((x, y, n["r"], wobble))

        import math
        max_dist = scale * 0.43
        for i, (x1, y1, _, ph) in enumerate(points):
            for j in range(i + 1, len(points)):
                x2, y2, _, _ = points[j]
                d = math.hypot(x2 - x1, y2 - y1)
                if d < max_dist:
                    alpha = int((1 - d / max_dist) * (75 if active else 30))
                    painter.setPen(QPen(QColor(62, 190, 235, alpha), 0.8))
                    painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))
                    pulse = (self.phase * 0.8 + ph * 0.17) % 1.0
                    if active and pulse < 0.18:
                        t = pulse / 0.18
                        px, py = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
                        painter.setPen(Qt.NoPen)
                        painter.setBrush(QColor(100, 235, 255, 190))
                        painter.drawEllipse(QPointF(px, py), 2.1, 2.1)

        for x, y, radius, ph in points:
            a = 180 if active else 75
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(82, 215, 255, a))
            painter.drawEllipse(QPointF(x, y), radius, radius)

        core = QRadialGradient(QPointF(cx, cy), scale * 0.23)
        core.setColorAt(0, QColor(160, 247, 255, 220 if active else 80))
        core.setColorAt(0.25, QColor(54, 194, 255, 145 if active else 45))
        core.setColorAt(0.72, QColor(24, 103, 180, 35))
        core.setColorAt(1, QColor(24, 103, 180, 0))
        painter.setBrush(QBrush(core))
        painter.drawEllipse(QPointF(cx, cy), scale * 0.23, scale * 0.23)
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(83, 222, 255, 110 if active else 45), 1.2))
        pulse = 1.0 + 0.035 * math.sin(self.phase * 1.7)
        painter.drawEllipse(QPointF(cx, cy), scale * 0.13 * pulse, scale * 0.13 * pulse)
        painter.end()

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Friday")
        self.setWindowIcon(QIcon(str(ROOT / "friday.ico")))
        self.resize(1240, 820)
        self.setMinimumSize(980, 680)
        self.setStyleSheet(self.stylesheet())
        self.process = None
        self.log_queue = queue.Queue()
        self.reader_thread = None
        self.api_worker = None
        self.gpu_worker = GpuWorker(self)
        self.gpu_worker.result_ready.connect(self.set_gpu_data)
        self.status_worker = StatusWorker(self)
        self.status_worker.result_ready.connect(self.apply_status_data)
        self.gpu_data = None
        self.last_gpu_request = 0.0
        self.start_time = None
        self.online = False
        self.last_health_check = 0.0
        self._build_ui()
        self.monitor_timer = QTimer(self)
        self.monitor_timer.timeout.connect(self.refresh_status)
        self.monitor_timer.start(5000)
        self.log_timer = QTimer(self)
        self.log_timer.timeout.connect(self.drain_logs)
        self.log_timer.start(250)

        self.set_online(False, "Checking Friday status…")
        self.refresh_status()
        self.refresh_files()
        self.refresh_tasks()
        self.refresh_status()

    def stylesheet(self):
        c = COLORS
        return f"""
        QWidget {{ background: {c['bg']}; color: {c['text']}; font-family: 'Segoe UI'; font-size: 10pt; }}
        QMainWindow {{ background: {c['bg']}; }}
        QFrame#Sidebar {{ background: {c['sidebar']}; border-right: 1px solid {c['line']}; }}
        QFrame#Panel {{ background: {c['panel']}; border: 1px solid {c['line']}; border-radius: 14px; }}
        QLabel#Muted {{ color: {c['muted']}; }}
        QLabel#Title {{ font-size: 23pt; font-weight: 700; }}
        QLabel#Section {{ font-size: 15pt; font-weight: 650; }}
        QPushButton {{ background: {c['panel2']}; color: {c['text']}; border: 1px solid {c['line']}; border-radius: 9px; padding: 10px 14px; }}
        QPushButton:hover {{ border-color: {c['cyan']}; background: #15334a; }}
        QPushButton:pressed {{ background: #1b4763; }}
        QPushButton#Nav {{ text-align: left; padding: 13px 15px; border: 0; background: transparent; color: {c['muted']}; }}
        QPushButton#Nav:checked {{ background: #12344a; color: {c['cyan']}; border-left: 3px solid {c['cyan']}; }}
        QPushButton#Power {{ background: #0c3d3a; color: {c['green']}; border: 1px solid #1a7666; border-radius: 13px; font-size: 13pt; font-weight: 700; padding: 13px 25px; }}
        QPushButton#Power[off="true"] {{ background: #153047; color: {c['cyan']}; border-color: #27617c; }}
        QPushButton#Primary {{ background: #087da5; border-color: #21bfe8; color: white; font-weight: 700; }}
        QLineEdit, QTextEdit, QTextBrowser {{ background: #081827; border: 1px solid {c['line']}; border-radius: 9px; padding: 10px; selection-background-color: #12658a; }}
        QProgressBar {{ border: 0; border-radius: 4px; background: #1a3347; height: 7px; text-align: center; }}
        QProgressBar::chunk {{ background: {c['cyan']}; border-radius: 4px; }}
        QScrollArea {{ border: 0; }}
        """

    def _build_ui(self):
        root = QWidget()
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(218)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(18, 24, 18, 18)
        sl.setSpacing(8)
        brand = QLabel("◈  FRIDAY")
        brand.setStyleSheet("font-size:20pt;font-weight:800;letter-spacing:2px;color:#65e4ff;padding:4px 3px;")
        sl.addWidget(brand)
        sub = QLabel("NEURAL CONTROL SYSTEM")
        sub.setObjectName("Muted")
        sub.setStyleSheet("font-size:8pt;letter-spacing:1px;padding:0 4px 20px;")
        sl.addWidget(sub)

        self.nav_buttons = {}
        for key, label in [
            ("home", "◉   Overview"),
            ("chat", "▤   Chat"),
            ("files", "▧   Configuration files"),
            ("monitor", "⌁   System monitor"),
            ("tasks", "⌘   Custom tasks"),
            ("logs", "≋   Activity logs"),
        ]:
            b = QPushButton(label)
            b.setObjectName("Nav")
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, k=key: self.show_page(k))
            self.nav_buttons[key] = b
            sl.addWidget(b)
        sl.addStretch(1)

        self.side_status = QLabel("●  OFFLINE")
        self.side_status.setStyleSheet("color:#83a8bd;font-weight:700;padding:10px 4px;")
        sl.addWidget(self.side_status)
        version = QLabel("LOCAL INSTANCE  ·  WINDOWS")
        version.setObjectName("Muted")
        version.setStyleSheet("font-size:8pt;padding:2px 4px;")
        sl.addWidget(version)

        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(28, 22, 28, 22)
        cl.setSpacing(16)

        top = QHBoxLayout()
        self.page_title = QLabel("Overview")
        self.page_title.setObjectName("Section")
        top.addWidget(self.page_title)
        top.addStretch(1)
        self.top_status = QLabel("● OFFLINE")
        self.top_status.setStyleSheet("color:#83a8bd;font-weight:700;")
        top.addWidget(self.top_status)
        cl.addLayout(top)

        self.stack = QStackedWidget()
        self.pages = {
            "home": self.make_home(),
            "chat": self.make_chat(),
            "files": self.make_files(),
            "monitor": self.make_monitor(),
            "tasks": self.make_tasks(),
            "logs": self.make_logs(),
        }
        for page in self.pages.values():
            self.stack.addWidget(page)
        cl.addWidget(self.stack, 1)

        outer.addWidget(side)
        outer.addWidget(content, 1)
        self.setCentralWidget(root)
        self.show_page("home")

    def panel(self, title=None, subtitle=None):
        frame = QFrame()
        frame.setObjectName("Panel")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(17, 15, 17, 17)
        layout.setSpacing(9)
        if title:
            label = QLabel(title)
            label.setObjectName("Section")
            layout.addWidget(label)
        if subtitle:
            hint = QLabel(subtitle)
            hint.setObjectName("Muted")
            hint.setWordWrap(True)
            layout.addWidget(hint)
        return frame, layout

    def make_home(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(14)

        head = QHBoxLayout()
        welcome = QVBoxLayout()
        title = QLabel("Your AI, under control.")
        title.setObjectName("Title")
        welcome.addWidget(title)
        hint = QLabel("Local-first personal assistant")
        hint.setObjectName("Muted")
        welcome.addWidget(hint)
        head.addLayout(welcome)
        head.addStretch(1)
        self.power_button = QPushButton("⏻   START FRIDAY")
        self.power_button.setObjectName("Power")
        self.power_button.setProperty("off", True)
        self.power_button.clicked.connect(self.toggle_power)
        head.addWidget(self.power_button, 0, Qt.AlignVCenter)
        v.addLayout(head)

        neural_panel, np_l = self.panel()
        self.neural = NeuralCanvas()
        np_l.addWidget(self.neural, 1)
        self.neural_label = QLabel("SYSTEM STANDBY")
        self.neural_label.setAlignment(Qt.AlignCenter)
        self.neural_label.setStyleSheet("color:#52cce9;font-size:9pt;letter-spacing:3px;font-weight:700;")
        np_l.addWidget(self.neural_label)
        v.addWidget(neural_panel, 1)

        cards = QGridLayout()
        cards.setSpacing(12)
        self.home_cards = {}
        for i, (key, title_text) in enumerate([
            ("agent", "FRIDAY AGENT"), ("inference", "INFERENCE ENGINE"), ("gpu", "GPU"), ("memory", "SYSTEM MEMORY")
        ]):
            card, lay = self.panel(title_text)
            value = QLabel("Checking…")
            value.setStyleSheet("font-size:16pt;font-weight:700;color:#5ce6b0;")
            lay.addWidget(value)
            self.home_cards[key] = value
            cards.addWidget(card, i // 2, i % 2)
        v.addLayout(cards)
        return page

    def make_chat(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        toolbar = QHBoxLayout()
        toolbar.addWidget(QLabel("Talk to Friday through text. Voice remains available when the assistant is running."))
        toolbar.addStretch(1)
        v.addLayout(toolbar)
        self.chat_view = QTextBrowser()
        self.chat_view.setOpenExternalLinks(True)
        self.chat_view.append('<div style="color:#75dfff"><b>FRIDAY</b></div><div>Ready when you are.</div>')
        v.addWidget(self.chat_view, 1)
        composer = QHBoxLayout()
        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("Message Friday…")
        self.chat_input.returnPressed.connect(self.send_chat)
        self.send_button = QPushButton("SEND  ➤")
        self.send_button.setObjectName("Primary")
        self.send_button.clicked.connect(self.send_chat)
        composer.addWidget(self.chat_input, 1)
        composer.addWidget(self.send_button)
        v.addLayout(composer)
        return page

    def make_files(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        intro = QLabel("Open any listed file directly in Windows Notepad. Back up files before changing code or settings.")
        intro.setObjectName("Muted")
        intro.setWordWrap(True)
        v.addWidget(intro)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        holder = QWidget()
        self.file_layout = QVBoxLayout(holder)
        self.file_layout.setContentsMargins(0, 0, 6, 0)
        self.file_layout.setSpacing(12)
        scroll.setWidget(holder)
        v.addWidget(scroll, 1)
        return page

    def make_monitor(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        grid = QGridLayout()
        self.monitor_values = {}
        for i, (key, title) in enumerate([
            ("cpu", "CPU LOAD"), ("ram", "RAM USED"), ("gpu", "GPU LOAD"), ("vram", "VRAM"),
            ("models", "AVAILABLE MODEL ROLES"), ("kit", "INFERENCE SERVICE"), ("agent", "FRIDAY PROCESS"), ("uptime", "SESSION")
        ]):
            card, lay = self.panel(title)
            val = QLabel("—")
            val.setStyleSheet("font-size:17pt;font-weight:700;color:#5ce6b0;")
            lay.addWidget(val)
            self.monitor_values[key] = val
            grid.addWidget(card, i // 2, i % 2)
        v.addLayout(grid)
        note = QLabel("GPU readings use nvidia-smi when available. Model state is read from llama-swap-kit.")
        note.setObjectName("Muted")
        v.addWidget(note)
        return page

    def make_tasks(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        label = QLabel("Saved routines taught to Friday.")
        label.setObjectName("Muted")
        top.addWidget(label)
        top.addStretch(1)
        open_btn = QPushButton("OPEN TASK FILE IN NOTEPAD")
        open_btn.clicked.connect(lambda: self.open_notepad("data/custom_tasks.json"))
        top.addWidget(open_btn)
        v.addLayout(top)
        self.tasks_text = QTextBrowser()
        v.addWidget(self.tasks_text, 1)
        return page

    def make_logs(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(QLabel("Live output from the Friday process."))
        top.addStretch(1)
        clear = QPushButton("CLEAR")
        clear.clicked.connect(lambda: self.logs.clear())
        top.addWidget(clear)
        v.addLayout(top)
        self.logs = QTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setLineWrapMode(QTextEdit.NoWrap)
        v.addWidget(self.logs, 1)
        return page

    def show_page(self, key):
        keys = list(self.pages.keys())
        self.stack.setCurrentIndex(keys.index(key))
        self.neural.set_animation_enabled(key == "home")
        self.page_title.setText({
            "home": "Overview", "chat": "Chat", "files": "Configuration files",
            "monitor": "System monitor", "tasks": "Custom tasks", "logs": "Activity logs"
        }[key])
        for k, button in self.nav_buttons.items():
            button.setChecked(k == key)

    def add_log(self, text):
        stamp = time.strftime("%H:%M:%S")
        self.logs.append(f'<span style="color:#5d8aa4">[{stamp}]</span> {self.html(text)}')

    @staticmethod
    def html(text):
        return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace('"', "&quot;").replace("'", "&#39;"))

    def refresh_files(self):
        while self.file_layout.count():
            item = self.file_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        groups = list(FILE_GROUPS)
        listed = {rel for _, entries in groups for _, rel, _ in entries}
        extra_code = []
        for path in sorted((ROOT / "agentd").rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel not in listed and "__pycache__" not in rel:
                extra_code.append((path.name, rel, "Python source module. Open to inspect or edit the implementation."))
        if extra_code:
            groups.append(("OTHER PYTHON MODULES", extra_code))
        for group, entries in groups:
            title = QLabel(group)
            title.setStyleSheet("color:#55dfff;font-size:9pt;font-weight:800;letter-spacing:1px;padding:8px 2px 2px;")
            self.file_layout.addWidget(title)
            for label, rel, description in entries:
                path = ROOT / rel
                row, layout = self.panel(label, description)
                line = QHBoxLayout()
                path_label = QLabel(rel)
                path_label.setObjectName("Muted")
                path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
                line.addWidget(path_label, 1)
                button = QPushButton("OPEN IN NOTEPAD")
                button.setEnabled(path.is_file())
                button.clicked.connect(lambda checked=False, r=rel: self.open_notepad(r))
                line.addWidget(button)
                layout.addLayout(line)
                self.file_layout.addWidget(row)
        self.file_layout.addStretch(1)

    def open_notepad(self, relative):
        path = ROOT / relative
        if not path.is_file():
            QMessageBox.warning(self, "File not found", f"Could not find:\n{path}")
            return
        try:
            subprocess.Popen(["notepad.exe", str(path)])
        except Exception as exc:
            QMessageBox.critical(self, "Could not open Notepad", str(exc))

    def refresh_tasks(self):
        path = DATA_DIR / "custom_tasks.json"
        try:
            tasks = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            tasks = []
        if not tasks:
            self.tasks_text.setHtml("<p style='color:#83a8bd'>No saved tasks found yet.</p>")
            return
        html = []
        for task in tasks:
            name = self.html(task.get("name", "Unnamed task")).replace("_", " ")
            triggers = ", ".join(task.get("triggers", []))
            actions = task.get("actions", [])
            html.append(
                f"<div style='padding:14px;margin:8px 0;background:#10283d;border:1px solid #1c3d56;border-radius:10px'>"
                f"<b style='color:#55dfff;font-size:12pt'>{name}</b><br>"
                f"<span style='color:#83a8bd'>Trigger: {self.html(triggers)}</span><br>"
                f"<span style='color:#c6dce9'>Actions: {len(actions)}</span>"
                f"<ul>" + "".join(f"<li>{self.html(a.get('type','action'))}: {self.html(a.get('name', a.get('path','')))}</li>" for a in actions) + "</ul></div>"
            )
        self.tasks_text.setHtml("".join(html))

    def check_remote(self):
        token = read_token()
        if not token:
            return False
        try:
            request_json(remote_url() + "/api/status", token, timeout=0.45)
            return True
        except Exception:
            return False

    def set_online(self, online, message=""):
        self.online = online
        self.power_button.setText("⏻   STOP FRIDAY" if online else "⏻   START FRIDAY")
        self.power_button.setProperty("off", not online)
        self.power_button.style().unpolish(self.power_button)
        self.power_button.style().polish(self.power_button)
        color = COLORS["green"] if online else COLORS["muted"]
        state = "ONLINE" if online else "OFFLINE"
        self.top_status.setText("● " + state)
        self.top_status.setStyleSheet(f"color:{color};font-weight:700;")
        self.side_status.setText("●  " + state)
        self.side_status.setStyleSheet(f"color:{color};font-weight:700;padding:10px 4px;")
        self.neural.set_state("ONLINE" if online else "OFFLINE")
        self.neural_label.setText(message.upper() if message else ("NEURAL SYSTEM ACTIVE" if online else "SYSTEM STANDBY"))
        self.add_log(message or ("Friday is online." if online else "Friday is offline."))

    def toggle_power(self):
        if self.online or (self.process and self.process.poll() is None):
            self.stop_friday()
        else:
            self.start_friday()

    def start_friday(self):
        if self.process and self.process.poll() is None:
            self.add_log("Friday is already starting.")
            return
        run_script = ROOT / "desktop_run.ps1"
        python = ROOT / ".venv" / "Scripts" / "python.exe"
        if not run_script.is_file() or not python.is_file():
            QMessageBox.critical(
                self, "Friday installation not found",
                "I couldn't find desktop_run.ps1 or the existing .venv Python environment.\n\n"
                f"Expected project folder:\n{ROOT}"
            )
            return
        self.set_online(False, "STARTING FRIDAY…")
        self.neural.set_state("STARTING")
        self.start_time = time.monotonic()
        command = [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(run_script), "--no-overlay"
        ]
        try:
            self.process = subprocess.Popen(
                command, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1,
                creationflags=CREATE_NO_WINDOW
            )
            self.reader_thread = threading.Thread(target=self.read_process_output, daemon=True)
            self.reader_thread.start()
            self.add_log("Starting the inference kit if needed, then starting Friday…")
            self.neural_label.setText("INITIALIZING NEURAL SYSTEM")
        except Exception as exc:
            self.process = None
            self.set_online(False, "START FAILED")
            QMessageBox.critical(self, "Could not start Friday", str(exc))

    def read_process_output(self):
        proc = self.process
        if not proc or not proc.stdout:
            return
        for line in proc.stdout:
            self.log_queue.put(line.rstrip())

    def drain_logs(self):
        count = 0
        while count < 80:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.add_log(line)
            count += 1
        if self.process and self.process.poll() is not None:
            code = self.process.returncode
            self.process = None
            if self.online:
                self.set_online(False, "FRIDAY STOPPED")
            elif code:
                self.neural_label.setText("STARTUP FAILED — CHECK LOGS")
                self.add_log(f"Startup process exited with code {code}.")

    def stop_friday(self):
        proc = self.process
        if proc and proc.poll() is None:
            self.add_log("Stopping Friday and its managed process tree…")
            # run.ps1 starts Friday and, if necessary, the inference kit as child processes.
            # Killing this process tree only affects services started by this app.
            try:
                subprocess.run(
                    ["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True, text=True, timeout=10,
                    creationflags=CREATE_NO_WINDOW
                )
            except Exception as exc:
                self.add_log(f"Could not stop the managed process tree: {exc}")
            self.process = None
        else:
            # If Friday was already running before this UI was opened, locate only the daemon process.
            self.add_log("Looking for an already-running Friday daemon…")
            try:
                script = (
                    "$p=Get-CimInstance Win32_Process | Where-Object { "
                    "$_.Name -match '^python(w)?\\.exe$' -and $_.CommandLine -match '-m agentd' "
                    "} | Select-Object -First 1 -ExpandProperty ProcessId; "
                    "if ($p) { Write-Output $p }"
                )
                result = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-Command", script],
                    capture_output=True, text=True, timeout=8,
                    creationflags=CREATE_NO_WINDOW
                )
                pid = result.stdout.strip()
                if pid.isdigit():
                    subprocess.run(["taskkill.exe", "/PID", pid, "/T", "/F"], capture_output=True, timeout=8, creationflags=CREATE_NO_WINDOW)
            except Exception as exc:
                self.add_log(f"Could not locate existing Friday process: {exc}")
        # Unload models to release GPU memory. The inference service itself may remain idle
        # if it was already running before Friday Desktop was opened.
        try:
            req = urllib.request.Request(kit_url() + "/api/models/unload", data=b"", method="POST")
            with urllib.request.urlopen(req, timeout=8) as response:
                self.add_log(f"Inference models unloaded ({response.status}).")
        except Exception:
            self.add_log("Inference service is already stopped or model unload was unavailable.")
        self.set_online(False, "SYSTEM OFFLINE")
        self.neural.set_state("OFFLINE")

    def refresh_status(self):
        # Never perform HTTP requests or system queries on the GUI thread.
        if not self.status_worker.isRunning():
            self.status_worker.start()
        now = time.monotonic()
        if now - self.last_gpu_request >= 8.0 and not self.gpu_worker.isRunning():
            self.last_gpu_request = now
            self.gpu_worker.start()

    def apply_status_data(self, data):
        remote_online = bool(data.get("remote"))
        if remote_online and not self.online:
            self.set_online(True, "FRIDAY ONLINE")
        elif not remote_online and self.online:
            self.set_online(False, "FRIDAY OFFLINE")
        elif not remote_online and self.process and self.process.poll() is None:
            self.neural.set_state("STARTING")

        cpu = data.get("cpu")
        ram_percent = data.get("ram_percent")
        ram_used = data.get("ram_used_gb")
        self.monitor_values["cpu"].setText(f"{cpu:.0f}%" if cpu is not None else "Unavailable")
        if ram_percent is not None and ram_used is not None:
            self.monitor_values["ram"].setText(f"{ram_percent:.0f}%  ·  {ram_used:.1f} GB")
            self.home_cards["memory"].setText(f"{ram_percent:.0f}% RAM used")
        else:
            self.monitor_values["ram"].setText("Unavailable")
        self.monitor_values["kit"].setText("ONLINE" if data.get("kit") else "OFFLINE")
        self.home_cards["inference"].setText("Ready" if data.get("kit") else "Offline")
        self.monitor_values["agent"].setText("RUNNING" if remote_online else "STOPPED")
        self.home_cards["agent"].setText("Running" if remote_online else "Stopped")
        self.monitor_values["models"].setText(data.get("models", "Unavailable"))
        if self.start_time and self.online:
            self.monitor_values["uptime"].setText(f"{int((time.monotonic()-self.start_time)//60)} min")
        else:
            self.monitor_values["uptime"].setText("—")
        gpu = self.gpu_data
        if gpu:
            self.monitor_values["gpu"].setText(f"{gpu[0]}%")
            self.monitor_values["vram"].setText(f"{gpu[1]} / {gpu[2]} MB")
            self.home_cards["gpu"].setText(f"{gpu[0]}% · {gpu[1]} MB VRAM")
        else:
            self.monitor_values["gpu"].setText("Telemetry unavailable")
            self.monitor_values["vram"].setText("—")
            self.home_cards["gpu"].setText("Telemetry unavailable")

    def check_kit(self):
        try:
            req = urllib.request.Request(kit_url() + "/health")
            with urllib.request.urlopen(req, timeout=0.35) as response:
                return response.status == 200
        except Exception:
            return False

    def read_models(self):
        try:
            req = urllib.request.Request(kit_url() + "/v1/models")
            with urllib.request.urlopen(req, timeout=0.5) as response:
                data = json.loads(response.read().decode("utf-8"))
            models = [m.get("id", "?") for m in data.get("data", [])]
            return ", ".join(models[:4]) if models else "No model loaded"
        except Exception:
            return "Unavailable"

    def set_gpu_data(self, result):
        self.gpu_data = result

    def send_chat(self):
        message = self.chat_input.text().strip()
        if not message:
            return
        if not self.check_remote():
            self.append_chat("SYSTEM", "Friday is offline. Turn it on from Overview first.")
            return
        if self.api_worker and self.api_worker.isRunning():
            return
        token = read_token()
        if not token:
            self.append_chat("SYSTEM", "The local pairing token is missing. Start Friday again to regenerate it.")
            return
        self.append_chat("YOU", message)
        self.chat_input.clear()
        self.send_button.setEnabled(False)
        self.send_button.setText("THINKING…")
        self.api_worker = ApiWorker(message, token, self)
        self.api_worker.finished.connect(self.chat_finished)
        self.api_worker.start()

    def append_chat(self, who, text):
        color = "#55dfff" if who == "FRIDAY" else ("#9b82ff" if who == "YOU" else "#ffc66d")
        self.chat_view.append(
            f'<p style="margin:12px 0 3px;color:{color};font-weight:700">{self.html(who)}</p>'
            f'<p style="margin:0 0 12px;white-space:pre-wrap">{self.html(text)}</p>'
        )
        self.chat_view.moveCursor(QTextCursor.End)

    def chat_finished(self, reply, screenshot, error):
        self.send_button.setEnabled(True)
        self.send_button.setText("SEND  ➤")
        if error:
            self.append_chat("SYSTEM", error)
        else:
            self.append_chat("FRIDAY", reply)
            if screenshot:
                pix = QPixmap()
                if pix.loadFromData(screenshot):
                    # Display screenshot scaled to a useful width in the chat history.
                    label = QLabel()
                    label.setPixmap(pix.scaledToWidth(720, Qt.SmoothTransformation))
                    label.setStyleSheet("border:1px solid #1c3d56;border-radius:8px;margin:6px;")
                    self.chat_view.append("<p style='color:#83a8bd'>Screenshot received (shown in the chat panel).</p>")
                    self.chat_view.document().addResource(
                        QTextDocument.ImageResource,
                        QUrl("friday-screenshot"),
                        pix
                    )
                    cursor = self.chat_view.textCursor()
                    cursor.movePosition(QTextCursor.End)
                    cursor.insertImage("friday-screenshot")
                    self.chat_view.setTextCursor(cursor)
        self.refresh_tasks()

    def closeEvent(self, event):
        if self.process and self.process.poll() is None:
            answer = QMessageBox.question(
                self, "Friday is running",
                "Friday is currently running.\n\nTurn Friday off before closing the control app?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.No
            )
            if answer == QMessageBox.Cancel:
                event.ignore()
                return
            if answer == QMessageBox.Yes:
                self.stop_friday()
        event.accept()

def main():
    import ctypes
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Friday.Desktop.Assistant")
    app = QApplication(sys.argv)
    app.setApplicationName("Friday")
    icon = QIcon(str(ROOT / "friday.ico"))
    print("Friday icon loaded:", not icon.isNull())
    app.setWindowIcon(icon)
    app.setWindowIcon(QIcon(str(ROOT / "friday.ico")))
    app.setOrganizationName("Friday")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
