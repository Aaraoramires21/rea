import math
import threading

import cv2
import numpy as np

ZOOM_MIN = 1.0
ZOOM_MAX = 6.0
CUBIC_PIXEL_LIMIT = 1920 * 1200


class ZoomController:
    def __init__(self, level=2.0, follow_mouse=True, zoom_time=0.18, pan_time=0.25):
        self._lock = threading.Lock()
        self.level = level
        self.follow_mouse = follow_mouse
        self.zoom_time = zoom_time
        self.pan_time = pan_time
        self.enabled = False
        self._current = 1.0
        self._center = None
        self._fixed_center = None

    def toggle(self, focus=None):
        with self._lock:
            self.enabled = not self.enabled
            self._fixed_center = focus if self.enabled else None
            return self.enabled

    def set_enabled(self, enabled):
        with self._lock:
            self.enabled = enabled

    def change_level(self, delta):
        with self._lock:
            self.level = round(min(ZOOM_MAX, max(1.25, self.level + delta)), 2)
            self.enabled = True
            return self.level

    def set_level(self, level):
        with self._lock:
            self.level = min(ZOOM_MAX, max(1.25, level))

    @property
    def active(self):
        return self._current > 1.01 or self.enabled

    def reset(self):
        with self._lock:
            self._current = 1.0
            self._center = None

    def apply(self, frame, cursor_xy, dt):
        height, width = frame.shape[:2]
        with self._lock:
            target = self.level if self.enabled else 1.0
            follow = self.follow_mouse
            if self.enabled and not follow and self._fixed_center is None and cursor_xy is not None:
                self._fixed_center = cursor_xy
            fixed = self._fixed_center
        self._current += (target - self._current) * _smoothing(dt, self.zoom_time)
        if abs(self._current - target) < 0.002:
            self._current = target
        inside = cursor_xy is not None and 0 <= cursor_xy[0] < width and 0 <= cursor_xy[1] < height
        if follow and inside:
            goal = cursor_xy
        elif follow and self._center is not None:
            goal = self._center
        elif fixed is not None and 0 <= fixed[0] < width and 0 <= fixed[1] < height:
            goal = fixed
        else:
            goal = (width / 2, height / 2)
        goal = (min(max(goal[0], 0), width), min(max(goal[1], 0), height))
        if self._center is None:
            self._center = goal
        else:
            k = _smoothing(dt, self.pan_time)
            self._center = (
                self._center[0] + (goal[0] - self._center[0]) * k,
                self._center[1] + (goal[1] - self._center[1]) * k,
            )
        if self._current <= 1.001:
            return frame
        crop_w = max(int(round(width / self._current)), 2)
        crop_h = max(int(round(height / self._current)), 2)
        left = int(round(min(max(self._center[0] - crop_w / 2, 0), width - crop_w)))
        top = int(round(min(max(self._center[1] - crop_h / 2, 0), height - crop_h)))
        crop = frame[top:top + crop_h, left:left + crop_w]
        interpolation = cv2.INTER_CUBIC if width * height <= CUBIC_PIXEL_LIMIT else cv2.INTER_LINEAR
        return cv2.resize(crop, (width, height), interpolation=interpolation)


def _smoothing(dt, time_constant):
    if time_constant <= 0:
        return 1.0
    return 1.0 - math.exp(-max(dt, 0.0) / time_constant)


ARROW = np.array([[0, 0], [0, 17], [4, 13], [7, 20], [9, 19], [6, 12], [12, 12]], dtype=np.float32)


def _blend_rgba(frame, image, left, top):
    height, width = frame.shape[:2]
    ih, iw = image.shape[:2]
    x0, y0 = max(left, 0), max(top, 0)
    x1, y1 = min(left + iw, width), min(top + ih, height)
    if x0 >= x1 or y0 >= y1:
        return
    src = image[y0 - top:y1 - top, x0 - left:x1 - left]
    alpha = src[:, :, 3:4].astype(np.uint16)
    dst = frame[y0:y1, x0:x1, :3]
    blended = (src[:, :, :3].astype(np.uint16) * alpha + dst.astype(np.uint16) * (255 - alpha)) // 255
    frame[y0:y1, x0:x1, :3] = blended.astype(np.uint8)


def draw_click_ring(frame, x, y, color_bgr, radius):
    height, width = frame.shape[:2]
    pad = radius + 4
    x0, y0 = max(int(x) - pad, 0), max(int(y) - pad, 0)
    x1, y1 = min(int(x) + pad, width), min(int(y) + pad, height)
    if x0 >= x1 or y0 >= y1:
        return
    roi = frame[y0:y1, x0:x1]
    overlay = roi.copy()
    center = (int(x) - x0, int(y) - y0)
    cv2.circle(overlay, center, radius, (*color_bgr, 255), -1, cv2.LINE_AA)
    cv2.addWeighted(overlay, 0.35, roi, 0.65, 0, dst=roi)
    cv2.circle(roi, center, radius, (*color_bgr, 255), 2, cv2.LINE_AA)


def draw_cursor(frame, cursor, origin, scale, highlight, clicks):
    x = cursor.x - origin[0]
    y = cursor.y - origin[1]
    if highlight:
        draw_click_ring(frame, x, y, (0, 220, 255), int(22 * scale))
    left_down, right_down = clicks
    if left_down:
        draw_click_ring(frame, x, y, (60, 60, 255), int(18 * scale))
    elif right_down:
        draw_click_ring(frame, x, y, (255, 140, 40), int(18 * scale))
    if cursor.image is not None:
        image = cursor.image
        if abs(scale - 1.0) > 0.05:
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
        _blend_rgba(frame, image, int(x - cursor.hot_x * scale), int(y - cursor.hot_y * scale))
        return
    points = (ARROW * 1.3 * scale + np.float32([x, y])).astype(np.int32)
    cv2.fillPoly(frame, [points], (255, 255, 255, 255), cv2.LINE_AA)
    cv2.polylines(frame, [points], True, (0, 0, 0, 255), max(1, int(scale)), cv2.LINE_AA)
