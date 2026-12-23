"""Core recording engine: screen + webcam overlay + microphone + system (speaker) audio."""
import ctypes
import os
import queue
import subprocess
import threading
import time
import warnings
import wave
from datetime import datetime

import cv2
import imageio_ffmpeg
import mss
import numpy as np
import soundcard as sc

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
SAMPLE_RATE = 48000
CHANNELS = 2
CHUNK = 1024
warnings.filterwarnings("ignore", message="data discontinuity")
import sys

_default_unraisable = sys.unraisablehook


def _quiet_unraisable(u):
    # dxcam's COM objects sometimes complain while being garbage-collected; harmless noise
    if "comtypes" in repr(getattr(u, "object", "")) or "_compointer_base" in repr(getattr(u, "object", "")):
        return
    _default_unraisable(u)


sys.unraisablehook = _quiet_unraisable
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # hide ffmpeg console window


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def cursor_pos():
    pt = _POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def mouse_buttons_down():
    gk = ctypes.windll.user32.GetAsyncKeyState
    return bool(gk(0x01) & 0x8000) or bool(gk(0x02) & 0x8000)


# Arrow-shaped mouse cursor (screen capture does not include the real cursor)
_CURSOR = np.array([[0, 0], [0, 17], [4, 13], [7, 20], [10, 19], [7, 12], [12, 12]], np.int32)


_HW = None


def hw_encoder_available():
    """True if Intel Quick Sync H.264 hardware encoding works on this PC (checked once)."""
    global _HW
    if _HW is None:
        r = subprocess.run([FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "color=s=640x360:d=0.2",
                            "-c:v", "h264_qsv", "-f", "null", "-"], capture_output=True, creationflags=NO_WINDOW)
        _HW = r.returncode == 0
    return _HW


_DX_CACHE = {}


class Grabber:
    """Screen capture. Uses DXGI Desktop Duplication (GPU) via dxcam in streaming mode,
    which delivers frames at the target FPS; falls back to mss (GDI, ~30 ms/frame)
    for 'all screens' or if DXGI is unavailable."""

    def __init__(self, monitor_index, fps, region=None):
        with mss.MSS() as s:
            mon = s.monitors[monitor_index]
        full_w, full_h = mon["width"], mon["height"]
        rx, ry, rw, rh = region or (0, 0, full_w, full_h)
        rw, rh = rw - rw % 2, rh - rh % 2  # H.264 needs even sizes
        self.left, self.top, self.width, self.height = mon["left"] + rx, mon["top"] + ry, rw, rh
        dx_region = (rx, ry, rx + rw, ry + rh)
        mon = {"left": self.left, "top": self.top, "width": rw, "height": rh}
        self.fps = fps
        self.dx = None
        self.sct = None
        if monitor_index > 0:
            try:
                import dxcam
                dx = _DX_CACHE.get(monitor_index)
                if dx is None:  # dxcam objects are reused, never released (avoids a COM crash)
                    dx = dxcam.create(output_idx=monitor_index - 1, output_color="BGRA")
                    _DX_CACHE[monitor_index] = dx
                if dx is not None and (dx.width, dx.height) == (full_w, full_h):
                    dx.start(region=dx_region, target_fps=fps, video_mode=True)
                    self.dx = dx
            except Exception:
                self.dx = None
        if self.dx is None:
            self.sct = mss.MSS()
            self.mon = mon
            self._next = time.perf_counter()

    def grab(self):
        """Blocks until the next frame is due, then returns it (BGRA numpy array)."""
        if self.dx is not None:
            return self.dx.get_latest_frame()
        # mss fallback: pace ourselves
        self._next += 1.0 / self.fps
        spare = self._next - time.perf_counter()
        if spare > 0:
            time.sleep(spare)
        else:
            self._next = time.perf_counter()
        img = self.sct.grab(self.mon)
        return np.frombuffer(img.raw, np.uint8).reshape(img.height, img.width, 4)

    def close(self):
        if self.dx is not None:
            try:
                self.dx.stop()
            except Exception:
                pass
            self.dx = None
        if self.sct is not None:
            self.sct.close()
            self.sct = None


def list_monitors():
    with mss.MSS() as s:
        return s.monitors  # [0] = all monitors combined, [1..] = individual


def list_microphones():
    try:
        return [m.name for m in sc.all_microphones(include_loopback=False)]
    except Exception:  # no audio devices / audio service off
        return []


class AudioTrack(threading.Thread):
    """Records one audio source (mic or speaker loopback) into a WAV file."""

    def __init__(self, device, path, rec):
        super().__init__(daemon=True)
        self.device, self.path, self.rec = device, path, rec
        self.error = None
        self.level = 0.0  # peak 0..1, for the level meter
        self.muted = False

    def run(self):
        try:
            with wave.open(self.path, "wb") as wf:
                wf.setnchannels(CHANNELS)
                wf.setsampwidth(2)
                wf.setframerate(SAMPLE_RATE)
                with self.device.recorder(samplerate=SAMPLE_RATE, channels=CHANNELS, blocksize=CHUNK) as r:
                    while not self.rec.stop_event.is_set():
                        data = r.record(numframes=None)  # everything available -> no gaps
                        if not len(data):
                            time.sleep(0.005)
                            continue
                        self.level = float(np.abs(data).max())
                        if self.rec.paused or not self.rec.started.is_set():
                            continue
                        if self.muted:
                            data = np.zeros_like(data)
                        pcm = np.clip(data, -1.0, 1.0)
                        wf.writeframes((pcm * 32767).astype(np.int16).tobytes())
        except Exception as e:  # device unplugged etc.
            self.error = e


class SilencePlayer(threading.Thread):
    """Plays inaudible silence so WASAPI loopback keeps delivering data
    (otherwise loopback stalls whenever nothing is playing -> audio drift)."""

    def __init__(self, speaker, stop_event):
        super().__init__(daemon=True)
        self.speaker, self.stop_event = speaker, stop_event

    def run(self):
        try:
            silence = np.zeros((CHUNK * 4, CHANNELS), np.float32)
            with self.speaker.player(samplerate=SAMPLE_RATE, channels=CHANNELS) as p:
                while not self.stop_event.is_set():
                    p.play(silence)
        except Exception:
            pass


class Camera(threading.Thread):
    def __init__(self, index=0):
        super().__init__(daemon=True)
        self.index = index
        self.frame = None
        self.stop_event = threading.Event()
        self.ok = False
        self.mirror = True

    def run(self):
        cap = cv2.VideoCapture(self.index, cv2.CAP_DSHOW)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))  # full frame rate at HD
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        self.ok = cap.isOpened()
        while self.ok and not self.stop_event.is_set():
            ok, f = cap.read()
            if ok:
                self.frame = cv2.flip(f, 1) if self.mirror else f  # mirror like a selfie view
            else:
                time.sleep(0.01)
        cap.release()


class Recorder:
    def __init__(self, out_dir, monitor_index=1, fps=30, crf=18, use_mic=True, mic_name=None,
                 use_system_audio=True, use_camera=False, camera_index=0,
                 camera_pos="bottom-right", camera_size=0.22, draw_cursor=True, on_status=None,
                 region=None, highlight_clicks=True):
        self.out_dir = out_dir
        self.monitor_index = monitor_index
        self.fps = fps
        self.crf = crf
        self.use_mic, self.mic_name = use_mic, mic_name
        self.use_system_audio = use_system_audio
        self.use_camera, self.camera_index = use_camera, camera_index
        self.camera_pos, self.camera_size = camera_pos, camera_size
        self.draw_cursor = draw_cursor
        self.region = region  # (x, y, w, h) inside the monitor, or None for full screen
        self.highlight_clicks = highlight_clicks
        self.mic_track = None
        self.sys_track = None
        self._click_until = 0.0
        self._click_pos = (0, 0)
        self.on_status = on_status or (lambda msg: None)

        self.stop_event = threading.Event()
        self.started = threading.Event()
        self.paused = False
        self._pause_started = 0.0
        self._paused_total = 0.0
        self._t0 = 0.0
        self.threads = []
        self.camera = None
        self.final_path = None
        self.frames_written = 0
        self.captured = 0
        self.video_ready = threading.Event()
        self.video_error = None
        self._end = None
        self.mic_device_name = None
        self.speaker_device_name = None

    # ---------- public API ----------
    def start(self):
        os.makedirs(self.out_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.tmp_base = os.path.join(self.out_dir, f".tmp_{stamp}")
        self.final_path = os.path.join(self.out_dir, f"Recording_{stamp}.mp4")
        self.video_path = self.tmp_base + "_video.mp4"
        self.audio_paths = []

        # Audio: the Windows *default* devices are re-read at every start, so plugging
        # in a headset (headphones + mic) is picked up automatically.
        # A PC without a microphone or speakers still records video (that track is just skipped).
        self.warnings = []
        if self.use_mic:
            try:
                mic = None
                if self.mic_name:
                    mic = next((m for m in sc.all_microphones() if m.name == self.mic_name), None)
                mic = mic or sc.default_microphone()
                if mic is None:
                    raise RuntimeError("no microphone")
                self.mic_device_name = mic.name
                p = self.tmp_base + "_mic.wav"
                self.audio_paths.append(p)
                self.mic_track = AudioTrack(mic, p, self)
                self.threads.append(self.mic_track)
            except Exception:
                self.warnings.append("No microphone found - recording without your voice.")
        if self.use_system_audio:
            try:
                spk = sc.default_speaker()
                if spk is None:
                    raise RuntimeError("no speaker")
                loop = sc.get_microphone(id=str(spk.id), include_loopback=True)
                self.speaker_device_name = spk.name
                p = self.tmp_base + "_system.wav"
                self.audio_paths.append(p)
                self.threads.append(SilencePlayer(spk, self.stop_event))
                self.sys_track = AudioTrack(loop, p, self)
                self.threads.append(self.sys_track)
            except Exception:
                self.warnings.append("No speaker/headphones found - recording without computer sound.")

        if self.use_camera:
            self.camera = Camera(self.camera_index)
            self.camera.start()

        self.video_thread = threading.Thread(target=self._video_loop, daemon=True)
        self.threads.append(self.video_thread)
        for t in self.threads:
            t.start()
        # Wait until capture + encoder (and webcam) are ready, so the video starts instantly.
        self.video_ready.wait(timeout=15)
        if self.camera:
            deadline = time.perf_counter() + 4
            while self.camera.frame is None and time.perf_counter() < deadline:
                time.sleep(0.02)
        if self.video_error:
            self.stop_event.set()
            if self.camera:
                self.camera.stop_event.set()
            raise RuntimeError(f"Could not start screen capture: {self.video_error}")
        self._t0 = time.perf_counter()
        self.started.set()

    def set_mic_muted(self, muted):
        if self.mic_track:
            self.mic_track.muted = muted

    def levels(self):
        return (self.mic_track.level if self.mic_track else 0.0,
                self.sys_track.level if self.sys_track else 0.0)

    def pause(self):
        if not self.paused:
            self.paused = True
            self._pause_started = time.perf_counter()

    def resume(self):
        if self.paused:
            self._paused_total += time.perf_counter() - self._pause_started
            self.paused = False

    def elapsed(self):
        if not self.started.is_set():
            return 0.0
        now = self._end or (self._pause_started if self.paused else time.perf_counter())
        return max(0.0, now - self._t0 - self._paused_total)

    def stop(self):
        """Stops recording and merges audio + video. Blocking; returns final file path."""
        if self.paused:
            self.resume()
        self._end = time.perf_counter()
        self.stop_event.set()
        for t in self.threads:
            t.join(timeout=10)
        if self.camera:
            self.camera.stop_event.set()
            self.camera.join(timeout=3)
        self.on_status("Saving video...")
        return self._mux()

    # ---------- internals ----------
    def _encoder_args(self):
        if hw_encoder_available():
            # Intel Quick Sync: encoding runs on the GPU, leaves the CPU free
            q = {14: 18, 18: 22, 23: 27}.get(self.crf, 22)
            return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", str(q), "-pix_fmt", "nv12"]
        return ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                "-crf", str(self.crf), "-pix_fmt", "yuv420p"]

    def _video_loop(self):
        """Capture thread: grabs frames at the target FPS and hands them to the encoder thread."""
        grabber = None
        try:
            grabber = Grabber(self.monitor_index, self.fps, self.region)
            w, h = grabber.width, grabber.height
            ff = subprocess.Popen(
                [FFMPEG, "-y", "-loglevel", "error",
                 "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{w}x{h}", "-r", str(self.fps), "-i", "-",
                 "-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0",
                 *self._encoder_args(), "-movflags", "+faststart", self.video_path],
                stdin=subprocess.PIPE, creationflags=NO_WINDOW)
            q = queue.Queue(maxsize=max(4, self.fps // 2))
            writer = threading.Thread(target=self._writer, args=(ff, q), daemon=True)
            writer.start()
            frame = self._compose(grabber.grab(), grabber)
        except Exception as e:
            self.video_error = e
            self.video_ready.set()
            if grabber:
                grabber.close()
            return
        self.video_ready.set()  # recording clock starts now
        self.started.wait()

        queued = 0
        try:
            while not self.stop_event.is_set():
                raw = grabber.grab()  # paced to the target FPS
                if self.paused or raw is None:
                    continue
                frame = self._compose(raw, grabber)
                self.captured += 1
                # Keep video length == real (un-paused) time: repeat the frame if we fell behind.
                due = int(self.elapsed() * self.fps) + 1
                if due > queued:
                    q.put((frame, due - queued))
                    queued = due
            # top up to the exact stop time so audio and video lengths match
            final = int(self.elapsed() * self.fps)
            if final > queued:
                q.put((frame, final - queued))
        except Exception as e:
            self.on_status(f"Video error: {e}")
        finally:
            q.put(None)
            writer.join()
            try:
                ff.stdin.close()
            except OSError:
                pass
            try:
                ff.wait(timeout=60)
            except subprocess.TimeoutExpired:
                ff.kill()
            grabber.close()

    def _writer(self, ff, q):
        """Encoder thread: pipes frames into ffmpeg so capture never waits on encoding."""
        broken = False
        while True:
            item = q.get()
            if item is None:
                return
            if broken:  # keep draining so the capture thread never blocks
                continue
            frame, count = item
            buf = memoryview(frame).cast("B")
            try:
                for _ in range(count):
                    ff.stdin.write(buf)
                    self.frames_written += 1
            except (BrokenPipeError, OSError, ValueError) as e:
                broken = True
                self.video_error = e
                self.on_status("Video encoder stopped unexpectedly")

    def _compose(self, raw, grabber):
        # dxcam already hands us a fresh copy; mss memory is read-only and must be copied
        frame = raw if (grabber.dx is not None and raw.flags.writeable) else np.array(raw, copy=True)
        if self.draw_cursor or self.highlight_clicks:
            x, y = cursor_pos()
            x, y = x - grabber.left, y - grabber.top
            scale = max(1.0, grabber.height / 1080)
            if self.highlight_clicks:
                now = time.perf_counter()
                if mouse_buttons_down():
                    self._click_until, self._click_pos = now + 0.35, (x, y)
                if now < self._click_until:  # yellow ring that lingers briefly after a click
                    cx, cy = self._click_pos if not mouse_buttons_down() else (x, y)
                    r = int(22 * scale)
                    cv2.circle(frame, (cx, cy), r, (0, 215, 255, 255), max(3, int(4 * scale)), cv2.LINE_AA)
            if self.draw_cursor and 0 <= x < grabber.width and 0 <= y < grabber.height:
                pts = (_CURSOR * scale).astype(np.int32) + (x, y)
                cv2.fillPoly(frame, [pts], (255, 255, 255, 255), cv2.LINE_AA)
                cv2.polylines(frame, [pts], True, (0, 0, 0, 255), max(1, int(scale)), cv2.LINE_AA)
        if self.camera is not None and self.camera.frame is not None:
            self._overlay_camera(frame, self.camera.frame)
        return frame

    def _overlay_camera(self, frame, cam):
        H, W = frame.shape[:2]
        if getattr(self, "_cam_src", None) is not cam:  # resize only when the webcam gives a new frame
            cw = int(W * self.camera_size)
            ch = int(cw * cam.shape[0] / cam.shape[1])
            self._cam_small = cv2.resize(cam, (cw, ch), interpolation=cv2.INTER_AREA)
            self._cam_src = cam
        small = self._cam_small
        ch, cw = small.shape[:2]
        m = int(W * 0.015)
        x = m if "left" in self.camera_pos else W - cw - m
        y = m if "top" in self.camera_pos else H - ch - m
        b = max(2, W // 640)
        frame[y - b:y + ch + b, x - b:x + cw + b, :3] = 255  # white border
        frame[y:y + ch, x:x + cw, :3] = small

    def _mux(self):
        if not os.path.exists(self.video_path) or self.frames_written == 0:
            raise RuntimeError(f"No video was recorded ({self.video_error or 'the recording was too short'}).")
        audio =[p for p in self.audio_paths if os.path.exists(p) and os.path.getsize(p) > 100]
        dur = f"{self.frames_written / self.fps:.3f}"
        pad = f"apad=whole_dur={dur},atrim=end={dur}"
        cmd = [FFMPEG, "-y", "-loglevel", "error", "-i", self.video_path]
        for p in audio:
            cmd += ["-i", p]
        if len(audio) == 0:
            cmd += ["-c", "copy"]
        elif len(audio) == 1:
            cmd += ["-filter_complex", f"[1:a]{pad}[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
        else:
            cmd += ["-filter_complex",
                    f"[1:a][2:a]amix=inputs=2:duration=longest:normalize=0,{pad}[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]
        cmd += ["-movflags", "+faststart", self.final_path]
        r = subprocess.run(cmd, capture_output=True, text=True, creationflags=NO_WINDOW)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "ffmpeg failed")
        for p in [self.video_path] + self.audio_paths:
            try:
                os.remove(p)
            except OSError:
                pass
        return self.final_path
