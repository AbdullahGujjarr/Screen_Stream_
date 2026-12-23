"""Desktop Screen Recorder - GUI, global hotkeys, camera bubble, area capture, screenshots.

Hotkeys (work even while the app is in the background):
    F9  Start / Stop          F10  Pause / Resume
    F8  Camera on / off       F7   Mic mute / unmute
    F6  Screenshot
    Also: Ctrl+Alt + R start, P pause, S stop, C camera, M mic, X screenshot
"""
import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

# Capture real pixels on high-DPI screens (must happen before any window exists)
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

import keyboard
import mss
import mss.tools
import soundcard as sc

from overlays import AreaSelector, CameraBubble, RegionBorder, countdown, exclude_from_capture
from recorder import Recorder, list_microphones, list_monitors

APP_NAME = "Screen Recorder"
APP_VERSION = "1.0.0"
FROZEN = getattr(sys, "frozen", False)  # True when running as the installed .exe


def _known_folder(guid, fallback):
    """Real location of the user's Videos/Pictures folder (follows OneDrive / moved folders)."""
    try:
        import uuid
        from ctypes import wintypes
        g = uuid.UUID(guid).bytes_le
        buf = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.c_char_p(g), 0, None, ctypes.byref(buf)) == 0:
            path = buf.value
            ctypes.windll.ole32.CoTaskMemFree(buf)
            if path:
                return path
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), fallback)


if FROZEN:
    # Installed app: never write into the install folder; use the normal per-user folders.
    DATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
    OUT_DIR = os.path.join(_known_folder("{18989B1D-99B5-455B-841C-AB7C74E4DDFC}", "Videos"), APP_NAME)
    SHOT_DIR = os.path.join(_known_folder("{33E28130-4E1E-4676-835A-98395C3BC3BB}", "Pictures"), APP_NAME)
else:
    DATA_DIR = os.path.dirname(os.path.abspath(__file__))
    OUT_DIR = os.path.join(DATA_DIR, "recordings")
    SHOT_DIR = os.path.join(DATA_DIR, "screenshots")
os.makedirs(DATA_DIR, exist_ok=True)
APP_DIR = DATA_DIR
SETTINGS = os.path.join(DATA_DIR, "settings.json")

# One function key per action: never pressed while typing, so they can't get mixed up.
FKEYS = {"shot": "f6", "mute": "f7", "camera": "f8", "toggle_rec": "f9", "pause": "f10"}

HOTKEYS = {
    "start": "ctrl+alt+r", "pause": "ctrl+alt+p", "stop": "ctrl+alt+s",
    "camera": "ctrl+alt+c", "mute": "ctrl+alt+m", "shot": "ctrl+alt+x",
}
QUALITY = {"High (CRF 18)": 18, "Very high (CRF 14)": 14, "Balanced (CRF 23)": 23}
CAM_SIZES = {"Small": 180, "Medium": 260, "Large": 360, "Extra large": 480}
DEFAULT_MIC = "Windows default (auto: headset when plugged in)"

BG, PANEL, FG, MUTED = "#1e1f24", "#2a2c33", "#f2f2f2", "#9aa0aa"
RED, AMBER, GREEN, BLUE = "#e5484d", "#f5a524", "#30a46c", "#3b82f6"


class App:
    def __init__(self, root):
        self.root = root
        self.rec = None
        self.state = "idle"  # idle | countdown | recording | paused | saving
        self.events = queue.Queue()
        self.bubble = None
        self.region = None        # (x, y, w, h) inside the chosen screen, None = full screen
        self.border = None
        self.last_file = None
        self.mic_muted = False
        self._last_key = {}

        root.title(APP_NAME)
        try:
            base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
            root.iconbitmap(default=os.path.join(base, "assets", "icon.ico"))
        except Exception:
            pass
        root.configure(bg=BG)
        root.resizable(False, False)
        root.attributes("-topmost", True)
        self._style()
        self._build()
        self._load_settings()
        self._register_hotkeys()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(300, lambda: exclude_from_capture(root))  # this panel never appears in videos
        root.after(100, self._poll)

    # ---------------- UI ----------------
    def _style(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, fieldbackground=PANEL, font=("Segoe UI", 10))
        s.configure("TCheckbutton", background=BG, foreground=FG)
        s.map("TCheckbutton", background=[("active", BG)])
        s.configure("TLabelframe", background=BG, bordercolor="#3a3d46")
        s.configure("TLabelframe.Label", background=BG, foreground=MUTED, font=("Segoe UI", 9, "bold"))
        s.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=FG, arrowcolor=FG)
        s.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", FG)])

    def _btn(self, parent, text, color, cmd, width=9, small=False):
        return tk.Button(parent, text=text, command=cmd, bg=color, fg="white", activebackground=color,
                         activeforeground="white", relief="flat", width=width, cursor="hand2",
                         font=("Segoe UI", 9 if small else 11, "bold"), pady=3 if small else 6,
                         disabledforeground="#cfcfcf")

    def _build(self):
        pad = {"padx": 12, "pady": 4}
        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=12, pady=(10, 4))
        self.dot = tk.Label(top, text="●", fg=MUTED, bg=BG, font=("Segoe UI", 16))
        self.dot.pack(side="left")
        self.timer = tk.Label(top, text="00:00:00", fg=FG, bg=BG, font=("Consolas", 22, "bold"))
        self.timer.pack(side="left", padx=8)
        self.status = tk.Label(top, text="Ready", fg=MUTED, bg=BG, font=("Segoe UI", 10))
        self.status.pack(side="right")

        btns = tk.Frame(self.root, bg=BG)
        btns.pack(**pad)
        self.b_start = self._btn(btns, "● Start  F9", RED, self.start, width=11)
        self.b_pause = self._btn(btns, "❚❚ Pause  F10", AMBER, self.toggle_pause, width=12)
        self.b_stop = self._btn(btns, "■ Stop  F9", "#4b4f5a", self.stop, width=11)
        for b in (self.b_start, self.b_pause, self.b_stop):
            b.pack(side="left", padx=4)

        tools = tk.Frame(self.root, bg=BG)
        tools.pack(**pad)
        self.b_cam = self._btn(tools, "📷 Camera  F8", BLUE, self.toggle_camera, width=13, small=True)
        self.b_mute = self._btn(tools, "🎤 Mic on  F7", "#4b4f5a", self.toggle_mute, width=13, small=True)
        self.b_shot = self._btn(tools, "📸 Shot  F6", "#4b4f5a", self.screenshot, width=11, small=True)
        for b in (self.b_cam, self.b_mute, self.b_shot):
            b.pack(side="left", padx=4)

        # level meters
        meters = tk.Frame(self.root, bg=BG)
        meters.pack(fill="x", padx=16, pady=(2, 4))
        self.meter = {}
        for i, name in enumerate(("Mic", "Sound")):
            tk.Label(meters, text=name, fg=MUTED, bg=BG, font=("Segoe UI", 8), width=6, anchor="w").grid(row=i, column=0)
            c = tk.Canvas(meters, width=330, height=8, bg=PANEL, highlightthickness=0)
            c.grid(row=i, column=1, pady=2)
            self.meter[name] = (c, c.create_rectangle(0, 0, 0, 8, fill=GREEN, width=0))

        # --- video
        vf = ttk.LabelFrame(self.root, text="VIDEO")
        vf.pack(fill="x", **pad)
        self.monitors = list_monitors()
        self.mon_names = [f"Screen {i} ({m['width']}x{m['height']})" for i, m in enumerate(self.monitors) if i > 0]
        if len(self.monitors) > 2:
            self.mon_names.append(f"All screens ({self.monitors[0]['width']}x{self.monitors[0]['height']})")
        self.v_mon = tk.StringVar(value=self.mon_names[0])
        self.v_fps = tk.StringVar(value="30")
        self.v_quality = tk.StringVar(value="High (CRF 18)")
        self.v_cursor = tk.BooleanVar(value=True)
        self.v_clicks = tk.BooleanVar(value=True)
        self._row(vf, 0, "Screen", ttk.Combobox(vf, textvariable=self.v_mon, values=self.mon_names, state="readonly", width=30))
        area = tk.Frame(vf, bg=BG)
        self.area_lbl = tk.Label(area, text="Full screen", fg=FG, bg=BG, width=17, anchor="w")
        self.area_lbl.pack(side="left")
        self.b_area = tk.Button(area, text="Select area", command=self.select_area, bg=PANEL, fg=FG, relief="flat", cursor="hand2")
        self.b_area.pack(side="left", padx=2)
        self.b_full = tk.Button(area, text="Full", command=self.clear_area, bg=PANEL, fg=FG, relief="flat", cursor="hand2")
        self.b_full.pack(side="left", padx=2)
        self._row(vf, 1, "Area", area)
        self._row(vf, 2, "FPS", ttk.Combobox(vf, textvariable=self.v_fps, values=["24", "30", "60"], state="readonly", width=30))
        self._row(vf, 3, "Quality", ttk.Combobox(vf, textvariable=self.v_quality, values=list(QUALITY), state="readonly", width=30))
        ttk.Checkbutton(vf, text="Show mouse cursor", variable=self.v_cursor).grid(row=4, column=1, sticky="w", pady=1)
        ttk.Checkbutton(vf, text="Highlight mouse clicks", variable=self.v_clicks).grid(row=5, column=1, sticky="w", pady=1)
        self.v_mon.trace_add("write", lambda *a: self.clear_area())

        # --- audio
        af = ttk.LabelFrame(self.root, text="AUDIO")
        af.pack(fill="x", **pad)
        self.v_mic = tk.BooleanVar(value=True)
        self.v_sys = tk.BooleanVar(value=True)
        self.v_mic_dev = tk.StringVar(value=DEFAULT_MIC)
        ttk.Checkbutton(af, text="Record my voice (microphone / headset)", variable=self.v_mic).grid(row=0, column=0, columnspan=2, sticky="w", padx=6, pady=1)
        self._row(af, 1, "Mic", ttk.Combobox(af, textvariable=self.v_mic_dev, values=[DEFAULT_MIC] + list_microphones(), state="readonly", width=30))
        ttk.Checkbutton(af, text="Record computer sound (speaker / headphones)", variable=self.v_sys).grid(row=2, column=0, columnspan=2, sticky="w", padx=6, pady=1)
        self.dev_info = tk.Label(af, text="", fg=MUTED, bg=BG, font=("Segoe UI", 8), justify="left", wraplength=380)
        self.dev_info.grid(row=3, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 4))
        self._refresh_devices()

        # --- camera
        cf = ttk.LabelFrame(self.root, text="CAMERA")
        cf.pack(fill="x", **pad)
        self.v_cam_idx = tk.StringVar(value="0")
        self.v_cam_shape = tk.StringVar(value="circle")
        self.v_cam_size = tk.StringVar(value="Medium")
        self.v_cam_pos = tk.StringVar(value="bottom-right")
        self._row(cf, 0, "Camera #", ttk.Combobox(cf, textvariable=self.v_cam_idx, values=["0", "1", "2"], state="readonly", width=30))
        self._row(cf, 1, "Shape", ttk.Combobox(cf, textvariable=self.v_cam_shape, values=list(CameraBubble.SHAPES), state="readonly", width=30))
        self._row(cf, 2, "Size", ttk.Combobox(cf, textvariable=self.v_cam_size, values=list(CAM_SIZES), state="readonly", width=30))
        self._row(cf, 3, "Starts at", ttk.Combobox(cf, textvariable=self.v_cam_pos, values=["bottom-right", "bottom-left", "top-right", "top-left"], state="readonly", width=30))
        tk.Label(cf, text="Drag the bubble to move it · mouse wheel = resize · right-click = options",
                 fg=MUTED, bg=BG, font=("Segoe UI", 8)).grid(row=4, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 4))
        for v in (self.v_cam_shape, self.v_cam_size):
            v.trace_add("write", lambda *a: self._apply_bubble_style())

        # --- options
        of = ttk.LabelFrame(self.root, text="OPTIONS")
        of.pack(fill="x", **pad)
        self.v_countdown = tk.BooleanVar(value=True)
        self.v_hide = tk.BooleanVar(value=False)
        ttk.Checkbutton(of, text="3-second countdown before recording", variable=self.v_countdown).grid(row=0, column=0, sticky="w", padx=6, pady=1)
        ttk.Checkbutton(of, text="Minimise this panel while recording (use hotkeys)", variable=self.v_hide).grid(row=1, column=0, sticky="w", padx=6, pady=1)

        # --- footer
        ft = tk.Frame(self.root, bg=BG)
        ft.pack(fill="x", padx=12, pady=(4, 10))
        hk = ("F9  Start / Stop      F10 Pause / Resume\n"
              "F8  Camera on / off   F7  Mic mute / unmute\n"
              "F6  Screenshot\n"
              "Also: Ctrl+Alt + R start · P pause · S stop · C camera · M mic · X screenshot")
        tk.Label(ft, text=hk, fg=MUTED, bg=BG, font=("Consolas", 9), justify="left").pack(anchor="w")
        tk.Label(ft, text=f"Videos: {OUT_DIR}", fg=MUTED, bg=BG, font=("Segoe UI", 8)).pack(anchor="w")
        row = tk.Frame(ft, bg=BG)
        row.pack(anchor="w", pady=(6, 0))
        for text, cmd in (("Open recordings", lambda: self.open_dir(OUT_DIR)),
                          ("Open screenshots", lambda: self.open_dir(SHOT_DIR)),
                          ("▶ Play last video", self.play_last)):
            tk.Button(row, text=text, command=cmd, bg=PANEL, fg=FG, relief="flat", activebackground="#3a3d46",
                      activeforeground=FG, cursor="hand2").pack(side="left", padx=(0, 6))

        self.config_widgets = [w for f in (vf, af, of) for w in f.winfo_children()
                               if isinstance(w, (ttk.Combobox, ttk.Checkbutton))] + [self.b_area, self.b_full]
        self._set_state("idle")

    def _row(self, parent, r, label, widget):
        ttk.Label(parent, text=label, foreground=MUTED).grid(row=r, column=0, sticky="w", padx=6, pady=1)
        widget.grid(row=r, column=1, sticky="w", padx=6, pady=1)

    def _refresh_devices(self):
        if self.state != "idle":
            return
        try:
            self.dev_info.config(text=f"Current mic: {sc.default_microphone().name}\nCurrent output: {sc.default_speaker().name}")
        except Exception:
            pass
        self.root.after(3000, self._refresh_devices)

    # ---------------- settings ----------------
    def _vars(self):
        return {"monitor": self.v_mon, "fps": self.v_fps, "quality": self.v_quality, "cursor": self.v_cursor,
                "clicks": self.v_clicks, "mic": self.v_mic, "sys": self.v_sys, "mic_dev": self.v_mic_dev,
                "cam_idx": self.v_cam_idx, "cam_shape": self.v_cam_shape, "cam_size": self.v_cam_size,
                "cam_pos": self.v_cam_pos, "countdown": self.v_countdown, "hide": self.v_hide}

    def _load_settings(self):
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        for k, v in self._vars().items():
            if k in data:
                if k == "monitor" and data[k] not in self.mon_names:
                    continue
                try:
                    v.set(data[k])
                except Exception:
                    pass

    def _save_settings(self):
        try:
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump({k: v.get() for k, v in self._vars().items()}, f, indent=2)
        except Exception:
            pass

    # ---------------- hotkeys ----------------
    def _register_hotkeys(self):
        try:
            for name, combo in list(HOTKEYS.items()) + list(FKEYS.items()):
                keyboard.add_hotkey(combo, lambda n=name, c=combo: self._key(n, c))
        except Exception as e:
            messagebox.showwarning("Hotkeys", f"Could not register global hotkeys:\n{e}")

    def _key(self, action, combo):
        """Runs in the keyboard hook thread. Ignore auto-repeat while a key is held down."""
        now = time.monotonic()
        if now - self._last_key.get(combo, 0) < 0.4:
            return
        self._last_key[combo] = now
        self.events.put(action)

    def toggle_recording(self):
        if self.state == "idle":
            self.start()
        elif self.state in ("recording", "paused"):
            self.stop()

    def _poll(self):
        actions = {"start": self.start, "pause": self.toggle_pause, "stop": self.stop,
                   "toggle_rec": self.toggle_recording,
                   "camera": self.toggle_camera, "mute": self.toggle_mute, "shot": self.screenshot}
        while not self.events.empty():
            ev = self.events.get()
            if ev in actions:
                actions[ev]()
            elif ev[0] == "saved":
                self._on_saved(ev[1])
            elif ev[0] == "error":
                self._after_recording()
                messagebox.showerror("Recording failed", str(ev[1]))
            elif ev[0] == "status":
                self.status.config(text=ev[1])
        if self.rec and self.state in ("recording", "paused"):
            t = int(self.rec.elapsed())
            self.timer.config(text=f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}")
            if self.state == "paused":
                self.dot.config(fg=AMBER if int(self.rec.elapsed() * 2) % 2 == 0 else BG)
            mic, snd = self.rec.levels()
            self._meter("Mic", 0 if self.mic_muted else mic)
            self._meter("Sound", snd)
        else:
            self._meter("Mic", 0)
            self._meter("Sound", 0)
        self.root.after(100, self._poll)

    def _meter(self, name, level):
        c, bar = self.meter[name]
        level = min(1.0, level * 1.5)
        c.coords(bar, 0, 0, int(330 * level), 8)
        c.itemconfig(bar, fill=RED if level > 0.9 else AMBER if level > 0.6 else GREEN)

    # ---------------- area ----------------
    def _mon_index(self):
        return 0 if self.v_mon.get().startswith("All") else int(self.v_mon.get().split()[1])

    def select_area(self):
        if self.state != "idle":
            return
        mon = self.monitors[self._mon_index()]
        self.root.withdraw()
        self.root.after(200, lambda: AreaSelector(self.root, mon, self._area_chosen))

    def _area_chosen(self, region):
        self.root.deiconify()
        if region:
            self.region = region
            self.area_lbl.config(text=f"Area {region[2]}x{region[3]}")

    def clear_area(self):
        self.region = None
        self.area_lbl.config(text="Full screen")

    # ---------------- camera / mic / screenshot ----------------
    def toggle_camera(self):
        if self.bubble:
            self.bubble.close()
            return
        self.bubble = CameraBubble(self.root, int(self.v_cam_idx.get()), CAM_SIZES[self.v_cam_size.get()],
                                   self.v_cam_shape.get(), self.v_cam_pos.get(), on_close=self._bubble_closed)
        self.b_cam.config(text="📷 Camera off  F8", bg="#4b4f5a")
        if self.region and self.state in ("recording", "paused"):
            mon = self.monitors[self._mon_index()]
            x, y, w, h = self.region
            self.root.after(100, lambda: self.bubble and self.bubble.keep_inside(mon["left"] + x, mon["top"] + y, w, h))

    def _bubble_closed(self):
        self.bubble = None
        self.b_cam.config(text="📷 Camera  F8", bg=BLUE)

    def _apply_bubble_style(self):
        if self.bubble:
            self.bubble.shape = self.v_cam_shape.get()
            self.bubble.set_size(CAM_SIZES[self.v_cam_size.get()])

    def toggle_mute(self):
        self.mic_muted = not self.mic_muted
        if self.rec:
            self.rec.set_mic_muted(self.mic_muted)
        self.b_mute.config(text="🔇 Mic muted  F7" if self.mic_muted else "🎤 Mic on  F7",
                           bg=RED if self.mic_muted else "#4b4f5a")

    def screenshot(self):
        os.makedirs(SHOT_DIR, exist_ok=True)
        mon = dict(self.monitors[self._mon_index()])
        if self.region:
            x, y, w, h = self.region
            mon = {"left": mon["left"] + x, "top": mon["top"] + y, "width": w, "height": h}
        path = os.path.join(SHOT_DIR, f"Screenshot_{datetime.now():%Y-%m-%d_%H-%M-%S}.png")
        try:
            with mss.MSS() as s:
                img = s.grab(mon)
                mss.tools.to_png(img.rgb, img.size, output=path)
            self._flash(f"Screenshot saved ✓")
        except Exception as e:
            messagebox.showerror("Screenshot", str(e))

    def _flash(self, text):
        old = self.status.cget("text")
        self.status.config(text=text, fg=GREEN)
        self.root.after(1800, lambda: self.status.config(text=old if self.status.cget("text") == text else self.status.cget("text"), fg=MUTED))

    # ---------------- recording ----------------
    def start(self):
        if self.state != "idle":
            return
        self._save_settings()
        if self.v_countdown.get():
            self._set_state("countdown")
            countdown(self.root, 3, self._begin)
        else:
            self._begin()

    def _begin(self):
        mic_dev = self.v_mic_dev.get()
        self.rec = Recorder(
            OUT_DIR, monitor_index=self._mon_index(), fps=int(self.v_fps.get()), crf=QUALITY[self.v_quality.get()],
            use_mic=self.v_mic.get(), mic_name=None if mic_dev == DEFAULT_MIC else mic_dev,
            use_system_audio=self.v_sys.get(), draw_cursor=self.v_cursor.get(),
            highlight_clicks=self.v_clicks.get(), region=self.region,
            on_status=lambda m: self.events.put(("status", m)))
        try:
            self.rec.start()
        except Exception as e:
            self.rec = None
            self._set_state("idle")
            messagebox.showerror("Could not start", str(e))
            return
        self.rec.set_mic_muted(self.mic_muted)
        if self.region:
            mon = self.monitors[self._mon_index()]
            x, y, w, h = self.region
            self.border = RegionBorder(self.root, mon["left"] + x, mon["top"] + y, w, h)
            if self.bubble:  # make sure the camera is inside the recorded area
                self.bubble.keep_inside(mon["left"] + x, mon["top"] + y, w, h)
        self._set_state("recording")
        info = []
        if self.rec.mic_device_name:
            info.append(f"Mic: {self.rec.mic_device_name}")
        if self.rec.speaker_device_name:
            info.append(f"Sound: {self.rec.speaker_device_name}")
        self.dev_info.config(text="\n".join(info + self.rec.warnings) or "No audio")
        if self.v_hide.get():
            self.root.iconify()

    def toggle_pause(self):
        if self.state == "recording":
            self.rec.pause()
            self._set_state("paused")
        elif self.state == "paused":
            self.rec.resume()
            self._set_state("recording")

    def stop(self):
        if self.state not in ("recording", "paused"):
            return
        self._set_state("saving")
        rec = self.rec

        def worker():
            try:
                self.events.put(("saved", rec.stop()))
            except Exception as e:
                self.events.put(("error", e))

        threading.Thread(target=worker, daemon=True).start()

    def _after_recording(self):
        if self.border:
            self.border.close()
            self.border = None
        self._set_state("idle")
        self.root.deiconify()
        self.root.after(4000, self._refresh_devices)

    def _on_saved(self, path):
        self.last_file = path
        self._after_recording()
        self.status.config(text="Saved ✓")
        self.dev_info.config(text=f"Saved: {os.path.basename(path)}")

    def _set_state(self, st):
        self.state = st
        idle = st == "idle"
        live = st in ("recording", "paused")
        self.b_start.config(state="normal" if idle else "disabled", bg=RED if idle else "#5a3033")
        self.b_pause.config(state="normal" if live else "disabled", text="▶ Resume  F10" if st == "paused" else "❚❚ Pause  F10")
        self.b_stop.config(state="normal" if live else "disabled")
        for w in self.config_widgets:
            try:
                if isinstance(w, ttk.Combobox):
                    w.config(state="readonly" if idle else "disabled")
                else:
                    w.config(state="normal" if idle else "disabled")
            except tk.TclError:
                pass
        self.dot.config(fg={"idle": MUTED, "countdown": AMBER, "recording": RED, "paused": AMBER, "saving": GREEN}[st])
        self.status.config(text={"idle": "Ready", "countdown": "Get ready...", "recording": "Recording",
                                 "paused": "Paused", "saving": "Saving..."}[st])
        if idle:
            self.timer.config(text="00:00:00")

    # ---------------- misc ----------------
    def open_dir(self, path):
        os.makedirs(path, exist_ok=True)
        os.startfile(path)

    def play_last(self):
        path = self.last_file
        if not path:
            files = sorted((f for f in os.listdir(OUT_DIR) if f.endswith(".mp4") and not f.startswith(".")),
                           reverse=True) if os.path.isdir(OUT_DIR) else []
            path = os.path.join(OUT_DIR, files[0]) if files else None
        if path and os.path.exists(path):
            os.startfile(path)
        else:
            messagebox.showinfo("No video yet", "You haven't recorded anything yet.")

    def on_close(self):
        if self.state in ("recording", "paused"):
            if not messagebox.askyesno("Recording", "A recording is running. Stop and save it before exiting?"):
                return
            try:
                self.rec.stop()
            except Exception as e:
                messagebox.showerror("Save failed", str(e))
        self._save_settings()
        if self.bubble:
            self.bubble.close()
        keyboard.unhook_all()
        self.root.destroy()


def _already_running():
    """Only one copy may run: two copies would fight over the hotkeys and the camera."""
    global _mutex
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "ScreenRecorder_SingleInstance_Mutex")
    return ctypes.windll.kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS


def _setup_logging():
    """pythonw has no console, so errors would vanish silently. Write them to app.log instead."""
    import sys
    import traceback
    log_path = os.path.join(APP_DIR, "app.log")
    if sys.stderr is None or sys.stdout is None:
        f = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stderr = sys.stderr or f
        sys.stdout = sys.stdout or f

    def report(exc, val, tb):
        traceback.print_exception(exc, val, tb)
        messagebox.showerror("Something went wrong", f"{val}\n\nDetails were saved to app.log")
    return report


def _selftest(out_dir):
    """`ScreenRecorder.exe --selftest <folder>`: records 3 s headless and writes selftest.json.
    Used to verify a build on a real PC without clicking through the UI."""
    import traceback
    res = {"version": APP_VERSION, "frozen": FROZEN}
    try:
        import recorder as R
        res["ffmpeg"] = os.path.exists(R.FFMPEG)
        res["monitors"] = len(list_monitors()) - 1
        res["mics"] = list_microphones()
        res["hw_encoder"] = R.hw_encoder_available()
        rec = Recorder(out_dir, monitor_index=1, fps=30, crf=23, use_mic=True, use_system_audio=True)
        rec.start()
        time.sleep(3)
        path = rec.stop()
        res.update(file=path, size=os.path.getsize(path), frames=rec.frames_written,
                   mic=rec.mic_device_name, speaker=rec.speaker_device_name, warnings=rec.warnings, ok=True)
    except Exception:
        res.update(ok=False, error=traceback.format_exc())
    with open(os.path.join(out_dir, "selftest.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2)


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        os.makedirs(sys.argv[2], exist_ok=True)
        _selftest(sys.argv[2])
        raise SystemExit
    report = _setup_logging()
    root = tk.Tk()
    if _already_running():
        root.withdraw()
        messagebox.showinfo("Screen Recorder", "Screen Recorder is already open.\n\n"
                            "Look for it on your screen or taskbar. If you just updated the app, "
                            "close the old window first and open it again.")
        raise SystemExit
    root.report_callback_exception = report
    App(root)
    root.mainloop()
