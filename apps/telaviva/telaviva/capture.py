import mss
import numpy as np

from .platform_win import IS_WINDOWS


_CAMERAS = {}


def _camera_for(device_idx, output_idx):
    import dxcam

    key = (device_idx, output_idx)
    if key not in _CAMERAS:
        _CAMERAS[key] = dxcam.create(device_idx=device_idx, output_idx=output_idx, output_color="BGRA")
    return _CAMERAS[key]


def _dxgi_target(region):
    import dxcam

    factory = getattr(dxcam, "__factory")
    for device_idx, outputs in enumerate(factory.outputs):
        for output_idx, output in enumerate(outputs):
            output.update_desc()
            if output.rotation_angle != 0:
                continue
            box = output.desc.DesktopCoordinates
            if (box.left <= region.left and box.top <= region.top
                    and region.left + region.width <= box.right and region.top + region.height <= box.bottom):
                local = (region.left - box.left, region.top - box.top,
                         region.left - box.left + region.width, region.top - box.top + region.height)
                return device_idx, output_idx, local
    return None


class ScreenSource:
    def __init__(self, region, prefer_gpu=True):
        self.region = region
        self.backend = "gdi"
        self._camera = None
        self._local = None
        self._last = None
        if IS_WINDOWS and prefer_gpu:
            try:
                target = _dxgi_target(region)
                if target is not None:
                    device_idx, output_idx, self._local = target
                    self._camera = _camera_for(device_idx, output_idx)
                    self.backend = "dxgi"
            except Exception:
                self._camera = None
        self._mss = mss.mss() if self._camera is None else None

    def grab(self):
        if self._camera is not None:
            try:
                frame = self._camera.grab(region=self._local, new_frame_only=False)
            except Exception:
                frame = None
            if frame is not None:
                self._last = frame
                return frame.copy()
            if self._last is not None:
                return self._last.copy()
            with mss.mss() as fallback:
                return self._from_mss(fallback)
        return self._from_mss(self._mss)

    def _from_mss(self, sct):
        shot = sct.grab({"left": self.region.left, "top": self.region.top,
                         "width": self.region.width, "height": self.region.height})
        return np.frombuffer(shot.raw, dtype=np.uint8).reshape(self.region.height, self.region.width, 4)

    def close(self):
        self._camera = None
        self._last = None
        if self._mss is not None:
            self._mss.close()
            self._mss = None
