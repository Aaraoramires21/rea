import os
import queue
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field

import cv2
import mss
import numpy as np

from . import encoding
from .audio import AudioTrack
from .capture import ScreenSource
from .frames import ZoomController, draw_cursor
from .platform_win import NO_WINDOW_FLAGS, CursorReader, mouse_buttons_down


@dataclass
class Region:
    left: int
    top: int
    width: int
    height: int

    def as_mss(self):
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}

    def even(self):
        return Region(self.left, self.top, self.width - self.width % 2, self.height - self.height % 2)

    def clamped(self, bounds):
        left = max(self.left, bounds.left)
        top = max(self.top, bounds.top)
        right = min(self.left + self.width, bounds.left + bounds.width)
        bottom = min(self.top + self.height, bounds.top + bounds.height)
        return Region(left, top, max(right - left, 0), max(bottom - top, 0))


def monitor_regions():
    with mss.mss() as sct:
        return [Region(m["left"], m["top"], m["width"], m["height"]) for m in sct.monitors]


WARM_UP_FRAMES = 2


@dataclass
class RecordConfig:
    region: Region
    output_path: str
    fps: int = 60
    speed: float = 1.0
    quality: str = "maxima"
    encoder: str = "auto"
    show_cursor: bool = True
    highlight_cursor: bool = False
    show_clicks: bool = True
    cursor_scale: float = 1.0
    record_microphone: bool = False
    record_system_audio: bool = False
    microphone_name: str | None = None
    zoom: ZoomController = field(default_factory=ZoomController)


@dataclass
class CapturedFrame:
    image: np.ndarray
    cursor: object
    clicks: tuple
    timestamp: float
    repeat: int


def compose_frame(captured, region, config, dt):
    frame = captured.image
    cursor_xy = None
    if captured.cursor is not None:
        cursor_xy = (captured.cursor.x - region.left, captured.cursor.y - region.top)
        if config.show_cursor:
            draw_cursor(frame, captured.cursor, (region.left, region.top), config.cursor_scale,
                        config.highlight_cursor, captured.clicks)
    output = config.zoom.apply(frame, cursor_xy, dt)
    return output.copy() if output is frame and not frame.flags.owndata else output


class Recorder:
    def __init__(self, config, on_finished=None, on_error=None):
        self.config = config
        self.on_finished = on_finished
        self.on_error = on_error
        self.timing = encoding.plan_timing(config.fps, config.speed)
        self.encoder = encoding.resolve_encoder(config.encoder, config.quality)
        self._stop = threading.Event()
        self._paused = threading.Event()
        self._raw_queue = queue.Queue(maxsize=4)
        self._converted_queue = queue.Queue(maxsize=4)
        self._queue = queue.Queue(maxsize=4)
        self.capture_backend = None
        self._warm = threading.Event()
        self._go = threading.Event()
        self._recording = threading.Event()
        self.stage_seconds = {"grab": 0.0, "compose": 0.0, "convert": 0.0, "write": 0.0}
        self.stage_counts = {"grab": 0, "compose": 0, "convert": 0, "write": 0}
        self._workdir = tempfile.mkdtemp(prefix="telaviva-")
        self._video_tmp = os.path.join(self._workdir, "video" + encoding.container_extension(config.quality))
        self._stderr_path = os.path.join(self._workdir, "ffmpeg.log")
        self._process = None
        self._threads = []
        self._audio = []
        self._active_seconds = 0.0
        self._resumed_at = None
        self._lock = threading.Lock()
        self.dropped_frames = 0
        self.frames_written = 0
        self.region = None

    @property
    def paused(self):
        return self._paused.is_set()

    def elapsed(self):
        with self._lock:
            extra = 0.0 if self._resumed_at is None else time.perf_counter() - self._resumed_at
            return self._active_seconds + extra

    def start(self):
        with mss.mss() as sct:
            desktop = sct.monitors[0]
        bounds = Region(desktop["left"], desktop["top"], desktop["width"], desktop["height"])
        self.region = self.config.region.clamped(bounds).even()
        if self.region.width < 16 or self.region.height < 16:
            raise ValueError("A área escolhida é pequena demais.")
        command = encoding.encoder_command(
            self.region.width, self.region.height, self.timing, self.encoder, self.config.quality, self._video_tmp
        )
        self._stderr = open(self._stderr_path, "wb")
        self._process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._stderr,
            creationflags=NO_WINDOW_FLAGS,
        )
        self.config.zoom.reset()
        writer = threading.Thread(target=self._write_loop, daemon=True, name="writer")
        convert = threading.Thread(target=self._convert_loop, daemon=True, name="convert")
        process = threading.Thread(target=self._process_loop, daemon=True, name="process")
        capture = threading.Thread(target=self._capture_loop, daemon=True, name="capture")
        self._threads = [writer, convert, process, capture]
        writer.start()
        convert.start()
        process.start()
        capture.start()
        for kind, enabled in (("mic", self.config.record_microphone), ("system", self.config.record_system_audio)):
            if enabled:
                track = AudioTrack(kind, os.path.join(self._workdir, f"{kind}.wav"), self._paused, self._stop,
                                   self._recording, self.config.microphone_name if kind == "mic" else None)
                track.start()
                self._audio.append(track)
        self._warm.wait(timeout=20)
        for track in self._audio:
            track.ready.wait(timeout=5)
        with self._lock:
            self._resumed_at = time.perf_counter()
        self._recording.set()
        self._go.set()

    def pause(self):
        with self._lock:
            if self._resumed_at is not None:
                self._active_seconds += time.perf_counter() - self._resumed_at
                self._resumed_at = None
        self._paused.set()

    def resume(self):
        with self._lock:
            if self._resumed_at is None:
                self._resumed_at = time.perf_counter()
        self._paused.clear()

    def toggle_pause(self):
        if self.paused:
            self.resume()
        else:
            self.pause()
        return self.paused

    def stop(self):
        self._stop.set()
        self._paused.clear()
        self._go.set()
        threading.Thread(target=self._finish, daemon=True, name="finish").start()

    def _capture_loop(self):
        cursor_reader = CursorReader()
        interval = 1.0 / self.timing.capture_fps
        source = None
        try:
            source = ScreenSource(self.region)
            self.capture_backend = source.backend
            self._warm_up(source, cursor_reader)
            self._warm.set()
            self._go.wait()
            next_tick = time.perf_counter()
            while not self._stop.is_set():
                if self._paused.is_set():
                    time.sleep(0.02)
                    next_tick = time.perf_counter()
                    continue
                now = time.perf_counter()
                if now < next_tick:
                    time.sleep(min(next_tick - now, 0.004))
                    continue
                started = time.perf_counter()
                image = source.grab()
                self._measure("grab", started)
                need_cursor = self.config.show_cursor or self.config.zoom.active
                cursor = cursor_reader.read() if need_cursor else None
                clicks = mouse_buttons_down() if self.config.show_clicks else (False, False)
                due = int(self.elapsed() * self.timing.capture_fps) + 1 - self.frames_written
                next_tick += interval
                if next_tick < now - interval:
                    next_tick = now + interval
                if due <= 0:
                    continue
                if due > 1:
                    self.dropped_frames += due - 1
                self._raw_queue.put(CapturedFrame(image, cursor, clicks, now, due))
                self.frames_written += due
        except Exception as error:
            self._report(f"Erro na captura: {error}")
            self._stop.set()
        finally:
            self._warm.set()
            if source is not None:
                source.close()
            self._raw_queue.put(None)

    def _warm_up(self, source, cursor_reader):
        cursor = cursor_reader.read() if self.config.show_cursor else None
        captured = CapturedFrame(source.grab(), cursor, (False, False), time.perf_counter(), 1)
        frame = compose_frame(captured, self.region, self.config, 0.0)
        if encoding.input_pixel_format(self.config.quality) == "yuv420p":
            frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2YUV_I420)
        for _ in range(WARM_UP_FRAMES):
            self._process.stdin.write(frame.data)
        self.frames_written = WARM_UP_FRAMES

    def _process_loop(self):
        last = None
        try:
            while True:
                captured = self._raw_queue.get()
                if captured is None:
                    break
                dt = 0.0 if last is None else captured.timestamp - last
                last = captured.timestamp
                started = time.perf_counter()
                frame = compose_frame(captured, self.region, self.config, dt)
                self._measure("compose", started)
                self._converted_queue.put((frame, captured.repeat))
        except Exception as error:
            self._report(f"Erro ao preparar o vídeo: {error}")
            self._stop.set()
            while self._raw_queue.get() is not None:
                pass
        finally:
            self._converted_queue.put(None)

    def _convert_loop(self):
        to_yuv = encoding.input_pixel_format(self.config.quality) == "yuv420p"
        try:
            while True:
                item = self._converted_queue.get()
                if item is None:
                    break
                frame, repeat = item
                if to_yuv:
                    started = time.perf_counter()
                    frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2YUV_I420)
                    self._measure("convert", started)
                self._queue.put((frame, repeat))
        except Exception as error:
            self._report(f"Erro ao converter o vídeo: {error}")
            self._stop.set()
            while self._converted_queue.get() is not None:
                pass
        finally:
            self._queue.put(None)

    def _write_loop(self):
        stdin = self._process.stdin
        try:
            while True:
                item = self._queue.get()
                if item is None:
                    break
                frame, repeat = item
                data = frame.data
                started = time.perf_counter()
                for _ in range(repeat):
                    stdin.write(data)
                self._measure("write", started)
        except (BrokenPipeError, OSError):
            self._report("O codificador de vídeo parou: " + self._ffmpeg_log())
            self._stop.set()
            while self._queue.get() is not None:
                pass
        finally:
            try:
                stdin.close()
            except OSError:
                pass

    def _finish(self):
        for thread in self._threads:
            thread.join()
        for track in self._audio:
            track.join(timeout=5)
        code = self._process.wait()
        self._stderr.close()
        if code != 0 or not os.path.exists(self._video_tmp):
            self._report("Falha ao gerar o vídeo: " + self._ffmpeg_log())
            return
        final = self.config.output_path
        audio_files = [t.path for t in self._audio if t.error is None and t.frames > 0 and os.path.exists(t.path)]
        warnings = [t.error for t in self._audio if t.error]
        try:
            if audio_files:
                encoding.mux_audio(self._video_tmp, audio_files, self.config.speed, final)
            else:
                os.replace(self._video_tmp, final)
        except Exception as error:
            fallback = os.path.splitext(final)[0] + "-sem-audio" + encoding.container_extension(self.config.quality)
            os.replace(self._video_tmp, fallback)
            final = fallback
            warnings.append(f"áudio não foi adicionado ({error})")
        self._cleanup()
        if self.on_finished:
            self.on_finished(final, warnings)

    def _measure(self, stage, started):
        self.stage_seconds[stage] += time.perf_counter() - started
        self.stage_counts[stage] += 1

    def stage_report(self):
        return {stage: round(1000 * total / max(self.stage_counts[stage], 1), 2)
                for stage, total in self.stage_seconds.items()}

    def _ffmpeg_log(self):
        try:
            with open(self._stderr_path, "rb") as handle:
                return handle.read().decode("utf-8", "replace").strip()[-600:] or "sem detalhes"
        except OSError:
            return "sem detalhes"

    def _report(self, message):
        if self.on_error:
            self.on_error(message)

    def _cleanup(self):
        for name in os.listdir(self._workdir):
            try:
                os.remove(os.path.join(self._workdir, name))
            except OSError:
                pass
        try:
            os.rmdir(self._workdir)
        except OSError:
            pass


def take_screenshot(region, show_cursor=True, cursor_scale=1.0):
    with mss.mss() as sct:
        desktop = sct.monitors[0]
        bounds = Region(desktop["left"], desktop["top"], desktop["width"], desktop["height"])
        target = region.clamped(bounds)
        shot = sct.grab(target.as_mss())
    frame = np.frombuffer(shot.raw, dtype=np.uint8).reshape(target.height, target.width, 4).copy()
    if show_cursor:
        draw_cursor(frame, CursorReader().read(), (target.left, target.top), cursor_scale, False, (False, False))
    return frame


def save_png(frame, path):
    ok, data = cv2.imencode(".png", frame[:, :, :3])
    if not ok:
        raise RuntimeError("Não foi possível gerar o PNG")
    with open(path, "wb") as handle:
        handle.write(data.tobytes())
