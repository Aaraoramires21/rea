from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from .hotkeys import describe
from .platform_win import cursor_position, exclude_from_capture, place_window_physical
from .recorder import Region

ACCENT = QColor(255, 72, 88)


class _SelectorScreen(QWidget):
    def __init__(self, owner, screen):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.owner = owner
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.setGeometry(screen.geometry())

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.owner.begin(event.globalPosition().toPoint())
        elif event.button() == Qt.RightButton:
            self.owner.cancel()

    def mouseMoveEvent(self, event):
        self.owner.drag(event.globalPosition().toPoint())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.owner.end(event.globalPosition().toPoint())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.owner.cancel()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 110))
        rect = self.owner.logical_rect()
        if rect is None:
            painter.setPen(QColor(255, 255, 255))
            painter.setFont(QFont("Segoe UI", 14, QFont.Bold))
            painter.drawText(self.rect(), Qt.AlignCenter,
                             "Arraste para escolher a área de gravação\nEsc ou botão direito para cancelar")
            return
        local = QRect(self.mapFromGlobal(rect.topLeft()), rect.size())
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(local, QColor(0, 0, 0, 1))
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setPen(QPen(ACCENT, 2))
        painter.drawRect(local.adjusted(0, 0, -1, -1))
        width, height = self.owner.physical_size()
        label = f"{width} × {height}"
        painter.setFont(QFont("Segoe UI", 10, QFont.Bold))
        metrics = painter.fontMetrics()
        box = QRect(local.left(), max(local.top() - 26, 0), metrics.horizontalAdvance(label) + 16, 22)
        painter.fillRect(box, ACCENT)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(box, Qt.AlignCenter, label)


class RegionSelector(QWidget):
    selected = Signal(object)
    cancelled = Signal()

    def __init__(self):
        super().__init__()
        self._screens = [_SelectorScreen(self, screen) for screen in QGuiApplication.screens()]
        self._start_logical = None
        self._end_logical = None
        self._start_physical = None
        self._end_physical = None

    def open(self):
        for screen in self._screens:
            screen.show()
            screen.raise_()
            screen.activateWindow()
        under = QGuiApplication.screenAt(QPoint(*self._logical_cursor()))
        for screen in self._screens:
            if under is not None and screen.geometry() == under.geometry():
                screen.activateWindow()

    @staticmethod
    def _logical_cursor():
        from PySide6.QtGui import QCursor

        pos = QCursor.pos()
        return pos.x(), pos.y()

    def begin(self, point):
        self._start_logical = point
        self._end_logical = point
        self._start_physical = cursor_position()
        self._end_physical = self._start_physical
        self._repaint()

    def drag(self, point):
        if self._start_logical is None:
            return
        self._end_logical = point
        self._end_physical = cursor_position()
        self._repaint()

    def end(self, point):
        if self._start_logical is None:
            return
        self._end_logical = point
        self._end_physical = cursor_position()
        width, height = self.physical_size()
        (x0, y0), (x1, y1) = self._start_physical, self._end_physical
        self._close()
        if width < 16 or height < 16:
            self.cancelled.emit()
            return
        self.selected.emit(Region(min(x0, x1), min(y0, y1), width, height))

    def cancel(self):
        self._close()
        self.cancelled.emit()

    def logical_rect(self):
        if self._start_logical is None:
            return None
        return QRect(self._start_logical, self._end_logical).normalized()

    def physical_size(self):
        (x0, y0), (x1, y1) = self._start_physical, self._end_physical
        return abs(x1 - x0), abs(y1 - y0)

    def _repaint(self):
        for screen in self._screens:
            screen.update()

    def _close(self):
        for screen in self._screens:
            screen.close()
            screen.deleteLater()
        self._screens = []


class RegionBorder(QWidget):
    MARGIN = 3

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.paused = False

    def show_around(self, region):
        margin = self.MARGIN
        self.setGeometry(region.left - margin, region.top - margin, region.width + 2 * margin,
                         region.height + 2 * margin)
        self.show()
        exclude_from_capture(self.winId())
        place_window_physical(self.winId(), region.left - margin, region.top - margin,
                              region.width + 2 * margin, region.height + 2 * margin)

    def set_paused(self, paused):
        self.paused = paused
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        color = QColor(255, 196, 0) if self.paused else ACCENT
        pen = QPen(color, 2, Qt.DashLine)
        painter.setPen(pen)
        painter.drawRect(self.rect().adjusted(1, 1, -2, -2))


class Countdown(QWidget):
    finished = Signal()

    def __init__(self, seconds):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.remaining = seconds
        self.resize(220, 220)
        screen = QGuiApplication.screenAt(QPoint(*RegionSelector._logical_cursor())) or QGuiApplication.primaryScreen()
        self.move(screen.geometry().center() - self.rect().center())
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

    def start(self):
        if self.remaining <= 0:
            self.finished.emit()
            return
        self.show()
        exclude_from_capture(self.winId())
        self.timer.start(1000)

    def _tick(self):
        self.remaining -= 1
        if self.remaining <= 0:
            self.timer.stop()
            self.close()
            QTimer.singleShot(120, self.finished.emit)
        else:
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(20, 20, 28, 220))
        painter.setPen(QPen(ACCENT, 6))
        painter.drawEllipse(self.rect().adjusted(6, 6, -6, -6))
        painter.setPen(QColor(255, 255, 255))
        painter.setFont(QFont("Segoe UI", 72, QFont.Bold))
        painter.drawText(self.rect(), Qt.AlignCenter, str(self.remaining))


class RecordingToolbar(QWidget):
    stop_clicked = Signal()
    pause_clicked = Signal()
    zoom_clicked = Signal()
    zoom_in_clicked = Signal()
    zoom_out_clicked = Signal()
    screenshot_clicked = Signal()

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._drag_offset = None
        self.setStyleSheet("""
            QWidget#bar { background: rgba(22, 22, 30, 235); border-radius: 12px; border: 1px solid #3a3a4a; }
            QLabel { color: white; font: bold 13px 'Segoe UI'; padding: 0 6px; }
            QPushButton { color: white; background: #2e2e3c; border: none; border-radius: 8px;
                          font: bold 13px 'Segoe UI'; padding: 7px 10px; min-width: 28px; }
            QPushButton:hover { background: #44445a; }
            QPushButton#stop { background: #e63946; }
            QPushButton#stop:hover { background: #ff4d5a; }
            QPushButton:checked { background: #2a9d8f; }
        """)
        bar = QWidget(self)
        bar.setObjectName("bar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(6)
        self.dot = QLabel("●")
        self.dot.setStyleSheet("color: #ff4858; font-size: 16px;")
        self.time_label = QLabel("00:00:00")
        self.info_label = QLabel("")
        self.info_label.setStyleSheet("color: #a8a8bc; font: 11px 'Segoe UI';")
        self.pause_button = self._button("⏸", f"Pausar / continuar ({describe('pause')})", self.pause_clicked)
        self.zoom_button = self._button("🔍", f"Zoom liga/desliga ({describe('zoom')})", self.zoom_clicked)
        self.zoom_button.setCheckable(True)
        minus = self._button("−", f"Diminuir zoom ({describe('zoom_out')})", self.zoom_out_clicked)
        plus = self._button("+", f"Aumentar zoom ({describe('zoom_in')})", self.zoom_in_clicked)
        self.zoom_label = QLabel("2.0x")
        shot = self._button("📷", f"Tirar print ({describe('screenshot')})", self.screenshot_clicked)
        stop = self._button("■ Parar", f"Parar gravação ({describe('record')})", self.stop_clicked)
        stop.setObjectName("stop")
        for widget in (self.dot, self.time_label, self.info_label, self.pause_button, self.zoom_button, minus,
                       self.zoom_label, plus, shot, stop):
            layout.addWidget(widget)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(bar)
        self.blink = QTimer(self)
        self.blink.timeout.connect(lambda: self.dot.setVisible(not self.dot.isVisible() or self._paused))
        self._paused = False

    def _button(self, text, tip, signal):
        button = QPushButton(text)
        button.setToolTip(tip)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(signal.emit)
        return button

    def show_for(self, region_text):
        self.info_label.setText(region_text)
        self.adjustSize()
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.move(screen.center().x() - self.width() // 2, screen.top() + 12)
        self.show()
        exclude_from_capture(self.winId())
        self.blink.start(600)

    def set_time(self, seconds):
        seconds = int(seconds)
        self.time_label.setText(f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}")

    def set_paused(self, paused):
        self._paused = paused
        self.pause_button.setText("▶" if paused else "⏸")
        self.dot.setStyleSheet(f"color: {'#ffc400' if paused else '#ff4858'}; font-size: 16px;")
        self.dot.setVisible(True)

    def set_zoom(self, enabled, level):
        self.zoom_button.setChecked(enabled)
        self.zoom_label.setText(f"{level:.2g}x" if level < 10 else f"{level:.0f}x")

    def hideEvent(self, event):
        self.blink.stop()
        super().hideEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, _event):
        self._drag_offset = None
