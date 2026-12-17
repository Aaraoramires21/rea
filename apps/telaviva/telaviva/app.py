import datetime
import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from . import encoding
from .audio import list_microphones
from .frames import ZoomController
from .hotkeys import HOTKEYS, GlobalHotkeys, describe
from .overlays import Countdown, RecordingToolbar, RegionBorder, RegionSelector
from .recorder import RecordConfig, Recorder, monitor_regions, save_png, take_screenshot

APP_NAME = "TelaViva"

SPEEDS = [
    (0.25, "0,25x · câmera lenta"),
    (0.5, "0,5x · câmera lenta"),
    (1.0, "1x · normal"),
    (2.0, "2x · rápido"),
    (4.0, "4x · rápido"),
    (8.0, "8x · timelapse"),
    (16.0, "16x · timelapse"),
    (60.0, "60x · timelapse (1 min vira 1 s)"),
]

STYLE = """
QWidget { background: #16161e; color: #e8e8f0; font: 13px 'Segoe UI'; }
QGroupBox { border: 1px solid #2c2c3a; border-radius: 10px; margin-top: 14px; padding: 10px 8px 6px 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; padding: 0 4px; color: #ff6b7a; font-weight: bold; }
QComboBox, QLineEdit, QSpinBox { background: #22222e; border: 1px solid #34344a; border-radius: 6px; padding: 5px 8px; }
QComboBox QAbstractItemView { background: #22222e; selection-background-color: #e63946; }
QPushButton { background: #2a2a38; border: none; border-radius: 8px; padding: 8px 14px; }
QPushButton:hover { background: #3a3a4e; }
QPushButton#record { background: #e63946; font: bold 16px 'Segoe UI'; padding: 14px; }
QPushButton#record:hover { background: #ff4d5a; }
QPushButton#shot { background: #2a9d8f; font: bold 16px 'Segoe UI'; padding: 14px; }
QPushButton#shot:hover { background: #33b5a5; }
QCheckBox::indicator { width: 16px; height: 16px; }
QLabel#hint { color: #9494a8; font-size: 12px; }
QSlider::groove:horizontal { height: 6px; background: #2c2c3a; border-radius: 3px; }
QSlider::handle:horizontal { background: #ff6b7a; width: 16px; margin: -6px 0; border-radius: 8px; }
"""


def app_icon():
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(QColor("#22222e"))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)
    painter.setBrush(QColor("#ff4858"))
    painter.drawEllipse(18, 18, 28, 28)
    painter.end()
    return QIcon(pixmap)


def default_folder(kind):
    home = Path.home()
    base = home / ("Videos" if kind == "video" else "Pictures")
    if not base.exists():
        base = home
    return str(base / APP_NAME)


def timestamp():
    return datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


def open_path(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(path))


class Bridge(QObject):
    finished = Signal(str, list)
    error = Signal(str)
    hotkey = Signal(str)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} · Gravador de tela")
        self.setWindowIcon(app_icon())
        self.settings = QSettings(APP_NAME, APP_NAME)
        self.bridge = Bridge()
        self.bridge.finished.connect(self._on_finished)
        self.bridge.error.connect(self._on_error)
        self.bridge.hotkey.connect(self._on_hotkey)
        self.zoom = ZoomController()
        self.recorder = None
        self.custom_region = None
        self.monitors = monitor_regions()
        self.last_video = None
        self.toolbar = RecordingToolbar()
        self.border = RegionBorder()
        self._wire_toolbar()
        self.clock = QTimer(self)
        self.clock.timeout.connect(self._update_clock)
        self._build_ui()
        self._load_settings()
        self.hotkeys = GlobalHotkeys(self.bridge.hotkey.emit)
        self.hotkeys.start()
        if self.hotkeys.failed:
            names = ", ".join(describe(action) for action in self.hotkeys.failed)
            self.status.setText(f"Atalhos em uso por outro programa: {names}")
        threading.Thread(target=self._warm_encoders, daemon=True).start()

    def _wire_toolbar(self):
        self.toolbar.stop_clicked.connect(self.stop_recording)
        self.toolbar.pause_clicked.connect(self.toggle_pause)
        self.toolbar.zoom_clicked.connect(self.zoom_toggle)
        self.toolbar.zoom_in_clicked.connect(lambda: self.zoom_step(0.25))
        self.toolbar.zoom_out_clicked.connect(lambda: self.zoom_step(-0.25))
        self.toolbar.screenshot_clicked.connect(lambda: self.screenshot(False))

    def _warm_encoders(self):
        for name in encoding.HARDWARE_ORDER:
            try:
                encoding.encoder_works(name)
            except Exception:
                pass

    def _build_ui(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(8)

        title = QLabel(f"<span style='font-size:22px;font-weight:bold'>● {APP_NAME}</span>"
                       "<span style='color:#9494a8'>  gravador de tela</span>")
        title.setTextFormat(Qt.RichText)
        layout.addWidget(title)

        area_box = QGroupBox("Área de gravação")
        area_layout = QVBoxLayout(area_box)
        row = QHBoxLayout()
        self.area_combo = QComboBox()
        for index, monitor in enumerate(self.monitors):
            if index == 0:
                label = f"Todas as telas ({monitor.width}×{monitor.height})"
            else:
                label = f"Tela {index} ({monitor.width}×{monitor.height})"
            self.area_combo.addItem(label, index)
        self.area_combo.addItem("Área selecionada", -1)
        self.area_combo.currentIndexChanged.connect(self._area_changed)
        select = QPushButton("✂ Selecionar área")
        select.clicked.connect(lambda: self._select_region(None))
        row.addWidget(self.area_combo, 1)
        row.addWidget(select)
        area_layout.addLayout(row)
        self.area_label = QLabel("")
        self.area_label.setObjectName("hint")
        area_layout.addWidget(self.area_label)
        layout.addWidget(area_box)

        video_box = QGroupBox("Vídeo")
        form = QFormLayout(video_box)
        self.speed_combo = QComboBox()
        for value, label in SPEEDS:
            self.speed_combo.addItem(label, value)
        self.fps_combo = QComboBox()
        for fps in (24, 30, 60):
            self.fps_combo.addItem(f"{fps} quadros por segundo", fps)
        self.quality_combo = QComboBox()
        for key, label in encoding.QUALITIES.items():
            self.quality_combo.addItem(label, key)
        self.encoder_combo = QComboBox()
        for key, label in encoding.ENCODERS.items():
            self.encoder_combo.addItem(label, key)
        form.addRow("Velocidade", self.speed_combo)
        form.addRow("Fluidez", self.fps_combo)
        form.addRow("Qualidade", self.quality_combo)
        form.addRow("Codificador", self.encoder_combo)
        speed_hint = QLabel("Câmera lenta captura a até 60 quadros por segundo e estica o tempo. "
                            "Rápido e timelapse aceleram o vídeo final.")
        speed_hint.setObjectName("hint")
        speed_hint.setWordWrap(True)
        form.addRow(speed_hint)
        layout.addWidget(video_box)

        zoom_box = QGroupBox("Zoom")
        zoom_form = QFormLayout(zoom_box)
        zoom_row = QHBoxLayout()
        self.zoom_slider = QSlider(Qt.Horizontal)
        self.zoom_slider.setRange(125, 600)
        self.zoom_slider.setSingleStep(25)
        self.zoom_value = QLabel("2.0x")
        self.zoom_slider.valueChanged.connect(self._zoom_slider_changed)
        zoom_row.addWidget(self.zoom_slider, 1)
        zoom_row.addWidget(self.zoom_value)
        zoom_form.addRow("Aproximação", zoom_row)
        self.zoom_follow = QCheckBox("Seguir o mouse")
        self.zoom_smooth = QComboBox()
        self.zoom_smooth.addItem("Suave", 0.25)
        self.zoom_smooth.addItem("Rápida", 0.1)
        self.zoom_smooth.addItem("Instantânea", 0.0)
        zoom_form.addRow(self.zoom_follow)
        zoom_form.addRow("Transição", self.zoom_smooth)
        zoom_hint = QLabel(f"Durante a gravação: {describe('zoom')} liga/desliga, "
                           f"{describe('zoom_in')} e {describe('zoom_out')} ajustam.")
        zoom_hint.setObjectName("hint")
        zoom_hint.setWordWrap(True)
        zoom_form.addRow(zoom_hint)
        layout.addWidget(zoom_box)

        extras_box = QGroupBox("Cursor e áudio")
        extras = QFormLayout(extras_box)
        self.cursor_check = QCheckBox("Mostrar o cursor")
        self.clicks_check = QCheckBox("Destacar cliques")
        self.halo_check = QCheckBox("Círculo amarelo no cursor")
        cursor_row = QHBoxLayout()
        cursor_row.addWidget(self.cursor_check)
        cursor_row.addWidget(self.clicks_check)
        cursor_row.addWidget(self.halo_check)
        extras.addRow(cursor_row)
        self.system_audio_check = QCheckBox("Som do computador")
        self.mic_check = QCheckBox("Microfone")
        self.mic_combo = QComboBox()
        self.mic_combo.addItem("Microfone padrão", "")
        for name in list_microphones():
            self.mic_combo.addItem(name, name)
        audio_row = QHBoxLayout()
        audio_row.addWidget(self.system_audio_check)
        audio_row.addWidget(self.mic_check)
        audio_row.addWidget(self.mic_combo, 1)
        extras.addRow(audio_row)
        self.countdown_spin = QSpinBox()
        self.countdown_spin.setRange(0, 10)
        self.countdown_spin.setSuffix(" s")
        extras.addRow("Contagem antes de gravar", self.countdown_spin)
        layout.addWidget(extras_box)

        folder_box = QGroupBox("Onde salvar")
        folder_form = QFormLayout(folder_box)
        self.video_folder = QLineEdit()
        self.shot_folder = QLineEdit()
        folder_form.addRow("Vídeos", self._folder_row(self.video_folder))
        folder_form.addRow("Prints", self._folder_row(self.shot_folder))
        layout.addWidget(folder_box)

        actions = QHBoxLayout()
        self.record_button = QPushButton(f"● Gravar   ({describe('record')})")
        self.record_button.setObjectName("record")
        self.record_button.clicked.connect(self.toggle_recording)
        self.shot_button = QPushButton(f"📷 Print   ({describe('screenshot')})")
        self.shot_button.setObjectName("shot")
        self.shot_button.clicked.connect(lambda: self.screenshot(False))
        actions.addWidget(self.record_button, 3)
        actions.addWidget(self.shot_button, 2)
        layout.addLayout(actions)

        extra_actions = QHBoxLayout()
        shot_area = QPushButton(f"✂ Print de área ({describe('screenshot_area')})")
        shot_area.clicked.connect(lambda: self.screenshot(True))
        self.open_last = QPushButton("▶ Abrir último vídeo")
        self.open_last.setEnabled(False)
        self.open_last.clicked.connect(lambda: self.last_video and open_path(self.last_video))
        open_folder = QPushButton("📁 Abrir pasta")
        open_folder.clicked.connect(self._open_video_folder)
        extra_actions.addWidget(shot_area)
        extra_actions.addWidget(self.open_last)
        extra_actions.addWidget(open_folder)
        layout.addLayout(extra_actions)

        self.status = QLabel("Pronto.")
        self.status.setObjectName("hint")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.setCentralWidget(root)

    def _folder_row(self, line_edit):
        widget = QWidget()
        row = QHBoxLayout(widget)
        row.setContentsMargins(0, 0, 0, 0)
        browse = QPushButton("…")
        browse.setFixedWidth(36)
        browse.clicked.connect(lambda: self._browse(line_edit))
        row.addWidget(line_edit, 1)
        row.addWidget(browse)
        return widget

    def _browse(self, line_edit):
        folder = QFileDialog.getExistingDirectory(self, "Escolher pasta", line_edit.text())
        if folder:
            line_edit.setText(folder)

    def _open_video_folder(self):
        folder = self.video_folder.text()
        os.makedirs(folder, exist_ok=True)
        open_path(folder)

    def _load_settings(self):
        s = self.settings

        def select(combo, value):
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)

        select(self.speed_combo, float(s.value("speed", 1.0)))
        select(self.fps_combo, int(s.value("fps", 60)))
        select(self.quality_combo, s.value("quality", "maxima"))
        select(self.encoder_combo, s.value("encoder", "auto"))
        select(self.zoom_smooth, float(s.value("zoom_smooth", 0.25)))
        select(self.mic_combo, s.value("mic_name", ""))
        self.zoom_slider.setValue(int(s.value("zoom_level", 200)))
        self.zoom_follow.setChecked(s.value("zoom_follow", "true") == "true")
        self.cursor_check.setChecked(s.value("cursor", "true") == "true")
        self.clicks_check.setChecked(s.value("clicks", "true") == "true")
        self.halo_check.setChecked(s.value("halo", "false") == "true")
        self.system_audio_check.setChecked(s.value("system_audio", "true") == "true")
        self.mic_check.setChecked(s.value("mic", "false") == "true")
        self.countdown_spin.setValue(int(s.value("countdown", 3)))
        self.video_folder.setText(s.value("video_folder", default_folder("video")))
        self.shot_folder.setText(s.value("shot_folder", default_folder("shot")))
        area = s.value("area")
        if area:
            try:
                from .recorder import Region

                self.custom_region = Region(*[int(v) for v in str(area).split(",")])
            except (TypeError, ValueError):
                self.custom_region = None
        select(self.area_combo, int(s.value("area_mode", 1 if len(self.monitors) > 1 else 0)))
        self._area_changed()

    def _save_settings(self):
        s = self.settings
        s.setValue("speed", self.speed_combo.currentData())
        s.setValue("fps", self.fps_combo.currentData())
        s.setValue("quality", self.quality_combo.currentData())
        s.setValue("encoder", self.encoder_combo.currentData())
        s.setValue("zoom_smooth", self.zoom_smooth.currentData())
        s.setValue("mic_name", self.mic_combo.currentData())
        s.setValue("zoom_level", self.zoom_slider.value())
        for key, box in (("zoom_follow", self.zoom_follow), ("cursor", self.cursor_check),
                         ("clicks", self.clicks_check), ("halo", self.halo_check),
                         ("system_audio", self.system_audio_check), ("mic", self.mic_check)):
            s.setValue(key, "true" if box.isChecked() else "false")
        s.setValue("countdown", self.countdown_spin.value())
        s.setValue("video_folder", self.video_folder.text())
        s.setValue("shot_folder", self.shot_folder.text())
        s.setValue("area_mode", self.area_combo.currentData())
        if self.custom_region:
            r = self.custom_region
            s.setValue("area", f"{r.left},{r.top},{r.width},{r.height}")

    def _zoom_slider_changed(self, value):
        self.zoom_value.setText(f"{value / 100:.2f}x")
        self.zoom.set_level(value / 100)
        self.toolbar.set_zoom(self.zoom.enabled, self.zoom.level)

    def _area_changed(self, *_):
        mode = self.area_combo.currentData()
        region = self._current_region()
        if mode == -1 and region is None:
            self.area_label.setText("Nenhuma área escolhida ainda. Clique em “Selecionar área”.")
        elif region is not None:
            self.area_label.setText(f"{region.width} × {region.height} pixels, a partir de ({region.left}, {region.top})")

    def _current_region(self):
        mode = self.area_combo.currentData()
        if mode == -1:
            return self.custom_region
        return self.monitors[mode]

    def _select_region(self, then):
        self._selector = RegionSelector()
        self.hide()

        def chosen(region):
            self.custom_region = region
            self.area_combo.setCurrentIndex(self.area_combo.findData(-1))
            self._area_changed()
            self._save_settings()
            if then is None:
                self.show()
            else:
                then(region)

        def cancelled():
            self.show()

        self._selector.selected.connect(chosen)
        self._selector.cancelled.connect(cancelled)
        QTimer.singleShot(150, self._selector.open)

    def toggle_recording(self):
        if self.recorder is not None:
            self.stop_recording()
            return
        if getattr(self, "_countdown", None) is not None:
            return
        region = self._current_region()
        if region is None:
            self._select_region(self._begin_countdown)
            return
        self._begin_countdown(region)

    def _begin_countdown(self, region):
        self._save_settings()
        self.showMinimized()
        self._countdown = Countdown(self.countdown_spin.value())
        self._countdown.finished.connect(lambda: self._start_recording(region))
        QTimer.singleShot(200, self._countdown.start)

    def _start_recording(self, region):
        self._countdown = None
        quality = self.quality_combo.currentData()
        folder = self.video_folder.text()
        os.makedirs(folder, exist_ok=True)
        output = os.path.join(folder, f"{APP_NAME}_{timestamp()}{encoding.container_extension(quality)}")
        self.zoom.set_enabled(False)
        self.zoom.follow_mouse = self.zoom_follow.isChecked()
        self.zoom.zoom_time = min(self.zoom_smooth.currentData(), 0.2)
        self.zoom.pan_time = self.zoom_smooth.currentData()
        speed = self.speed_combo.currentData()
        config = RecordConfig(
            region=region,
            output_path=output,
            fps=self.fps_combo.currentData(),
            speed=speed,
            quality=quality,
            encoder=self.encoder_combo.currentData(),
            show_cursor=self.cursor_check.isChecked(),
            show_clicks=self.clicks_check.isChecked(),
            highlight_cursor=self.halo_check.isChecked(),
            cursor_scale=1.0,
            record_microphone=self.mic_check.isChecked(),
            record_system_audio=self.system_audio_check.isChecked(),
            microphone_name=self.mic_combo.currentData() or None,
            zoom=self.zoom,
        )
        recorder = Recorder(config, on_finished=self.bridge.finished.emit, on_error=self.bridge.error.emit)
        try:
            recorder.start()
        except Exception as error:
            self.showNormal()
            QMessageBox.critical(self, APP_NAME, f"Não foi possível começar a gravar:\n{error}")
            return
        self.recorder = recorder
        r = recorder.region
        self.border.show_around(r)
        self.border.set_paused(False)
        speed_text = "" if speed == 1.0 else f" · {self.speed_combo.currentText().split(' ')[0]}"
        self.toolbar.set_paused(False)
        self.toolbar.set_zoom(False, self.zoom.level)
        self.toolbar.show_for(f"{r.width}×{r.height}{speed_text}")
        self.toolbar.set_time(0)
        self.clock.start(250)
        self.record_button.setText(f"■ Parar   ({describe('record')})")
        self.status.setText(f"Gravando com {encoding.ENCODERS.get(recorder.encoder, recorder.encoder)}…")

    def stop_recording(self):
        if self.recorder is None:
            return
        self.clock.stop()
        self.toolbar.hide()
        self.border.hide()
        self.recorder.stop()
        self.status.setText("Finalizando o vídeo…")
        self.record_button.setEnabled(False)
        self.showNormal()
        self.raise_()

    def toggle_pause(self):
        if self.recorder is None:
            return
        paused = self.recorder.toggle_pause()
        self.toolbar.set_paused(paused)
        self.border.set_paused(paused)

    def zoom_toggle(self):
        self.zoom.toggle()
        self.toolbar.set_zoom(self.zoom.enabled, self.zoom.level)

    def zoom_step(self, delta):
        level = self.zoom.change_level(delta)
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(int(level * 100))
        self.zoom_value.setText(f"{level:.2f}x")
        self.zoom_slider.blockSignals(False)
        self.toolbar.set_zoom(self.zoom.enabled, level)

    def _update_clock(self):
        if self.recorder is not None:
            self.toolbar.set_time(self.recorder.elapsed())

    def _on_finished(self, path, warnings):
        recorder = self.recorder
        self.recorder = None
        self.record_button.setEnabled(True)
        self.record_button.setText(f"● Gravar   ({describe('record')})")
        self.last_video = path
        self.open_last.setEnabled(True)
        message = f"Vídeo salvo: {path}"
        if recorder is not None and recorder.dropped_frames:
            message += f"\nO computador não acompanhou {recorder.dropped_frames} quadros (foram repetidos)."
        if warnings:
            message += "\nAviso: " + "; ".join(warnings)
        self.status.setText(message)

    def _on_error(self, message):
        if self.recorder is not None:
            self.clock.stop()
            self.toolbar.hide()
            self.border.hide()
            self.recorder = None
        self.record_button.setEnabled(True)
        self.record_button.setText(f"● Gravar   ({describe('record')})")
        self.showNormal()
        QMessageBox.critical(self, APP_NAME, message)

    def _on_hotkey(self, action):
        if action == "record":
            self.toggle_recording()
        elif action == "pause":
            self.toggle_pause()
        elif action == "screenshot":
            self.screenshot(False)
        elif action == "screenshot_area":
            self.screenshot(True)
        elif action == "zoom":
            self.zoom_toggle()
        elif action == "zoom_in":
            self.zoom_step(0.25)
        elif action == "zoom_out":
            self.zoom_step(-0.25)

    def screenshot(self, choose_area):
        if choose_area:
            self._select_region_for_shot()
            return
        region = self.recorder.region if self.recorder is not None else self._current_region()
        if region is None:
            region = self.monitors[0]
        was_visible = self.isVisible() and not self.isMinimized()
        if was_visible:
            self.hide()
        QTimer.singleShot(250 if was_visible else 0, lambda: self._capture_shot(region, was_visible))

    def _select_region_for_shot(self):
        self._shot_selector = RegionSelector()
        was_visible = self.isVisible() and not self.isMinimized()
        self.hide()

        def chosen(region):
            QTimer.singleShot(150, lambda: self._capture_shot(region, was_visible))

        self._shot_selector.selected.connect(chosen)
        self._shot_selector.cancelled.connect(lambda: was_visible and self.show())
        QTimer.singleShot(150, self._shot_selector.open)

    def _capture_shot(self, region, restore):
        try:
            frame = take_screenshot(region, show_cursor=False)
            folder = self.shot_folder.text()
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"{APP_NAME}_print_{timestamp()}.png")
            save_png(frame, path)
            height, width = frame.shape[:2]
            image = QImage(frame.data, width, height, frame.strides[0], QImage.Format_ARGB32).copy()
            image = image.convertToFormat(QImage.Format_RGB32)
            QGuiApplication.clipboard().setImage(image)
            self.status.setText(f"Print salvo e copiado: {path}")
        except Exception as error:
            self.status.setText(f"Falha no print: {error}")
        if restore:
            self.show()

    def closeEvent(self, event):
        if self.recorder is not None:
            answer = QMessageBox.question(self, APP_NAME, "Há uma gravação em andamento. Parar e sair?")
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self.stop_recording()
        self._save_settings()
        self.hotkeys.stop()
        self.toolbar.close()
        self.border.close()
        super().closeEvent(event)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(STYLE)
    app.setWindowIcon(app_icon())
    window = MainWindow()
    window.resize(560, 0)
    window.show()
    return app.exec()
