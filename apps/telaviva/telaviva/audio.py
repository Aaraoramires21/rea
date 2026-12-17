import ctypes
import sys
import threading
import wave
import warnings

import numpy as np

SAMPLE_RATE = 48000
BLOCK = 1024


def list_microphones():
    try:
        import soundcard

        return [mic.name for mic in soundcard.all_microphones(include_loopback=False)]
    except Exception:
        return []


def _open_source(kind, name):
    import soundcard

    if kind == "system":
        speaker = soundcard.default_speaker()
        return soundcard.get_microphone(id=str(speaker.name), include_loopback=True)
    if name:
        for mic in soundcard.all_microphones(include_loopback=False):
            if mic.name == name:
                return mic
    return soundcard.default_microphone()


class AudioTrack(threading.Thread):
    def __init__(self, kind, path, paused, stop, recording, device_name=None):
        super().__init__(daemon=True, name=f"audio-{kind}")
        self.kind = kind
        self.path = path
        self.paused = paused
        self.stop_event = stop
        self.recording = recording
        self.device_name = device_name
        self.error = None
        self.ready = threading.Event()
        self.frames = 0

    def run(self):
        try:
            import soundcard

            warnings.filterwarnings("ignore", category=RuntimeWarning, module=soundcard.__name__)
            if sys.platform == "win32":
                ctypes.windll.ole32.CoInitializeEx(None, 0)
            self._record()
        except Exception as error:
            self.error = f"{self.kind}: {error}"
        finally:
            self.ready.set()

    def _record(self):
        source = _open_source(self.kind, self.device_name)
        channels = 2
        with source.recorder(samplerate=SAMPLE_RATE, channels=channels, blocksize=BLOCK) as recorder, \
                wave.open(self.path, "wb") as output:
            output.setnchannels(channels)
            output.setsampwidth(2)
            output.setframerate(SAMPLE_RATE)
            self.ready.set()
            while not self.stop_event.is_set():
                data = recorder.record(numframes=BLOCK)
                if self.paused.is_set() or not self.recording.is_set():
                    continue
                if data.ndim == 1:
                    data = np.repeat(data[:, None], channels, axis=1)
                elif data.shape[1] == 1:
                    data = np.repeat(data, channels, axis=1)
                pcm = (np.clip(data[:, :channels], -1.0, 1.0) * 32767.0).astype("<i2")
                output.writeframes(pcm.tobytes())
                self.frames += len(pcm)

