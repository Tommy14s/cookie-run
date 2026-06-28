import io
import json
import math
import queue
import random
import subprocess
import threading
import time
import tkinter as tk
from dataclasses import asdict, dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None

try:
    import cv2
    import numpy as np
except ImportError:  # pragma: no cover
    cv2 = None
    np = None

try:
    from pynput import mouse
except ImportError:  # pragma: no cover
    mouse = None


APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "automation_config.json"
ACTIONS_PATH = APP_DIR / "actions.json"
LOBBY_ACTIONS_PATH = APP_DIR / "lobby_actions.json"
ITEM_REROLL_ACTIONS_PATH = APP_DIR / "item_reroll_actions.json"
ITEM_START_ACTIONS_PATH = APP_DIR / "item_start_actions.json"


DEFAULT_CONFIG = {
    "adb_path": "adb",
    "device_serial": "",
    "window_title": "LDPlayer",
    "calibration": {
        "screen_left": 0,
        "screen_top": 0,
        "screen_right": 0,
        "screen_bottom": 0,
        "device_width": 0,
        "device_height": 0,
    },
    "popup": {
        "enabled": False,
        "template_path": "popup_x.png",
        "threshold": 0.84,
        "close_x": 0,
        "close_y": 0,
        "check_before_each_action": True,
        "cooldown_seconds": 0.6,
    },
    "sync": {
        "enabled": False,
        "template_path": "ready.png",
        "threshold": 0.84,
        "timeout_seconds": 30.0,
        "start_delay_seconds": 0.0,
        "start_offset_seconds": 0.0,
        "poll_interval_seconds": 0.1,
        "before_each_loop": True,
    },
    "lobby": {
        "enabled": False,
        "template_path": "lobby.png",
        "threshold": 0.84,
        "run_before_each_loop": True,
    },
    "item_gate": {
        "enabled": False,
        "template_path": "target_item.png",
        "threshold": 0.84,
        "target_button_x": 0,
        "target_button_y": 0,
        "max_attempts": 20,
        "wait_after_reroll_seconds": 0.8,
    },
    "runner": {
        "loop_count": 0,
        "default_delay": 0.25,
        "record_radius": 24,
        "right_hold_ms": 450,
        "delay_spike_enabled": False,
        "delay_spike_chance": 0.05,
        "delay_spike_min": 0.8,
        "delay_spike_max": 2.0,
    },
}


@dataclass
class TapAction:
    type: str = "tap"
    x: int = 0
    y: int = 0
    delay: float = 0.25
    radius: int = 0
    hold_ms: int = 0
    miss_pct: float = 0.0
    lag_pct: float = 0.0
    lag_min: float = 0.0
    lag_max: float = 0.0
    note: str = ""


def deep_merge(base, override):
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_json(path, default):
    if not path.exists():
        return default
    try:
        return deep_merge(default, json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError:
        return default


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


class AdbClient:
    def __init__(self, adb_path_getter, serial_getter, log):
        self.adb_path_getter = adb_path_getter
        self.serial_getter = serial_getter
        self.log = log

    def _cmd(self, *args):
        cmd = [self.adb_path_getter()]
        serial = self.serial_getter().strip()
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(args)
        return cmd

    def run(self, *args, timeout=15):
        cmd = self._cmd(*args)
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            stdout = proc.stdout.decode("utf-8", errors="replace").strip()
            raise RuntimeError(stderr or stdout or f"ADB failed: {' '.join(cmd)}")
        return proc.stdout

    def devices(self):
        proc = subprocess.run([self.adb_path_getter(), "devices"], capture_output=True, timeout=10)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.decode("utf-8", errors="replace").strip())
        lines = proc.stdout.decode("utf-8", errors="replace").splitlines()[1:]
        found = []
        for line in lines:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                found.append(parts[0])
        return found

    def tap(self, x, y):
        self.run("shell", "input", "tap", str(int(x)), str(int(y)), timeout=8)

    def hold(self, x, y, hold_ms):
        self.run(
            "shell",
            "input",
            "swipe",
            str(int(x)),
            str(int(y)),
            str(int(x)),
            str(int(y)),
            str(max(1, int(hold_ms))),
            timeout=8,
        )

    def screencap_png(self):
        return self.run("exec-out", "screencap", "-p", timeout=20)

    def screenshot_size(self):
        data = self.screencap_png()
        if Image is None:
            width = int.from_bytes(data[16:20], "big")
            height = int.from_bytes(data[20:24], "big")
            return width, height
        with Image.open(io.BytesIO(data)) as img:
            return img.size


class AutomationStudio(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("LDPlayer Automation Studio")
        self.geometry("1120x740")
        self.minsize(1000, 640)

        self.config_data = load_json(CONFIG_PATH, DEFAULT_CONFIG)
        self.actions = self.load_actions()
        self.lobby_actions = self.load_lobby_actions()
        self.item_reroll_actions = self.load_item_reroll_actions()
        self.item_start_actions = self.load_item_start_actions()
        self.event_queue = queue.Queue()
        self.stop_event = threading.Event()
        self.runner_thread = None
        self.listener = None

        self.adb_path = tk.StringVar(value=self.config_data["adb_path"])
        self.device_serial = tk.StringVar(value=self.config_data["device_serial"])
        self.window_title = tk.StringVar(value=self.config_data["window_title"])
        self.default_delay = tk.DoubleVar(value=self.config_data["runner"]["default_delay"])
        self.loop_count = tk.IntVar(value=self.config_data["runner"]["loop_count"])
        self.record_radius = tk.IntVar(value=self.config_data["runner"]["record_radius"])
        self.right_hold_ms = tk.IntVar(value=self.config_data["runner"]["right_hold_ms"])
        self.delay_spike_enabled = tk.BooleanVar(value=self.config_data["runner"]["delay_spike_enabled"])
        self.delay_spike_chance = tk.DoubleVar(value=self.config_data["runner"]["delay_spike_chance"])
        self.delay_spike_min = tk.DoubleVar(value=self.config_data["runner"]["delay_spike_min"])
        self.delay_spike_max = tk.DoubleVar(value=self.config_data["runner"]["delay_spike_max"])
        self.popup_enabled = tk.BooleanVar(value=self.config_data["popup"]["enabled"])
        self.popup_template = tk.StringVar(value=self.config_data["popup"]["template_path"])
        self.popup_threshold = tk.DoubleVar(value=self.config_data["popup"]["threshold"])
        self.popup_close_x = tk.IntVar(value=self.config_data["popup"]["close_x"])
        self.popup_close_y = tk.IntVar(value=self.config_data["popup"]["close_y"])
        self.popup_close_display = tk.StringVar(value=f"Close: {self.popup_close_x.get()}, {self.popup_close_y.get()}")
        self.sync_enabled = tk.BooleanVar(value=self.config_data["sync"]["enabled"])
        self.sync_template = tk.StringVar(value=self.config_data["sync"]["template_path"])
        self.sync_threshold = tk.DoubleVar(value=self.config_data["sync"]["threshold"])
        self.sync_timeout = tk.DoubleVar(value=self.config_data["sync"]["timeout_seconds"])
        self.sync_start_delay = tk.DoubleVar(value=self.config_data["sync"]["start_delay_seconds"])
        self.sync_start_offset = tk.DoubleVar(value=self.config_data["sync"]["start_offset_seconds"])
        self.sync_poll_interval = tk.DoubleVar(value=self.config_data["sync"]["poll_interval_seconds"])
        self.sync_before_each_loop = tk.BooleanVar(value=self.config_data["sync"]["before_each_loop"])
        self.lobby_enabled = tk.BooleanVar(value=self.config_data["lobby"]["enabled"])
        self.lobby_template = tk.StringVar(value=self.config_data["lobby"]["template_path"])
        self.lobby_threshold = tk.DoubleVar(value=self.config_data["lobby"]["threshold"])
        self.lobby_each_loop = tk.BooleanVar(value=self.config_data["lobby"]["run_before_each_loop"])
        self.lobby_count = tk.StringVar(value=f"Lobby actions: {len(self.lobby_actions)}")
        self.item_enabled = tk.BooleanVar(value=self.config_data["item_gate"]["enabled"])
        self.item_template = tk.StringVar(value=self.config_data["item_gate"]["template_path"])
        self.item_threshold = tk.DoubleVar(value=self.config_data["item_gate"]["threshold"])
        self.item_target_button_x = tk.IntVar(value=self.config_data["item_gate"]["target_button_x"])
        self.item_target_button_y = tk.IntVar(value=self.config_data["item_gate"]["target_button_y"])
        self.item_max_attempts = tk.IntVar(value=self.config_data["item_gate"]["max_attempts"])
        self.item_wait_after_reroll = tk.DoubleVar(value=self.config_data["item_gate"]["wait_after_reroll_seconds"])
        self.item_count = tk.StringVar(value=f"Reroll: {len(self.item_reroll_actions)}  Start: {len(self.item_start_actions)}")
        self.item_target_button_display = tk.StringVar(value=f"Target Button: {self.item_target_button_x.get()}, {self.item_target_button_y.get()}")
        self.status = tk.StringVar(value="Ready")
        self.quick_x = tk.StringVar(value="")
        self.quick_y = tk.StringVar(value="")
        self.quick_radius = tk.StringVar(value="")
        self.quick_delay = tk.StringVar(value="")
        self.quick_hold_ms = tk.StringVar(value="")
        self.quick_miss_pct = tk.StringVar(value="")
        self.quick_lag_pct = tk.StringVar(value="")
        self.quick_lag_min = tk.StringVar(value="")
        self.quick_lag_max = tk.StringVar(value="")
        self.quick_note = tk.StringVar(value="")
        self.goto_index = tk.StringVar(value="")
        self.is_recording = False
        self.record_listener = None
        self.last_record_time = None
        self.pending_record_press = None
        self.is_lobby_recording = False
        self.lobby_record_listener = None
        self.last_lobby_record_time = None
        self.pending_lobby_press = None
        self.is_item_recording = False
        self.item_record_listener = None
        self.item_record_mode = ""
        self.last_item_record_time = None
        self.pending_item_press = None

        self.adb = AdbClient(lambda: self.adb_path.get().strip() or "adb", lambda: self.device_serial.get(), self.log)

        self.create_widgets()
        self.refresh_table()
        self.after(100, self.drain_events)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def load_action_file(self, path):
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            actions = []
            for item in raw:
                if item.get("type") != "tap":
                    continue
                allowed = {
                    field: item.get(field)
                    for field in (
                        "type",
                        "x",
                        "y",
                        "delay",
                        "radius",
                        "hold_ms",
                        "miss_pct",
                        "lag_pct",
                        "lag_min",
                        "lag_max",
                        "note",
                    )
                    if field in item
                }
                actions.append(TapAction(**allowed))
            return actions
        except (json.JSONDecodeError, TypeError):
            return []

    def load_actions(self):
        return self.load_action_file(ACTIONS_PATH)

    def load_lobby_actions(self):
        return self.load_action_file(LOBBY_ACTIONS_PATH)

    def load_item_reroll_actions(self):
        return self.load_action_file(ITEM_REROLL_ACTIONS_PATH)

    def load_item_start_actions(self):
        return self.load_action_file(ITEM_START_ACTIONS_PATH)

    def create_widgets(self):
        root = ttk.Frame(self, padding=12)
        root.pack(fill=tk.BOTH, expand=True)

        connect = ttk.LabelFrame(root, text="1. Connect")
        connect.pack(fill=tk.X)
        ttk.Label(connect, text="ADB").grid(row=0, column=0, sticky="w", padx=8, pady=6)
        ttk.Entry(connect, textvariable=self.adb_path).grid(row=0, column=1, sticky="ew", padx=8, pady=6)
        ttk.Button(connect, text="Browse", command=self.browse_adb).grid(row=0, column=2, padx=6, pady=6)
        ttk.Button(connect, text="Refresh Device", command=self.refresh_devices).grid(row=0, column=3, padx=6, pady=6)
        ttk.Label(connect, text="Device").grid(row=1, column=0, sticky="w", padx=8, pady=6)
        self.device_combo = ttk.Combobox(connect, textvariable=self.device_serial, values=[], state="normal")
        self.device_combo.grid(row=1, column=1, sticky="ew", padx=8, pady=6)
        ttk.Button(connect, text="Calibrate", command=self.start_calibration).grid(row=1, column=2, padx=6, pady=6)
        ttk.Button(connect, text="Test Center Tap", command=self.test_tap_center).grid(row=1, column=3, padx=6, pady=6)
        connect.columnconfigure(1, weight=1)

        record = ttk.LabelFrame(root, text="2. Record Actions")
        record.pack(fill=tk.X, pady=(10, 0))
        self.start_record_button = ttk.Button(record, text="Start Record", command=self.start_recording)
        self.start_record_button.grid(row=0, column=0, padx=8, pady=8)
        self.stop_record_button = ttk.Button(record, text="Stop Record", command=self.stop_recording, state=tk.DISABLED)
        self.stop_record_button.grid(row=0, column=1, padx=8, pady=8)
        ttk.Label(record, text="Random Radius").grid(row=0, column=2, padx=(18, 6), pady=8)
        ttk.Entry(record, textvariable=self.record_radius, width=8).grid(row=0, column=3, padx=6, pady=8)
        ttk.Label(record, text="Right Hold").grid(row=0, column=4, padx=(18, 6), pady=8)
        ttk.Entry(record, textvariable=self.right_hold_ms, width=8).grid(row=0, column=5, padx=6, pady=8)
        ttk.Label(record, text="Base Delay").grid(row=0, column=6, padx=(18, 6), pady=8)
        ttk.Entry(record, textvariable=self.default_delay, width=8).grid(row=0, column=7, padx=6, pady=8)
        ttk.Button(record, text="Save", command=self.save_actions).grid(row=0, column=8, padx=(18, 6), pady=8)
        ttk.Button(record, text="Load", command=self.reload_actions).grid(row=0, column=9, padx=6, pady=8)
        ttk.Button(record, text="Reset Recorded", command=self.reset_recorded_actions).grid(row=0, column=10, padx=6, pady=8)
        ttk.Button(record, text="Fix Right Slides", command=self.fix_right_slides).grid(row=0, column=11, padx=6, pady=8)

        run = ttk.LabelFrame(root, text="3. Run Loop")
        run.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(run, text="Loops").grid(row=0, column=0, padx=8, pady=8)
        ttk.Entry(run, textvariable=self.loop_count, width=8).grid(row=0, column=1, padx=6, pady=8)
        ttk.Button(run, text="Run Loop", command=self.start_runner).grid(row=0, column=2, padx=(18, 6), pady=8)
        ttk.Button(run, text="Stop Run", command=self.stop_runner).grid(row=0, column=3, padx=6, pady=8)
        ttk.Checkbutton(run, text="Delay Spike", variable=self.delay_spike_enabled).grid(row=0, column=4, padx=(18, 6), pady=8)
        ttk.Label(run, text="Chance").grid(row=0, column=5, padx=(8, 4), pady=8)
        ttk.Entry(run, textvariable=self.delay_spike_chance, width=8).grid(row=0, column=6, padx=4, pady=8)
        ttk.Label(run, text="Extra Min/Max").grid(row=0, column=7, padx=(8, 4), pady=8)
        ttk.Entry(run, textvariable=self.delay_spike_min, width=8).grid(row=0, column=8, padx=4, pady=8)
        ttk.Entry(run, textvariable=self.delay_spike_max, width=8).grid(row=0, column=9, padx=4, pady=8)

        lobby = ttk.LabelFrame(root, text="4. Lobby Flow")
        lobby.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(lobby, text="Enable", variable=self.lobby_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(lobby, text="Lobby Image").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(lobby, textvariable=self.lobby_template).grid(row=0, column=2, sticky="ew", padx=8, pady=8)
        ttk.Button(lobby, text="Browse", command=self.browse_lobby_template).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(lobby, text="Test Lobby", command=self.test_lobby_template).grid(row=0, column=4, padx=6, pady=8)
        ttk.Button(lobby, text="Start Lobby Rec", command=self.start_lobby_recording).grid(row=0, column=5, padx=6, pady=8)
        self.stop_lobby_button = ttk.Button(lobby, text="Stop Lobby Rec", command=self.stop_lobby_recording, state=tk.DISABLED)
        self.stop_lobby_button.grid(row=0, column=6, padx=6, pady=8)
        ttk.Button(lobby, text="Run Lobby Now", command=self.run_lobby_actions_now).grid(row=0, column=7, padx=6, pady=8)
        ttk.Button(lobby, text="Clear Lobby", command=self.clear_lobby_actions).grid(row=0, column=8, padx=6, pady=8)
        ttk.Label(lobby, textvariable=self.lobby_count).grid(row=0, column=9, padx=6, pady=8)
        ttk.Label(lobby, text="Match").grid(row=1, column=0, padx=(8, 4), pady=4)
        ttk.Entry(lobby, textvariable=self.lobby_threshold, width=8).grid(row=1, column=1, padx=4, pady=4)
        ttk.Checkbutton(lobby, text="Check Each Loop", variable=self.lobby_each_loop).grid(row=1, column=2, padx=8, pady=4)
        lobby.columnconfigure(2, weight=1)

        item_gate = ttk.LabelFrame(root, text="5. Item Gate")
        item_gate.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(item_gate, text="Enable", variable=self.item_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(item_gate, text="Target Image").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(item_gate, textvariable=self.item_template).grid(row=0, column=2, sticky="ew", padx=8, pady=8)
        ttk.Button(item_gate, text="Browse", command=self.browse_item_template).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(item_gate, text="Test Target", command=self.test_item_template).grid(row=0, column=4, padx=6, pady=8)
        ttk.Button(item_gate, text="Record Reroll", command=lambda: self.start_item_recording("reroll")).grid(row=0, column=5, padx=6, pady=8)
        ttk.Button(item_gate, text="Record Start", command=lambda: self.start_item_recording("start")).grid(row=0, column=6, padx=6, pady=8)
        self.stop_item_button = ttk.Button(item_gate, text="Stop Item Rec", command=self.stop_item_recording, state=tk.DISABLED)
        self.stop_item_button.grid(row=0, column=7, padx=6, pady=8)
        ttk.Button(item_gate, text="Run Gate Now", command=self.run_item_gate_now).grid(row=0, column=8, padx=6, pady=8)
        ttk.Button(item_gate, text="Clear Gate", command=self.clear_item_actions).grid(row=0, column=9, padx=6, pady=8)
        ttk.Label(item_gate, textvariable=self.item_count).grid(row=0, column=10, padx=6, pady=8)
        ttk.Button(item_gate, text="Record Target Button", command=self.record_item_target_button).grid(row=1, column=6, padx=6, pady=4)
        ttk.Label(item_gate, textvariable=self.item_target_button_display).grid(row=1, column=7, columnspan=3, padx=6, pady=4, sticky="w")
        ttk.Label(item_gate, text="Match").grid(row=1, column=0, padx=(8, 4), pady=4)
        ttk.Entry(item_gate, textvariable=self.item_threshold, width=8).grid(row=1, column=1, padx=4, pady=4)
        ttk.Label(item_gate, text="Max Attempts").grid(row=1, column=2, padx=(8, 4), pady=4)
        ttk.Entry(item_gate, textvariable=self.item_max_attempts, width=8).grid(row=1, column=3, padx=4, pady=4)
        ttk.Label(item_gate, text="Wait After Reroll").grid(row=1, column=4, padx=(8, 4), pady=4)
        ttk.Entry(item_gate, textvariable=self.item_wait_after_reroll, width=8).grid(row=1, column=5, padx=4, pady=4)
        item_gate.columnconfigure(2, weight=1)

        sync = ttk.LabelFrame(root, text="6. Ready Sync")
        sync.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(sync, text="Enable", variable=self.sync_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(sync, text="Ready Image").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(sync, textvariable=self.sync_template).grid(row=0, column=2, sticky="ew", padx=8, pady=8)
        ttk.Button(sync, text="Browse", command=self.browse_ready_template).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(sync, text="Test Ready", command=self.test_ready_template).grid(row=0, column=4, padx=6, pady=8)
        ttk.Label(sync, text="Match").grid(row=0, column=5, padx=(8, 4), pady=8)
        ttk.Entry(sync, textvariable=self.sync_threshold, width=8).grid(row=0, column=6, padx=4, pady=8)
        ttk.Label(sync, text="Timeout").grid(row=0, column=7, padx=(8, 4), pady=8)
        ttk.Entry(sync, textvariable=self.sync_timeout, width=8).grid(row=0, column=8, padx=4, pady=8)
        ttk.Label(sync, text="Start Delay").grid(row=0, column=9, padx=(8, 4), pady=8)
        ttk.Entry(sync, textvariable=self.sync_start_delay, width=8).grid(row=0, column=10, padx=4, pady=8)
        ttk.Checkbutton(sync, text="Each Loop", variable=self.sync_before_each_loop).grid(row=0, column=11, padx=8, pady=8)
        ttk.Label(sync, text="Poll").grid(row=1, column=0, padx=(8, 4), pady=4)
        ttk.Entry(sync, textvariable=self.sync_poll_interval, width=8).grid(row=1, column=1, padx=4, pady=4)
        ttk.Label(sync, text="Start Offset").grid(row=1, column=2, padx=(8, 4), pady=4)
        ttk.Entry(sync, textvariable=self.sync_start_offset, width=8).grid(row=1, column=3, padx=4, pady=4)
        sync.columnconfigure(2, weight=1)

        popup = ttk.LabelFrame(root, text="7. Popup")
        popup.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(popup, text="Enable", variable=self.popup_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(popup, text="Image").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(popup, textvariable=self.popup_template).grid(row=0, column=2, sticky="ew", padx=8, pady=8)
        ttk.Button(popup, text="Browse", command=self.browse_template).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(popup, text="Record X Button", command=self.record_popup_close_point).grid(row=0, column=4, padx=6, pady=8)
        ttk.Label(popup, textvariable=self.popup_close_display).grid(row=0, column=5, padx=6, pady=8)
        ttk.Label(popup, text="Match").grid(row=0, column=6, padx=(8, 4), pady=8)
        ttk.Entry(popup, textvariable=self.popup_threshold, width=8).grid(row=0, column=7, padx=4, pady=8)
        popup.columnconfigure(2, weight=1)

        table_frame = ttk.Frame(root)
        table_frame.pack(fill=tk.BOTH, expand=True, pady=(10, 0))

        columns = ("index", "x", "y", "radius", "hold_ms", "delay", "miss_pct", "lag_pct", "lag_range", "note")
        self.table = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="browse")
        for col, label, width in [
            ("index", "#", 50),
            ("x", "X", 70),
            ("y", "Y", 70),
            ("radius", "Radius", 75),
            ("hold_ms", "Hold", 70),
            ("delay", "Delay", 75),
            ("miss_pct", "Miss %", 75),
            ("lag_pct", "Lag %", 75),
            ("lag_range", "Lag Range", 95),
            ("note", "Note", 220),
        ]:
            self.table.heading(col, text=label)
            self.table.column(col, width=width, anchor="center" if col != "note" else "w")
        self.table.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.table.bind("<Double-1>", self.edit_selected)
        self.table.bind("<<TreeviewSelect>>", self.on_table_select)

        scroll = ttk.Scrollbar(table_frame, orient=tk.VERTICAL, command=self.table.yview)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.table.configure(yscrollcommand=scroll.set)

        row_buttons = ttk.Frame(root)
        row_buttons.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(row_buttons, text="Edit Selected", command=self.edit_selected).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(row_buttons, text="Add Manual", command=self.add_manual_action).pack(side=tk.LEFT, padx=8)
        ttk.Button(row_buttons, text="Delete Selected", command=self.delete_selected).pack(side=tk.LEFT, padx=8)
        ttk.Label(row_buttons, text="Go #").pack(side=tk.LEFT, padx=(18, 4))
        ttk.Entry(row_buttons, textvariable=self.goto_index, width=7).pack(side=tk.LEFT, padx=4)
        ttk.Button(row_buttons, text="Select", command=self.select_action_number).pack(side=tk.LEFT, padx=4)
        ttk.Label(row_buttons, textvariable=self.status).pack(side=tk.RIGHT)

        quick = ttk.LabelFrame(root, text="Quick Edit Selected Action")
        quick.pack(fill=tk.X, pady=(8, 0))
        row0_fields = [
            ("X", self.quick_x, 7),
            ("Y", self.quick_y, 7),
            ("Radius", self.quick_radius, 7),
            ("Hold", self.quick_hold_ms, 7),
            ("Delay", self.quick_delay, 7),
            ("Note", self.quick_note, 14),
        ]
        for col, (label, var, width) in enumerate(row0_fields):
            ttk.Label(quick, text=label).grid(row=0, column=col * 2, padx=(8, 4), pady=6)
            ttk.Entry(quick, textvariable=var, width=width).grid(row=0, column=col * 2 + 1, padx=4, pady=6)
        row1_fields = [
            ("Miss %", self.quick_miss_pct, 7),
            ("Lag %", self.quick_lag_pct, 7),
            ("Lag Min", self.quick_lag_min, 7),
            ("Lag Max", self.quick_lag_max, 7),
        ]
        for col, (label, var, width) in enumerate(row1_fields):
            ttk.Label(quick, text=label).grid(row=1, column=col * 2, padx=(8, 4), pady=6)
            ttk.Entry(quick, textvariable=var, width=width).grid(row=1, column=col * 2 + 1, padx=4, pady=6)
        ttk.Button(quick, text="Apply", command=self.apply_quick_edit).grid(row=1, column=8, padx=(14, 4), pady=6)
        ttk.Button(quick, text="Test", command=self.test_selected_action).grid(row=1, column=9, padx=4, pady=6)
        ttk.Button(quick, text="Run From", command=self.start_runner_from_selected).grid(row=1, column=10, padx=4, pady=6)
        ttk.Button(quick, text="Lock", command=self.lock_selected_action).grid(row=1, column=11, padx=4, pady=6)
        ttk.Button(quick, text="Global Radius", command=self.use_global_radius_selected).grid(row=1, column=12, padx=4, pady=6)
        ttk.Button(quick, text="No Fault", command=self.clear_fault_selected).grid(row=1, column=13, padx=4, pady=6)

    def log(self, message):
        self.event_queue.put(("status", message))

    def drain_events(self):
        while True:
            try:
                kind, payload = self.event_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "status":
                self.status.set(payload)
            elif kind == "info":
                title, message = payload
                messagebox.showinfo(title, message)
            elif kind == "error":
                title, message = payload
                messagebox.showerror(title, message)
            elif kind == "refresh":
                self.refresh_table()
        self.after(100, self.drain_events)

    def browse_adb(self):
        path = filedialog.askopenfilename(title="Select adb.exe", filetypes=[("ADB", "adb.exe"), ("All files", "*.*")])
        if path:
            self.adb_path.set(path)
            self.save_config()

    def browse_template(self):
        path = filedialog.askopenfilename(title="Select popup template", filetypes=[("Images", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")])
        if path:
            self.popup_template.set(path)
            self.save_config()

    def browse_ready_template(self):
        path = filedialog.askopenfilename(title="Select ready template", filetypes=[("Images", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")])
        if path:
            self.sync_template.set(path)
            self.save_config()

    def browse_lobby_template(self):
        path = filedialog.askopenfilename(title="Select lobby template", filetypes=[("Images", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")])
        if path:
            self.lobby_template.set(path)
            self.save_config()

    def browse_item_template(self):
        path = filedialog.askopenfilename(title="Select target item template", filetypes=[("Images", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")])
        if path:
            self.item_template.set(path)
            self.save_config()

    def test_lobby_template(self):
        match = self.locate_template(self.lobby_template.get(), self.read_float(self.lobby_threshold, 0.84, 0, 1))
        if match:
            score, x, y = match
            messagebox.showinfo("Lobby Image", f"Found lobby image at {x}, {y}\nMatch: {score:.2f}")
        else:
            messagebox.showinfo("Lobby Image", "Lobby image was not found on the current screen.")

    def test_item_template(self):
        match = self.locate_template(self.item_template.get(), self.read_float(self.item_threshold, 0.84, 0, 1))
        if match:
            score, x, y = match
            messagebox.showinfo("Target Item", f"Found target item at {x}, {y}\nMatch: {score:.2f}")
        else:
            messagebox.showinfo("Target Item", "Target item was not found on the current screen.")

    def test_ready_template(self):
        match = self.locate_template(self.sync_template.get(), self.read_float(self.sync_threshold, 0.84, 0, 1))
        if match:
            score, x, y = match
            messagebox.showinfo("Ready Image", f"Found ready image at {x}, {y}\nMatch: {score:.2f}")
        else:
            messagebox.showinfo("Ready Image", "Ready image was not found on the current screen.")

    def refresh_devices(self):
        try:
            devices = self.adb.devices()
            self.device_combo["values"] = devices
            if devices and not self.device_serial.get():
                self.device_serial.set(devices[0])
            self.status.set(f"Found {len(devices)} device(s)")
            self.save_config()
        except Exception as exc:
            messagebox.showerror("ADB Error", str(exc))

    def start_calibration(self):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            device_width, device_height = self.adb.screenshot_size()
        except Exception as exc:
            messagebox.showerror("ADB Screenshot Error", str(exc))
            return

        points = []
        self.status.set("Calibration: click top-left, then bottom-right of the Android content area")

        def on_click(x, y, button, pressed):
            if pressed:
                points.append((x, y))
                self.log(f"Captured calibration point {len(points)}: {x}, {y}")
                if len(points) >= 2:
                    return False
            return True

        def worker():
            with mouse.Listener(on_click=on_click) as listener:
                listener.join()
            if len(points) < 2:
                self.event_queue.put(("error", ("Calibration", "Calibration did not capture two clicks.")))
                return
            left = min(points[0][0], points[1][0])
            right = max(points[0][0], points[1][0])
            top = min(points[0][1], points[1][1])
            bottom = max(points[0][1], points[1][1])
            if right <= left or bottom <= top:
                self.event_queue.put(("error", ("Calibration", "The selected area is not valid. Click top-left and bottom-right of the game area.")))
                return
            self.config_data["calibration"] = {
                "screen_left": left,
                "screen_top": top,
                "screen_right": right,
                "screen_bottom": bottom,
                "device_width": device_width,
                "device_height": device_height,
            }
            self.save_config()
            message = f"Screen area: {right-left}x{bottom-top}\nAndroid size: {device_width}x{device_height}"
            self.log(f"Calibrated screen {right-left}x{bottom-top} -> Android {device_width}x{device_height}")
            self.event_queue.put(("info", ("Calibration Complete", message)))

        threading.Thread(target=worker, daemon=True).start()

    def screen_to_device(self, sx, sy):
        cal = self.config_data["calibration"]
        left, top = cal["screen_left"], cal["screen_top"]
        right, bottom = cal["screen_right"], cal["screen_bottom"]
        dw, dh = cal["device_width"], cal["device_height"]
        if right <= left or bottom <= top or dw <= 0 or dh <= 0:
            raise RuntimeError("Please calibrate before recording clicks.")
        x = round((sx - left) / (right - left) * dw)
        y = round((sy - top) / (bottom - top) * dh)
        return max(0, min(dw - 1, x)), max(0, min(dh - 1, y))

    def screen_point_is_inside_calibration(self, sx, sy):
        cal = self.config_data["calibration"]
        left, top = cal["screen_left"], cal["screen_top"]
        right, bottom = cal["screen_right"], cal["screen_bottom"]
        return left <= sx <= right and top <= sy <= bottom

    def test_tap_center(self):
        cal = self.config_data["calibration"]
        dw = int(cal.get("device_width") or 0)
        dh = int(cal.get("device_height") or 0)
        if dw <= 0 or dh <= 0:
            messagebox.showinfo("Test Tap", "Calibrate first, then test tap.")
            return
        try:
            x = dw // 2
            y = dh // 2
            self.adb.tap(x, y)
            self.status.set(f"Test tapped Android center {x}, {y}")
        except Exception as exc:
            messagebox.showerror("ADB Error", str(exc))

    def start_recording(self):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Record", str(exc))
            return
        self.save_config()
        self.is_recording = True
        self.last_record_time = None
        self.pending_record_press = None
        self.start_record_button.configure(state=tk.DISABLED)
        self.stop_record_button.configure(state=tk.NORMAL)
        self.status.set("Recording: click/hold inside LDPlayer. Use Stop Record when done.")

        def on_click(x, y, button, pressed):
            if not self.is_recording:
                return False
            try:
                now = time.perf_counter()
                if pressed:
                    if not self.screen_point_is_inside_calibration(x, y):
                        return True
                    dx, dy = self.screen_to_device(x, y)
                    self.pending_record_press = {
                        "screen_x": x,
                        "screen_y": y,
                        "x": dx,
                        "y": dy,
                        "started_at": now,
                    }
                    self.status.set(f"Recording press at {dx}, {dy}")
                    return True

                if not self.pending_record_press:
                    return True

                press = self.pending_record_press
                self.pending_record_press = None
                dx = press["x"]
                dy = press["y"]
                press_started_at = press["started_at"]
                hold_ms = round(max(0, now - press_started_at) * 1000)
                if self.last_record_time is not None and self.actions:
                    self.actions[-1].delay = round(max(0, press_started_at - self.last_record_time), 3)
                device_width = int(self.config_data["calibration"].get("device_width") or 0)
                is_right_side = device_width > 0 and dx >= device_width / 2
                hold_threshold_ms = 120
                self.actions.append(
                    TapAction(
                        x=dx,
                        y=dy,
                        delay=self.read_float(self.default_delay, 0.25, 0),
                        radius=0 if is_right_side else self.read_int(self.record_radius, 24, 0),
                        hold_ms=hold_ms if (is_right_side or hold_ms >= hold_threshold_ms) else 0,
                        note="slide" if is_right_side else ("hold" if hold_ms >= hold_threshold_ms else "jump"),
                    )
                )
                self.last_record_time = press_started_at
                self.log(f"Recorded {self.actions[-1].note} #{len(self.actions)} at {dx}, {dy} hold {self.actions[-1].hold_ms}ms")
                self.event_queue.put(("refresh", None))
            except Exception as exc:
                self.log(str(exc))
            return True

        def worker():
            self.record_listener = mouse.Listener(on_click=on_click)
            self.record_listener.start()
            self.record_listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def stop_recording(self):
        self.is_recording = False
        if self.record_listener:
            self.record_listener.stop()
            self.record_listener = None
        self.last_record_time = None
        self.pending_record_press = None
        self.start_record_button.configure(state=tk.NORMAL)
        self.stop_record_button.configure(state=tk.DISABLED)
        self.save_actions()
        self.status.set(f"Stopped recording. Saved {len(self.actions)} action(s).")

    def start_lobby_recording(self):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Lobby Record", str(exc))
            return
        self.save_config()
        self.is_lobby_recording = True
        self.last_lobby_record_time = None
        self.pending_lobby_press = None
        self.stop_lobby_button.configure(state=tk.NORMAL)
        self.status.set("Lobby recording: click/hold lobby buttons, then Stop Lobby Rec.")

        def on_click(x, y, button, pressed):
            if not self.is_lobby_recording:
                return False
            try:
                now = time.perf_counter()
                if pressed:
                    if not self.screen_point_is_inside_calibration(x, y):
                        return True
                    dx, dy = self.screen_to_device(x, y)
                    self.pending_lobby_press = {"x": dx, "y": dy, "started_at": now}
                    self.status.set(f"Lobby press at {dx}, {dy}")
                    return True

                if not self.pending_lobby_press:
                    return True
                press = self.pending_lobby_press
                self.pending_lobby_press = None
                hold_ms = round(max(0, now - press["started_at"]) * 1000)
                if self.last_lobby_record_time is not None and self.lobby_actions:
                    self.lobby_actions[-1].delay = round(max(0, press["started_at"] - self.last_lobby_record_time), 3)
                self.lobby_actions.append(
                    TapAction(
                        x=press["x"],
                        y=press["y"],
                        delay=self.read_float(self.default_delay, 0.25, 0),
                        radius=0,
                        hold_ms=hold_ms if hold_ms >= 120 else 0,
                        note="lobby",
                    )
                )
                self.last_lobby_record_time = press["started_at"]
                self.lobby_count.set(f"Lobby actions: {len(self.lobby_actions)}")
                self.log(f"Recorded lobby action #{len(self.lobby_actions)} at {press['x']}, {press['y']} hold {self.lobby_actions[-1].hold_ms}ms")
            except Exception as exc:
                self.log(str(exc))
            return True

        def worker():
            self.lobby_record_listener = mouse.Listener(on_click=on_click)
            self.lobby_record_listener.start()
            self.lobby_record_listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def stop_lobby_recording(self):
        self.is_lobby_recording = False
        if self.lobby_record_listener:
            self.lobby_record_listener.stop()
            self.lobby_record_listener = None
        self.pending_lobby_press = None
        self.last_lobby_record_time = None
        self.stop_lobby_button.configure(state=tk.DISABLED)
        self.save_lobby_actions()
        self.status.set(f"Stopped lobby recording. Saved {len(self.lobby_actions)} lobby action(s).")

    def start_item_recording(self, mode):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Item Record", str(exc))
            return
        if mode not in ("reroll", "start"):
            return
        if self.is_item_recording:
            self.stop_item_recording()
        self.save_config()
        target_actions = self.item_reroll_actions if mode == "reroll" else self.item_start_actions
        self.is_item_recording = True
        self.item_record_mode = mode
        self.last_item_record_time = None
        self.pending_item_press = None
        self.stop_item_button.configure(state=tk.NORMAL)
        self.status.set(f"Item recording {mode}: click/hold buttons, then Stop Item Rec.")

        def on_click(x, y, button, pressed):
            if not self.is_item_recording:
                return False
            try:
                now = time.perf_counter()
                if pressed:
                    if not self.screen_point_is_inside_calibration(x, y):
                        return True
                    dx, dy = self.screen_to_device(x, y)
                    self.pending_item_press = {"x": dx, "y": dy, "started_at": now}
                    self.status.set(f"Item {mode} press at {dx}, {dy}")
                    return True

                if not self.pending_item_press:
                    return True
                press = self.pending_item_press
                self.pending_item_press = None
                hold_ms = round(max(0, now - press["started_at"]) * 1000)
                if self.last_item_record_time is not None and target_actions:
                    target_actions[-1].delay = round(max(0, press["started_at"] - self.last_item_record_time), 3)
                target_actions.append(
                    TapAction(
                        x=press["x"],
                        y=press["y"],
                        delay=self.read_float(self.default_delay, 0.25, 0),
                        radius=0,
                        hold_ms=hold_ms if hold_ms >= 120 else 0,
                        note=f"item_{mode}",
                    )
                )
                self.last_item_record_time = press["started_at"]
                self.item_count.set(f"Reroll: {len(self.item_reroll_actions)}  Start: {len(self.item_start_actions)}")
                self.log(f"Recorded item {mode} action #{len(target_actions)} at {press['x']}, {press['y']} hold {target_actions[-1].hold_ms}ms")
            except Exception as exc:
                self.log(str(exc))
            return True

        def worker():
            self.item_record_listener = mouse.Listener(on_click=on_click)
            self.item_record_listener.start()
            self.item_record_listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def stop_item_recording(self):
        self.is_item_recording = False
        if self.item_record_listener:
            self.item_record_listener.stop()
            self.item_record_listener = None
        self.pending_item_press = None
        self.last_item_record_time = None
        self.item_record_mode = ""
        self.stop_item_button.configure(state=tk.DISABLED)
        self.save_item_actions()
        self.status.set(f"Stopped item recording. {self.item_count.get()}.")

    def record_item_target_button(self):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Item Target Button", str(exc))
            return
        self.status.set("Item Gate: click the button to press after target item is found")

        def on_click(x, y, button, pressed):
            if pressed:
                try:
                    dx, dy = self.screen_to_device(x, y)
                    self.item_target_button_x.set(dx)
                    self.item_target_button_y.set(dy)
                    self.item_target_button_display.set(f"Target Button: {dx}, {dy}")
                    self.save_config()
                    self.log(f"Item target button set to {dx}, {dy}")
                except Exception as exc:
                    self.log(str(exc))
                return False
            return True

        def worker():
            with mouse.Listener(on_click=on_click) as listener:
                listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def record_popup_close_point(self):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Popup", str(exc))
            return
        self.status.set("Popup: click the X/close button inside LDPlayer")

        def on_click(x, y, button, pressed):
            if pressed:
                try:
                    dx, dy = self.screen_to_device(x, y)
                    self.popup_close_x.set(dx)
                    self.popup_close_y.set(dy)
                    self.popup_close_display.set(f"Close: {dx}, {dy}")
                    self.save_config()
                    self.log(f"Popup close point set to {dx}, {dy}")
                except Exception as exc:
                    self.log(str(exc))
                return False
            return True

        def worker():
            with mouse.Listener(on_click=on_click) as listener:
                listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def record_one_click(self, note="recorded", radius=0):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        self.save_config()
        self.status.set(f"Record {note}: click once inside LDPlayer")

        def on_click(x, y, button, pressed):
            if pressed:
                try:
                    dx, dy = self.screen_to_device(x, y)
                    self.actions.append(TapAction(x=dx, y=dy, delay=self.read_float(self.default_delay, 0.25, 0), radius=radius, note=note))
                    self.log(f"Recorded {note} Android {dx}, {dy} radius {radius}")
                    self.event_queue.put(("refresh", None))
                except Exception as exc:
                    self.log(str(exc))
                return False
            return True

        def worker():
            with mouse.Listener(on_click=on_click) as listener:
                listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def refresh_table(self):
        for item in self.table.get_children():
            self.table.delete(item)
        for idx, action in enumerate(self.actions, start=1):
            lag_range = f"{action.lag_min}-{action.lag_max}"
            self.table.insert(
                "",
                tk.END,
                iid=str(idx - 1),
                values=(
                    idx,
                    action.x,
                    action.y,
                    action.radius,
                    action.hold_ms,
                    action.delay,
                    action.miss_pct,
                    action.lag_pct,
                    lag_range,
                    action.note,
                ),
            )

    def selected_index(self):
        selected = self.table.selection()
        if not selected:
            return None
        return int(selected[0])

    def load_quick_editor(self, idx):
        action = self.actions[idx]
        self.quick_x.set(str(action.x))
        self.quick_y.set(str(action.y))
        self.quick_radius.set(str(action.radius))
        self.quick_hold_ms.set(str(action.hold_ms))
        self.quick_delay.set(str(action.delay))
        self.quick_miss_pct.set(str(action.miss_pct))
        self.quick_lag_pct.set(str(action.lag_pct))
        self.quick_lag_min.set(str(action.lag_min))
        self.quick_lag_max.set(str(action.lag_max))
        self.quick_note.set(action.note)

    def clear_quick_editor(self):
        self.quick_x.set("")
        self.quick_y.set("")
        self.quick_radius.set("")
        self.quick_hold_ms.set("")
        self.quick_delay.set("")
        self.quick_miss_pct.set("")
        self.quick_lag_pct.set("")
        self.quick_lag_min.set("")
        self.quick_lag_max.set("")
        self.quick_note.set("")

    def on_table_select(self, event=None):
        idx = self.selected_index()
        if idx is None or idx >= len(self.actions):
            self.clear_quick_editor()
            return
        self.load_quick_editor(idx)

    def apply_quick_edit(self):
        idx = self.selected_index()
        if idx is None or idx >= len(self.actions):
            messagebox.showinfo("Quick Edit", "Select an action row first.")
            return
        action = self.actions[idx]
        try:
            action.x = int(self.quick_x.get())
            action.y = int(self.quick_y.get())
            action.radius = max(0, int(self.quick_radius.get()))
            action.hold_ms = max(0, int(self.quick_hold_ms.get()))
            action.delay = max(0, float(self.quick_delay.get()))
            action.miss_pct = max(0, min(100, float(self.quick_miss_pct.get() or 0)))
            action.lag_pct = max(0, min(100, float(self.quick_lag_pct.get() or 0)))
            action.lag_min = max(0, float(self.quick_lag_min.get() or 0))
            action.lag_max = max(action.lag_min, float(self.quick_lag_max.get() or 0))
        except ValueError:
            messagebox.showerror("Invalid Value", "X, Y, Radius, Hold, Delay, Miss, and Lag must be numbers.")
            return
        action.note = self.quick_note.get()
        self.refresh_table()
        self.table.selection_set(str(idx))
        self.table.focus(str(idx))
        self.save_actions()
        self.status.set(f"Updated action #{idx + 1}")

    def test_selected_action(self):
        idx = self.selected_index()
        if idx is None or idx >= len(self.actions):
            messagebox.showinfo("Test Selected", "Select an action row first.")
            return
        action = self.actions[idx]
        try:
            if action.hold_ms > 0:
                self.adb.hold(action.x, action.y, action.hold_ms)
                self.status.set(f"Test held action #{idx + 1} at {action.x}, {action.y} for {action.hold_ms}ms")
            else:
                self.adb.tap(action.x, action.y)
                self.status.set(f"Test tapped action #{idx + 1} at {action.x}, {action.y}")
        except Exception as exc:
            messagebox.showerror("ADB Error", str(exc))

    def lock_selected_action(self):
        idx = self.selected_index()
        if idx is None or idx >= len(self.actions):
            messagebox.showinfo("Lock Selected", "Select an action row first.")
            return
        self.actions[idx].radius = 0
        self.refresh_table()
        self.table.selection_set(str(idx))
        self.table.focus(str(idx))
        self.load_quick_editor(idx)
        self.save_actions()
        self.status.set(f"Locked action #{idx + 1}: radius 0")

    def use_global_radius_selected(self):
        idx = self.selected_index()
        if idx is None or idx >= len(self.actions):
            messagebox.showinfo("Use Global Radius", "Select an action row first.")
            return
        self.actions[idx].radius = self.read_int(self.record_radius, 24, 0)
        self.refresh_table()
        self.table.selection_set(str(idx))
        self.table.focus(str(idx))
        self.load_quick_editor(idx)
        self.save_actions()
        self.status.set(f"Action #{idx + 1} radius set to {self.actions[idx].radius}")

    def select_action_number(self):
        try:
            action_number = int(self.goto_index.get())
        except ValueError:
            messagebox.showinfo("Go #", "Enter an action number, for example 78.")
            return
        idx = action_number - 1
        if idx < 0 or idx >= len(self.actions):
            messagebox.showinfo("Go #", f"Action #{action_number} does not exist.")
            return
        row_id = str(idx)
        self.table.selection_set(row_id)
        self.table.focus(row_id)
        self.table.see(row_id)
        self.load_quick_editor(idx)
        self.status.set(f"Selected action #{action_number}")

    def fix_right_slides(self):
        device_width = int(self.config_data["calibration"].get("device_width") or 0)
        if device_width <= 0:
            messagebox.showinfo("Fix Right Slides", "Calibrate first so the program knows the Android screen width.")
            return
        hold_ms = self.read_int(self.right_hold_ms, 450, 0)
        fixed = 0
        for action in self.actions:
            if action.x >= device_width / 2:
                action.hold_ms = hold_ms
                action.radius = 0
                if action.note in ("", "recorded", "tap", "jump"):
                    action.note = "slide"
                fixed += 1
        self.refresh_table()
        self.save_actions()
        self.status.set(f"Fixed {fixed} right-side action(s) as slide.")

    def clear_fault_selected(self):
        idx = self.selected_index()
        if idx is None or idx >= len(self.actions):
            messagebox.showinfo("No Fault", "Select an action row first.")
            return
        action = self.actions[idx]
        action.miss_pct = 0
        action.lag_pct = 0
        action.lag_min = 0
        action.lag_max = 0
        self.refresh_table()
        self.table.selection_set(str(idx))
        self.table.focus(str(idx))
        self.load_quick_editor(idx)
        self.save_actions()
        self.status.set(f"Cleared miss/lag for action #{idx + 1}")

    def edit_selected(self, event=None):
        if event is not None:
            row_id = self.table.identify_row(event.y)
            if row_id:
                self.table.selection_set(row_id)
                self.table.focus(row_id)
        idx = self.selected_index()
        if idx is None:
            messagebox.showinfo("Edit Action", "Select an action row first.")
            return
        self.open_action_editor(idx)

    def add_manual_action(self):
        self.actions.append(TapAction(delay=self.read_float(self.default_delay, 0.25, 0), note="manual"))
        self.refresh_table()
        self.table.selection_set(str(len(self.actions) - 1))
        self.table.focus(str(len(self.actions) - 1))
        self.open_action_editor(len(self.actions) - 1)

    def open_action_editor(self, idx):
        action = self.actions[idx]
        win = tk.Toplevel(self)
        win.title("Edit Action")
        win.resizable(False, False)
        win.transient(self)
        win.grab_set()
        x_var = tk.IntVar(value=action.x)
        y_var = tk.IntVar(value=action.y)
        radius_var = tk.IntVar(value=action.radius)
        hold_var = tk.IntVar(value=action.hold_ms)
        delay_var = tk.DoubleVar(value=action.delay)
        miss_var = tk.DoubleVar(value=action.miss_pct)
        lag_pct_var = tk.DoubleVar(value=action.lag_pct)
        lag_min_var = tk.DoubleVar(value=action.lag_min)
        lag_max_var = tk.DoubleVar(value=action.lag_max)
        note_var = tk.StringVar(value=action.note)

        for row, (label, var) in enumerate([
            ("X", x_var),
            ("Y", y_var),
            ("Radius", radius_var),
            ("Hold ms", hold_var),
            ("Delay", delay_var),
            ("Miss %", miss_var),
            ("Lag %", lag_pct_var),
            ("Lag Min", lag_min_var),
            ("Lag Max", lag_max_var),
            ("Note", note_var),
        ]):
            ttk.Label(win, text=label).grid(row=row, column=0, padx=10, pady=8, sticky="w")
            ttk.Entry(win, textvariable=var, width=32).grid(row=row, column=1, padx=10, pady=8)

        def save():
            try:
                action.x = int(x_var.get())
                action.y = int(y_var.get())
                action.radius = max(0, int(radius_var.get()))
                action.hold_ms = max(0, int(hold_var.get()))
                action.delay = float(delay_var.get())
                action.miss_pct = max(0, min(100, float(miss_var.get())))
                action.lag_pct = max(0, min(100, float(lag_pct_var.get())))
                action.lag_min = max(0, float(lag_min_var.get()))
                action.lag_max = max(action.lag_min, float(lag_max_var.get()))
            except (tk.TclError, ValueError):
                messagebox.showerror("Invalid Value", "X, Y, Radius, Hold, Delay, Miss, and Lag must be numbers.")
                return
            action.note = note_var.get()
            self.refresh_table()
            self.table.selection_set(str(idx))
            self.table.focus(str(idx))
            win.destroy()

        ttk.Button(win, text="Save", command=save).grid(row=10, column=0, columnspan=2, pady=10)

    def delete_selected(self):
        idx = self.selected_index()
        if idx is not None:
            del self.actions[idx]
            self.refresh_table()

    def reset_recorded_actions(self):
        if not messagebox.askyesno("Reset Recorded", "Delete all recorded actions?"):
            return
        self.stop_event.set()
        if self.is_recording:
            self.is_recording = False
            if self.record_listener:
                self.record_listener.stop()
                self.record_listener = None
            self.start_record_button.configure(state=tk.NORMAL)
            self.stop_record_button.configure(state=tk.DISABLED)
        self.actions.clear()
        self.refresh_table()
        self.clear_quick_editor()
        save_json(ACTIONS_PATH, [])
        self.save_config()
        self.status.set("Recorded actions reset.")

    def clear_actions(self):
        self.reset_recorded_actions()

    def save_actions(self):
        save_json(ACTIONS_PATH, [asdict(action) for action in self.actions])
        self.save_config()
        self.status.set(f"Saved {len(self.actions)} action(s)")

    def save_lobby_actions(self):
        save_json(LOBBY_ACTIONS_PATH, [asdict(action) for action in self.lobby_actions])
        self.lobby_count.set(f"Lobby actions: {len(self.lobby_actions)}")
        self.save_config()

    def save_item_actions(self):
        save_json(ITEM_REROLL_ACTIONS_PATH, [asdict(action) for action in self.item_reroll_actions])
        save_json(ITEM_START_ACTIONS_PATH, [asdict(action) for action in self.item_start_actions])
        self.item_count.set(f"Reroll: {len(self.item_reroll_actions)}  Start: {len(self.item_start_actions)}")
        self.save_config()

    def clear_lobby_actions(self):
        if not messagebox.askyesno("Clear Lobby", "Delete all lobby actions?"):
            return
        if self.is_lobby_recording:
            self.stop_lobby_recording()
        self.lobby_actions.clear()
        save_json(LOBBY_ACTIONS_PATH, [])
        self.lobby_count.set("Lobby actions: 0")
        self.status.set("Lobby actions cleared.")

    def clear_item_actions(self):
        if not messagebox.askyesno("Clear Item Gate", "Delete reroll and start actions?"):
            return
        if self.is_item_recording:
            self.stop_item_recording()
        self.item_reroll_actions.clear()
        self.item_start_actions.clear()
        save_json(ITEM_REROLL_ACTIONS_PATH, [])
        save_json(ITEM_START_ACTIONS_PATH, [])
        self.item_count.set("Reroll: 0  Start: 0")
        self.status.set("Item gate actions cleared.")

    def run_lobby_actions_now(self):
        if not self.lobby_actions:
            messagebox.showinfo("Lobby", "No lobby actions recorded yet.")
            return
        self.stop_event.clear()
        threading.Thread(target=self.run_lobby_actions, daemon=True).start()

    def run_item_gate_now(self):
        self.stop_event.clear()
        threading.Thread(target=self.run_item_gate, daemon=True).start()

    def reload_actions(self):
        self.actions = self.load_actions()
        self.refresh_table()
        self.status.set(f"Loaded {len(self.actions)} action(s)")

    def read_float(self, var, default, min_value=None, max_value=None):
        try:
            value = float(var.get())
        except (tk.TclError, ValueError):
            value = default
        if min_value is not None:
            value = max(min_value, value)
        if max_value is not None:
            value = min(max_value, value)
        var.set(value)
        return value

    def read_int(self, var, default, min_value=None, max_value=None):
        try:
            value = int(var.get())
        except (tk.TclError, ValueError):
            value = default
        if min_value is not None:
            value = max(min_value, value)
        if max_value is not None:
            value = min(max_value, value)
        var.set(value)
        return value

    def save_config(self):
        self.config_data["adb_path"] = self.adb_path.get()
        self.config_data["device_serial"] = self.device_serial.get()
        self.config_data["window_title"] = self.window_title.get()
        self.config_data["runner"]["default_delay"] = self.read_float(self.default_delay, 0.25, 0)
        self.config_data["runner"]["loop_count"] = self.read_int(self.loop_count, 0, 0)
        self.config_data["runner"]["record_radius"] = self.read_int(self.record_radius, 24, 0)
        self.config_data["runner"]["right_hold_ms"] = self.read_int(self.right_hold_ms, 450, 0)
        self.config_data["runner"]["delay_spike_enabled"] = bool(self.delay_spike_enabled.get())
        self.config_data["runner"]["delay_spike_chance"] = self.read_float(self.delay_spike_chance, 0.05, 0, 1)
        self.config_data["runner"]["delay_spike_min"] = self.read_float(self.delay_spike_min, 0.8, 0)
        self.config_data["runner"]["delay_spike_max"] = self.read_float(self.delay_spike_max, 2.0, 0)
        self.config_data["popup"]["enabled"] = bool(self.popup_enabled.get())
        self.config_data["popup"]["template_path"] = self.popup_template.get()
        self.config_data["popup"]["threshold"] = self.read_float(self.popup_threshold, 0.84, 0, 1)
        self.config_data["popup"]["close_x"] = self.read_int(self.popup_close_x, 0, 0)
        self.config_data["popup"]["close_y"] = self.read_int(self.popup_close_y, 0, 0)
        self.config_data["sync"]["enabled"] = bool(self.sync_enabled.get())
        self.config_data["sync"]["template_path"] = self.sync_template.get()
        self.config_data["sync"]["threshold"] = self.read_float(self.sync_threshold, 0.84, 0, 1)
        self.config_data["sync"]["timeout_seconds"] = self.read_float(self.sync_timeout, 30.0, 0)
        self.config_data["sync"]["start_delay_seconds"] = self.read_float(self.sync_start_delay, 0.0, 0)
        self.config_data["sync"]["start_offset_seconds"] = self.read_float(self.sync_start_offset, 0.0, 0)
        self.config_data["sync"]["poll_interval_seconds"] = self.read_float(self.sync_poll_interval, 0.1, 0.01)
        self.config_data["sync"]["before_each_loop"] = bool(self.sync_before_each_loop.get())
        self.config_data["lobby"]["enabled"] = bool(self.lobby_enabled.get())
        self.config_data["lobby"]["template_path"] = self.lobby_template.get()
        self.config_data["lobby"]["threshold"] = self.read_float(self.lobby_threshold, 0.84, 0, 1)
        self.config_data["lobby"]["run_before_each_loop"] = bool(self.lobby_each_loop.get())
        self.config_data["item_gate"]["enabled"] = bool(self.item_enabled.get())
        self.config_data["item_gate"]["template_path"] = self.item_template.get()
        self.config_data["item_gate"]["threshold"] = self.read_float(self.item_threshold, 0.84, 0, 1)
        self.config_data["item_gate"]["target_button_x"] = self.read_int(self.item_target_button_x, 0, 0)
        self.config_data["item_gate"]["target_button_y"] = self.read_int(self.item_target_button_y, 0, 0)
        self.config_data["item_gate"]["max_attempts"] = self.read_int(self.item_max_attempts, 20, 0)
        self.config_data["item_gate"]["wait_after_reroll_seconds"] = self.read_float(self.item_wait_after_reroll, 0.8, 0)
        self.item_target_button_display.set(f"Target Button: {self.item_target_button_x.get()}, {self.item_target_button_y.get()}")
        self.popup_close_display.set(f"Close: {self.popup_close_x.get()}, {self.popup_close_y.get()}")
        save_json(CONFIG_PATH, self.config_data)

    def start_runner(self):
        if self.runner_thread and self.runner_thread.is_alive():
            self.status.set("Runner is already active")
            return
        if self.is_recording:
            self.stop_recording()
        if not self.actions:
            messagebox.showinfo("No Actions", "Record or load at least one action first.")
            return
        self.save_actions()
        self.stop_event.clear()
        self.runner_thread = threading.Thread(target=self.run_loop, daemon=True)
        self.runner_thread.start()

    def start_runner_from_selected(self):
        idx = self.selected_index()
        if idx is None or idx >= len(self.actions):
            messagebox.showinfo("Run From Selected", "Select an action row first.")
            return
        if self.runner_thread and self.runner_thread.is_alive():
            self.status.set("Runner is already active")
            return
        if self.is_recording:
            self.stop_recording()
        self.save_actions()
        self.stop_event.clear()
        self.runner_thread = threading.Thread(target=self.run_loop, args=(idx,), daemon=True)
        self.runner_thread.start()

    def stop_runner(self):
        self.stop_event.set()
        self.status.set("Stopping...")

    def resolve_action_point(self, action):
        radius = max(0, int(action.radius))
        if radius == 0:
            return action.x, action.y
        angle = random.uniform(0, 2 * 3.141592653589793)
        distance = radius * (random.random() ** 0.5)
        cal = self.config_data["calibration"]
        dw = int(cal.get("device_width") or 0)
        dh = int(cal.get("device_height") or 0)
        x = round(action.x + distance * math.cos(angle))
        y = round(action.y + distance * math.sin(angle))
        if dw > 0:
            x = max(0, min(dw - 1, x))
        if dh > 0:
            y = max(0, min(dh - 1, y))
        return x, y

    def sleep_interruptible(self, seconds):
        end_at = time.perf_counter() + max(0, seconds)
        while not self.stop_event.is_set():
            remaining = end_at - time.perf_counter()
            if remaining <= 0:
                return
            time.sleep(min(0.05, remaining))

    def should_miss_action(self, action):
        miss_pct = max(0, min(100, float(action.miss_pct)))
        return miss_pct > 0 and random.uniform(0, 100) < miss_pct

    def resolve_action_lag(self, action):
        lag_pct = max(0, min(100, float(action.lag_pct)))
        if lag_pct > 0 and random.uniform(0, 100) < lag_pct:
            lag_min = max(0, float(action.lag_min))
            lag_max = max(lag_min, float(action.lag_max))
            if lag_min == 0 and lag_max == 0:
                lag_min = self.read_float(self.delay_spike_min, 0.8, 0)
                lag_max = max(lag_min, self.read_float(self.delay_spike_max, 2.0, 0))
            return random.uniform(lag_min, lag_max), "event"
        if self.delay_spike_enabled.get():
            chance = self.read_float(self.delay_spike_chance, 0.05, 0, 1)
            if random.random() < chance:
                spike_min = self.read_float(self.delay_spike_min, 0.8, 0)
                spike_max = max(spike_min, self.read_float(self.delay_spike_max, 2.0, 0))
                return random.uniform(spike_min, spike_max), "global"
        return 0, ""

    def execute_basic_action(self, action):
        tap_x, tap_y = self.resolve_action_point(action)
        if action.hold_ms > 0:
            self.adb.hold(tap_x, tap_y, action.hold_ms)
        else:
            self.adb.tap(tap_x, tap_y)
        return tap_x, tap_y

    def run_action_sequence(self, actions, label):
        for action in list(actions):
            if self.stop_event.is_set():
                break
            if self.popup_enabled.get():
                self.close_popup_if_found()
            try:
                x, y = self.execute_basic_action(action)
                self.log(f"{label} {action.note or 'action'} at {x}, {y}")
            except Exception as exc:
                self.log(f"{label} error: {exc}")
                break
            self.sleep_interruptible(max(0, float(action.delay)))

    def is_lobby_visible(self):
        if not self.lobby_enabled.get():
            return False
        template = self.lobby_template.get().strip()
        if not template:
            return False
        return self.locate_template(template, self.read_float(self.lobby_threshold, 0.84, 0, 1)) is not None

    def run_lobby_actions(self):
        if not self.lobby_actions:
            self.log("Lobby detected but no lobby actions recorded")
            return
        self.log(f"Running {len(self.lobby_actions)} lobby action(s)")
        self.run_action_sequence(self.lobby_actions, "Lobby")

    def run_lobby_if_visible(self):
        if not self.is_lobby_visible():
            return False
        self.log("Lobby image found")
        self.run_lobby_actions()
        return True

    def is_target_item_visible(self):
        if not self.item_enabled.get():
            return False
        template = self.item_template.get().strip()
        if not template:
            return False
        return self.locate_template(template, self.read_float(self.item_threshold, 0.84, 0, 1)) is not None

    def press_item_target_button_if_set(self):
        x = self.read_int(self.item_target_button_x, 0, 0)
        y = self.read_int(self.item_target_button_y, 0, 0)
        if x <= 0 and y <= 0:
            return False
        self.adb.tap(x, y)
        self.log(f"Pressed target button at {x}, {y}")
        return True

    def run_item_gate(self):
        if not self.item_enabled.get():
            return True
        if not self.item_template.get().strip():
            self.log("Item gate skipped: no target image")
            return True
        max_attempts = self.read_int(self.item_max_attempts, 20, 0)
        wait_after = self.read_float(self.item_wait_after_reroll, 0.8, 0)
        attempt = 0
        while not self.stop_event.is_set():
            if self.is_target_item_visible():
                self.log("Target item found")
                self.press_item_target_button_if_set()
                if self.item_start_actions:
                    self.run_action_sequence(self.item_start_actions, "Start")
                else:
                    self.log("No start actions recorded; continuing")
                return True
            if max_attempts > 0 and attempt >= max_attempts:
                self.log("Target item not found; max attempts reached")
                return False
            if not self.item_reroll_actions:
                self.log("Target item not found and no reroll actions recorded")
                return False
            attempt += 1
            self.log(f"Target item not found; reroll attempt {attempt}")
            self.run_action_sequence(self.item_reroll_actions, "Reroll")
            self.sleep_interruptible(wait_after)
        return False

    def run_loop(self, start_index=0):
        loop_count = self.read_int(self.loop_count, 0, 0)
        current_loop = 0
        planned_at = time.perf_counter()
        try:
            while not self.stop_event.is_set():
                current_loop += 1
                self.log(f"Running loop {current_loop}")
                if self.lobby_enabled.get() and (current_loop == 1 or self.lobby_each_loop.get()):
                    ran_lobby = self.run_lobby_if_visible()
                    if ran_lobby:
                        planned_at = time.perf_counter()
                    if self.stop_event.is_set():
                        break
                if self.item_enabled.get() and (current_loop == 1 or self.lobby_each_loop.get()):
                    item_ready = self.run_item_gate()
                    planned_at = time.perf_counter()
                    if not item_ready:
                        break
                    if self.stop_event.is_set():
                        break
                if self.sync_enabled.get() and (current_loop == 1 or self.sync_before_each_loop.get()):
                    self.wait_for_ready()
                    planned_at = time.perf_counter() - self.read_float(self.sync_start_offset, 0.0, 0)
                    if self.stop_event.is_set():
                        break
                actions = list(self.actions)
                if current_loop == 1 and start_index > 0:
                    actions = actions[start_index:]
                for action in actions:
                    if self.stop_event.is_set():
                        break
                    self.sleep_interruptible(planned_at - time.perf_counter())
                    if self.stop_event.is_set():
                        break
                    lag_seconds, lag_source = self.resolve_action_lag(action)
                    if lag_seconds > 0:
                        self.log(f"Lag {lag_source} on {action.note or 'action'}: {lag_seconds:.2f}s")
                        self.sleep_interruptible(lag_seconds)
                    missed = self.should_miss_action(action)
                    if self.popup_enabled.get():
                        self.close_popup_if_found()
                    if missed:
                        self.log(f"Missed {action.note or 'action'} by rule ({action.miss_pct}%)")
                    else:
                        tap_x, tap_y = self.resolve_action_point(action)
                        if action.hold_ms > 0:
                            self.adb.hold(tap_x, tap_y, action.hold_ms)
                        else:
                            self.adb.tap(tap_x, tap_y)
                        if action.hold_ms > 0:
                            self.log(f"{action.note or 'hold'} hold {tap_x}, {tap_y} for {action.hold_ms}ms")
                        elif action.radius > 0:
                            self.log(f"{action.note or 'tap'} tap {tap_x}, {tap_y} within radius {action.radius}")
                    planned_at += max(0, float(action.delay))
                if loop_count > 0 and current_loop >= loop_count:
                    break
            self.log("Stopped" if self.stop_event.is_set() else "Completed")
        except Exception as exc:
            self.log(f"Error: {exc}")

    def on_close(self):
        self.stop_event.set()
        self.is_recording = False
        self.is_lobby_recording = False
        self.is_item_recording = False
        if self.record_listener:
            self.record_listener.stop()
        if self.lobby_record_listener:
            self.lobby_record_listener.stop()
        if self.item_record_listener:
            self.item_record_listener.stop()
        self.save_config()
        self.destroy()

    def resolve_template_path(self, template_path):
        path = Path(template_path)
        if not path.is_absolute():
            path = APP_DIR / path
        return path

    def locate_template(self, template_path, threshold):
        if cv2 is None or np is None or Image is None:
            self.log("Image match skipped: install opencv-python and Pillow")
            return None
        path = self.resolve_template_path(template_path)
        if not path.exists():
            return None

        screenshot = self.adb.screencap_png()
        with Image.open(io.BytesIO(screenshot)) as img:
            screen = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)
        template = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if template is None:
            return None
        result = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)
        if max_val < threshold:
            return None
        h, w = template.shape[:2]
        return max_val, max_loc[0] + w // 2, max_loc[1] + h // 2

    def wait_for_ready(self):
        if not self.sync_enabled.get():
            return True
        template = self.sync_template.get().strip()
        if not template:
            self.log("Ready sync skipped: no ready image")
            return True
        timeout = self.read_float(self.sync_timeout, 30.0, 0)
        threshold = self.read_float(self.sync_threshold, 0.84, 0, 1)
        poll_interval = self.read_float(self.sync_poll_interval, 0.1, 0.01)
        deadline = time.perf_counter() + timeout
        self.log("Waiting for ready image...")
        while not self.stop_event.is_set():
            if self.popup_enabled.get():
                self.close_popup_if_found()
            match = self.locate_template(template, threshold)
            if match:
                score, x, y = match
                self.log(f"Ready image found at {x}, {y} match {score:.2f}")
                start_delay = self.read_float(self.sync_start_delay, 0.0, 0)
                if start_delay > 0:
                    self.log(f"Ready start delay {start_delay:.2f}s")
                    self.sleep_interruptible(start_delay)
                return True
            if timeout > 0 and time.perf_counter() >= deadline:
                self.log("Ready sync timeout; continuing")
                return False
            time.sleep(poll_interval)
        return False

    def close_popup_if_found(self):
        match = self.locate_template(self.popup_template.get(), self.read_float(self.popup_threshold, 0.84, 0, 1))
        if not match:
            return False
        max_val, match_x, match_y = match
        close_x = self.read_int(self.popup_close_x, 0, 0)
        close_y = self.read_int(self.popup_close_y, 0, 0)
        if close_x > 0 or close_y > 0:
            cx, cy = close_x, close_y
        else:
            cx, cy = match_x, match_y
        self.adb.tap(cx, cy)
        self.log(f"Closed popup at {cx}, {cy} confidence {max_val:.2f}")
        time.sleep(float(self.config_data["popup"]["cooldown_seconds"]))
        return True


if __name__ == "__main__":
    app = AutomationStudio()
    app.mainloop()
