"""On-screen helper windows: live camera bubble, area selector, countdown, region border."""
import ctypes
import tkinter as tk

import cv2
import numpy as np
from PIL import Image, ImageTk

from recorder import Camera

KEY = "#010203"            # colour made fully transparent on screen
KEY_BGR = (3, 2, 1)
WDA_EXCLUDEFROMCAPTURE = 0x11


def exclude_from_capture(win):
    """Hide a Tk window from screen recordings/screenshots (still visible to you)."""
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


class CameraBubble:
    """A floating, always-on-top webcam window. It is a normal window on your screen, so it is
    recorded wherever you put it. Drag to move, mouse-wheel to resize, right-click for options."""

    SHAPES = ("circle", "rounded", "rectangle")

    def __init__(self, root, camera_index=0, size=260, shape="circle", corner="bottom-right", on_close=None):
        self.root = root
        self.size = size
        self.shape = shape
        self.on_close = on_close
        self.cam = Camera(camera_index)
        self.cam.start()
        self._photo = None
        self._last_src = None
        self._mask_cache = {}

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=KEY)
        self.win.attributes("-transparentcolor", KEY)
        self.label = tk.Label(self.win, bg=KEY, bd=0, highlightthickness=0, text="Starting camera...",
                              fg="white", font=("Segoe UI", 10))
        self.label.pack()
        self._place(corner)

        for w in (self.win, self.label):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<MouseWheel>", self._wheel)
            w.bind("<Button-3>", self._menu)
        self.menu = tk.Menu(self.win, tearoff=0)
        for sh in self.SHAPES:
            self.menu.add_command(label=f"Shape: {sh}", command=lambda s=sh: self.set_shape(s))
        self.menu.add_separator()
        for name, px in (("Small", 180), ("Medium", 260), ("Large", 360), ("Extra large", 480)):
            self.menu.add_command(label=f"Size: {name}", command=lambda p=px: self.set_size(p))
        self.menu.add_separator()
        self.menu.add_command(label="Mirror on/off", command=self.toggle_mirror)
        self.menu.add_command(label="Close camera", command=self.close)
        self._tick()

    # --- geometry
    def _dims(self):
        if self.shape == "rectangle":
            return self.size * 16 // 9, self.size
        return self.size, self.size

    def _place(self, corner):
        w, h = self._dims()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        m = 30
        x = m if "left" in corner else sw - w - m
        y = m if "top" in corner else sh - h - m - 50  # keep above the taskbar
        self.win.geometry(f"{w}x{h}+{x}+{y}")

    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y()

    def _drag_move(self, e):
        self.win.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _wheel(self, e):
        self.set_size(max(120, min(720, self.size + (20 if e.delta > 0 else -20))))

    def _menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def keep_inside(self, left, top, w, h, margin=20):
        """If the bubble is not fully inside the recorded area, move it to that area's
        bottom-right corner (shrinking it if the area is small) so it is always in the video."""
        if self.win is None:
            return
        self.win.update_idletasks()
        bw, bh = self._dims()
        if bw > w - 2 * margin or bh > h - 2 * margin:
            self.set_size(max(120, min(w, h) // 3))
            bw, bh = self._dims()
        x, y = self.win.winfo_x(), self.win.winfo_y()
        inside = left <= x and top <= y and x + bw <= left + w and y + bh <= top + h
        if not inside:
            self.win.geometry(f"+{left + w - bw - margin}+{top + h - bh - margin}")

    def set_size(self, px):
        x, y = self.win.winfo_x(), self.win.winfo_y()
        self.size = px
        w, h = self._dims()
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self._last_src = None

    def set_shape(self, shape):
        self.shape = shape
        self.set_size(self.size)

    def toggle_mirror(self):
        self.cam.mirror = not self.cam.mirror

    # --- rendering
    def _mask(self, w, h):
        key = (self.shape, w, h)
        if key not in self._mask_cache:
            m = np.zeros((h, w), np.uint8)
            if self.shape == "circle":
                cv2.circle(m, (w // 2, h // 2), min(w, h) // 2 - 1, 255, -1)
            elif self.shape == "rounded":
                r = min(w, h) // 6
                cv2.rectangle(m, (r, 0), (w - r, h), 255, -1)
                cv2.rectangle(m, (0, r), (w, h - r), 255, -1)
                for cx, cy in ((r, r), (w - r - 1, r), (r, h - r - 1), (w - r - 1, h - r - 1)):
                    cv2.circle(m, (cx, cy), r, 255, -1)
            else:
                m[:] = 255
            self._mask_cache[key] = m
        return self._mask_cache[key]

    def _render(self, frame):
        w, h = self._dims()
        fh, fw = frame.shape[:2]
        # centre-crop to the bubble's aspect ratio, then resize
        target = w / h
        if fw / fh > target:
            cw = int(fh * target)
            frame = frame[:, (fw - cw) // 2:(fw - cw) // 2 + cw]
        else:
            ch = int(fw / target)
            frame = frame[(fh - ch) // 2:(fh - ch) // 2 + ch]
        img = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
        mask = self._mask(w, h)
        img[mask == 0] = KEY_BGR
        # white ring around the edge
        inner = cv2.erode(np.pad(mask, 1), np.ones((7, 7), np.uint8))[1:-1, 1:-1]
        img[(mask > 0) & (inner == 0)] = (255, 255, 255)
        return ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))

    def _tick(self):
        if self.win is None:
            return
        f = self.cam.frame
        if f is not None and f is not self._last_src:
            self._last_src = f
            self._photo = self._render(f)
            self.label.configure(image=self._photo, text="")
        elif f is None and not self.cam.is_alive():
            # camera thread ended without ever giving a picture
            self.close()
            from tkinter import messagebox
            messagebox.showerror(
                "Camera could not start",
                "Your webcam did not open.\n\n"
                "• Close other apps that may be using it (Zoom, Teams, Skype, the Camera app, a browser tab).\n"
                "• Windows Settings > Privacy > Camera: turn ON 'Allow desktop apps to access your camera'.\n"
                "• If you have more than one camera, try another 'Camera #' in the app.")
            return
        self.win.after(15, self._tick)

    def close(self):
        if self.win is None:
            return
        self.cam.stop_event.set()
        self.win.destroy()
        self.win = None
        if self.on_close:
            self.on_close()


class AreaSelector:
    """Full-screen dimmed overlay: drag a rectangle to choose the area to record."""

    def __init__(self, root, monitor, callback):
        self.mon, self.callback = monitor, callback
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.35)
        self.win.geometry(f"{monitor['width']}x{monitor['height']}+{monitor['left']}+{monitor['top']}")
        self.c = tk.Canvas(self.win, bg="black", highlightthickness=0, cursor="crosshair")
        self.c.pack(fill="both", expand=True)
        self.c.create_text(monitor["width"] // 2, 60, fill="white", font=("Segoe UI", 22, "bold"),
                           text="Drag to select the area to record  ·  Esc to cancel")
        self.rect = None
        self.c.bind("<ButtonPress-1>", self._down)
        self.c.bind("<B1-Motion>", self._move)
        self.c.bind("<ButtonRelease-1>", self._up)
        self.win.bind("<Escape>", lambda e: self._finish(None))
        self.win.focus_force()

    def _down(self, e):
        self.x0, self.y0 = e.x, e.y
        self.rect = self.c.create_rectangle(e.x, e.y, e.x, e.y, outline="#ff3b3b", width=3, fill="white")

    def _move(self, e):
        if self.rect:
            self.c.coords(self.rect, self.x0, self.y0, e.x, e.y)

    def _up(self, e):
        x, y = min(self.x0, e.x), min(self.y0, e.y)
        w, h = abs(e.x - self.x0), abs(e.y - self.y0)
        self._finish((x, y, w, h) if w > 40 and h > 40 else None)

    def _finish(self, region):
        self.win.destroy()
        self.callback(region)


class RegionBorder:
    """Red dashed frame around the recording area (hidden from the recording itself)."""

    def __init__(self, root, left, top, w, h, color="#ff3b3b", t=3):
        self.wins = []
        for gx, gy, gw, gh in ((left - t, top - t, w + 2 * t, t), (left - t, top + h, w + 2 * t, t),
                               (left - t, top, t, h), (left + w, top, t, h)):
            win = tk.Toplevel(root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.configure(bg=color)
            win.geometry(f"{gw}x{gh}+{gx}+{gy}")
            exclude_from_capture(win)
            self.wins.append(win)

    def close(self):
        for w in self.wins:
            w.destroy()
        self.wins = []


def countdown(root, seconds, done):
    """Big 3-2-1 in the middle of the screen (not recorded), then calls done()."""
    win = tk.Toplevel(root)
    win.overrideredirect(True)
    win.attributes("-topmost", True)
    win.configure(bg=KEY)
    win.attributes("-transparentcolor", KEY)
    size = 220
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    win.geometry(f"{size}x{size}+{(sw - size) // 2}+{(sh - size) // 2}")
    c = tk.Canvas(win, width=size, height=size, bg=KEY, highlightthickness=0)
    c.pack()
    c.create_oval(4, 4, size - 4, size - 4, fill="#e5484d", outline="white", width=4)
    txt = c.create_text(size // 2, size // 2, fill="white", font=("Segoe UI", 90, "bold"))
    exclude_from_capture(win)

    def step(n):
        if n == 0:
            win.destroy()
            done()
            return
        c.itemconfig(txt, text=str(n))
        win.after(1000, step, n - 1)

    step(seconds)
