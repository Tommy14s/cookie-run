import io
import itertools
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
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # pragma: no cover
    Image = None
    ImageDraw = None
    ImageTk = None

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
GAME_ACTIONS_PATH = APP_DIR / "game_actions.json"
FINISH_ACTIONS_PATH = APP_DIR / "finish_actions.json"
MYSTERY_BOX_ACTIONS_PATH = APP_DIR / "mystery_box_actions.json"
POPUP_RULES_PATH = APP_DIR / "popup_rules.json"
AUTOMATION_SETS_PATH = APP_DIR / "automation_sets.json"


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
        "check_before_each_action": False,
        "post_run_enabled": True,
        "post_run_wait_seconds": 0.6,
        "post_run_max_passes": 5,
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
        "target_button_radius": 0,
        "max_attempts": 20,
        "wait_after_reroll_seconds": 0.8,
    },
    "game_flow": {
        "enabled": False,
        "radius": 0,
        "test_error_pct": 0.0,
        "ready_enabled": False,
        "ready_template_path": "game_ready.png",
        "ready_threshold": 0.84,
        "ready_timeout_seconds": 30.0,
        "ready_poll_interval_seconds": 0.03,
        "start_delay_seconds": 0.0,
        "extra_delay_seconds": 0.0,
        "timeline_enabled": False,
        "input_offset_ms": 0,
        "late_skip_ms": 0,
    },
    "live_overlay": {
        "enabled": False,
        "tap_show_ms": 320,
    },
    "finish": {
        "enabled": False,
        "template_path": "finish.png",
        "threshold": 0.84,
        "button_x": 0,
        "button_y": 0,
        "button_radius": 0,
    },
    "mystery_box": {
        "enabled": False,
        "template_path": "mystery_box.png",
        "threshold": 0.84,
        "button_x": 0,
        "button_y": 0,
        "button_radius": 0,
    },
    "odd_cards": {
        "enabled": False,
        "trigger_template_path": "odd_cards.png",
        "threshold": 0.84,
        "max_attempts": 10,
        "cols": 3,
        "rows": 2,
        "area_x1": 0,
        "area_y1": 0,
        "area_x2": 0,
        "area_y2": 0,
        "click_gap_seconds": 0.6,
        "tap_hold_ms": 120,
        "change_threshold": 0.08,
        "fallback_score": 0.35,
        "round_wait_seconds": 0.8,
    },
    "process_names": {
        "lobby": "Lobby",
        "item": "Item",
        "game": "Game",
        "finish": "Finish",
        "mystery_box": "Mystery Box",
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
    "cycle": {
        "poll_seconds": 1.0,
        "game_timeout_seconds": 600.0,
        "target_timeout_seconds": 120.0,
        "target_confirm_count": 2,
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
    at: float = None


@dataclass
class PopupRule:
    template_path: str = ""
    threshold: float = 0.84
    close_x: int = 0
    close_y: int = 0
    enabled: bool = True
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
    def __init__(self, adb_path_getter, serial_getter, log, input_observer=None):
        self.adb_path_getter = adb_path_getter
        self.serial_getter = serial_getter
        self.log = log
        self.input_observer = input_observer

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

    def emit_input(self, kind, x, y, hold_ms=0):
        if self.input_observer is not None:
            self.input_observer(kind, int(x), int(y), int(hold_ms))

    def tap(self, x, y):
        self.emit_input("tap", x, y, 0)
        self.run("shell", "input", "tap", str(int(x)), str(int(y)), timeout=8)

    def hold(self, x, y, hold_ms):
        self.emit_input("hold", x, y, hold_ms)
        end_y = int(y) + 1
        self.run(
            "shell",
            "input",
            "touchscreen",
            "swipe",
            str(int(x)),
            str(int(y)),
            str(int(x)),
            str(end_y),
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
        self.geometry("1120x820")
        self.minsize(1000, 720)

        self.config_data = load_json(CONFIG_PATH, DEFAULT_CONFIG)
        self.actions = self.load_actions()
        self.lobby_actions = self.load_lobby_actions()
        self.item_reroll_actions = self.load_item_reroll_actions()
        self.item_start_actions = self.load_item_start_actions()
        self.game_actions = self.load_game_actions()
        self.finish_actions = self.load_finish_actions()
        self.mystery_box_actions = self.load_mystery_box_actions()
        self.popup_rules = self.load_popup_rules()
        self.automation_sets = self.load_automation_sets()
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
        self.cycle_poll_seconds = tk.DoubleVar(value=self.config_data["cycle"]["poll_seconds"])
        self.cycle_game_timeout = tk.DoubleVar(value=self.config_data["cycle"]["game_timeout_seconds"])
        self.cycle_target_timeout = tk.DoubleVar(value=self.config_data["cycle"]["target_timeout_seconds"])
        self.cycle_target_confirm_count = tk.IntVar(value=self.config_data["cycle"]["target_confirm_count"])
        self.popup_enabled = tk.BooleanVar(value=self.config_data["popup"]["enabled"])
        self.popup_template = tk.StringVar(value=self.config_data["popup"]["template_path"])
        self.popup_threshold = tk.DoubleVar(value=self.config_data["popup"]["threshold"])
        self.popup_close_x = tk.IntVar(value=self.config_data["popup"]["close_x"])
        self.popup_close_y = tk.IntVar(value=self.config_data["popup"]["close_y"])
        self.popup_before_each_action = tk.BooleanVar(value=self.config_data["popup"]["check_before_each_action"])
        self.popup_post_run_enabled = tk.BooleanVar(value=self.config_data["popup"]["post_run_enabled"])
        self.popup_post_run_wait = tk.DoubleVar(value=self.config_data["popup"]["post_run_wait_seconds"])
        self.popup_post_run_passes = tk.IntVar(value=self.config_data["popup"]["post_run_max_passes"])
        self.popup_close_display = tk.StringVar(value=f"Close: {self.popup_close_x.get()}, {self.popup_close_y.get()}")
        self.popup_rule_choice = tk.StringVar(value="")
        self.popup_rule_count = tk.StringVar(value=f"Rules: {len(self.popup_rules)}")
        self.sync_enabled = tk.BooleanVar(value=self.config_data["sync"]["enabled"])
        self.sync_template = tk.StringVar(value=self.config_data["sync"]["template_path"])
        self.sync_threshold = tk.DoubleVar(value=self.config_data["sync"]["threshold"])
        self.sync_timeout = tk.DoubleVar(value=self.config_data["sync"]["timeout_seconds"])
        self.sync_start_delay = tk.DoubleVar(value=self.config_data["sync"]["start_delay_seconds"])
        self.sync_start_offset = tk.DoubleVar(value=self.config_data["sync"]["start_offset_seconds"])
        self.sync_poll_interval = tk.DoubleVar(value=self.config_data["sync"]["poll_interval_seconds"])
        self.sync_before_each_loop = tk.BooleanVar(value=self.config_data["sync"]["before_each_loop"])
        self.lobby_enabled = tk.BooleanVar(value=self.config_data["lobby"]["enabled"])
        self.lobby_process_name = tk.StringVar(value=self.config_data["process_names"]["lobby"])
        self.lobby_template = tk.StringVar(value=self.config_data["lobby"]["template_path"])
        self.lobby_threshold = tk.DoubleVar(value=self.config_data["lobby"]["threshold"])
        self.lobby_each_loop = tk.BooleanVar(value=self.config_data["lobby"]["run_before_each_loop"])
        self.lobby_count = tk.StringVar(value=f"Lobby actions: {len(self.lobby_actions)}")
        self.item_enabled = tk.BooleanVar(value=self.config_data["item_gate"]["enabled"])
        self.item_process_name = tk.StringVar(value=self.config_data["process_names"]["item"])
        self.item_template = tk.StringVar(value=self.config_data["item_gate"]["template_path"])
        self.item_threshold = tk.DoubleVar(value=self.config_data["item_gate"]["threshold"])
        self.item_target_button_x = tk.IntVar(value=self.config_data["item_gate"]["target_button_x"])
        self.item_target_button_y = tk.IntVar(value=self.config_data["item_gate"]["target_button_y"])
        self.item_target_button_radius = tk.IntVar(value=self.config_data["item_gate"]["target_button_radius"])
        self.item_max_attempts = tk.IntVar(value=self.config_data["item_gate"]["max_attempts"])
        self.item_wait_after_reroll = tk.DoubleVar(value=self.config_data["item_gate"]["wait_after_reroll_seconds"])
        self.item_count = tk.StringVar(value=f"Item actions: {len(self.item_start_actions)}")
        self.item_target_button_display = tk.StringVar(value=f"Target Button: {self.item_target_button_x.get()}, {self.item_target_button_y.get()} r{self.item_target_button_radius.get()}")
        self.game_flow_enabled = tk.BooleanVar(value=self.config_data["game_flow"]["enabled"])
        self.game_process_name = tk.StringVar(value=self.config_data["process_names"]["game"])
        self.game_radius = tk.IntVar(value=self.config_data["game_flow"]["radius"])
        self.game_test_error_pct = tk.DoubleVar(value=self.config_data["game_flow"]["test_error_pct"])
        self.game_ready_enabled = tk.BooleanVar(value=self.config_data["game_flow"].get("ready_enabled", False))
        self.game_ready_template = tk.StringVar(value=self.config_data["game_flow"].get("ready_template_path", "game_ready.png"))
        self.game_ready_threshold = tk.DoubleVar(value=self.config_data["game_flow"].get("ready_threshold", 0.84))
        self.game_ready_timeout = tk.DoubleVar(value=self.config_data["game_flow"].get("ready_timeout_seconds", 30.0))
        self.game_ready_poll = tk.DoubleVar(value=self.config_data["game_flow"].get("ready_poll_interval_seconds", 0.03))
        self.game_start_delay = tk.DoubleVar(value=self.config_data["game_flow"].get("start_delay_seconds", 0.0))
        self.game_extra_delay = tk.DoubleVar(value=self.config_data["game_flow"].get("extra_delay_seconds", 0.0))
        self.game_timeline_enabled = tk.BooleanVar(value=self.config_data["game_flow"].get("timeline_enabled", True))
        self.game_input_offset_ms = tk.IntVar(value=self.config_data["game_flow"].get("input_offset_ms", 0))
        self.game_late_skip_ms = tk.IntVar(value=self.config_data["game_flow"].get("late_skip_ms", 0))
        self.live_overlay_enabled = tk.BooleanVar(value=self.config_data["live_overlay"].get("enabled", False))
        self.live_overlay_tap_ms = tk.IntVar(value=self.config_data["live_overlay"].get("tap_show_ms", 320))
        self.game_count = tk.StringVar(value=f"Game actions: {len(self.game_actions)}")
        self.finish_enabled = tk.BooleanVar(value=self.config_data["finish"]["enabled"])
        self.finish_process_name = tk.StringVar(value=self.config_data["process_names"]["finish"])
        self.finish_template = tk.StringVar(value=self.config_data["finish"]["template_path"])
        self.finish_threshold = tk.DoubleVar(value=self.config_data["finish"]["threshold"])
        self.finish_button_x = tk.IntVar(value=self.config_data["finish"]["button_x"])
        self.finish_button_y = tk.IntVar(value=self.config_data["finish"]["button_y"])
        self.finish_button_radius = tk.IntVar(value=self.config_data["finish"]["button_radius"])
        self.finish_count = tk.StringVar(value=f"Finish actions: {len(self.finish_actions)}")
        self.mystery_box_enabled = tk.BooleanVar(value=self.config_data["mystery_box"]["enabled"])
        self.mystery_box_process_name = tk.StringVar(value=self.config_data["process_names"]["mystery_box"])
        self.mystery_box_template = tk.StringVar(value=self.config_data["mystery_box"]["template_path"])
        self.mystery_box_threshold = tk.DoubleVar(value=self.config_data["mystery_box"]["threshold"])
        self.mystery_box_button_x = tk.IntVar(value=self.config_data["mystery_box"]["button_x"])
        self.mystery_box_button_y = tk.IntVar(value=self.config_data["mystery_box"]["button_y"])
        self.mystery_box_button_radius = tk.IntVar(value=self.config_data["mystery_box"]["button_radius"])
        self.mystery_box_count = tk.StringVar(value=f"Mystery actions: {len(self.mystery_box_actions)}")
        self.odd_cards_enabled = tk.BooleanVar(value=self.config_data["odd_cards"]["enabled"])
        self.odd_cards_trigger_template = tk.StringVar(value=self.config_data["odd_cards"]["trigger_template_path"])
        self.odd_cards_threshold = tk.DoubleVar(value=self.config_data["odd_cards"]["threshold"])
        self.odd_cards_rounds = tk.IntVar(value=self.config_data["odd_cards"].get("max_attempts", self.config_data["odd_cards"].get("rounds", 10)))
        self.odd_cards_click_gap = tk.DoubleVar(value=self.config_data["odd_cards"].get("click_gap_seconds", 0.6))
        self.odd_cards_tap_hold_ms = tk.IntVar(value=self.config_data["odd_cards"].get("tap_hold_ms", 120))
        self.odd_cards_area_x1 = tk.IntVar(value=self.config_data["odd_cards"]["area_x1"])
        self.odd_cards_area_y1 = tk.IntVar(value=self.config_data["odd_cards"]["area_y1"])
        self.odd_cards_area_x2 = tk.IntVar(value=self.config_data["odd_cards"]["area_x2"])
        self.odd_cards_area_y2 = tk.IntVar(value=self.config_data["odd_cards"]["area_y2"])
        self.odd_cards_area_display = tk.StringVar(
            value=f"Area: {self.odd_cards_area_x1.get()}, {self.odd_cards_area_y1.get()} -> {self.odd_cards_area_x2.get()}, {self.odd_cards_area_y2.get()}"
        )
        self.set_name = tk.StringVar(value="")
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
        self.stop_lobby_button = None
        self.stop_item_button = None
        self.stop_finish_button = None
        self.stop_mystery_box_button = None
        self.start_record_button = None
        self.stop_record_button = None
        self.table = None
        self.is_process_recording = False
        self.process_record_listener = None
        self.process_actions = None
        self.process_save_callback = None
        self.process_count_callback = None
        self.process_stop_button = None
        self.process_record_label = ""
        self.pending_process_press = None
        self.process_record_started_at = None
        self.last_process_record_time = None
        self.last_process_release_time = None
        self.live_overlay_window = None
        self.live_overlay_canvas = None
        self.live_overlay_geometry = None
        self.live_overlay_hide_after = None
        self.live_overlay_next_label = ""

        self.adb = AdbClient(
            lambda: self.adb_path.get().strip() or "adb",
            lambda: self.device_serial.get(),
            self.log,
            self.observe_adb_input,
        )

        self.create_widgets()
        self.refresh_table()
        self.after(100, self.drain_events)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def actions_from_items(self, raw):
        actions = []
        for item in raw or []:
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
                    "at",
                )
                if field in item
            }
            actions.append(TapAction(**allowed))
        return actions

    def popup_rules_from_items(self, raw):
        rules = []
        for item in raw or []:
            allowed = {
                field: item.get(field)
                for field in (
                    "template_path",
                    "threshold",
                    "close_x",
                    "close_y",
                    "enabled",
                    "note",
                )
                if field in item
            }
            rules.append(PopupRule(**allowed))
        return rules

    def load_action_file(self, path):
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return self.actions_from_items(raw)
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

    def load_game_actions(self):
        return self.load_action_file(GAME_ACTIONS_PATH)

    def load_finish_actions(self):
        return self.load_action_file(FINISH_ACTIONS_PATH)

    def load_mystery_box_actions(self):
        return self.load_action_file(MYSTERY_BOX_ACTIONS_PATH)

    def load_automation_sets(self):
        if not AUTOMATION_SETS_PATH.exists():
            return {}
        try:
            raw = json.loads(AUTOMATION_SETS_PATH.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except json.JSONDecodeError:
            return {}

    def load_popup_rules(self):
        if not POPUP_RULES_PATH.exists():
            return []
        try:
            raw = json.loads(POPUP_RULES_PATH.read_text(encoding="utf-8"))
            return self.popup_rules_from_items(raw)
        except (json.JSONDecodeError, TypeError):
            return []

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

        profiles = ttk.LabelFrame(root, text="2. Profiles")
        profiles.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(profiles, text="Profile").grid(row=0, column=0, padx=8, pady=8)
        self.set_combo = ttk.Combobox(profiles, textvariable=self.set_name, values=sorted(self.automation_sets.keys()), state="normal", width=32)
        self.set_combo.grid(row=0, column=1, columnspan=2, sticky="ew", padx=6, pady=8)
        ttk.Button(profiles, text="Save Profile", command=self.save_current_set).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(profiles, text="Load Profile", command=self.load_selected_set).grid(row=0, column=4, padx=6, pady=8)
        ttk.Button(profiles, text="Delete Profile", command=self.delete_selected_set).grid(row=0, column=5, padx=6, pady=8)
        profiles.columnconfigure(1, weight=1)

        run = ttk.LabelFrame(root, text="3. Lobby Cycle")
        run.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(run, text="Loops").grid(row=0, column=0, padx=8, pady=8)
        ttk.Entry(run, textvariable=self.loop_count, width=8).grid(row=0, column=1, padx=6, pady=8)
        ttk.Button(run, text="Run Lobby Cycle", command=self.start_lobby_cycle).grid(row=0, column=2, padx=(18, 6), pady=8)
        ttk.Button(run, text="Stop", command=self.stop_runner).grid(row=0, column=3, padx=6, pady=8)
        ttk.Label(run, text="Poll").grid(row=0, column=4, padx=(18, 4), pady=8)
        ttk.Entry(run, textvariable=self.cycle_poll_seconds, width=8).grid(row=0, column=5, padx=4, pady=8)
        ttk.Label(run, text="Target Timeout").grid(row=0, column=6, padx=(18, 4), pady=8)
        ttk.Entry(run, textvariable=self.cycle_target_timeout, width=8).grid(row=0, column=7, padx=4, pady=8)
        ttk.Label(run, text="Flow Timeout").grid(row=0, column=8, padx=(18, 4), pady=8)
        ttk.Entry(run, textvariable=self.cycle_game_timeout, width=8).grid(row=0, column=9, padx=4, pady=8)
        ttk.Label(run, text="Target Hits").grid(row=0, column=10, padx=(18, 4), pady=8)
        ttk.Entry(run, textvariable=self.cycle_target_confirm_count, width=6).grid(row=0, column=11, padx=4, pady=8)
        lobby = ttk.LabelFrame(root, text="4. Lobby")
        lobby.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(lobby, text="Enable", variable=self.lobby_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(lobby, text="Lobby Image").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(lobby, textvariable=self.lobby_template).grid(row=0, column=2, sticky="ew", padx=8, pady=8)
        ttk.Button(lobby, text="Browse", command=self.browse_lobby_template).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(lobby, text="Test Lobby", command=self.test_lobby_template).grid(row=0, column=4, padx=6, pady=8)
        ttk.Button(lobby, text="Start Lobby Rec", command=self.start_lobby_recording).grid(row=0, column=5, padx=6, pady=8)
        self.stop_lobby_button = ttk.Button(lobby, text="Stop Lobby Rec", command=self.stop_lobby_recording, state=tk.DISABLED)
        self.stop_lobby_button.grid(row=0, column=6, padx=6, pady=8)
        ttk.Button(lobby, text="Test Lobby Flow", command=self.run_lobby_actions_now).grid(row=0, column=7, padx=6, pady=8)
        ttk.Button(lobby, text="Clear Lobby", command=self.clear_lobby_actions).grid(row=0, column=8, padx=6, pady=8)
        ttk.Label(lobby, textvariable=self.lobby_count).grid(row=0, column=9, padx=6, pady=8)
        ttk.Label(lobby, text="Match").grid(row=1, column=0, padx=(8, 4), pady=4)
        ttk.Entry(lobby, textvariable=self.lobby_threshold, width=8).grid(row=1, column=1, padx=4, pady=4)
        ttk.Label(lobby, text="Name").grid(row=1, column=2, padx=(8, 4), pady=4)
        ttk.Entry(lobby, textvariable=self.lobby_process_name, width=22).grid(row=1, column=3, columnspan=2, sticky="ew", padx=4, pady=4)
        lobby.columnconfigure(2, weight=1)

        item_gate = ttk.LabelFrame(root, text="5. Item")
        item_gate.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(item_gate, text="Enable", variable=self.item_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(item_gate, text="Target Image").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(item_gate, textvariable=self.item_template).grid(row=0, column=2, sticky="ew", padx=8, pady=8)
        ttk.Button(item_gate, text="Browse", command=self.browse_item_template).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(item_gate, text="Test Target", command=self.test_item_template).grid(row=0, column=4, padx=6, pady=8)
        ttk.Button(item_gate, text="Start Item Rec", command=self.start_item_flow_recording).grid(row=0, column=5, padx=6, pady=8)
        self.stop_item_button = ttk.Button(item_gate, text="Stop Item Rec", command=self.stop_process_recording, state=tk.DISABLED)
        self.stop_item_button.grid(row=0, column=6, padx=6, pady=8)
        ttk.Button(item_gate, text="Test Item Wait", command=self.run_item_gate_now).grid(row=0, column=7, padx=6, pady=8)
        ttk.Button(item_gate, text="Clear Item", command=self.clear_item_actions).grid(row=0, column=8, padx=6, pady=8)
        ttk.Label(item_gate, textvariable=self.item_count).grid(row=0, column=9, padx=6, pady=8)
        ttk.Label(item_gate, text="Match").grid(row=1, column=0, padx=(8, 4), pady=4)
        ttk.Entry(item_gate, textvariable=self.item_threshold, width=8).grid(row=1, column=1, padx=4, pady=4)
        ttk.Label(item_gate, text="Name").grid(row=1, column=2, padx=(8, 4), pady=4)
        ttk.Entry(item_gate, textvariable=self.item_process_name, width=22).grid(row=1, column=3, columnspan=2, sticky="ew", padx=4, pady=4)
        item_gate.columnconfigure(2, weight=1)

        finish = ttk.LabelFrame(root, text="6. Finish")
        finish.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(finish, text="Enable", variable=self.finish_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(finish, text="Finish Image").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(finish, textvariable=self.finish_template).grid(row=0, column=2, sticky="ew", padx=8, pady=8)
        ttk.Button(finish, text="Browse", command=self.browse_finish_template).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(finish, text="Test Finish", command=self.test_finish_template).grid(row=0, column=4, padx=6, pady=8)
        ttk.Button(finish, text="Start Finish Rec", command=self.start_finish_flow_recording).grid(row=0, column=5, padx=6, pady=8)
        self.stop_finish_button = ttk.Button(finish, text="Stop Finish Rec", command=self.stop_process_recording, state=tk.DISABLED)
        self.stop_finish_button.grid(row=0, column=6, padx=6, pady=8)
        ttk.Label(finish, textvariable=self.finish_count).grid(row=0, column=7, padx=6, pady=8)
        ttk.Button(finish, text="Clear Finish", command=self.clear_finish_actions).grid(row=0, column=8, padx=6, pady=8)
        ttk.Label(finish, text="Match").grid(row=1, column=0, padx=(8, 4), pady=4)
        ttk.Entry(finish, textvariable=self.finish_threshold, width=8).grid(row=1, column=1, padx=4, pady=4)
        ttk.Label(finish, text="Name").grid(row=1, column=2, padx=(8, 4), pady=4)
        ttk.Entry(finish, textvariable=self.finish_process_name, width=22).grid(row=1, column=3, columnspan=2, sticky="ew", padx=4, pady=4)
        finish.columnconfigure(2, weight=1)

        odd_cards = ttk.LabelFrame(root, text="7. Odd Cards")
        odd_cards.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(odd_cards, text="Enable", variable=self.odd_cards_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(odd_cards, text="Trigger Image").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(odd_cards, textvariable=self.odd_cards_trigger_template).grid(row=0, column=2, sticky="ew", padx=8, pady=8)
        ttk.Button(odd_cards, text="Browse", command=self.browse_odd_cards_trigger_template).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(odd_cards, text="Test Trigger", command=self.test_odd_cards_trigger_template).grid(row=0, column=4, padx=6, pady=8)
        ttk.Button(odd_cards, text="Record Area", command=self.record_odd_cards_area).grid(row=0, column=5, padx=6, pady=8)
        ttk.Button(odd_cards, text="Test Pick", command=self.test_odd_cards_pick).grid(row=0, column=6, padx=6, pady=8)
        ttk.Button(odd_cards, text="Tap Pick", command=self.tap_odd_cards_pick_now).grid(row=0, column=7, padx=6, pady=8)
        ttk.Label(odd_cards, text="Match").grid(row=1, column=0, padx=(8, 4), pady=4)
        ttk.Entry(odd_cards, textvariable=self.odd_cards_threshold, width=8).grid(row=1, column=1, padx=4, pady=4)
        ttk.Label(odd_cards, text="Max Tries").grid(row=1, column=2, padx=(8, 4), pady=4)
        ttk.Entry(odd_cards, textvariable=self.odd_cards_rounds, width=8).grid(row=1, column=3, padx=4, pady=4)
        ttk.Label(odd_cards, text="Tap Gap").grid(row=1, column=4, padx=(8, 4), pady=4)
        ttk.Entry(odd_cards, textvariable=self.odd_cards_click_gap, width=8).grid(row=1, column=5, padx=4, pady=4)
        ttk.Label(odd_cards, text="Hold ms").grid(row=1, column=6, padx=(8, 4), pady=4)
        ttk.Entry(odd_cards, textvariable=self.odd_cards_tap_hold_ms, width=8).grid(row=1, column=7, padx=4, pady=4)
        ttk.Label(odd_cards, textvariable=self.odd_cards_area_display).grid(row=2, column=0, columnspan=8, padx=8, pady=(0, 6), sticky="w")
        odd_cards.columnconfigure(2, weight=1)

        mystery_box = ttk.LabelFrame(root, text="8. Mystery Box")
        mystery_box.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(mystery_box, text="Enable", variable=self.mystery_box_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(mystery_box, text="Box Image").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(mystery_box, textvariable=self.mystery_box_template).grid(row=0, column=2, sticky="ew", padx=8, pady=8)
        ttk.Button(mystery_box, text="Browse", command=self.browse_mystery_box_template).grid(row=0, column=3, padx=6, pady=8)
        ttk.Button(mystery_box, text="Test Box", command=self.test_mystery_box_template).grid(row=0, column=4, padx=6, pady=8)
        ttk.Button(mystery_box, text="Start Box Rec", command=self.start_mystery_box_flow_recording).grid(row=0, column=5, padx=6, pady=8)
        self.stop_mystery_box_button = ttk.Button(mystery_box, text="Stop Box Rec", command=self.stop_process_recording, state=tk.DISABLED)
        self.stop_mystery_box_button.grid(row=0, column=6, padx=6, pady=8)
        ttk.Label(mystery_box, textvariable=self.mystery_box_count).grid(row=0, column=7, padx=6, pady=8)
        ttk.Button(mystery_box, text="Clear Box", command=self.clear_mystery_box_actions).grid(row=0, column=8, padx=6, pady=8)
        ttk.Label(mystery_box, text="Match").grid(row=1, column=0, padx=(8, 4), pady=4)
        ttk.Entry(mystery_box, textvariable=self.mystery_box_threshold, width=8).grid(row=1, column=1, padx=4, pady=4)
        ttk.Label(mystery_box, text="Name").grid(row=1, column=2, padx=(8, 4), pady=4)
        ttk.Entry(mystery_box, textvariable=self.mystery_box_process_name, width=22).grid(row=1, column=3, columnspan=2, sticky="ew", padx=4, pady=4)
        mystery_box.columnconfigure(2, weight=1)

        popup = ttk.LabelFrame(root, text="9. Popup / Confirm")
        popup.pack(fill=tk.X, pady=(10, 0))
        ttk.Checkbutton(popup, text="Enable", variable=self.popup_enabled).grid(row=0, column=0, padx=8, pady=8)
        ttk.Label(popup, text="Default Match").grid(row=0, column=1, padx=8, pady=8)
        ttk.Entry(popup, textvariable=self.popup_threshold, width=8).grid(row=0, column=2, padx=4, pady=8)
        ttk.Label(popup, text="Passes").grid(row=0, column=3, padx=(18, 4), pady=8)
        ttk.Entry(popup, textvariable=self.popup_post_run_passes, width=8).grid(row=0, column=4, padx=4, pady=8)
        ttk.Button(popup, text="Add Close Images", command=self.add_popup_rules).grid(row=0, column=5, padx=6, pady=8)
        ttk.Button(popup, text="Test", command=self.test_popup_rules).grid(row=0, column=6, padx=6, pady=8)
        ttk.Button(popup, text="Close Now", command=self.close_popup_rules_now).grid(row=0, column=7, padx=6, pady=8)
        self.popup_rule_combo = ttk.Combobox(popup, textvariable=self.popup_rule_choice, values=[], state="readonly", width=28)
        self.popup_rule_combo.grid(row=1, column=0, columnspan=4, sticky="ew", padx=8, pady=4)
        ttk.Button(popup, text="Record Close", command=self.record_popup_rule_close_point).grid(row=1, column=4, padx=6, pady=4)
        ttk.Button(popup, text="Remove", command=self.remove_popup_rule).grid(row=1, column=5, padx=6, pady=4)
        ttk.Button(popup, text="Clear Rules", command=self.clear_popup_rules).grid(row=1, column=6, padx=6, pady=4)
        ttk.Label(popup, textvariable=self.popup_rule_count).grid(row=1, column=7, padx=6, pady=4)
        popup.columnconfigure(1, weight=1)
        self.refresh_popup_rule_options()

        status_bar = ttk.Frame(root)
        status_bar.pack(fill=tk.X, pady=(10, 0))
        ttk.Label(status_bar, textvariable=self.status).pack(side=tk.LEFT)

    def log(self, message):
        try:
            timestamp = time.strftime("%H:%M:%S")
            with (APP_DIR / "automation_debug.log").open("a", encoding="utf-8") as handle:
                handle.write(f"[{timestamp}] {message}\n")
        except OSError:
            pass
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
            elif kind == "game_preview":
                self.show_game_flow_preview(payload)
            elif kind == "live_overlay":
                self.show_live_overlay_marker(payload)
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

    def popup_rule_label(self, idx, rule):
        name = Path(rule.template_path).name or "popup"
        close = f"{rule.close_x},{rule.close_y}" if rule.close_x > 0 or rule.close_y > 0 else "match"
        return f"{idx + 1}: {name} -> {close}"

    def refresh_popup_rule_options(self, select_idx=None):
        values = [self.popup_rule_label(idx, rule) for idx, rule in enumerate(self.popup_rules)]
        self.popup_rule_count.set(f"Rules: {len(self.popup_rules)}")
        if hasattr(self, "popup_rule_combo"):
            self.popup_rule_combo["values"] = values
        if not values:
            self.popup_rule_choice.set("")
            return
        if select_idx is None:
            current_idx = self.selected_popup_rule_index(allow_default=False)
            select_idx = current_idx if current_idx is not None else len(values) - 1
        select_idx = max(0, min(len(values) - 1, select_idx))
        self.popup_rule_choice.set(values[select_idx])

    def selected_popup_rule_index(self, allow_default=True):
        choice = self.popup_rule_choice.get().strip()
        if choice:
            try:
                idx = int(choice.split(":", 1)[0]) - 1
                if 0 <= idx < len(self.popup_rules):
                    return idx
            except ValueError:
                pass
        if allow_default and self.popup_rules:
            return len(self.popup_rules) - 1
        return None

    def add_popup_rules(self):
        paths = filedialog.askopenfilenames(title="Add popup or close-button templates", filetypes=[("Images", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")])
        if not paths:
            return
        threshold = self.read_float(self.popup_threshold, 0.84, 0, 1)
        for path in paths:
            self.popup_rules.append(PopupRule(template_path=path, threshold=threshold, note=Path(path).stem))
        self.popup_enabled.set(True)
        self.popup_before_each_action.set(False)
        self.popup_post_run_enabled.set(True)
        self.save_popup_rules()
        self.save_config()
        self.refresh_popup_rule_options(len(self.popup_rules) - 1)
        self.status.set(f"Added {len(paths)} popup rule(s).")

    def remove_popup_rule(self):
        idx = self.selected_popup_rule_index()
        if idx is None:
            messagebox.showinfo("Popup Rules", "Add or select a popup rule first.")
            return
        removed = Path(self.popup_rules[idx].template_path).name
        del self.popup_rules[idx]
        self.save_popup_rules()
        self.refresh_popup_rule_options(max(0, idx - 1))
        self.status.set(f"Removed popup rule: {removed}")

    def clear_popup_rules(self):
        if not self.popup_rules:
            self.status.set("No popup rules to clear.")
            return
        if not messagebox.askyesno("Clear Popup Rules", "Delete all popup image rules?"):
            return
        self.popup_rules.clear()
        self.save_popup_rules()
        self.refresh_popup_rule_options()
        self.status.set("Popup rules cleared.")

    def test_popup_rules(self):
        match = self.find_first_popup_rule_match(include_single=False)
        if not match:
            messagebox.showinfo("Popup Rules", "No popup rule matched the current screen.")
            return
        rule, score, x, y = match
        close_x, close_y = self.popup_rule_close_point(rule, x, y)
        messagebox.showinfo(
            "Popup Rules",
            f"Found {Path(rule.template_path).name} at {x}, {y}\nClose point: {close_x}, {close_y}\nMatch: {score:.2f}",
        )

    def close_popup_rules_now(self):
        if self.runner_thread and self.runner_thread.is_alive():
            self.status.set("Runner is active; popup cleanup will run after the current loop.")
            return
        self.stop_event.clear()
        threading.Thread(target=self.close_post_run_popups, daemon=True).start()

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

    def browse_game_ready_template(self):
        path = filedialog.askopenfilename(title="Select game ready template", filetypes=[("Images", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")])
        if path:
            self.game_ready_template.set(path)
            self.game_ready_enabled.set(True)
            self.save_config()

    def browse_finish_template(self):
        path = filedialog.askopenfilename(title="Select finish template", filetypes=[("Images", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")])
        if path:
            self.finish_template.set(path)
            self.save_config()

    def browse_mystery_box_template(self):
        path = filedialog.askopenfilename(title="Select mystery box template", filetypes=[("Images", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")])
        if path:
            self.mystery_box_template.set(path)
            self.save_config()

    def browse_odd_cards_trigger_template(self):
        path = filedialog.askopenfilename(title="Select odd cards trigger template", filetypes=[("Images", "*.png;*.jpg;*.jpeg"), ("All files", "*.*")])
        if path:
            self.odd_cards_trigger_template.set(path)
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

    def test_game_ready_template(self):
        match = self.locate_game_ready_image()
        if match:
            score, x, y = match
            messagebox.showinfo("Game Ready", f"Found game ready image at {x}, {y}\nMatch: {score:.2f}")
        else:
            messagebox.showinfo("Game Ready", "Game ready image was not found on the current screen.")

    def test_finish_template(self):
        match = self.locate_template(self.finish_template.get(), self.read_float(self.finish_threshold, 0.84, 0, 1))
        if match:
            score, x, y = match
            messagebox.showinfo("Finish Image", f"Found finish image at {x}, {y}\nMatch: {score:.2f}")
        else:
            messagebox.showinfo("Finish Image", "Finish image was not found on the current screen.")

    def test_mystery_box_template(self):
        match = self.locate_template(self.mystery_box_template.get(), self.read_float(self.mystery_box_threshold, 0.84, 0, 1))
        if match:
            score, x, y = match
            messagebox.showinfo("Mystery Box", f"Found mystery box image at {x}, {y}\nMatch: {score:.2f}")
        else:
            messagebox.showinfo("Mystery Box", "Mystery box image was not found on the current screen.")

    def test_odd_cards_trigger_template(self):
        match = self.locate_odd_cards_trigger()
        if match:
            score, x, y = match
            messagebox.showinfo("Odd Cards", f"Found odd cards trigger at {x}, {y}\nMatch: {score:.2f}")
        else:
            messagebox.showinfo("Odd Cards", "Odd cards trigger was not found on the current screen.")

    def test_odd_cards_pick(self):
        if not self.odd_cards_area_is_valid():
            messagebox.showinfo("Odd Cards", "Record the 6-card area first.")
            return
        screen = self.capture_screen_bgr()
        result = self.find_odd_card_pair(screen)
        if not result:
            messagebox.showinfo("Odd Cards", "Could not identify the odd pair on the current screen.")
            return
        indices, score = result
        cells = self.odd_card_cells(screen)
        human_indices = ", ".join(str(idx + 1) for idx in indices)
        points = ", ".join(f"{idx + 1}=({cells[idx]['center'][0]}, {cells[idx]['center'][1]})" for idx in indices)
        messagebox.showinfo("Odd Cards", f"Odd pair: {human_indices}\nTap points: {points}\nScore: {score:.3f}")

    def tap_odd_cards_pick_now(self):
        if not self.odd_cards_area_is_valid():
            messagebox.showinfo("Odd Cards", "Record the 6-card area first.")
            return
        try:
            screen = self.capture_screen_bgr()
            result = self.find_odd_card_pair(screen)
            if not result:
                messagebox.showinfo("Odd Cards", "Could not identify the odd pair on the current screen.")
                return
            indices, score = result
            cells = self.odd_card_cells(screen)
            click_gap = self.read_float(self.odd_cards_click_gap, 0.6, 0)
            tapped = self.tap_odd_card_pair(indices, cells, click_gap, f"Odd Cards manual score {score:.3f}", screen)
            self.status.set(f"Tapped odd cards: {', '.join(str(idx + 1) for idx in tapped)}")
        except Exception as exc:
            messagebox.showerror("ADB Error", str(exc))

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

    def screen_point_is_inside_app_window(self, sx, sy):
        try:
            left = self.winfo_rootx()
            top = self.winfo_rooty()
            right = left + self.winfo_width()
            bottom = top + self.winfo_height()
        except tk.TclError:
            return False
        return left <= sx <= right and top <= sy <= bottom

    def observe_adb_input(self, kind, x, y, hold_ms):
        return

    def on_live_overlay_toggle(self):
        if not self.live_overlay_enabled.get():
            self.destroy_live_overlay()
        self.save_config()

    def test_live_overlay(self):
        rect = self.live_overlay_rect()
        if rect is None:
            messagebox.showinfo("Live Overlay", "Calibrate first so the overlay knows the LDPlayer area.")
            return
        _, _, _, _, device_width, device_height = rect
        payload = {
            "kind": "tap",
            "x": device_width // 2,
            "y": device_height // 2,
            "hold_ms": 0,
            "label": "Overlay test",
            "force": True,
        }
        self.show_live_overlay_marker(payload)
        self.status.set("Overlay test shown at Android center")

    def live_overlay_rect(self):
        cal = self.config_data["calibration"]
        left = int(cal.get("screen_left") or 0)
        top = int(cal.get("screen_top") or 0)
        right = int(cal.get("screen_right") or 0)
        bottom = int(cal.get("screen_bottom") or 0)
        dw = int(cal.get("device_width") or 0)
        dh = int(cal.get("device_height") or 0)
        if right <= left or bottom <= top or dw <= 0 or dh <= 0:
            return None
        return left, top, right - left, bottom - top, dw, dh

    def make_window_click_through(self, window):
        try:
            import ctypes

            window.update_idletasks()
            hwnd = window.winfo_id()
            gwl_exstyle = -20
            ws_ex_transparent = 0x00000020
            ws_ex_layered = 0x00080000
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongW(hwnd, gwl_exstyle)
            user32.SetWindowLongW(hwnd, gwl_exstyle, style | ws_ex_layered | ws_ex_transparent)
        except Exception:
            pass

    def ensure_live_overlay(self):
        rect = self.live_overlay_rect()
        if rect is None:
            return None
        left, top, width, height, _, _ = rect
        geometry = (left, top, width, height)
        if self.live_overlay_window is not None and self.live_overlay_geometry != geometry:
            self.destroy_live_overlay()
        if self.live_overlay_window is None or not self.live_overlay_window.winfo_exists():
            transparent_color = "#ff00ff"
            window = tk.Toplevel(self)
            window.withdraw()
            window.overrideredirect(True)
            window.configure(bg=transparent_color)
            window.attributes("-topmost", True)
            try:
                window.wm_attributes("-transparentcolor", transparent_color)
            except tk.TclError:
                window.attributes("-alpha", 0.35)
            canvas = tk.Canvas(window, bg=transparent_color, highlightthickness=0, bd=0)
            canvas.pack(fill=tk.BOTH, expand=True)
            self.live_overlay_window = window
            self.live_overlay_canvas = canvas
            self.live_overlay_geometry = geometry
            self.make_window_click_through(window)
        self.live_overlay_window.geometry(f"{width}x{height}+{left}+{top}")
        self.live_overlay_window.deiconify()
        self.live_overlay_window.lift()
        return rect

    def hide_live_overlay_marker(self):
        self.live_overlay_hide_after = None
        if self.live_overlay_canvas is not None:
            try:
                self.live_overlay_canvas.delete("marker")
            except tk.TclError:
                pass
        if self.live_overlay_window is not None:
            try:
                self.live_overlay_window.withdraw()
            except tk.TclError:
                pass

    def destroy_live_overlay(self):
        if self.live_overlay_hide_after is not None:
            try:
                self.after_cancel(self.live_overlay_hide_after)
            except tk.TclError:
                pass
            self.live_overlay_hide_after = None
        if self.live_overlay_window is not None:
            try:
                self.live_overlay_window.destroy()
            except tk.TclError:
                pass
        self.live_overlay_window = None
        self.live_overlay_canvas = None
        self.live_overlay_geometry = None

    def show_live_overlay_marker(self, payload):
        if not self.live_overlay_enabled.get() and not payload.get("force"):
            self.destroy_live_overlay()
            return
        rect = self.ensure_live_overlay()
        if rect is None or self.live_overlay_canvas is None:
            return
        _, _, width, height, device_width, device_height = rect
        x = max(0, min(device_width - 1, int(payload.get("x", 0))))
        y = max(0, min(device_height - 1, int(payload.get("y", 0))))
        local_x = round(x / max(1, device_width) * width)
        local_y = round(y / max(1, device_height) * height)
        kind = payload.get("kind", "tap")
        hold_ms = max(0, int(payload.get("hold_ms", 0)))
        label = payload.get("label") or ("HOLD" if kind == "hold" else "TAP")
        if hold_ms > 0 and "hold" not in label.lower():
            label = f"{label}  HOLD {hold_ms}ms"
        label = f"{label}\n{x}, {y}"
        canvas = self.live_overlay_canvas
        if self.live_overlay_hide_after is not None:
            try:
                self.after_cancel(self.live_overlay_hide_after)
            except tk.TclError:
                pass
            self.live_overlay_hide_after = None
        canvas.delete("marker")
        color = "#ffc107" if hold_ms > 0 else "#00aaff"
        radius = 46 if hold_ms > 0 else 34
        canvas.create_oval(
            local_x - radius,
            local_y - radius,
            local_x + radius,
            local_y + radius,
            fill=color,
            outline=color,
            width=4,
            stipple="gray25",
            tags="marker",
        )
        canvas.create_line(local_x - 14, local_y, local_x + 14, local_y, fill="#ffffff", width=3, tags="marker")
        canvas.create_line(local_x, local_y - 14, local_x, local_y + 14, fill="#ffffff", width=3, tags="marker")
        text_x = min(width - 12, local_x + radius + 10)
        text_y = max(12, local_y - radius)
        text_id = canvas.create_text(text_x, text_y, text=label, fill="#ffffff", anchor=tk.NW, tags="marker")
        bbox = canvas.bbox(text_id)
        if bbox and bbox[2] > width - 8:
            text_x = max(8, local_x - radius - (bbox[2] - bbox[0]) - 18)
            canvas.coords(text_id, text_x, text_y)
            bbox = canvas.bbox(text_id)
        if bbox:
            rect_id = canvas.create_rectangle(
                bbox[0] - 6,
                bbox[1] - 4,
                bbox[2] + 6,
                bbox[3] + 4,
                fill="#000000",
                outline="",
                stipple="gray50",
                tags="marker",
            )
            canvas.tag_raise(text_id, rect_id)
        duration = self.read_int(self.live_overlay_tap_ms, 320, 50, 5000)
        if hold_ms > 0:
            duration = max(duration, hold_ms + 180)
        self.live_overlay_hide_after = self.after(duration, self.hide_live_overlay_marker)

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
            self.adb_tap_with_label(x, y, "Test Tap")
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
        if self.start_record_button is not None:
            self.start_record_button.configure(state=tk.DISABLED)
        if self.stop_record_button is not None:
            self.stop_record_button.configure(state=tk.NORMAL)
        self.status.set("Recording: click/hold inside LDPlayer. Use Stop Record when done.")

        def on_click(x, y, button, pressed):
            if not self.is_recording:
                return False
            try:
                now = time.perf_counter()
                if pressed:
                    if self.screen_point_is_inside_app_window(x, y):
                        return True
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
        if self.start_record_button is not None:
            self.start_record_button.configure(state=tk.NORMAL)
        if self.stop_record_button is not None:
            self.stop_record_button.configure(state=tk.DISABLED)
        self.save_actions()
        self.status.set(f"Stopped recording. Saved {len(self.actions)} action(s).")

    def start_lobby_recording(self):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        if self.is_lobby_recording:
            self.status.set("Lobby recording is already active.")
            return
        if self.is_process_recording:
            self.stop_process_recording()
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Lobby Record", str(exc))
            return
        self.save_config()
        self.lobby_actions.clear()
        self.lobby_count.set("Lobby actions: 0")
        self.is_lobby_recording = True
        self.last_lobby_record_time = None
        self.pending_lobby_press = None
        if self.stop_lobby_button is not None:
            self.stop_lobby_button.configure(state=tk.NORMAL)
        self.status.set("Lobby recording: old lobby flow cleared. Click each lobby button, then Stop Lobby Rec.")

        def on_click(x, y, button, pressed):
            if not self.is_lobby_recording:
                return False
            try:
                now = time.perf_counter()
                if pressed:
                    if self.screen_point_is_inside_app_window(x, y):
                        return True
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
                self.log(f"Recorded lobby action #{len(self.lobby_actions)} at {press['x']}, {press['y']} r{self.lobby_actions[-1].radius} hold {self.lobby_actions[-1].hold_ms}ms")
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
        if self.stop_lobby_button is not None:
            self.stop_lobby_button.configure(state=tk.DISABLED)
        self.save_lobby_actions()
        self.status.set(f"Stopped lobby recording. Saved {len(self.lobby_actions)} lobby action(s).")

    def update_flow_counts(self):
        self.lobby_count.set(f"Lobby actions: {len(self.lobby_actions)}")
        self.item_count.set(f"Item actions: {len(self.item_start_actions)}")
        self.game_count.set(f"Game actions: {len(self.game_actions)}")
        self.finish_count.set(f"Finish actions: {len(self.finish_actions)}")
        self.mystery_box_count.set(f"Mystery actions: {len(self.mystery_box_actions)}")

    def start_process_recording(self, label, actions, save_callback, stop_button, hold_threshold_ms=120):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        if self.is_lobby_recording:
            self.stop_lobby_recording()
        if self.is_process_recording:
            self.stop_process_recording()
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo(f"{label} Record", str(exc))
            return
        self.save_config()
        actions.clear()
        self.update_flow_counts()
        self.is_process_recording = True
        self.process_actions = actions
        self.process_save_callback = save_callback
        self.process_stop_button = stop_button
        self.process_record_label = label
        self.pending_process_press = None
        self.process_record_started_at = time.perf_counter()
        self.last_process_record_time = None
        self.last_process_release_time = None
        if stop_button is not None:
            stop_button.configure(state=tk.NORMAL)
        self.status.set(f"{label} recording: old flow cleared. Click each button, then Stop Rec.")

        def on_click(x, y, button, pressed):
            if not self.is_process_recording:
                return False
            try:
                now = time.perf_counter()
                if pressed:
                    if self.screen_point_is_inside_app_window(x, y):
                        return True
                    if not self.screen_point_is_inside_calibration(x, y):
                        return True
                    dx, dy = self.screen_to_device(x, y)
                    self.pending_process_press = {"x": dx, "y": dy, "started_at": now}
                    self.status.set(f"{label} press at {dx}, {dy}")
                    return True

                if not self.pending_process_press:
                    return True
                press = self.pending_process_press
                self.pending_process_press = None
                hold_ms = round(max(0, now - press["started_at"]) * 1000)
                if self.last_process_release_time is not None and actions:
                    actions[-1].delay = round(max(0, press["started_at"] - self.last_process_release_time), 3)
                recorded_hold_ms = hold_ms if hold_ms >= hold_threshold_ms else 0
                actions.append(
                    TapAction(
                        x=press["x"],
                        y=press["y"],
                        delay=self.read_float(self.default_delay, 0.25, 0),
                        radius=0,
                        hold_ms=recorded_hold_ms,
                        note=label.lower().replace(" ", "_"),
                        at=round(max(0, press["started_at"] - self.process_record_started_at), 3),
                    )
                )
                self.last_process_record_time = press["started_at"]
                self.last_process_release_time = now
                self.update_flow_counts()
                self.log(
                    f"Recorded {label} action #{len(actions)} at {press['x']}, {press['y']} "
                    f"t+{actions[-1].at:.3f}s raw {hold_ms}ms hold {actions[-1].hold_ms}ms"
                )
            except Exception as exc:
                self.log(str(exc))
            return True

        def worker():
            self.process_record_listener = mouse.Listener(on_click=on_click)
            self.process_record_listener.start()
            self.process_record_listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def stop_process_recording(self):
        if not self.is_process_recording:
            return
        label = self.process_record_label or "Process"
        self.is_process_recording = False
        if self.process_record_listener:
            self.process_record_listener.stop()
            self.process_record_listener = None
        if self.process_stop_button is not None:
            self.process_stop_button.configure(state=tk.DISABLED)
        if self.process_save_callback is not None:
            self.process_save_callback()
        count = len(self.process_actions or [])
        self.process_actions = None
        self.process_save_callback = None
        self.process_stop_button = None
        self.process_record_label = ""
        self.pending_process_press = None
        self.process_record_started_at = None
        self.last_process_record_time = None
        self.last_process_release_time = None
        self.update_flow_counts()
        self.status.set(f"Stopped {label} recording. Saved {count} action(s).")

    def start_item_flow_recording(self):
        self.start_process_recording(self.item_process_name.get().strip() or "Item", self.item_start_actions, self.save_item_actions, self.stop_item_button)

    def start_game_flow_recording(self):
        self.start_process_recording(self.game_process_name.get().strip() or "Game", self.game_actions, self.save_game_actions, self.stop_game_button, hold_threshold_ms=60)

    def start_finish_flow_recording(self):
        self.start_process_recording(self.finish_process_name.get().strip() or "Finish", self.finish_actions, self.save_finish_actions, self.stop_finish_button)

    def start_mystery_box_flow_recording(self):
        self.start_process_recording(self.mystery_box_process_name.get().strip() or "Mystery Box", self.mystery_box_actions, self.save_mystery_box_actions, self.stop_mystery_box_button)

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
        if self.stop_item_button is not None:
            self.stop_item_button.configure(state=tk.NORMAL)
        self.status.set(f"Item recording {mode}: click/hold buttons, then Stop Item Rec.")

        def on_click(x, y, button, pressed):
            if not self.is_item_recording:
                return False
            try:
                now = time.perf_counter()
                if pressed:
                    if self.screen_point_is_inside_app_window(x, y):
                        return True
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
                self.update_flow_counts()
                self.log(f"Recorded item {mode} action #{len(target_actions)} at {press['x']}, {press['y']} r{target_actions[-1].radius} hold {target_actions[-1].hold_ms}ms")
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
        if self.stop_item_button is not None:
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
                    radius = 0
                    self.item_target_button_x.set(dx)
                    self.item_target_button_y.set(dy)
                    self.item_target_button_radius.set(radius)
                    self.item_target_button_display.set(f"Target Button: {dx}, {dy} r{radius}")
                    self.save_config()
                    self.log(f"Item target button set to {dx}, {dy} r{radius}")
                except Exception as exc:
                    self.log(str(exc))
                return False
            return True

        def worker():
            with mouse.Listener(on_click=on_click) as listener:
                listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def record_finish_button(self):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Finish Button", str(exc))
            return
        self.status.set("Finish: click the button that returns to lobby")

        def on_click(x, y, button, pressed):
            if pressed:
                try:
                    dx, dy = self.screen_to_device(x, y)
                    radius = 0
                    self.finish_button_x.set(dx)
                    self.finish_button_y.set(dy)
                    self.finish_button_radius.set(radius)
                    self.finish_count.set(f"Finish actions: {len(self.finish_actions)}")
                    self.save_config()
                    self.log(f"Finish button set to {dx}, {dy} r{radius}")
                except Exception as exc:
                    self.log(str(exc))
                return False
            return True

        def worker():
            with mouse.Listener(on_click=on_click) as listener:
                listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def record_mystery_box_button(self):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Mystery Box Button", str(exc))
            return
        self.status.set("Mystery Box: click the button to continue")

        def on_click(x, y, button, pressed):
            if pressed:
                try:
                    dx, dy = self.screen_to_device(x, y)
                    radius = 0
                    self.mystery_box_button_x.set(dx)
                    self.mystery_box_button_y.set(dy)
                    self.mystery_box_button_radius.set(radius)
                    self.mystery_box_count.set(f"Mystery actions: {len(self.mystery_box_actions)}")
                    self.save_config()
                    self.log(f"Mystery box button set to {dx}, {dy} r{radius}")
                except Exception as exc:
                    self.log(str(exc))
                return False
            return True

        def worker():
            with mouse.Listener(on_click=on_click) as listener:
                listener.join()

        threading.Thread(target=worker, daemon=True).start()

    def record_odd_cards_area(self):
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Odd Cards Area", str(exc))
            return
        points = []
        self.status.set("Odd Cards: click top-left, then bottom-right around the 6 cards")

        def on_click(x, y, button, pressed):
            if not pressed:
                return True
            if self.screen_point_is_inside_app_window(x, y):
                return True
            if not self.screen_point_is_inside_calibration(x, y):
                return True
            try:
                dx, dy = self.screen_to_device(x, y)
                points.append((dx, dy))
                self.log(f"Odd Cards area point {len(points)}: {dx}, {dy}")
                if len(points) >= 2:
                    x1 = min(points[0][0], points[1][0])
                    y1 = min(points[0][1], points[1][1])
                    x2 = max(points[0][0], points[1][0])
                    y2 = max(points[0][1], points[1][1])
                    self.odd_cards_area_x1.set(x1)
                    self.odd_cards_area_y1.set(y1)
                    self.odd_cards_area_x2.set(x2)
                    self.odd_cards_area_y2.set(y2)
                    self.odd_cards_area_display.set(f"Area: {x1}, {y1} -> {x2}, {y2}")
                    self.save_config()
                    self.log("Odd Cards area saved")
                    return False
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

    def record_popup_rule_close_point(self):
        idx = self.selected_popup_rule_index()
        if idx is None:
            messagebox.showinfo("Popup Rules", "Add or select a popup rule first.")
            return
        if mouse is None:
            messagebox.showerror("Missing dependency", "Install pynput first: python -m pip install -r requirements.txt")
            return
        try:
            self.screen_to_device(
                self.config_data["calibration"]["screen_left"],
                self.config_data["calibration"]["screen_top"],
            )
        except Exception as exc:
            messagebox.showinfo("Popup Rules", str(exc))
            return
        rule = self.popup_rules[idx]
        self.status.set(f"Popup rule: click close point for {Path(rule.template_path).name}")

        def on_click(x, y, button, pressed):
            if pressed:
                try:
                    dx, dy = self.screen_to_device(x, y)
                    rule.close_x = dx
                    rule.close_y = dy
                    self.save_popup_rules()
                    self.refresh_popup_rule_options(idx)
                    self.log(f"Popup rule close point set to {dx}, {dy}")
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
        if self.table is None:
            return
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
                self.adb_hold_with_label(action.x, action.y, action.hold_ms, f"Test Selected #{idx + 1}")
                self.status.set(f"Test held action #{idx + 1} at {action.x}, {action.y} for {action.hold_ms}ms")
            else:
                self.adb_tap_with_label(action.x, action.y, f"Test Selected #{idx + 1}")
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
            if self.start_record_button is not None:
                self.start_record_button.configure(state=tk.NORMAL)
            if self.stop_record_button is not None:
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
        self.item_count.set(f"Item actions: {len(self.item_start_actions)}")
        self.save_config()

    def save_game_actions(self):
        save_json(GAME_ACTIONS_PATH, [asdict(action) for action in self.game_actions])
        self.game_count.set(f"Game actions: {len(self.game_actions)}")
        self.save_config()

    def save_finish_actions(self):
        save_json(FINISH_ACTIONS_PATH, [asdict(action) for action in self.finish_actions])
        self.finish_count.set(f"Finish actions: {len(self.finish_actions)}")
        self.save_config()

    def save_mystery_box_actions(self):
        save_json(MYSTERY_BOX_ACTIONS_PATH, [asdict(action) for action in self.mystery_box_actions])
        self.mystery_box_count.set(f"Mystery actions: {len(self.mystery_box_actions)}")
        self.save_config()

    def save_popup_rules(self):
        save_json(POPUP_RULES_PATH, [asdict(rule) for rule in self.popup_rules])
        self.popup_rule_count.set(f"Rules: {len(self.popup_rules)}")

    def refresh_set_options(self):
        if hasattr(self, "set_combo"):
            self.set_combo["values"] = sorted(self.automation_sets.keys())

    def current_set_snapshot(self):
        self.save_config()
        return {
            "config": json.loads(json.dumps(self.config_data)),
            "actions": [asdict(action) for action in self.actions],
            "lobby_actions": [asdict(action) for action in self.lobby_actions],
            "item_reroll_actions": [asdict(action) for action in self.item_reroll_actions],
            "item_actions": [asdict(action) for action in self.item_start_actions],
            "game_actions": [asdict(action) for action in self.game_actions],
            "finish_actions": [asdict(action) for action in self.finish_actions],
            "mystery_box_actions": [asdict(action) for action in self.mystery_box_actions],
            "popup_rules": [asdict(rule) for rule in self.popup_rules],
        }

    def save_current_set(self):
        name = self.set_name.get().strip()
        if not name:
            messagebox.showinfo("Save Profile", "Enter a profile name first.")
            return
        self.automation_sets[name] = self.current_set_snapshot()
        save_json(AUTOMATION_SETS_PATH, self.automation_sets)
        self.refresh_set_options()
        self.status.set(f"Saved profile: {name}")

    def apply_config_to_vars(self):
        cfg = self.config_data
        self.adb_path.set(cfg["adb_path"])
        self.device_serial.set(cfg["device_serial"])
        self.window_title.set(cfg["window_title"])
        self.default_delay.set(cfg["runner"]["default_delay"])
        self.loop_count.set(cfg["runner"]["loop_count"])
        self.record_radius.set(cfg["runner"]["record_radius"])
        self.right_hold_ms.set(cfg["runner"]["right_hold_ms"])
        self.delay_spike_enabled.set(cfg["runner"]["delay_spike_enabled"])
        self.delay_spike_chance.set(cfg["runner"]["delay_spike_chance"])
        self.delay_spike_min.set(cfg["runner"]["delay_spike_min"])
        self.delay_spike_max.set(cfg["runner"]["delay_spike_max"])
        self.cycle_poll_seconds.set(cfg["cycle"]["poll_seconds"])
        self.cycle_target_timeout.set(cfg["cycle"]["target_timeout_seconds"])
        self.cycle_game_timeout.set(cfg["cycle"]["game_timeout_seconds"])
        self.cycle_target_confirm_count.set(cfg["cycle"]["target_confirm_count"])
        self.popup_enabled.set(cfg["popup"]["enabled"])
        self.popup_template.set(cfg["popup"]["template_path"])
        self.popup_threshold.set(cfg["popup"]["threshold"])
        self.popup_close_x.set(cfg["popup"]["close_x"])
        self.popup_close_y.set(cfg["popup"]["close_y"])
        self.popup_before_each_action.set(cfg["popup"]["check_before_each_action"])
        self.popup_post_run_enabled.set(cfg["popup"]["post_run_enabled"])
        self.popup_post_run_wait.set(cfg["popup"]["post_run_wait_seconds"])
        self.popup_post_run_passes.set(cfg["popup"]["post_run_max_passes"])
        self.sync_enabled.set(cfg["sync"]["enabled"])
        self.sync_template.set(cfg["sync"]["template_path"])
        self.sync_threshold.set(cfg["sync"]["threshold"])
        self.sync_timeout.set(cfg["sync"]["timeout_seconds"])
        self.sync_start_delay.set(cfg["sync"]["start_delay_seconds"])
        self.sync_start_offset.set(cfg["sync"]["start_offset_seconds"])
        self.sync_poll_interval.set(cfg["sync"]["poll_interval_seconds"])
        self.sync_before_each_loop.set(cfg["sync"]["before_each_loop"])
        self.lobby_enabled.set(cfg["lobby"]["enabled"])
        self.lobby_template.set(cfg["lobby"]["template_path"])
        self.lobby_threshold.set(cfg["lobby"]["threshold"])
        self.lobby_each_loop.set(cfg["lobby"]["run_before_each_loop"])
        self.item_enabled.set(cfg["item_gate"]["enabled"])
        self.item_template.set(cfg["item_gate"]["template_path"])
        self.item_threshold.set(cfg["item_gate"]["threshold"])
        self.item_target_button_x.set(cfg["item_gate"]["target_button_x"])
        self.item_target_button_y.set(cfg["item_gate"]["target_button_y"])
        self.item_target_button_radius.set(cfg["item_gate"]["target_button_radius"])
        self.item_max_attempts.set(cfg["item_gate"]["max_attempts"])
        self.item_wait_after_reroll.set(cfg["item_gate"]["wait_after_reroll_seconds"])
        self.game_flow_enabled.set(cfg["game_flow"]["enabled"])
        self.game_radius.set(cfg["game_flow"]["radius"])
        self.game_test_error_pct.set(cfg["game_flow"]["test_error_pct"])
        self.game_ready_enabled.set(cfg["game_flow"].get("ready_enabled", False))
        self.game_ready_template.set(cfg["game_flow"].get("ready_template_path", "game_ready.png"))
        self.game_ready_threshold.set(cfg["game_flow"].get("ready_threshold", 0.84))
        self.game_ready_timeout.set(cfg["game_flow"].get("ready_timeout_seconds", 30.0))
        self.game_ready_poll.set(cfg["game_flow"].get("ready_poll_interval_seconds", 0.03))
        self.game_start_delay.set(cfg["game_flow"].get("start_delay_seconds", 0.0))
        self.game_extra_delay.set(cfg["game_flow"].get("extra_delay_seconds", 0.0))
        self.game_timeline_enabled.set(cfg["game_flow"].get("timeline_enabled", True))
        self.game_input_offset_ms.set(cfg["game_flow"].get("input_offset_ms", 0))
        self.game_late_skip_ms.set(cfg["game_flow"].get("late_skip_ms", 0))
        self.live_overlay_enabled.set(cfg["live_overlay"].get("enabled", False))
        self.live_overlay_tap_ms.set(cfg["live_overlay"].get("tap_show_ms", 320))
        self.finish_enabled.set(cfg["finish"]["enabled"])
        self.finish_template.set(cfg["finish"]["template_path"])
        self.finish_threshold.set(cfg["finish"]["threshold"])
        self.finish_button_x.set(cfg["finish"]["button_x"])
        self.finish_button_y.set(cfg["finish"]["button_y"])
        self.finish_button_radius.set(cfg["finish"]["button_radius"])
        self.mystery_box_enabled.set(cfg["mystery_box"]["enabled"])
        self.mystery_box_template.set(cfg["mystery_box"]["template_path"])
        self.mystery_box_threshold.set(cfg["mystery_box"]["threshold"])
        self.mystery_box_button_x.set(cfg["mystery_box"]["button_x"])
        self.mystery_box_button_y.set(cfg["mystery_box"]["button_y"])
        self.mystery_box_button_radius.set(cfg["mystery_box"]["button_radius"])
        self.odd_cards_enabled.set(cfg["odd_cards"]["enabled"])
        self.odd_cards_trigger_template.set(cfg["odd_cards"]["trigger_template_path"])
        self.odd_cards_threshold.set(cfg["odd_cards"]["threshold"])
        self.odd_cards_rounds.set(cfg["odd_cards"].get("max_attempts", cfg["odd_cards"].get("rounds", 10)))
        self.odd_cards_click_gap.set(cfg["odd_cards"].get("click_gap_seconds", 0.6))
        self.odd_cards_tap_hold_ms.set(cfg["odd_cards"].get("tap_hold_ms", 120))
        self.odd_cards_area_x1.set(cfg["odd_cards"]["area_x1"])
        self.odd_cards_area_y1.set(cfg["odd_cards"]["area_y1"])
        self.odd_cards_area_x2.set(cfg["odd_cards"]["area_x2"])
        self.odd_cards_area_y2.set(cfg["odd_cards"]["area_y2"])
        self.lobby_process_name.set(cfg["process_names"]["lobby"])
        self.item_process_name.set(cfg["process_names"]["item"])
        self.game_process_name.set(cfg["process_names"]["game"])
        self.finish_process_name.set(cfg["process_names"]["finish"])
        self.mystery_box_process_name.set(cfg["process_names"]["mystery_box"])
        self.update_flow_counts()
        self.odd_cards_area_display.set(
            f"Area: {self.odd_cards_area_x1.get()}, {self.odd_cards_area_y1.get()} -> {self.odd_cards_area_x2.get()}, {self.odd_cards_area_y2.get()}"
        )
        self.popup_close_display.set(f"Close: {self.popup_close_x.get()}, {self.popup_close_y.get()}")

    def load_selected_set(self):
        name = self.set_name.get().strip()
        if not name or name not in self.automation_sets:
            messagebox.showinfo("Load Profile", "Select a saved profile first.")
            return
        if self.runner_thread and self.runner_thread.is_alive():
            self.status.set("Stop the runner before loading a set.")
            return
        if self.is_lobby_recording:
            self.stop_lobby_recording()
        if self.is_process_recording:
            self.stop_process_recording()
        data = self.automation_sets[name]
        self.config_data = deep_merge(json.loads(json.dumps(DEFAULT_CONFIG)), data.get("config", {}))
        self.actions = self.actions_from_items(data.get("actions", []))
        self.lobby_actions = self.actions_from_items(data.get("lobby_actions", []))
        self.item_reroll_actions = self.actions_from_items(data.get("item_reroll_actions", []))
        self.item_start_actions = self.actions_from_items(data.get("item_actions", data.get("item_start_actions", [])))
        self.game_actions = self.actions_from_items(data.get("game_actions", []))
        self.finish_actions = self.actions_from_items(data.get("finish_actions", []))
        self.mystery_box_actions = self.actions_from_items(data.get("mystery_box_actions", []))
        self.popup_rules = self.popup_rules_from_items(data.get("popup_rules", []))
        self.apply_config_to_vars()
        save_json(ACTIONS_PATH, [asdict(action) for action in self.actions])
        save_json(LOBBY_ACTIONS_PATH, [asdict(action) for action in self.lobby_actions])
        save_json(ITEM_REROLL_ACTIONS_PATH, [asdict(action) for action in self.item_reroll_actions])
        save_json(ITEM_START_ACTIONS_PATH, [asdict(action) for action in self.item_start_actions])
        save_json(GAME_ACTIONS_PATH, [asdict(action) for action in self.game_actions])
        save_json(FINISH_ACTIONS_PATH, [asdict(action) for action in self.finish_actions])
        save_json(MYSTERY_BOX_ACTIONS_PATH, [asdict(action) for action in self.mystery_box_actions])
        save_json(POPUP_RULES_PATH, [asdict(rule) for rule in self.popup_rules])
        self.refresh_popup_rule_options()
        self.refresh_table()
        self.save_config()
        self.status.set(f"Loaded profile: {name}")

    def delete_selected_set(self):
        name = self.set_name.get().strip()
        if not name or name not in self.automation_sets:
            messagebox.showinfo("Delete Profile", "Select a saved profile first.")
            return
        if not messagebox.askyesno("Delete Profile", f"Delete profile '{name}'?"):
            return
        del self.automation_sets[name]
        save_json(AUTOMATION_SETS_PATH, self.automation_sets)
        self.refresh_set_options()
        self.set_name.set("")
        self.status.set(f"Deleted profile: {name}")

    def apply_lobby_radius(self):
        radius = self.current_record_radius()
        for action in self.lobby_actions:
            action.radius = radius
        self.save_lobby_actions()
        self.status.set(f"Lobby radius set to {radius} for {len(self.lobby_actions)} action(s).")

    def lock_lobby_radius(self):
        for action in self.lobby_actions:
            action.radius = 0
        self.save_lobby_actions()
        self.status.set(f"Lobby radius locked to 0 for {len(self.lobby_actions)} action(s).")

    def apply_item_radius(self):
        radius = self.current_record_radius()
        for action in self.item_reroll_actions + self.item_start_actions:
            action.radius = radius
        self.item_target_button_radius.set(radius)
        self.save_item_actions()
        self.status.set(f"Item gate radius set to {radius}.")

    def lock_item_radius(self):
        for action in self.item_reroll_actions + self.item_start_actions:
            action.radius = 0
        self.item_target_button_radius.set(0)
        self.save_item_actions()
        self.status.set("Item gate radius locked to 0.")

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
        if not messagebox.askyesno("Clear Item", "Delete all item actions?"):
            return
        if self.is_item_recording:
            self.stop_item_recording()
        if self.is_process_recording and self.process_actions is self.item_start_actions:
            self.stop_process_recording()
        self.item_reroll_actions.clear()
        self.item_start_actions.clear()
        self.item_target_button_x.set(0)
        self.item_target_button_y.set(0)
        self.item_target_button_radius.set(0)
        save_json(ITEM_REROLL_ACTIONS_PATH, [])
        save_json(ITEM_START_ACTIONS_PATH, [])
        self.item_count.set("Item actions: 0")
        self.save_config()
        self.status.set("Item actions cleared.")

    def clear_game_actions(self):
        if not messagebox.askyesno("Clear Game", "Delete all game actions?"):
            return
        if self.is_process_recording and self.process_actions is self.game_actions:
            self.stop_process_recording()
        self.game_actions.clear()
        save_json(GAME_ACTIONS_PATH, [])
        self.game_count.set("Game actions: 0")
        self.save_config()
        self.status.set("Game actions cleared.")

    def clear_finish_actions(self):
        if not messagebox.askyesno("Clear Finish", "Delete all finish actions?"):
            return
        if self.is_process_recording and self.process_actions is self.finish_actions:
            self.stop_process_recording()
        self.finish_actions.clear()
        save_json(FINISH_ACTIONS_PATH, [])
        self.finish_count.set("Finish actions: 0")
        self.status.set("Finish actions cleared.")

    def clear_mystery_box_actions(self):
        if not messagebox.askyesno("Clear Mystery Box", "Delete all mystery box actions?"):
            return
        if self.is_process_recording and self.process_actions is self.mystery_box_actions:
            self.stop_process_recording()
        self.mystery_box_actions.clear()
        save_json(MYSTERY_BOX_ACTIONS_PATH, [])
        self.mystery_box_count.set("Mystery actions: 0")
        self.status.set("Mystery box actions cleared.")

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
        if threading.current_thread() is threading.main_thread():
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
        if threading.current_thread() is threading.main_thread():
            var.set(value)
        return value

    def current_record_radius(self):
        return self.read_int(self.record_radius, 24, 0)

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
        self.config_data["cycle"]["poll_seconds"] = self.read_float(self.cycle_poll_seconds, 1.0, 0.1)
        self.config_data["cycle"]["target_timeout_seconds"] = self.read_float(self.cycle_target_timeout, 120.0, 0)
        self.config_data["cycle"]["game_timeout_seconds"] = self.read_float(self.cycle_game_timeout, 600.0, 0)
        self.config_data["cycle"]["target_confirm_count"] = self.read_int(self.cycle_target_confirm_count, 2, 1)
        self.config_data["popup"]["enabled"] = bool(self.popup_enabled.get())
        self.config_data["popup"]["template_path"] = self.popup_template.get()
        self.config_data["popup"]["threshold"] = self.read_float(self.popup_threshold, 0.84, 0, 1)
        self.config_data["popup"]["close_x"] = self.read_int(self.popup_close_x, 0, 0)
        self.config_data["popup"]["close_y"] = self.read_int(self.popup_close_y, 0, 0)
        self.config_data["popup"]["check_before_each_action"] = bool(self.popup_before_each_action.get())
        self.config_data["popup"]["post_run_enabled"] = bool(self.popup_post_run_enabled.get())
        self.config_data["popup"]["post_run_wait_seconds"] = self.read_float(self.popup_post_run_wait, 0.6, 0)
        self.config_data["popup"]["post_run_max_passes"] = self.read_int(self.popup_post_run_passes, 5, 1)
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
        self.config_data["item_gate"]["target_button_radius"] = self.read_int(self.item_target_button_radius, 0, 0)
        self.config_data["item_gate"]["max_attempts"] = self.read_int(self.item_max_attempts, 20, 0)
        self.config_data["item_gate"]["wait_after_reroll_seconds"] = self.read_float(self.item_wait_after_reroll, 0.8, 0)
        self.config_data["game_flow"]["enabled"] = False
        self.config_data["game_flow"]["radius"] = self.read_int(self.game_radius, 0, 0)
        self.config_data["game_flow"]["test_error_pct"] = self.read_float(self.game_test_error_pct, 0.0, 0, 100)
        self.config_data["game_flow"]["ready_enabled"] = False
        self.config_data["game_flow"]["ready_template_path"] = self.game_ready_template.get()
        self.config_data["game_flow"]["ready_threshold"] = self.read_float(self.game_ready_threshold, 0.84, 0, 1)
        self.config_data["game_flow"]["ready_timeout_seconds"] = self.read_float(self.game_ready_timeout, 30.0, 0)
        self.config_data["game_flow"]["ready_poll_interval_seconds"] = self.read_float(self.game_ready_poll, 0.03, 0.01)
        self.config_data["game_flow"]["start_delay_seconds"] = self.read_float(self.game_start_delay, 0.0, 0)
        self.config_data["game_flow"]["extra_delay_seconds"] = self.read_float(self.game_extra_delay, 0.0, 0)
        self.config_data["game_flow"]["timeline_enabled"] = False
        self.config_data["game_flow"]["input_offset_ms"] = self.read_int(self.game_input_offset_ms, 0, 0, 1000)
        self.config_data["game_flow"]["late_skip_ms"] = self.read_int(self.game_late_skip_ms, 0, 0)
        self.config_data["live_overlay"]["enabled"] = False
        self.config_data["live_overlay"]["tap_show_ms"] = self.read_int(self.live_overlay_tap_ms, 320, 50, 5000)
        self.config_data["finish"]["enabled"] = bool(self.finish_enabled.get())
        self.config_data["finish"]["template_path"] = self.finish_template.get()
        self.config_data["finish"]["threshold"] = self.read_float(self.finish_threshold, 0.84, 0, 1)
        self.config_data["finish"]["button_x"] = self.read_int(self.finish_button_x, 0, 0)
        self.config_data["finish"]["button_y"] = self.read_int(self.finish_button_y, 0, 0)
        self.config_data["finish"]["button_radius"] = self.read_int(self.finish_button_radius, 0, 0)
        self.config_data["mystery_box"]["enabled"] = bool(self.mystery_box_enabled.get())
        self.config_data["mystery_box"]["template_path"] = self.mystery_box_template.get()
        self.config_data["mystery_box"]["threshold"] = self.read_float(self.mystery_box_threshold, 0.84, 0, 1)
        self.config_data["mystery_box"]["button_x"] = self.read_int(self.mystery_box_button_x, 0, 0)
        self.config_data["mystery_box"]["button_y"] = self.read_int(self.mystery_box_button_y, 0, 0)
        self.config_data["mystery_box"]["button_radius"] = self.read_int(self.mystery_box_button_radius, 0, 0)
        self.config_data["odd_cards"]["enabled"] = bool(self.odd_cards_enabled.get())
        self.config_data["odd_cards"]["trigger_template_path"] = self.odd_cards_trigger_template.get()
        self.config_data["odd_cards"]["threshold"] = self.read_float(self.odd_cards_threshold, 0.84, 0, 1)
        self.config_data["odd_cards"]["max_attempts"] = self.read_int(self.odd_cards_rounds, 10, 1)
        self.config_data["odd_cards"].pop("rounds", None)
        self.config_data["odd_cards"]["area_x1"] = self.read_int(self.odd_cards_area_x1, 0, 0)
        self.config_data["odd_cards"]["area_y1"] = self.read_int(self.odd_cards_area_y1, 0, 0)
        self.config_data["odd_cards"]["area_x2"] = self.read_int(self.odd_cards_area_x2, 0, 0)
        self.config_data["odd_cards"]["area_y2"] = self.read_int(self.odd_cards_area_y2, 0, 0)
        self.config_data["odd_cards"]["click_gap_seconds"] = self.read_float(self.odd_cards_click_gap, 0.6, 0)
        self.config_data["odd_cards"]["tap_hold_ms"] = self.read_int(self.odd_cards_tap_hold_ms, 120, 0)
        try:
            self.config_data["odd_cards"]["change_threshold"] = max(0.01, float(self.config_data["odd_cards"].get("change_threshold", 0.08)))
        except (TypeError, ValueError):
            self.config_data["odd_cards"]["change_threshold"] = 0.08
        try:
            self.config_data["odd_cards"]["fallback_score"] = max(0, float(self.config_data["odd_cards"].get("fallback_score", 0.35)))
        except (TypeError, ValueError):
            self.config_data["odd_cards"]["fallback_score"] = 0.35
        self.config_data["odd_cards"]["round_wait_seconds"] = max(0, float(self.config_data["odd_cards"].get("round_wait_seconds", 0.8)))
        self.config_data["process_names"]["lobby"] = self.lobby_process_name.get().strip() or "Lobby"
        self.config_data["process_names"]["item"] = self.item_process_name.get().strip() or "Item"
        self.config_data["process_names"]["game"] = self.game_process_name.get().strip() or "Game"
        self.config_data["process_names"]["finish"] = self.finish_process_name.get().strip() or "Finish"
        self.config_data["process_names"]["mystery_box"] = self.mystery_box_process_name.get().strip() or "Mystery Box"
        self.item_target_button_display.set(f"Target Button: {self.item_target_button_x.get()}, {self.item_target_button_y.get()} r{self.item_target_button_radius.get()}")
        self.update_flow_counts()
        self.odd_cards_area_display.set(
            f"Area: {self.odd_cards_area_x1.get()}, {self.odd_cards_area_y1.get()} -> {self.odd_cards_area_x2.get()}, {self.odd_cards_area_y2.get()}"
        )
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

    def start_lobby_cycle(self):
        if self.runner_thread and self.runner_thread.is_alive():
            self.status.set("Runner is already active")
            return
        if self.is_recording:
            self.stop_recording()
        if self.is_lobby_recording:
            self.stop_lobby_recording()
        if self.is_item_recording:
            self.stop_item_recording()
        if self.is_process_recording:
            self.stop_process_recording()
        self.save_actions()
        self.save_lobby_actions()
        self.save_item_actions()
        self.save_game_actions()
        self.save_finish_actions()
        self.save_mystery_box_actions()
        self.save_config()
        if not self.lobby_enabled.get() or not self.lobby_template.get().strip():
            messagebox.showinfo("Lobby Cycle", "Enable Lobby Flow and set Lobby Image first.")
            return
        if not self.item_enabled.get() or not self.item_template.get().strip():
            messagebox.showinfo("Lobby Cycle", "Enable Item and set Item Target Image first.")
            return
        item_template_path = self.resolve_template_path(self.item_template.get().strip())
        if not item_template_path.exists():
            messagebox.showinfo("Lobby Cycle", f"Item Target Image was not found:\n{item_template_path}")
            return
        try:
            (APP_DIR / "automation_debug.log").write_text("", encoding="utf-8")
        except OSError:
            pass
        self.stop_event.clear()
        self.log("Starting fresh Lobby Cycle run")
        self.runner_thread = threading.Thread(target=self.run_lobby_cycle, daemon=True)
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

    def save_debug_screenshot(self, filename):
        try:
            data = self.adb.screencap_png()
            (APP_DIR / filename).write_bytes(data)
            self.log(f"Saved debug screenshot: {filename}")
        except Exception as exc:
            self.log(f"Debug screenshot failed: {exc}")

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

    def execute_basic_action(self, action, overlay_label=""):
        tap_x, tap_y = self.resolve_action_point(action)
        self.live_overlay_next_label = overlay_label or action.note or ""
        try:
            if action.hold_ms > 0:
                self.adb.hold(tap_x, tap_y, action.hold_ms)
            else:
                self.adb.tap(tap_x, tap_y)
        finally:
            self.live_overlay_next_label = ""
        return tap_x, tap_y

    def adb_tap_with_label(self, x, y, label):
        self.live_overlay_next_label = label
        try:
            self.adb.tap(x, y)
        finally:
            self.live_overlay_next_label = ""

    def adb_hold_with_label(self, x, y, hold_ms, label):
        self.live_overlay_next_label = label
        try:
            self.adb.hold(x, y, hold_ms)
        finally:
            self.live_overlay_next_label = ""

    def exact_actions(self, actions):
        exact = []
        for action in actions:
            data = asdict(action)
            data["radius"] = 0
            exact.append(TapAction(**data))
        return exact

    def game_flow_actions(self, include_extra_delay=True):
        radius = self.read_int(self.game_radius, 0, 0)
        miss_pct = self.read_float(self.game_test_error_pct, 0.0, 0, 100)
        extra_delay = self.read_float(self.game_extra_delay, 0.0, 0)
        prepared = []
        for action in self.game_actions:
            data = asdict(action)
            data["radius"] = radius
            data["miss_pct"] = miss_pct
            if include_extra_delay:
                data["delay"] = max(0, float(data.get("delay", 0)) + extra_delay)
            prepared.append(TapAction(**data))
        return prepared

    def adb_screencap_png_direct(self, adb_path, serial):
        cmd = [adb_path]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(["exec-out", "screencap", "-p"])
        proc = subprocess.run(cmd, capture_output=True, timeout=20)
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            stdout = proc.stdout.decode("utf-8", errors="replace").strip()
            raise RuntimeError(stderr or stdout or f"ADB failed: {' '.join(cmd)}")
        return proc.stdout

    def preview_color(self, index):
        palette = [
            (0, 170, 255),
            (255, 193, 7),
            (0, 200, 120),
            (255, 96, 96),
            (180, 120, 255),
            (255, 140, 40),
        ]
        return palette[index % len(palette)]

    def render_game_flow_preview_image(self, screen_image, actions, targets):
        base = screen_image.convert("RGBA")
        overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        lines = []
        previous_point = None
        previous_time = 0.0
        label_every = 1 if len(actions) <= 40 else 5
        for idx, (action, target_seconds) in enumerate(zip(actions, targets), start=1):
            x, y = int(action.x), int(action.y)
            try:
                action_radius = max(0, int(action.radius or 0))
            except (TypeError, ValueError):
                action_radius = 0
            try:
                hold_ms = max(0, int(action.hold_ms or 0))
            except (TypeError, ValueError):
                hold_ms = 0
            base_radius = 16 if len(actions) > 80 else 24
            radius = max(12, min(72, action_radius if action_radius > 0 else base_radius))
            color = self.preview_color(idx - 1)
            if previous_point is not None:
                draw.line((previous_point[0], previous_point[1], x, y), fill=(*color, 95), width=3)
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=(*color, 58), outline=(*color, 230), width=4)
            draw.line((x - 9, y, x + 9, y), fill=(*color, 230), width=3)
            draw.line((x, y - 9, x, y + 9), fill=(*color, 230), width=3)
            should_label = idx == 1 or idx == len(actions) or idx % label_every == 0 or hold_ms > 0
            if should_label:
                label = f"{idx}  {target_seconds:.2f}s"
                if hold_ms > 0:
                    label += f" h{hold_ms}"
                text_x = min(base.width - 12, x + radius + 8)
                text_y = max(8, y - radius)
                bbox = draw.textbbox((text_x, text_y), label)
                if bbox[2] > base.width - 8:
                    text_x = max(8, x - radius - (bbox[2] - bbox[0]) - 14)
                    bbox = draw.textbbox((text_x, text_y), label)
                draw.rectangle((bbox[0] - 5, bbox[1] - 3, bbox[2] + 5, bbox[3] + 3), fill=(0, 0, 0, 150))
                draw.text((text_x, text_y), label, fill=(255, 255, 255, 255))
            gap = target_seconds - previous_time if idx > 1 else target_seconds
            hold_text = f" hold {hold_ms}ms" if hold_ms > 0 else ""
            lines.append(f"{idx:02d}  t+{target_seconds:7.3f}s  gap {gap:6.3f}s  ({x}, {y}){hold_text}")
            previous_point = (x, y)
            previous_time = target_seconds
        return Image.alpha_composite(base, overlay).convert("RGB"), lines

    def request_game_flow_preview(self):
        if not self.game_actions:
            messagebox.showinfo("Game Preview", "Record Game flow first.")
            return
        if Image is None or ImageDraw is None or ImageTk is None:
            messagebox.showerror("Game Preview", "Install Pillow first: python -m pip install -r requirements.txt")
            return
        self.save_config()
        timeline_enabled = bool(self.game_timeline_enabled.get())
        extra_delay = self.read_float(self.game_extra_delay, 0.0, 0)
        if timeline_enabled:
            actions = self.game_flow_actions(include_extra_delay=False)
            targets = self.build_action_timeline(actions, extra_delay=extra_delay)
        else:
            actions = self.game_flow_actions(include_extra_delay=True)
            targets = self.build_action_timeline(actions, extra_delay=0.0)
        adb_path = self.adb_path.get().strip() or "adb"
        serial = self.device_serial.get().strip()
        self.status.set("Capturing Game preview...")

        def worker():
            try:
                png = self.adb_screencap_png_direct(adb_path, serial)
                with Image.open(io.BytesIO(png)) as img:
                    screen_image = img.convert("RGB")
                preview_image, lines = self.render_game_flow_preview_image(screen_image, actions, targets)
                self.event_queue.put(("game_preview", (preview_image, lines)))
            except Exception as exc:
                self.event_queue.put(("error", ("Game Preview", str(exc))))

        threading.Thread(target=worker, daemon=True).start()

    def show_game_flow_preview(self, payload):
        preview_image, lines = payload
        window = tk.Toplevel(self)
        window.title("Game Flow Preview")
        window.geometry("960x820")
        frame = ttk.Frame(window, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        display_image = preview_image.copy()
        display_image.thumbnail((920, 610), Image.LANCZOS)
        photo = ImageTk.PhotoImage(display_image)
        image_label = ttk.Label(frame, image=photo)
        image_label.image = photo
        image_label.pack(anchor=tk.CENTER)
        ttk.Label(frame, text=f"Game actions: {len(lines)}").pack(anchor=tk.W, pady=(10, 4))
        text = tk.Text(frame, height=10, wrap=tk.NONE)
        text.pack(fill=tk.BOTH, expand=True)
        text.insert(tk.END, "\n".join(lines))
        text.configure(state=tk.DISABLED)
        self.status.set("Game preview ready")

    def action_at_seconds(self, action):
        value = getattr(action, "at", None)
        if value is None or value == "":
            return None
        try:
            return max(0, float(value))
        except (TypeError, ValueError):
            return None

    def build_action_timeline(self, actions, extra_delay=0.0):
        extra_delay = max(0, float(extra_delay))
        use_recorded_times = any(self.action_at_seconds(action) is not None for action in actions)
        targets = []
        fallback_time = 0.0
        last_target = 0.0
        for idx, action in enumerate(actions):
            recorded_at = self.action_at_seconds(action)
            if use_recorded_times and recorded_at is not None:
                target = recorded_at + (idx * extra_delay)
            else:
                target = fallback_time
            if targets:
                target = max(last_target, target)
            targets.append(target)
            hold_seconds = max(0, int(action.hold_ms)) / 1000.0
            gap_seconds = max(0, float(action.delay))
            fallback_time = target + hold_seconds + gap_seconds + extra_delay
            last_target = target
        return targets

    def sleep_until(self, target_at):
        while not self.stop_event.is_set():
            remaining = target_at - time.perf_counter()
            if remaining <= 0:
                return
            if remaining > 0.1:
                time.sleep(0.05)
            elif remaining > 0.02:
                time.sleep(0.005)
            else:
                time.sleep(min(0.001, remaining))

    def run_timeline_action_sequence(self, actions, label, input_offset_ms=0, late_skip_ms=0, extra_delay=0.0, check_odd=True):
        actions = list(actions)
        targets = self.build_action_timeline(actions, extra_delay=extra_delay)
        base_at = time.perf_counter()
        input_offset = float(input_offset_ms) / 1000.0
        late_skip = float(late_skip_ms) / 1000.0
        self.log(f"{label} timeline start with {len(actions)} action(s), offset {input_offset_ms}ms")
        for idx, (action, target_seconds) in enumerate(zip(actions, targets), start=1):
            if self.stop_event.is_set():
                break
            scheduled_at = base_at + target_seconds
            send_at = scheduled_at - input_offset
            self.sleep_until(send_at)
            if self.stop_event.is_set():
                break
            if check_odd and self.run_odd_cards_if_visible():
                self.log(f"{label} interrupted by Odd Cards")
                break
            if self.popup_enabled.get() and self.popup_before_each_action.get():
                self.close_popup_if_found()
            late_by = max(0.0, time.perf_counter() - scheduled_at)
            if late_skip > 0 and late_by > late_skip:
                self.log(f"{label} skipped late action #{idx} by {late_by * 1000:.0f}ms")
                continue
            try:
                lag_seconds, lag_source = self.resolve_action_lag(action)
                if lag_seconds > 0:
                    self.log(f"Lag {lag_source} on {action.note or 'action'}: {lag_seconds:.2f}s")
                    self.sleep_interruptible(lag_seconds)
                if self.should_miss_action(action):
                    self.log(f"{label} {action.note or 'action'} test error skipped")
                    continue
                overlay_label = f"{label} #{idx} t+{target_seconds:.3f}s"
                x, y = self.execute_basic_action(action, overlay_label)
                if late_by > 0.02:
                    self.log(f"{label} {action.note or 'action'} at {x}, {y} late {late_by * 1000:.0f}ms")
                else:
                    self.log(f"{label} {action.note or 'action'} at {x}, {y}")
            except Exception as exc:
                self.log(f"{label} error: {exc}")
                break

    def run_action_sequence(self, actions, label, check_odd=True):
        for idx, action in enumerate(list(actions), start=1):
            if self.stop_event.is_set():
                break
            if check_odd and self.run_odd_cards_if_visible():
                self.log(f"{label} interrupted by Odd Cards")
                break
            if self.popup_enabled.get() and self.popup_before_each_action.get():
                self.close_popup_if_found()
            try:
                if self.should_miss_action(action):
                    self.log(f"{label} {action.note or 'action'} test error skipped")
                    self.sleep_interruptible(max(0, float(action.delay)))
                    continue
                x, y = self.execute_basic_action(action, f"{label} #{idx}")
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
        self.run_action_sequence(self.exact_actions(self.lobby_actions), "Lobby")

    def run_lobby_if_visible(self):
        if not self.is_lobby_visible():
            return False
        self.log("Lobby image found")
        self.run_lobby_actions()
        return True

    def is_target_item_visible(self):
        return self.locate_target_item_image() is not None

    def locate_target_item_image(self):
        if not self.item_enabled.get():
            return None
        template = self.item_template.get().strip()
        if not template:
            return None
        return self.locate_template(template, self.read_float(self.item_threshold, 0.84, 0, 1))

    def locate_game_ready_image(self):
        template = self.game_ready_template.get().strip()
        if not template:
            return None
        return self.locate_template(template, self.read_float(self.game_ready_threshold, 0.84, 0, 1))

    def wait_for_game_ready(self):
        if not self.game_ready_enabled.get():
            return True
        template = self.game_ready_template.get().strip()
        if not template:
            self.log("Game ready sync skipped: no ready image")
            return True
        timeout = self.read_float(self.game_ready_timeout, 30.0, 0)
        threshold = self.read_float(self.game_ready_threshold, 0.84, 0, 1)
        poll_interval = self.read_float(self.game_ready_poll, 0.03, 0.01)
        if cv2 is None or np is None or Image is None:
            self.log("Game ready sync skipped: install opencv-python and Pillow")
            return True
        template_path = self.resolve_template_path(template)
        if not template_path.exists():
            self.log(f"Game ready sync skipped: image not found {template_path}")
            return True
        template_image = cv2.imread(str(template_path), cv2.IMREAD_COLOR)
        if template_image is None:
            self.log(f"Game ready sync skipped: cannot read {template_path}")
            return True
        template_h, template_w = template_image.shape[:2]
        deadline = time.perf_counter() + timeout if timeout > 0 else None
        started_at = time.perf_counter()
        self.log("Waiting for game ready image...")
        while not self.stop_event.is_set():
            screen = self.capture_screen_bgr()
            if screen is not None:
                screen_h, screen_w = screen.shape[:2]
                if template_h <= screen_h and template_w <= screen_w:
                    result = cv2.matchTemplate(screen, template_image, cv2.TM_CCOEFF_NORMED)
                    _, score, _, max_loc = cv2.minMaxLoc(result)
                    if score >= threshold:
                        x = max_loc[0] + template_w // 2
                        y = max_loc[1] + template_h // 2
                        elapsed = time.perf_counter() - started_at
                        self.log(f"Game ready image found at {x}, {y} match {score:.2f} after {elapsed:.2f}s")
                        return True
            if deadline is not None and time.perf_counter() >= deadline:
                self.log("Game ready sync timeout; skipping game flow to avoid mistimed input")
                return False
            self.sleep_interruptible(poll_interval)
        return False

    def press_item_target_button_if_set(self):
        x = self.read_int(self.item_target_button_x, 0, 0)
        y = self.read_int(self.item_target_button_y, 0, 0)
        radius = 0
        if x <= 0 and y <= 0:
            return False
        tap_x, tap_y = self.resolve_action_point(TapAction(x=x, y=y, radius=radius))
        self.adb_tap_with_label(tap_x, tap_y, "Item target button")
        if radius > 0:
            self.log(f"Pressed target button at {tap_x}, {tap_y} within radius {radius}")
        else:
            self.log(f"Pressed target button at {tap_x}, {tap_y}")
        return True

    def run_item_target_flow(self):
        if self.item_start_actions:
            label = self.item_process_name.get().strip() or "Item"
            self.run_action_sequence(self.exact_actions(self.item_start_actions), label)
            self.log("Item flow finished")
            return True
        if self.press_item_target_button_if_set():
            self.log("Item target button finished")
            return True
        return False

    def run_game_after_item_flow(self):
        return True

    def run_game_actions_now(self):
        self.status.set("Game flow controls were removed from Lobby Cycle.")

    def run_item_gate(self):
        return self.wait_for_target_item_cycle(require_lobby_gone=False)

    def close_popup_stack(self):
        if not self.active_popup_rules(include_single=False):
            return 0
        max_passes = self.read_int(self.popup_post_run_passes, 5, 1)
        closed_count = 0
        for _ in range(max_passes):
            if self.stop_event.is_set():
                break
            if not self.close_first_popup_rule(include_single=False):
                break
            closed_count += 1
        if closed_count > 0:
            self.log(f"Closed {closed_count} popup/confirm screen(s)")
        return closed_count

    def wait_for_lobby_cycle(self, timeout_seconds):
        poll = self.read_float(self.cycle_poll_seconds, 1.0, 0.1)
        deadline = time.perf_counter() + timeout_seconds if timeout_seconds > 0 else None
        while not self.stop_event.is_set():
            if self.run_odd_cards_if_visible():
                self.sleep_interruptible(poll)
            closed_count = self.close_popup_stack()
            if closed_count > 0:
                self.sleep_interruptible(poll)
                continue
            if self.close_mystery_box_if_visible():
                self.sleep_interruptible(poll)
                continue
            if self.is_lobby_visible():
                return True
            if deadline is not None and time.perf_counter() >= deadline:
                return False
            self.sleep_interruptible(poll)
        return False

    def wait_for_target_item_cycle(self, require_lobby_gone=False):
        if not self.item_enabled.get():
            self.log("Cycle item wait skipped: Item Gate is disabled")
            return False
        if not self.item_template.get().strip():
            self.log("Cycle item wait skipped: no target image")
            return False
        poll = self.read_float(self.cycle_poll_seconds, 1.0, 0.1)
        timeout = self.read_float(self.cycle_target_timeout, 120.0, 0)
        confirm_count = self.read_int(self.cycle_target_confirm_count, 2, 1)
        deadline = time.perf_counter() + timeout if timeout > 0 else None
        target_hits = 0
        lobby_has_left = not require_lobby_gone
        target_scan_started_at = time.perf_counter() if lobby_has_left else None
        last_lobby_wait_log = 0.0
        last_target_wait_log = 0.0
        self.log("Waiting for target item...")
        while not self.stop_event.is_set():
            if self.run_odd_cards_if_visible():
                self.sleep_interruptible(poll)
                continue
            if not lobby_has_left:
                if self.is_lobby_visible():
                    target_hits = 0
                    now = time.perf_counter()
                    if now - last_lobby_wait_log >= 2.0:
                        self.log("Still on lobby; waiting before scanning item target")
                        last_lobby_wait_log = now
                    if deadline is not None and now >= deadline:
                        self.log("Target item wait timeout while still on lobby")
                        return False
                    self.sleep_interruptible(poll)
                    continue
                lobby_has_left = True
                target_scan_started_at = time.perf_counter()
                self.log("Lobby image is gone; scanning item target image")
            if target_scan_started_at is not None:
                elapsed_since_scan = time.perf_counter() - target_scan_started_at
                if elapsed_since_scan < 1.0:
                    self.log(f"Waiting 1.0s after lobby before accepting item target ({elapsed_since_scan:.2f}s)")
                    self.sleep_interruptible(min(poll, 0.2))
                    continue
            target_match = self.locate_target_item_image()
            if target_match:
                target_hits += 1
                score, x, y = target_match
                if target_hits < confirm_count:
                    self.log(f"Target item candidate {target_hits}/{confirm_count} at {x}, {y} match {score:.2f}")
                    self.sleep_interruptible(poll)
                    continue
                self.log(f"Target item found at {x}, {y} match {score:.2f}; running item flow")
                self.save_debug_screenshot("debug_item_target_found.png")
                if not self.run_item_target_flow():
                    self.log("Target item found but no item flow recorded")
                    return False
                return True
            target_hits = 0
            now = time.perf_counter()
            if now - last_target_wait_log >= 2.0:
                self.log("Item target not found yet; still waiting")
                last_target_wait_log = now
            if deadline is not None and time.perf_counter() >= deadline:
                self.log("Target item wait timeout")
                return False
            self.sleep_interruptible(poll)
        return False

    def locate_finish_image(self):
        if not self.finish_enabled.get():
            return None
        template = self.finish_template.get().strip()
        if not template:
            return None
        return self.locate_template(template, self.read_float(self.finish_threshold, 0.84, 0, 1))

    def press_finish_button(self, match_x=None, match_y=None):
        x = self.read_int(self.finish_button_x, 0, 0)
        y = self.read_int(self.finish_button_y, 0, 0)
        radius = 0
        if x <= 0 and y <= 0:
            if match_x is None or match_y is None:
                return False
            x, y = match_x, match_y
        tap_x, tap_y = self.resolve_action_point(TapAction(x=x, y=y, radius=radius))
        self.adb_tap_with_label(tap_x, tap_y, "Finish return")
        self.log(f"Pressed finish return at {tap_x}, {tap_y}")
        return True

    def run_finish_flow(self, match_x=None, match_y=None):
        if self.finish_actions:
            label = self.finish_process_name.get().strip() or "Finish"
            self.run_action_sequence(self.exact_actions(self.finish_actions), label)
            return True
        return self.press_finish_button(match_x, match_y)

    def locate_mystery_box_image(self):
        if not self.mystery_box_enabled.get():
            return None
        template = self.mystery_box_template.get().strip()
        if not template:
            return None
        return self.locate_template(template, self.read_float(self.mystery_box_threshold, 0.84, 0, 1))

    def press_mystery_box_button(self, match_x=None, match_y=None):
        x = self.read_int(self.mystery_box_button_x, 0, 0)
        y = self.read_int(self.mystery_box_button_y, 0, 0)
        radius = 0
        if x <= 0 and y <= 0:
            if match_x is None or match_y is None:
                return False
            x, y = match_x, match_y
        tap_x, tap_y = self.resolve_action_point(TapAction(x=x, y=y, radius=radius))
        self.adb_tap_with_label(tap_x, tap_y, "Mystery box")
        self.log(f"Pressed mystery box button at {tap_x}, {tap_y}")
        return True

    def run_mystery_box_flow(self, match_x=None, match_y=None):
        if self.mystery_box_actions:
            label = self.mystery_box_process_name.get().strip() or "Mystery Box"
            self.run_action_sequence(self.exact_actions(self.mystery_box_actions), label)
            return True
        return self.press_mystery_box_button(match_x, match_y)

    def close_mystery_box_if_visible(self):
        match = self.locate_mystery_box_image()
        if not match:
            return False
        score, x, y = match
        self.log(f"Mystery box found at {x}, {y} match {score:.2f}")
        if not self.run_mystery_box_flow(x, y):
            self.log("Mystery box found but no flow recorded")
            return False
        return True

    def locate_odd_cards_trigger(self):
        if not self.odd_cards_enabled.get():
            return None
        template = self.odd_cards_trigger_template.get().strip()
        if not template:
            return None
        return self.locate_template(template, self.read_float(self.odd_cards_threshold, 0.84, 0, 1))

    def locate_odd_cards_trigger_on_screen(self, screen):
        if not self.odd_cards_enabled.get():
            return None
        template = self.odd_cards_trigger_template.get().strip()
        if not template:
            return None
        return self.locate_template_on_screen(screen, template, self.read_float(self.odd_cards_threshold, 0.84, 0, 1))

    def odd_cards_area_is_valid(self):
        x1 = self.read_int(self.odd_cards_area_x1, 0, 0)
        y1 = self.read_int(self.odd_cards_area_y1, 0, 0)
        x2 = self.read_int(self.odd_cards_area_x2, 0, 0)
        y2 = self.read_int(self.odd_cards_area_y2, 0, 0)
        cols = max(1, int(self.config_data["odd_cards"].get("cols", 3)))
        rows = max(1, int(self.config_data["odd_cards"].get("rows", 2)))
        return abs(x2 - x1) >= cols * 20 and abs(y2 - y1) >= rows * 20

    def odd_card_cells(self, screen=None):
        x1 = min(self.odd_cards_area_x1.get(), self.odd_cards_area_x2.get())
        y1 = min(self.odd_cards_area_y1.get(), self.odd_cards_area_y2.get())
        x2 = max(self.odd_cards_area_x1.get(), self.odd_cards_area_x2.get())
        y2 = max(self.odd_cards_area_y1.get(), self.odd_cards_area_y2.get())
        cols = max(1, int(self.config_data["odd_cards"].get("cols", 3)))
        rows = max(1, int(self.config_data["odd_cards"].get("rows", 2)))
        if screen is not None:
            height, width = screen.shape[:2]
            x1, x2 = max(0, x1), min(width, x2)
            y1, y2 = max(0, y1), min(height, y2)
        cell_w = (x2 - x1) / cols
        cell_h = (y2 - y1) / rows
        cells = []
        for row in range(rows):
            for col in range(cols):
                left = round(x1 + col * cell_w)
                top = round(y1 + row * cell_h)
                right = round(x1 + (col + 1) * cell_w)
                bottom = round(y1 + (row + 1) * cell_h)
                cx = round((left + right) / 2)
                cy = round((top + bottom) / 2)
                cells.append({"box": (left, top, right, bottom), "center": (cx, cy)})
        return cells

    def odd_card_foreground(self, crop):
        h, w = crop.shape[:2]
        mx = max(1, int(w * 0.12))
        my = max(1, int(h * 0.10))
        inner = crop[my:max(my + 1, h - my), mx:max(mx + 1, w - mx)]
        if inner.size == 0:
            inner = crop
        hsv = cv2.cvtColor(inner, cv2.COLOR_BGR2HSV)
        gray = cv2.cvtColor(inner, cv2.COLOR_BGR2GRAY)
        mask = (((hsv[:, :, 1] > 40) & (hsv[:, :, 2] > 80)) | (gray < 105)).astype("uint8")
        kernel = np.ones((3, 3), np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        component_count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        keep = np.zeros_like(mask)
        for label in range(1, component_count):
            area = stats[label, cv2.CC_STAT_AREA]
            if area < 20:
                continue
            x = stats[label, cv2.CC_STAT_LEFT]
            y = stats[label, cv2.CC_STAT_TOP]
            width = stats[label, cv2.CC_STAT_WIDTH]
            height = stats[label, cv2.CC_STAT_HEIGHT]
            touches_edge = x < 3 or y < 3 or x + width > mask.shape[1] - 3 or y + height > mask.shape[0] - 3
            if touches_edge and area < 200:
                continue
            keep[labels == label] = 1
        ys, xs = np.where(keep > 0)
        if len(xs) == 0:
            return None, None
        pad = 8
        left = max(0, int(xs.min()) - pad)
        top = max(0, int(ys.min()) - pad)
        right = min(inner.shape[1], int(xs.max()) + pad + 1)
        bottom = min(inner.shape[0], int(ys.max()) + pad + 1)
        return inner[top:bottom, left:right], keep[top:bottom, left:right]

    def odd_card_letterbox(self, image, mask, size=64):
        h, w = image.shape[:2]
        if h <= 0 or w <= 0:
            return None, None
        scale = min(size / w, size / h)
        new_w = max(1, round(w * scale))
        new_h = max(1, round(h * scale))
        resized = cv2.resize(image, (new_w, new_h), interpolation=cv2.INTER_AREA)
        resized_mask = cv2.resize(mask, (new_w, new_h), interpolation=cv2.INTER_NEAREST)
        canvas = np.full((size, size, 3), 245, dtype=np.uint8)
        mask_canvas = np.zeros((size, size), dtype=np.uint8)
        left = (size - new_w) // 2
        top = (size - new_h) // 2
        canvas[top:top + new_h, left:left + new_w] = resized
        mask_canvas[top:top + new_h, left:left + new_w] = resized_mask
        return canvas, mask_canvas

    def odd_card_feature(self, screen, box):
        left, top, right, bottom = box
        if right <= left or bottom <= top:
            return None
        crop = screen[top:bottom, left:right]
        if crop.size == 0:
            return None
        foreground, mask = self.odd_card_foreground(crop)
        if foreground is None or mask is None:
            return None
        resized, resized_mask = self.odd_card_letterbox(foreground, mask, 64)
        if resized is None or resized_mask is None:
            return None
        hsv = cv2.cvtColor(resized, cv2.COLOR_BGR2HSV)
        gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
        hist = cv2.calcHist([hsv], [0, 1], resized_mask, [16, 8], [0, 180, 0, 256]).flatten()
        hist = hist / (np.linalg.norm(hist) + 1e-6)
        edges = cv2.Canny(gray, 50, 150)
        edges = (edges * (resized_mask > 0)).astype("uint8")
        edge_small = cv2.resize(edges, (16, 16), interpolation=cv2.INTER_AREA).astype("float32").flatten() / 255.0
        mask_small = cv2.resize(resized_mask, (16, 16), interpolation=cv2.INTER_AREA).astype("float32").flatten() / 255.0
        vertical = resized_mask.mean(axis=1).astype("float32")
        vertical = vertical / (np.linalg.norm(vertical) + 1e-6)
        horizontal = resized_mask.mean(axis=0).astype("float32")
        horizontal = horizontal / (np.linalg.norm(horizontal) + 1e-6)
        return np.concatenate([hist * 1.2, edge_small * 0.8, mask_small * 1.3, vertical * 1.2, horizontal * 0.4])

    def find_odd_card_pair(self, screen):
        if screen is None or not self.odd_cards_area_is_valid():
            return None
        cells = self.odd_card_cells(screen)
        if len(cells) < 6:
            return None
        features = [self.odd_card_feature(screen, cell["box"]) for cell in cells]
        if any(feature is None for feature in features):
            return None
        distances = {}
        for i, j in itertools.combinations(range(len(features)), 2):
            distances[(i, j)] = float(np.linalg.norm(features[i] - features[j]))

        def dist(i, j):
            return distances[(min(i, j), max(i, j))]

        best_pair = None
        best_score = None
        indices = list(range(len(features)))
        for pair in itertools.combinations(indices, 2):
            other = [idx for idx in indices if idx not in pair]
            within_pair = dist(pair[0], pair[1])
            within_other_values = [dist(a, b) for a, b in itertools.combinations(other, 2)]
            within_other = sum(within_other_values) / max(1, len(within_other_values))
            between_values = [dist(a, b) for a in pair for b in other]
            between = sum(between_values) / max(1, len(between_values))
            score = between - (within_other * 1.2) - (within_pair * 0.35)
            if best_score is None or score > best_score:
                best_pair = pair
                best_score = score
        if best_pair is None or best_score is None:
            return None
        return list(best_pair), best_score

    def odd_card_compare_crop(self, screen, box):
        left, top, right, bottom = box
        if right <= left or bottom <= top:
            return None
        crop = screen[top:bottom, left:right]
        if crop.size == 0:
            return None
        h, w = crop.shape[:2]
        mx = max(1, int(w * 0.10))
        my = max(1, int(h * 0.10))
        inner = crop[my:max(my + 1, h - my), mx:max(mx + 1, w - mx)]
        if inner.size == 0:
            inner = crop
        gray = cv2.cvtColor(inner, cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, (48, 48), interpolation=cv2.INTER_AREA)

    def odd_card_change_scores(self, before_screen, after_screen, cells):
        scores = []
        for cell in cells:
            before = self.odd_card_compare_crop(before_screen, cell["box"])
            after = self.odd_card_compare_crop(after_screen, cell["box"])
            if before is None or after is None:
                scores.append(1.0)
                continue
            diff = cv2.absdiff(before, after)
            scores.append(float(diff.mean()) / 255.0)
        return scores

    def press_odd_card(self, idx, cells, label):
        if idx < 0 or idx >= len(cells):
            return False
        hold_ms = self.read_int(self.odd_cards_tap_hold_ms, 120, 0)
        x, y = cells[idx]["center"]
        if hold_ms > 0:
            self.adb_hold_with_label(x, y, hold_ms, f"{label} card {idx + 1}")
        else:
            self.adb_tap_with_label(x, y, f"{label} card {idx + 1}")
        self.log(f"{label}: pressed card {idx + 1} at {x}, {y} for {hold_ms}ms")
        return True

    def tap_odd_card_pair(self, indices, cells, click_gap, label, before_screen=None):
        tapped = []
        if len(indices) < 2:
            return tapped
        first_idx, second_idx = indices[0], indices[1]
        if not self.press_odd_card(first_idx, cells, label):
            return tapped
        tapped.append(first_idx)
        self.sleep_interruptible(click_gap)
        if before_screen is None:
            self.log(f"{label}: missing before-screen; cannot verify first card")
            return tapped
        after_first = self.capture_screen_bgr()
        if after_first is None:
            return tapped
        scores = self.odd_card_change_scores(before_screen, after_first, cells)
        try:
            threshold = max(0.01, float(self.config_data["odd_cards"].get("change_threshold", 0.08)))
        except (TypeError, ValueError):
            threshold = 0.08
        first_score = scores[first_idx] if first_idx < len(scores) else 0
        max_score = max(scores or [0])
        other_changed = [
            idx for idx, score in enumerate(scores)
            if idx != first_idx and score >= max(threshold, first_score * 0.55)
        ]
        score_text = ", ".join(f"{idx + 1}:{score:.2f}" for idx, score in enumerate(scores))
        self.log(f"{label}: change after first [{score_text}]")
        if first_score < threshold and max_score < threshold:
            self.log(f"{label}: first card did not visibly change; restarting")
            return tapped
        if len(other_changed) >= 3:
            self.log(f"{label}: board changed after first card; assuming wrong pick/new set, restarting")
            return tapped
        if self.press_odd_card(second_idx, self.odd_card_cells(after_first), label):
            tapped.append(second_idx)
            self.sleep_interruptible(click_gap)
        return tapped

    def run_odd_cards_if_visible(self):
        if not self.odd_cards_enabled.get():
            return False
        if not self.odd_cards_area_is_valid():
            return False
        screen = self.capture_screen_bgr()
        if screen is None:
            return False
        trigger = self.locate_odd_cards_trigger_on_screen(screen)
        try:
            fallback_score = max(0, float(self.config_data["odd_cards"].get("fallback_score", 0.35)))
        except (TypeError, ValueError):
            fallback_score = 0.35
        pending_result = None
        if not trigger:
            pending_result = self.find_odd_card_pair(screen)
            if not pending_result or pending_result[1] < fallback_score:
                return False
            self.log(f"Odd Cards trigger not found, but board score {pending_result[1]:.3f} matched fallback")
        max_attempts = self.read_int(self.odd_cards_rounds, 10, 1)
        click_gap = self.read_float(self.odd_cards_click_gap, 0.6, 0)
        round_wait = max(0, float(self.config_data["odd_cards"].get("round_wait_seconds", 0.8)))
        self.log(f"Odd Cards board found; solving until clear, max {max_attempts} try/tries")
        for attempt_index in range(max_attempts):
            if self.stop_event.is_set():
                break
            if attempt_index > 0:
                screen = self.capture_screen_bgr()
                if screen is None:
                    return True
                trigger = self.locate_odd_cards_trigger_on_screen(screen)
                pending_result = None
                if not trigger:
                    pending_result = self.find_odd_card_pair(screen)
                    if not pending_result or pending_result[1] < fallback_score:
                        self.log("Odd Cards cleared")
                        return True
            result = pending_result or self.find_odd_card_pair(screen)
            if not result:
                self.log("Odd Cards could not identify a pair; skipping")
                return True
            pending_result = None
            indices, score = result
            cells = self.odd_card_cells(screen)
            self.log(f"Odd Cards try {attempt_index + 1}: tapping cards {indices[0] + 1}, {indices[1] + 1} score {score:.3f}")
            try:
                self.tap_odd_card_pair(indices, cells, click_gap, f"Odd Cards try {attempt_index + 1}", screen)
            except Exception as exc:
                self.log(f"Odd Cards tap error: {exc}")
                return True
            self.sleep_interruptible(round_wait)
        if not self.stop_event.is_set():
            self.log("Odd Cards max tries reached; continuing checks")
        return True

    def wait_for_finish_cycle(self):
        if not self.finish_enabled.get():
            self.log("Finish image disabled; waiting for lobby return")
            return self.wait_for_lobby_cycle(self.read_float(self.cycle_game_timeout, 600.0, 0))
        if not self.finish_template.get().strip():
            self.log("Finish image skipped: no finish image")
            return self.wait_for_lobby_cycle(self.read_float(self.cycle_game_timeout, 600.0, 0))
        poll = self.read_float(self.cycle_poll_seconds, 1.0, 0.1)
        timeout = self.read_float(self.cycle_game_timeout, 600.0, 0)
        deadline = time.perf_counter() + timeout if timeout > 0 else None
        self.log("Waiting for finish image...")
        while not self.stop_event.is_set():
            if self.run_odd_cards_if_visible():
                self.sleep_interruptible(poll)
            self.close_popup_stack()
            match = self.locate_finish_image()
            if match:
                score, x, y = match
                self.log(f"Finish image found at {x}, {y} match {score:.2f}")
                self.run_finish_flow(x, y)
                self.sleep_interruptible(poll)
                self.run_odd_cards_if_visible()
                self.close_popup_stack()
                return True
            if deadline is not None and time.perf_counter() >= deadline:
                self.log("Finish wait timeout")
                return False
            self.sleep_interruptible(poll)
        return False

    def run_lobby_cycle(self):
        loop_count = self.read_int(self.loop_count, 0, 0)
        poll = self.read_float(self.cycle_poll_seconds, 1.0, 0.1)
        game_timeout = self.read_float(self.cycle_game_timeout, 600.0, 0)
        completed_loops = 0

        try:
            self.log("Lobby cycle started: lobby -> item target -> item flow -> finish -> lobby")
            while not self.stop_event.is_set():
                self.log("Waiting for lobby image...")
                if not self.wait_for_lobby_cycle(game_timeout):
                    if self.stop_event.is_set():
                        break
                    self.log("Lobby image wait timeout; retrying lobby check")
                    continue

                self.log("Lobby image found; running lobby action sequence")
                if self.lobby_actions:
                    self.run_action_sequence(self.exact_actions(self.lobby_actions), "Lobby")
                else:
                    self.log("No lobby flow recorded")
                if self.stop_event.is_set():
                    break

                if self.item_enabled.get() and self.item_template.get().strip():
                    self.log("Lobby actions finished; waiting for item target image before item flow")
                    if not self.wait_for_target_item_cycle(require_lobby_gone=True):
                        if self.stop_event.is_set():
                            break
                        self.log("Item target was not confirmed; restarting from lobby image check")
                        continue
                else:
                    self.log("Item target disabled or missing; cannot continue cycle")
                    continue

                if self.stop_event.is_set():
                    break

                self.log("Item flow done; checking odd cards before finish")
                if self.run_odd_cards_if_visible():
                    self.sleep_interruptible(poll)
                if self.close_popup_stack() > 0:
                    self.sleep_interruptible(poll)

                if not self.wait_for_finish_cycle():
                    if self.stop_event.is_set():
                        break
                    self.log("Finish was not confirmed; restarting from lobby image check")
                    continue

                self.log("Finish flow done; checking mystery box and waiting for lobby")
                if self.close_mystery_box_if_visible():
                    self.sleep_interruptible(poll)

                if not self.wait_for_lobby_cycle(game_timeout):
                    if self.stop_event.is_set():
                        break
                    self.log("Return-to-lobby wait timeout; restarting from lobby image check")
                    continue

                completed_loops += 1
                self.log(f"Completed cycle {completed_loops}")
                if loop_count > 0 and completed_loops >= loop_count:
                    break
                self.sleep_interruptible(poll)

            if loop_count > 0 and completed_loops >= loop_count:
                self.log("Lobby cycle completed")
            else:
                self.log("Stopped" if self.stop_event.is_set() else "Lobby cycle completed")
        except Exception as exc:
            self.log(f"Lobby cycle error: {exc}")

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
                for idx, action in enumerate(actions, start=1):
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
                    if self.popup_enabled.get() and self.popup_before_each_action.get():
                        self.close_popup_if_found()
                    if missed:
                        self.log(f"Missed {action.note or 'action'} by rule ({action.miss_pct}%)")
                    else:
                        tap_x, tap_y = self.execute_basic_action(action, f"Main #{idx}")
                        if action.hold_ms > 0:
                            self.log(f"{action.note or 'hold'} hold {tap_x}, {tap_y} for {action.hold_ms}ms")
                        elif action.radius > 0:
                            self.log(f"{action.note or 'tap'} tap {tap_x}, {tap_y} within radius {action.radius}")
                    planned_at += max(0, float(action.delay))
                if not self.stop_event.is_set() and self.popup_enabled.get() and self.popup_post_run_enabled.get():
                    closed_count = self.close_post_run_popups()
                    if closed_count > 0:
                        planned_at = time.perf_counter()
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
        self.is_process_recording = False
        if self.record_listener:
            self.record_listener.stop()
        if self.lobby_record_listener:
            self.lobby_record_listener.stop()
        if self.item_record_listener:
            self.item_record_listener.stop()
        if self.process_record_listener:
            self.process_record_listener.stop()
        self.process_record_started_at = None
        self.destroy_live_overlay()
        self.save_config()
        self.destroy()

    def resolve_template_path(self, template_path):
        path = Path(template_path)
        if not path.is_absolute():
            path = APP_DIR / path
        return path

    def capture_screen_bgr(self):
        if cv2 is None or np is None or Image is None:
            self.log("Image match skipped: install opencv-python and Pillow")
            return None
        screenshot = self.adb.screencap_png()
        with Image.open(io.BytesIO(screenshot)) as img:
            return cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)

    def locate_template_on_screen(self, screen, template_path, threshold):
        if screen is None:
            return None
        path = self.resolve_template_path(template_path)
        if not path.exists():
            return None
        template = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if template is None:
            return None
        screen_h, screen_w = screen.shape[:2]
        template_h, template_w = template.shape[:2]
        if template_h > screen_h or template_w > screen_w:
            return None
        result = cv2.matchTemplate(screen, template, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)
        if max_val < threshold:
            return None
        return max_val, max_loc[0] + template_w // 2, max_loc[1] + template_h // 2

    def locate_template(self, template_path, threshold):
        screen = self.capture_screen_bgr()
        return self.locate_template_on_screen(screen, template_path, threshold)

    def config_popup_rule(self):
        if not self.popup_enabled.get():
            return None
        template = self.popup_template.get().strip()
        if not template:
            return None
        return PopupRule(
            template_path=template,
            threshold=self.read_float(self.popup_threshold, 0.84, 0, 1),
            close_x=self.read_int(self.popup_close_x, 0, 0),
            close_y=self.read_int(self.popup_close_y, 0, 0),
            enabled=True,
            note="popup",
        )

    def active_popup_rules(self, include_single=True):
        if not self.popup_enabled.get():
            return []
        rules = []
        if include_single:
            single_rule = self.config_popup_rule()
            if single_rule is not None:
                rules.append(single_rule)
        for rule in self.popup_rules:
            if rule.enabled and rule.template_path.strip():
                rules.append(rule)
        return rules

    def popup_rule_close_point(self, rule, match_x, match_y):
        if rule.close_x > 0 or rule.close_y > 0:
            return rule.close_x, rule.close_y
        return match_x, match_y

    def find_first_popup_rule_match(self, include_single=True):
        rules = self.active_popup_rules(include_single=include_single)
        if not rules:
            return None
        screen = self.capture_screen_bgr()
        if screen is None:
            return None
        for rule in rules:
            threshold = max(0, min(1, float(rule.threshold)))
            match = self.locate_template_on_screen(screen, rule.template_path, threshold)
            if match:
                score, match_x, match_y = match
                return rule, score, match_x, match_y
        return None

    def close_first_popup_rule(self, include_single=True):
        match = self.find_first_popup_rule_match(include_single=include_single)
        if not match:
            return False
        rule, score, match_x, match_y = match
        close_x, close_y = self.popup_rule_close_point(rule, match_x, match_y)
        self.adb_tap_with_label(close_x, close_y, f"Close popup {Path(rule.template_path).name}")
        self.log(f"Closed popup {Path(rule.template_path).name} at {close_x}, {close_y} match {score:.2f}")
        self.sleep_interruptible(float(self.config_data["popup"]["cooldown_seconds"]))
        return True

    def close_post_run_popups(self):
        rules = self.active_popup_rules(include_single=False)
        if not rules:
            return 0
        wait_seconds = self.read_float(self.popup_post_run_wait, 0.6, 0)
        max_passes = self.read_int(self.popup_post_run_passes, 5, 1)
        if wait_seconds > 0:
            self.sleep_interruptible(wait_seconds)
        closed_count = 0
        for _ in range(max_passes):
            if self.stop_event.is_set():
                break
            if not self.close_first_popup_rule(include_single=False):
                break
            closed_count += 1
        if closed_count > 0:
            self.log(f"Post-run popup cleanup closed {closed_count} popup(s)")
        return closed_count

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
            if self.popup_enabled.get() and self.popup_before_each_action.get():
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
        return self.close_first_popup_rule(include_single=False)


if __name__ == "__main__":
    app = AutomationStudio()
    app.mainloop()
