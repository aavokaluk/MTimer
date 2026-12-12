import sys
import ctypes
from pathlib import Path
import json
import winreg
import threading

from PySide6.QtCore import (
    Qt,
    QTimer,
    QUrl,
    QPoint,
    QPointF,
    QEvent,
    QTime,
    QElapsedTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QPainter,
    QPen,
    QBrush,
    QIcon,
    QFontMetrics,
    QPainterPath,
    QTextLayout,
    QTextOption,
    QTextCursor,
)
from PySide6.QtMultimedia import QSoundEffect
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QPushButton,
    QLabel,
    QMenu,
    QLineEdit,
    QTextEdit,
    QDialog,
    QVBoxLayout,
    QCheckBox,
    QDialogButtonBox,
    QFrame,
    QSlider,
    QHBoxLayout,
)


# ============================================================
# Пути
# ============================================================

def resource_path(relative_path):
    """Корректный путь для ресурсов (картинки, звуки) внутри сборки PyInstaller"""
    try:
        base_path = Path(sys._MEIPASS)
    except AttributeError:
        base_path = Path(__file__).resolve().parent
    return base_path / relative_path


ICON_PATH = resource_path("assets/MTimer_logo.ico")
MEDIA_DIR = resource_path("media")
CLICK_SOUND = MEDIA_DIR / "klick.wav"
DONE_SOUND = MEDIA_DIR / "timer_done.wav"

CONFIG_FILE = (
    Path(sys.executable).parent / "mtimer_config.json"
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent / "mtimer_config.json"
)


# ============================================================
# Windows API
# ============================================================

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

HWND_TOPMOST = -1

SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "MTimer"


# ============================================================
# Размеры и константы
# ============================================================

TIMER_WIDTH = 150
TIMER_HEIGHT = 42

NOTE_MIN_WIDTH = 80
NOTE_MAX_WIDTH = TIMER_WIDTH
NOTE_HEIGHT = 24
NOTE_HEIGHT_2LINE = 38
NOTE_MAX_LENGTH = 36

MODE_TIMER = 0
MODE_STOPWATCH = 1
MODE_CLOCK = 2


# ============================================================
# Конфигурация
# ============================================================

DEFAULT_CONFIG = {
    "minutes": 25,
    "button_sound": True,
    "timer_sound": True,
    "timer_sound_loop": False,
    "autostart": False,
    "note_opacity": 95,
    "window_x": None,
    "window_y": None,
    "active_mode": MODE_TIMER,
}


def load_config():
    config = DEFAULT_CONFIG.copy()
    try:
        if CONFIG_FILE.exists():
            with open(CONFIG_FILE, "r", encoding="utf-8") as file:
                saved = json.load(file)
                if isinstance(saved, dict):
                    config.update(saved)
    except Exception:
        pass

    try:
        config["minutes"] = int(config.get("minutes", 25))
        if config["minutes"] <= 0:
            config["minutes"] = 25
    except Exception:
        config["minutes"] = 25

    config["button_sound"] = bool(config.get("button_sound", True))
    config["timer_sound"] = bool(config.get("timer_sound", True))
    config["timer_sound_loop"] = bool(config.get("timer_sound_loop", False))
    config["autostart"] = bool(config.get("autostart", False))

    try:
        config["note_opacity"] = int(config.get("note_opacity", 95))
        config["note_opacity"] = max(20, min(100, config["note_opacity"]))
    except Exception:
        config["note_opacity"] = 95

    try:
        config["active_mode"] = int(config.get("active_mode", MODE_TIMER))
        if config["active_mode"] not in (MODE_TIMER, MODE_STOPWATCH, MODE_CLOCK):
            config["active_mode"] = MODE_TIMER
    except Exception:
        config["active_mode"] = MODE_TIMER

    try:
        if config.get("window_x") is not None:
            config["window_x"] = int(config["window_x"])
    except Exception:
        config["window_x"] = None

    try:
        if config.get("window_y") is not None:
            config["window_y"] = int(config["window_y"])
    except Exception:
        config["window_y"] = None

    return config


_config_write_lock = threading.Lock()


def _write_config_to_disk(config_data: dict):
    """Фоновая потокобезопасная запись конфигурации на диск с защитой от сбоев"""
    try:
        with _config_write_lock:
            temp_file = CONFIG_FILE.with_suffix(".tmp")
            with open(temp_file, "w", encoding="utf-8") as file:
                json.dump(config_data, file, indent=4, ensure_ascii=False)
            try:
                temp_file.replace(CONFIG_FILE)
            except Exception:
                with open(CONFIG_FILE, "w", encoding="utf-8") as file:
                    json.dump(config_data, file, indent=4, ensure_ascii=False)
                if temp_file.exists():
                    try:
                        temp_file.unlink()
                    except Exception:
                        pass
    except Exception:
        # Ошибки диска (HDD задержки, права доступа) не должны приводить к сбою приложения
        pass


def save_config(config: dict):
    """Асинхронное сохранение конфигурации в фоновом daemon-потоке без блокировки GUI"""
    if config is None:
        return
    # Снимаем моментальный снимок данных в памяти (главный поток)
    config_snapshot = dict(config)
    # Сбрасываем на диск в отдельном фоновом потоке
    worker = threading.Thread(target=_write_config_to_disk, args=(config_snapshot,), daemon=True)
    worker.start()


# ============================================================
# Windows Autostart
# ============================================================

def is_autostart_enabled():
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_READ)
        try:
            winreg.QueryValueEx(key, APP_NAME)
            return True
        finally:
            winreg.CloseKey(key)
    except Exception:
        return False


def set_autostart(enabled):
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE)
        try:
            if enabled:
                if getattr(sys, "frozen", False):
                    command = f'"{sys.executable}"'
                else:
                    command = f'"{sys.executable}" "{Path(__file__).resolve()}"'
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        finally:
            winreg.CloseKey(key)
        return True
    except Exception:
        return False


# ============================================================
# Chevron Button (Кнопка-стрелочка переключения режимов)
# ============================================================

class ChevronButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.is_open = False
        self.setFixedSize(18, 10)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Switch mode")

    def set_open(self, is_open: bool):
        if self.is_open != is_open:
            self.is_open = is_open
            self.update()

    def setEnabled(self, enabled: bool):
        super().setEnabled(enabled)
        if not enabled:
            self.setCursor(Qt.ForbiddenCursor)
        else:
            self.setCursor(Qt.PointingHandCursor)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        w = self.width()
        h = self.height()
        cx = w / 2.0
        cy = h / 2.0

        if not self.isEnabled():
            color = QColor(100, 105, 115, 80)
        elif self.underMouse() or self.is_open:
            color = QColor(255, 255, 255, 255)
            # Легкая подсветка фона при наведении/открытии
            painter.setBrush(QColor(255, 255, 255, 16))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(1, 1, w - 2, h - 2, 2, 2)
        else:
            color = QColor(170, 178, 188, 170)

        painter.setPen(QPen(color, 1.25, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)

        if not self.is_open:
            # Стрелочка вверх (∧)
            painter.drawLine(QPointF(cx - 3.5, cy + 1.2), QPointF(cx, cy - 1.8))
            painter.drawLine(QPointF(cx, cy - 1.8), QPointF(cx + 3.5, cy + 1.2))
        else:
            # Стрелочка вниз (∨)
            painter.drawLine(QPointF(cx - 3.5, cy - 1.8), QPointF(cx, cy + 1.2))
            painter.drawLine(QPointF(cx, cy + 1.2), QPointF(cx + 3.5, cy - 1.8))


# ============================================================
# Mode Popup (Всплывающее меню переключения режимов)
# ============================================================

POPUP_WIDTH = 76
POPUP_HEIGHT = 26

class ModePopup(QWidget):
    def __init__(self, owner):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.owner = owner
        self.hover_mode = -1
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(POPUP_WIDTH, POPUP_HEIGHT)

        # Таймер автозакрытия при уходе мыши (1.2 сек)
        self.leave_timer = QTimer(self)
        self.leave_timer.setSingleShot(True)
        self.leave_timer.setInterval(1200)
        self.leave_timer.timeout.connect(self.on_leave_timeout)

        # Таймер общего таймаута неактивности (4.5 сек)
        self.inactivity_timer = QTimer(self)
        self.inactivity_timer.setSingleShot(True)
        self.inactivity_timer.setInterval(4500)
        self.inactivity_timer.timeout.connect(self.on_inactivity_timeout)

        self.hide()

    def update_position(self):
        if self.owner is None:
            return
        timer_geometry = self.owner.frameGeometry()
        x = timer_geometry.center().x() - self.width() // 2
        y = timer_geometry.top() - self.height() - 4
        self.move(x, y)

    def show_popup(self):
        self.update_position()
        self.show()
        self.raise_()
        self.inactivity_timer.start()
        self.leave_timer.stop()
        self.update()

    def hide_popup(self):
        self.leave_timer.stop()
        self.inactivity_timer.stop()
        self.hover_mode = -1
        self.hide()

    def on_leave_timeout(self):
        if self.isVisible():
            self.owner.hide_mode_popup()

    def on_inactivity_timeout(self):
        if self.isVisible():
            self.owner.hide_mode_popup()

    def enterEvent(self, event):
        self.leave_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.isVisible():
            self.leave_timer.start()
        self.hover_mode = -1
        self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event):
        self.inactivity_timer.start(4500)
        padding = 4
        inner_w = self.width() - padding * 2
        seg_w = inner_w / 3.0
        rel_x = event.position().x() - padding

        if 0 <= rel_x < inner_w and 3 <= event.position().y() <= self.height() - 3:
            idx = int(rel_x // seg_w)
            if self.hover_mode != idx:
                self.hover_mode = idx
                self.update()
        else:
            if self.hover_mode != -1:
                self.hover_mode = -1
                self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            padding = 4
            inner_w = self.width() - padding * 2
            seg_w = inner_w / 3.0
            rel_x = event.position().x() - padding

            if 0 <= rel_x < inner_w and 2 <= event.position().y() <= self.height() - 2:
                idx = int(rel_x // seg_w)
                if 0 <= idx < 3:
                    self.owner.switch_mode_from_user(idx)
                    self.owner.hide_mode_popup()
                    event.accept()
                    return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        w = self.width()
        h = self.height()

        # 1. Тень капсулы (4 слоя)
        for i in range(4):
            shadow_alpha = 18 - i * 4
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QColor(0, 0, 0, max(shadow_alpha, 2)))
            painter.drawRoundedRect(i, i, w - 1 - i * 2, h - 1 - i * 2, 8, 8)

        # 2. Фон и рамка
        painter.setBrush(QColor(21, 25, 30, 245))
        painter.setPen(QColor(60, 67, 75, 255))
        painter.drawRoundedRect(1, 1, w - 3, h - 3, 8, 8)

        # 3. Сегменты табов внутри
        padding = 4.0
        inner_x = padding
        inner_y = 3.0
        inner_w = w - padding * 2
        inner_h = h - 6.0
        seg_w = inner_w / 3.0
        active_mode = self.owner.active_mode

        for idx in range(3):
            seg_x = inner_x + idx * seg_w
            is_active = (idx == active_mode)
            is_hover = (idx == self.hover_mode and not is_active)

            # Подсветка сегмента
            if is_active or is_hover:
                seg_path = QPainterPath()
                radius = 5.0
                if idx == 0:
                    seg_path.moveTo(seg_x + radius, inner_y)
                    seg_path.lineTo(seg_x + seg_w, inner_y)
                    seg_path.lineTo(seg_x + seg_w, inner_y + inner_h)
                    seg_path.lineTo(seg_x + radius, inner_y + inner_h)
                    seg_path.quadTo(seg_x, inner_y + inner_h, seg_x, inner_y + inner_h - radius)
                    seg_path.lineTo(seg_x, inner_y + radius)
                    seg_path.quadTo(seg_x, inner_y, seg_x + radius, inner_y)
                elif idx == 2:
                    seg_path.moveTo(seg_x, inner_y)
                    seg_path.lineTo(seg_x + seg_w - radius, inner_y)
                    seg_path.quadTo(seg_x + seg_w, inner_y, seg_x + seg_w, inner_y + radius)
                    seg_path.lineTo(seg_x + seg_w, inner_y + inner_h - radius)
                    seg_path.quadTo(seg_x + seg_w, inner_y + inner_h, seg_x + seg_w - radius, inner_y + inner_h)
                    seg_path.lineTo(seg_x, inner_y + inner_h)
                    seg_path.closeSubpath()
                else:
                    seg_path.addRect(seg_x, inner_y, seg_w, inner_h)

                fill_color = QColor(46, 55, 66, 240) if is_active else QColor(255, 255, 255, 20)
                painter.fillPath(seg_path, fill_color)

            # Разделители 1px
            if idx > 0:
                painter.setPen(QPen(QColor(58, 66, 78, 180), 1.0))
                painter.drawLine(QPointF(seg_x, inner_y + 2.0), QPointF(seg_x, inner_y + inner_h - 2.0))

            # Иконка
            icon_color = QColor(255, 255, 255, 255) if is_active else (
                QColor(230, 236, 242, 230) if is_hover else QColor(150, 158, 168, 170)
            )
            painter.setPen(QPen(icon_color, 1.25))
            painter.setBrush(Qt.NoBrush)

            cx = seg_x + seg_w / 2.0
            cy = inner_y + inner_h / 2.0 - 0.5

            if idx == MODE_TIMER:
                # Векторные песочные часы
                painter.drawLine(QPointF(cx - 3.5, cy - 3.5), QPointF(cx + 3.5, cy - 3.5))
                painter.drawLine(QPointF(cx - 3.5, cy + 3.5), QPointF(cx + 3.5, cy + 3.5))
                painter.drawLine(QPointF(cx - 3.2, cy - 3.5), QPointF(cx + 3.2, cy + 3.5))
                painter.drawLine(QPointF(cx + 3.2, cy - 3.5), QPointF(cx - 3.2, cy + 3.5))

            elif idx == MODE_STOPWATCH:
                # Векторный секундомер
                r = 3.6
                painter.drawEllipse(QPointF(cx, cy + 0.4), r, r)
                painter.drawLine(QPointF(cx, cy + 0.4 - r), QPointF(cx, cy - 4.2))
                painter.drawLine(QPointF(cx - 1.4, cy - 4.2), QPointF(cx + 1.4, cy - 4.2))
                painter.drawLine(QPointF(cx, cy + 0.4), QPointF(cx + 1.5, cy - 1.1))

            elif idx == MODE_CLOCK:
                # Векторный циферблат
                r = 4.0
                painter.drawEllipse(QPointF(cx, cy), r, r)
                painter.drawLine(QPointF(cx, cy), QPointF(cx, cy - 2.5))
                painter.drawLine(QPointF(cx, cy), QPointF(cx + 2.0, cy))

            # Акцентная светлая полоска снизу 2px
            if is_active:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(245, 248, 250, 255))
                bar_w = 12.0
                bar_x = seg_x + (seg_w - bar_w) / 2.0
                painter.drawRoundedRect(bar_x, inner_y + inner_h - 2.0, bar_w, 1.5, 0.75, 0.75)


# ============================================================
# Action Button
# ============================================================

class ActionButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pause_mode = False
        self.setFixedSize(20, 20)
        self.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                color: rgba(220, 225, 230, 190);
                font-size: 15px;
                padding: 0px;
            }
            QPushButton:hover {
                color: rgba(255, 255, 255, 255);
            }
            QPushButton:pressed {
                color: white;
            }
            QPushButton:disabled {
                color: rgba(120, 125, 130, 100);
            }
        """)

    def setPauseMode(self, enabled):
        self.pause_mode = enabled
        if enabled:
            self.setText("")
        self.update()

    def paintEvent(self, event):
        if not self.pause_mode:
            super().paintEvent(event)
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(220, 225, 230, 190))
        painter.drawRoundedRect(5, 5, 4, 10, 1.5, 1.5)
        painter.drawRoundedRect(11, 5, 4, 10, 1.5, 1.5)


# ============================================================
# Note Button (Векторная иконка square-pen)
# ============================================================

class NoteButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 18)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Note")
        self.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0px; }")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        if not self.isEnabled():
            color = QColor(120, 125, 130, 100)
        elif self.isDown():
            color = QColor(255, 255, 255, 255)
        elif self.underMouse():
            color = QColor(255, 255, 255, 255)
        else:
            color = QColor(200, 208, 216, 195)

        painter.save()
        # Масштабируем viewBox 24x24 в область 14x14 по центру кнопки 18x18
        painter.translate(2.0, 2.0)
        painter.scale(14.0 / 24.0, 14.0 / 24.0)
        painter.setPen(QPen(color, 2.0, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)

        # Квадрат со скруглёнными углами (M12 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7)
        box = QPainterPath()
        box.moveTo(12.0, 3.0)
        box.lineTo(5.0, 3.0)
        box.arcTo(3.0, 3.0, 4.0, 4.0, 90.0, 90.0)
        box.lineTo(3.0, 19.0)
        box.arcTo(3.0, 17.0, 4.0, 4.0, 180.0, 90.0)
        box.lineTo(19.0, 21.0)
        box.arcTo(17.0, 17.0, 4.0, 4.0, 270.0, 90.0)
        box.lineTo(21.0, 12.0)
        painter.drawPath(box)

        # Карандаш (square-pen)
        pen_path = QPainterPath()
        pen_path.moveTo(18.375, 2.625)
        pen_path.quadTo(21.375, 2.625, 21.375, 5.625)
        pen_path.lineTo(12.362, 14.639)
        pen_path.quadTo(11.95, 15.02, 11.509, 15.144)
        pen_path.lineTo(8.636, 15.984)
        pen_path.quadTo(8.0, 16.0, 8.016, 15.364)
        pen_path.lineTo(8.856, 12.491)
        pen_path.quadTo(8.98, 12.05, 9.362, 11.639)
        pen_path.closeSubpath()
        painter.drawPath(pen_path)

        painter.restore()


# ============================================================
# Time Drum Editor (ЧЧ : ММ : СС)
# ============================================================

class TimeDrumSegment(QLineEdit):
    confirm_requested = Signal()
    cancel_requested = Signal()
    value_changed = Signal(int)

    def __init__(self, max_val: int, is_minutes: bool = False, parent=None):
        super().__init__(parent)
        self.max_val = max_val
        self.is_minutes = is_minutes
        self.prev_segment = None
        self.next_segment = None

        self.setMaxLength(2)
        self.setAlignment(Qt.AlignCenter)
        self.setTextMargins(0, 0, 0, 0)
        self.setFixedSize(18, 16)
        self.setText("00")
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QLineEdit {
                color: #F0F2F4;
                font-size: 10px;
                font-weight: 700;
                background-color: rgba(255, 255, 255, 0.08);
                border: 1px solid rgba(255, 255, 255, 0.14);
                border-radius: 4px;
                padding: 0px;
                margin: 0px;
                selection-background-color: rgba(130, 170, 255, 0.28);
            }
            QLineEdit:hover {
                background-color: rgba(255, 255, 255, 0.12);
                border: 1px solid rgba(130, 170, 255, 0.35);
            }
            QLineEdit:focus {
                background-color: rgba(255, 255, 255, 0.08);
                border: 1px solid rgba(130, 170, 255, 0.45);
            }
        """)
        self.textChanged.connect(self._on_text_changed)

    def _on_text_changed(self, _text: str):
        self.value_changed.emit(self.get_value())

    def get_value(self) -> int:
        txt = self.text().strip()
        if not txt.isdigit():
            return 0
        return max(0, min(self.max_val, int(txt)))

    def set_value(self, val: int):
        clamped = val % (self.max_val + 1)
        self.setText(f"{clamped:02d}")
        self.value_changed.emit(clamped)

    def step_value(self, delta_steps: int, shift_held: bool = False):
        step = 5 if (self.is_minutes and shift_held) else 1
        new_val = (self.get_value() + delta_steps * step) % (self.max_val + 1)
        self.set_value(new_val)
        self.selectAll()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        QTimer.singleShot(0, self.selectAll)

    def focusOutEvent(self, event):
        self.set_value(self.get_value())
        super().focusOutEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return
        direction = 1 if delta > 0 else -1
        shift_held = bool(event.modifiers() & Qt.ShiftModifier)
        self.step_value(direction, shift_held=shift_held)
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()

        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.set_value(self.get_value())
            self.confirm_requested.emit()
            event.accept()
            return

        if key == Qt.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return

        if key == Qt.Key_Up:
            step = 5 if (self.is_minutes and (event.modifiers() & Qt.ShiftModifier)) else 1
            self.set_value((self.get_value() + step) % (self.max_val + 1))
            self.selectAll()
            event.accept()
            return

        if key == Qt.Key_Down:
            step = 5 if (self.is_minutes and (event.modifiers() & Qt.ShiftModifier)) else 1
            self.set_value((self.get_value() - step) % (self.max_val + 1))
            self.selectAll()
            event.accept()
            return

        if key == Qt.Key_Left:
            if (self.cursorPosition() == 0 or self.hasSelectedText()) and self.prev_segment is not None:
                self.prev_segment.setFocus()
                self.prev_segment.selectAll()
                event.accept()
                return
            super().keyPressEvent(event)
            return

        if key == Qt.Key_Right:
            if (self.cursorPosition() == len(self.text()) or self.hasSelectedText()) and self.next_segment is not None:
                self.next_segment.setFocus()
                self.next_segment.selectAll()
                event.accept()
                return
            super().keyPressEvent(event)
            return

        if key == Qt.Key_Backspace:
            if not self.text() and self.prev_segment is not None:
                self.prev_segment.setFocus()
                self.prev_segment.selectAll()
                event.accept()
                return
            super().keyPressEvent(event)
            return

        if key in (Qt.Key_Delete, Qt.Key_Tab, Qt.Key_Backtab, Qt.Key_Home, Qt.Key_End):
            super().keyPressEvent(event)
            return

        text = event.text()
        if text and text.isdigit():
            super().keyPressEvent(event)
            current = self.text()
            if len(current) == 2 and current.isdigit():
                clamped = min(self.max_val, int(current))
                self.setText(f"{clamped:02d}")
                if self.next_segment is not None:
                    self.next_segment.setFocus()
                    self.next_segment.selectAll()
            return

        event.ignore()


class _DrumNeighborLabel(QLabel):
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(18, 10)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.PointingHandCursor)
        self.setStyleSheet("""
            QLabel {
                color: rgba(255, 255, 255, 0.30);
                font-size: 8px;
                font-weight: 600;
                background: transparent;
                padding: 0px;
                margin: 0px;
            }
            QLabel:hover {
                color: rgba(255, 255, 255, 0.55);
            }
        """)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class TimeDrumColumn(QWidget):
    def __init__(self, max_val: int, is_minutes: bool = False, parent=None):
        super().__init__(parent)
        self.max_val = max_val
        self.setFixedSize(18, 36)
        self.setAttribute(Qt.WA_TranslucentBackground)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.prev_label = _DrumNeighborLabel(self)
        self.edit = TimeDrumSegment(max_val, is_minutes=is_minutes, parent=self)
        self.next_label = _DrumNeighborLabel(self)

        layout.addWidget(self.prev_label)
        layout.addWidget(self.edit)
        layout.addWidget(self.next_label)

        self.edit.value_changed.connect(self.sync_neighbors)
        self.prev_label.clicked.connect(self._on_prev_clicked)
        self.next_label.clicked.connect(self._on_next_clicked)
        self.sync_neighbors(0)

    def sync_neighbors(self, current_val: int):
        mod = self.max_val + 1
        prev_val = (current_val - 1) % mod
        next_val = (current_val + 1) % mod
        self.prev_label.setText(f"{prev_val:02d}")
        self.next_label.setText(f"{next_val:02d}")

    def _on_prev_clicked(self):
        self.edit.step_value(-1)
        self.edit.setFocus()

    def _on_next_clicked(self):
        self.edit.step_value(1)
        self.edit.setFocus()

    def wheelEvent(self, event):
        self.edit.wheelEvent(event)


class TimeDrumEditor(QWidget):
    confirm_requested = Signal()
    cancel_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(58, 36)
        self.setAttribute(Qt.WA_TranslucentBackground)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.hh_col = TimeDrumColumn(99, is_minutes=False, parent=self)
        self.mm_col = TimeDrumColumn(59, is_minutes=True, parent=self)
        self.ss_col = TimeDrumColumn(59, is_minutes=False, parent=self)

        self.hh_edit = self.hh_col.edit
        self.mm_edit = self.mm_col.edit
        self.ss_edit = self.ss_col.edit

        self.hh_edit.next_segment = self.mm_edit
        self.mm_edit.prev_segment = self.hh_edit
        self.mm_edit.next_segment = self.ss_edit
        self.ss_edit.prev_segment = self.mm_edit

        colon_style = """
            QLabel {
                color: rgba(240, 242, 244, 175);
                font-size: 10px;
                font-weight: 700;
                background: transparent;
                padding: 0px;
                margin: 0px;
            }
        """
        colon1 = QLabel(":", self)
        colon1.setFixedSize(2, 36)
        colon1.setAlignment(Qt.AlignCenter)
        colon1.setStyleSheet(colon_style)

        colon2 = QLabel(":", self)
        colon2.setFixedSize(2, 36)
        colon2.setAlignment(Qt.AlignCenter)
        colon2.setStyleSheet(colon_style)

        layout.addWidget(self.hh_col)
        layout.addWidget(colon1)
        layout.addWidget(self.mm_col)
        layout.addWidget(colon2)
        layout.addWidget(self.ss_col)

        for seg in (self.hh_edit, self.mm_edit, self.ss_edit):
            seg.confirm_requested.connect(self.confirm_requested.emit)
            seg.cancel_requested.connect(self.cancel_requested.emit)

    def set_hms(self, hh: int, mm: int, ss: int):
        self.hh_edit.set_value(min(99, max(0, hh)))
        self.mm_edit.set_value(min(59, max(0, mm)))
        self.ss_edit.set_value(min(59, max(0, ss)))

    def get_hms(self) -> tuple[int, int, int]:
        return (
            self.hh_edit.get_value(),
            self.mm_edit.get_value(),
            self.ss_edit.get_value(),
        )

    def focus_first(self):
        self.hh_edit.setFocus()
        self.hh_edit.selectAll()

    def wheelEvent(self, event):
        event.accept()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancel_requested.emit()
            event.accept()
            return
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.confirm_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


# ============================================================
# Окно заметки
# ============================================================

class _NoteTextEdit(QTextEdit):
    returnPressed = Signal()
    escapePressed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._enforcing = False
        self.setFrameStyle(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setAcceptRichText(False)
        self.setTabChangesFocus(False)
        self.setPlaceholderText("Note...")
        self.document().setDocumentMargin(0)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("""
            QTextEdit {
                color: rgba(240, 242, 244, 255);
                background: transparent;
                border: none;
                outline: none;
                padding: 0px;
                margin: 0px;
                font-size: 12px;
                font-weight: 700;
                selection-background-color: #4A535C;
            }
            QTextEdit:focus {
                border: none;
                outline: none;
            }
        """)
        self.textChanged.connect(self._enforce_limits)

    def _enforce_limits(self):
        if self._enforcing:
            return
        raw = self.toPlainText()
        cleaned = raw.replace("\r", " ").replace("\n", " ")
        if len(cleaned) > NOTE_MAX_LENGTH:
            cleaned = cleaned[:NOTE_MAX_LENGTH]
        if cleaned != raw:
            self._enforcing = True
            cursor = self.textCursor()
            pos = min(cursor.position(), len(cleaned))
            self.setPlainText(cleaned)
            self._apply_center_alignment()
            cursor = self.textCursor()
            cursor.setPosition(pos)
            self.setTextCursor(cursor)
            self._enforcing = False

    def _apply_center_alignment(self):
        block_fmt = self.textCursor().blockFormat()
        block_fmt.setAlignment(Qt.AlignCenter)
        cursor = self.textCursor()
        cursor.select(QTextCursor.Document)
        cursor.setBlockFormat(block_fmt)

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str):
        cleaned = (text or "").replace("\r", " ").replace("\n", " ")[:NOTE_MAX_LENGTH]
        self._enforcing = True
        self.setPlainText(cleaned)
        self._apply_center_alignment()
        self.moveCursor(QTextCursor.End)
        self._enforcing = False

    def cursorPosition(self) -> int:
        return self.textCursor().position()

    def setCursorPosition(self, pos: int):
        cursor = self.textCursor()
        pos = max(0, min(pos, len(self.toPlainText())))
        cursor.setPosition(pos)
        self.setTextCursor(cursor)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if not (event.modifiers() & Qt.ShiftModifier):
                self.returnPressed.emit()
            event.accept()
            return
        if key == Qt.Key_Escape:
            self.escapePressed.emit()
            event.accept()
            return
        # Блокируем ввод новых символов сверх лимита 36 (кроме замены выделения и управляющих клавиш)
        if (
            event.text()
            and event.text().isprintable()
            and not (event.modifiers() & (Qt.ControlModifier | Qt.AltModifier))
            and not self.textCursor().hasSelection()
            and len(self.toPlainText()) >= NOTE_MAX_LENGTH
        ):
            event.ignore()
            return
        super().keyPressEvent(event)


class NoteWindow(QWidget):
    def __init__(self, owner):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.owner = owner
        self.drag_position = None

        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedHeight(NOTE_HEIGHT)
        self.setMinimumWidth(NOTE_MIN_WIDTH)
        self.setMaximumWidth(NOTE_MAX_WIDTH)

        if ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(ICON_PATH)))

        self.editor = _NoteTextEdit(self)

        self.display_label = QLabel(self)
        self.display_label.setAlignment(Qt.AlignCenter)
        self.display_label.setWordWrap(False)
        self.display_label.setStyleSheet("""
            QLabel {
                color: rgba(240, 242, 244, 255);
                background: transparent;
                border: none;
                padding: 0px 10px;
                font-size: 12px;
                font-weight: 700;
            }
        """)
        self.display_label.hide()

        self.editor.returnPressed.connect(self.finish_editing)
        self.editor.escapePressed.connect(self.cancel_editing)
        self.editor.textChanged.connect(self.update_note_size)

        self.installEventFilter(self)
        self.editor.installEventFilter(self)
        self.editor.viewport().installEventFilter(self)
        self.display_label.installEventFilter(self)

        self.update_note_size()
        self.hide()

    def get_opacity_alpha(self):
        if self.owner is None:
            return 242
        opacity = max(20, min(100, self.owner.note_opacity))
        return int(255 * opacity / 100)

    def update_opacity(self):
        alpha_factor = self.get_opacity_alpha() / 255.0
        self.editor.setStyleSheet(f"""
            QTextEdit {{
                background: transparent;
                border: none;
                outline: none;
                padding: 0px;
                margin: 0px;
                font-size: 12px;
                font-weight: 700;
                selection-background-color: #4A535C;
                color: rgba(255, 255, 255, {alpha_factor:.2f});
            }}
            QTextEdit:focus {{
                border: none;
                outline: none;
            }}
        """)
        self.display_label.setStyleSheet(f"""
            QLabel {{
                background: transparent;
                border: none;
                padding: 0px 10px;
                font-size: 12px;
                font-weight: 700;
                color: rgba(255, 255, 255, {alpha_factor:.2f});
            }}
        """)
        self.update()
        self.editor.update()
        self.display_label.update()

    def _compute_wrapped_note(self, text: str) -> tuple[str, int, int]:
        """Рассчитывает перенос (максимум 2 строки, WrapAtWordBoundaryOrAnywhere), многоточие и габариты"""
        font_metrics = QFontMetrics(self.display_label.font())
        side_padding = 24  # 10px * 2 + 4px внутр. поля
        avail_max_text_w = max(40, NOTE_MAX_WIDTH - side_padding)

        if not text:
            text_w = font_metrics.horizontalAdvance(self.editor.placeholderText())
            box_w = max(NOTE_MIN_WIDTH, min(NOTE_MAX_WIDTH, text_w + side_padding + 4))
            return "", box_w, NOTE_HEIGHT

        layout = QTextLayout(text, self.display_label.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        option.setAlignment(Qt.AlignCenter)
        layout.setTextOption(option)

        lines = []
        layout.beginLayout()
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(avail_max_text_w)
            lines.append(line)
        layout.endLayout()

        if len(lines) <= 1:
            natural_w = int(lines[0].naturalTextWidth() + 0.999) if lines else 0
            box_w = max(NOTE_MIN_WIDTH, min(NOTE_MAX_WIDTH, natural_w + side_padding + 4))
            return text, box_w, NOTE_HEIGHT

        line1 = text[lines[0].textStart() : lines[0].textStart() + lines[0].textLength()].rstrip()
        rest = text[lines[1].textStart():].lstrip()
        if len(lines) == 2:
            wrapped = f"{line1}\n{rest}"
        else:
            line2_elided = font_metrics.elidedText(rest, Qt.ElideRight, avail_max_text_w)
            wrapped = f"{line1}\n{line2_elided}"

        return wrapped, NOTE_MAX_WIDTH, NOTE_HEIGHT_2LINE

    def update_note_size(self):
        text = self.editor.text()
        is_editing = bool(self.owner is not None and self.owner.note_editing)

        if is_editing:
            wrapped_text, new_width, new_height = self._compute_wrapped_note(text)
            self.setFixedSize(new_width, new_height)
            self.editor.setGeometry(12, 3, self.width() - 24, new_height - 6)
            self.editor.show()
            self.display_label.hide()
            self.setToolTip("")
        else:
            clean_text = text.strip()
            wrapped_text, new_width, new_height = self._compute_wrapped_note(clean_text)
            self.setFixedSize(new_width, new_height)
            self.display_label.setText(wrapped_text)
            self.display_label.setGeometry(2, 2, self.width() - 4, new_height - 4)
            self.display_label.setToolTip(clean_text)
            self.setToolTip(clean_text)
            self.editor.hide()
            self.display_label.show()

        if self.isVisible():
            self.update_position()

    def update_position(self):
        if self.owner is None:
            return
        timer_geometry = self.owner.frameGeometry()
        x = timer_geometry.center().x() - self.width() // 2
        y = timer_geometry.top() - self.height() - 1
        self.move(x, y)

    def show_note(self):
        self.update_note_size()
        self.update_position()
        self.show()
        self.raise_()
        self.activateWindow()
        self.editor.setFocus()
        self.editor.setCursorPosition(len(self.editor.text()))

    def start_editing(self):
        if not self.isVisible():
            return
        if self.owner is not None:
            self.owner.note_editing = True
        self.update_note_size()
        self.activateWindow()
        self.editor.setFocus()
        self.editor.setCursorPosition(len(self.editor.text()))

    def finish_editing(self):
        if self.owner is None:
            return
        text = self.editor.text().strip()[:NOTE_MAX_LENGTH]
        if text != self.editor.text():
            self.editor.setText(text)
        self.owner.note_text = text
        self.owner.note_editing = False
        self.editor.clearFocus()
        self.update_note_size()

        if not text:
            QTimer.singleShot(0, self.owner.hide_note)

    def cancel_editing(self):
        if self.owner is None:
            return
        prev_text = (self.owner.note_text or "")[:NOTE_MAX_LENGTH]
        self.editor.setText(prev_text)
        self.owner.note_editing = False
        self.editor.clearFocus()
        self.update_note_size()

        if not prev_text.strip():
            QTimer.singleShot(0, self.owner.hide_note)

    def hide_note(self):
        self.editor.clearFocus()
        self.hide()

    def focusOutEvent(self, event):
        if self.owner is not None and self.owner.note_editing:
            self.finish_editing()
        super().focusOutEvent(event)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonPress:
            if obj is self.display_label:
                self.start_editing()
                return True
            if obj is self.editor or obj is self.editor.viewport():
                if self.owner is not None:
                    self.owner.note_editing = True
                self.editor.setFocus()
            else:
                if self.owner is not None and self.owner.note_editing:
                    self.finish_editing()
        elif event.type() == QEvent.WindowDeactivate:
            if self.owner is not None:
                if self.owner.note_editing:
                    self.finish_editing()
                elif not self.owner.note_text.strip():
                    QTimer.singleShot(0, self.owner.hide_note)
        elif event.type() == QEvent.FocusOut:
            if (obj is self.editor or obj is self.editor.viewport()) and self.owner is not None and self.owner.note_editing:
                QTimer.singleShot(0, self.finish_editing)

        return super().eventFilter(obj, event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton and self.drag_position is not None:
            new_position = event.globalPosition().toPoint() - self.drag_position
            self.move(new_position)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_position = None
            if self.owner is not None:
                self.update_position()
            event.accept()

    @staticmethod
    def _build_rounded_path(x: float, y: float, w: float, h: float, r_top: float, r_bottom: float) -> QPainterPath:
        path = QPainterPath()
        path.moveTo(x + r_top, y)
        path.lineTo(x + w - r_top, y)
        path.quadTo(x + w, y, x + w, y + r_top)
        path.lineTo(x + w, y + h - r_bottom)
        path.quadTo(x + w, y + h, x + w - r_bottom, y + h)
        path.lineTo(x + r_bottom, y + h)
        path.quadTo(x, y + h, x, y + h - r_bottom)
        path.lineTo(x, y + r_top)
        path.quadTo(x, y, x + r_top, y)
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        alpha = self.get_opacity_alpha()

        for i in range(4):
            shadow_alpha = int((18 - i * 4) * alpha / 255)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QColor(0, 0, 0, max(shadow_alpha, 2)))
            painter.drawRoundedRect(i, i, self.width() - 1 - i * 2, self.height() - 1 - i * 2, 5, 5)

        painter.setBrush(QColor(21, 25, 30, alpha))
        border_alpha = int(255 * alpha / 255)
        painter.setPen(QColor(60, 67, 75, border_alpha))
        painter.drawRoundedRect(1, 1, self.width() - 3, self.height() - 3, 5, 5)


# ============================================================
# Settings Dialog
# ============================================================

class SettingsDialog(QDialog):
    def __init__(self, button_sound, timer_sound, timer_sound_loop, autostart, note_opacity, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MTimer Settings")
        self.setFixedWidth(320)

        if ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(ICON_PATH)))

        self.setStyleSheet("""
            QDialog {
                background: #15191E;
                color: #F0F2F4;
            }
            QLabel {
                color: #F0F2F4;
                font-size: 13px;
            }
            QCheckBox {
                color: #F0F2F4;
                font-size: 13px;
                spacing: 8px;
            }
            QCheckBox::indicator {
                width: 15px;
                height: 15px;
            }
            QCheckBox::indicator:unchecked {
                border: 1px solid #59616A;
                background: #20252B;
                border-radius: 4px;
            }
            QCheckBox::indicator:checked {
                border: 1px solid #8A949E;
                background: #7D8791;
                border-radius: 4px;
            }
            QSlider::groove:horizontal {
                height: 4px;
                background: #343B42;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #7D8791;
                width: 14px;
                margin: -5px 0px;
                border-radius: 7px;
            }
            QPushButton {
                background: #252B31;
                color: #F0F2F4;
                border: 1px solid #3D454D;
                border-radius: 6px;
                padding: 6px 14px;
            }
            QPushButton:hover {
                background: #30373F;
            }
            QPushButton:pressed {
                background: #1D2227;
            }
        """)

        layout = QVBoxLayout()
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        # Sounds
        sound_title = QLabel("Sounds")
        sound_title.setStyleSheet("font-size: 15px; font-weight: 700; margin-bottom: 3px;")
        layout.addWidget(sound_title)

        self.button_sound_checkbox = QCheckBox("Button sounds")
        self.button_sound_checkbox.setChecked(button_sound)
        layout.addWidget(self.button_sound_checkbox)

        self.timer_sound_checkbox = QCheckBox("Timer completion sound")
        self.timer_sound_checkbox.setChecked(timer_sound)
        layout.addWidget(self.timer_sound_checkbox)

        self.loop_checkbox = QCheckBox("Loop completion sound")
        self.loop_checkbox.setChecked(timer_sound_loop)
        layout.addWidget(self.loop_checkbox)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color: #343B42;")
        layout.addWidget(line)

        # Note
        note_title = QLabel("Note")
        note_title.setStyleSheet("font-size: 15px; font-weight: 700; margin-bottom: 3px;")
        layout.addWidget(note_title)

        opacity_layout = QHBoxLayout()
        opacity_label = QLabel("Note opacity")
        self.opacity_value_label = QLabel()
        self.note_opacity_slider = QSlider(Qt.Horizontal)
        self.note_opacity_slider.setMinimum(20)
        self.note_opacity_slider.setMaximum(100)
        self.note_opacity_slider.setValue(note_opacity)
        self.opacity_value_label.setFixedWidth(38)
        self.opacity_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        opacity_layout.addWidget(opacity_label)
        opacity_layout.addWidget(self.opacity_value_label)
        layout.addLayout(opacity_layout)
        layout.addWidget(self.note_opacity_slider)

        self.update_opacity_label(note_opacity)
        self.note_opacity_slider.valueChanged.connect(self.update_opacity_label)

        line2 = QFrame()
        line2.setFrameShape(QFrame.HLine)
        line2.setStyleSheet("color: #343B42;")
        layout.addWidget(line2)

        # Startup
        autostart_title = QLabel("Startup")
        autostart_title.setStyleSheet("font-size: 15px; font-weight: 700; margin-bottom: 3px;")
        layout.addWidget(autostart_title)

        self.autostart_checkbox = QCheckBox("Start MTimer with Windows")
        self.autostart_checkbox.setChecked(autostart)
        layout.addWidget(self.autostart_checkbox)

        # Patreon
        line3 = QFrame()
        line3.setFrameShape(QFrame.HLine)
        line3.setStyleSheet("color: #343B42;")
        layout.addWidget(line3)

        patreon_label = QLabel('<a href="https://www.patreon.com/cw/Vokaluk">Support MTimer on Patreon</a>')
        patreon_label.setOpenExternalLinks(True)
        patreon_label.setAlignment(Qt.AlignCenter)
        patreon_label.setStyleSheet("""
            QLabel {
                color: #9AA3AC;
                font-size: 12px;
            }
            QLabel a {
                color: #FF6B35;
                text-decoration: none;
            }
            QLabel a:hover {
                color: #FF8A22;
                text-decoration: underline;
            }
        """)
        layout.addWidget(patreon_label)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.setLayout(layout)

    def update_opacity_label(self, value):
        self.opacity_value_label.setText(f"{value}%")

    def get_settings(self):
        return {
            "button_sound": self.button_sound_checkbox.isChecked(),
            "timer_sound": self.timer_sound_checkbox.isChecked(),
            "timer_sound_loop": self.loop_checkbox.isChecked(),
            "autostart": self.autostart_checkbox.isChecked(),
            "note_opacity": self.note_opacity_slider.value(),
        }


# ============================================================
# MTimer
# ============================================================

class MTimer(QWidget):
    def __init__(self):
        super().__init__()

        self.config = load_config()
        self.minutes = int(self.config["minutes"])
        self.old_minutes = self.minutes
        self.button_sound_enabled = bool(self.config["button_sound"])
        self.timer_sound_enabled = bool(self.config["timer_sound"])
        self.timer_sound_loop = bool(self.config["timer_sound_loop"])
        self.autostart_enabled = bool(self.config["autostart"])
        self.note_opacity = int(self.config["note_opacity"])
        self.active_mode = int(self.config.get("active_mode", MODE_TIMER))

        real_autostart = is_autostart_enabled()
        if real_autostart != self.autostart_enabled:
            self.autostart_enabled = real_autostart
            self.config["autostart"] = real_autostart
            save_config(self.config)

        self.setWindowTitle("MTimer")
        if ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(ICON_PATH)))

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.radius = 6
        self.drag_position = None

        self.setFixedSize(TIMER_WIDTH, TIMER_HEIGHT)

        # ------------------ Режим Таймера (Mode 0) ------------------
        self.editing = False
        self.configured_seconds = self.minutes * 60
        self.old_configured_seconds = self.configured_seconds
        self.remaining_seconds = self.configured_seconds
        self.running = False
        self.paused = False
        self.finished = False

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.tick)

        # ----------------- Режим Секундомера (Mode 1) ---------------
        self.sw_elapsed_timer = QElapsedTimer()
        self.sw_accumulated_ms = 0
        self.sw_running = False
        self.sw_paused = False

        self.sw_update_timer = QTimer(self)
        self.sw_update_timer.setInterval(50)
        self.sw_update_timer.timeout.connect(self.sw_tick)

        # ------------------- Режим Часов (Mode 2) -------------------
        self.clock_timer = QTimer(self)
        self.clock_timer.setInterval(1000)
        self.clock_timer.timeout.connect(self.clock_tick)

        # -------------------------- Заметки -------------------------
        self.note_visible = False
        self.note_editing = False
        self.note_text = ""
        self.note_window = NoteWindow(self)

        # Всплывающее меню режимов (Pop-up Bar)
        self.mode_popup = ModePopup(self)

        self.position_timer = QTimer(self)
        self.position_timer.setInterval(50)
        self.position_timer.timeout.connect(self.on_position_timer_tick)

        # Отложенное сохранение настроек без фризов UI
        self.save_config_timer = QTimer(self)
        self.save_config_timer.setSingleShot(True)
        self.save_config_timer.setInterval(500)
        self.save_config_timer.timeout.connect(lambda: save_config(self.config))

        # -------------------------- Звуки ---------------------------
        self.click_sound = QSoundEffect(self)
        self.click_sound.setVolume(0.35)
        if CLICK_SOUND.exists():
            self.click_sound.setSource(QUrl.fromLocalFile(str(CLICK_SOUND)))

        self.done_sound = QSoundEffect(self)
        self.done_sound.setVolume(0.7)
        if DONE_SOUND.exists():
            self.done_sound.setSource(QUrl.fromLocalFile(str(DONE_SOUND)))

        self.done_sound_loop_active = False
        self.done_sound_loop_timer = QTimer(self)
        self.done_sound_loop_timer.setSingleShot(True)
        self.done_sound_loop_timer.timeout.connect(self.restart_done_sound)

        # ============================================================
        # UI ЭЛЕМЕНТЫ (Zero-Jump Layout)
        # ============================================================

        # 1. Top Bar: Кнопка-шеврон (▲/▼)
        self.chevron_btn = ChevronButton(self)
        self.chevron_btn.clicked.connect(self.toggle_mode_popup)

        # 2. Общий стиль для цифр всех 3-х режимов
        DIGIT_STYLE = """
            QLabel {
                color: #F0F2F4;
                font-size: 13px;
                font-weight: 700;
                background: transparent;
            }
        """

        # Таймер: Лейбл и Поле ввода (барабаны ЧЧ : ММ : СС)
        self.time_label = QLabel(self)
        self.time_label.setStyleSheet(DIGIT_STYLE)
        self.time_label.setFixedHeight(15)

        self.time_edit = TimeDrumEditor(self)
        self.time_edit.hide()
        self.time_edit.confirm_requested.connect(self.confirm_edit)
        self.time_edit.cancel_requested.connect(self.cancel_edit)

        # Quick Adjust Buttons: '-' и '+' (Нижний ярус)
        quick_btn_style = """
            QPushButton {
                background: #1C2128;
                border: 1px solid #333945;
                border-radius: 3px;
                color: rgba(200, 205, 210, 180);
                font-size: 11px;
                font-weight: bold;
                padding: 0px;
                padding-bottom: 1px;
            }
            QPushButton:hover {
                background: #252D37;
                border-color: #FF9800;
                color: #FFFFFF;
            }
            QPushButton:pressed {
                background: #14171D;
                border-color: #E65100;
                color: #FF9800;
            }
            QPushButton:disabled {
                background: #15191E;
                border-color: #262B33;
                color: rgba(120, 125, 130, 70);
            }
        """
        self.sub_button = QPushButton("−", self)
        self.sub_button.setFixedSize(18, 10)
        self.sub_button.setToolTip("−1 min (Shift/Ctrl: −5 min)")
        self.sub_button.setStyleSheet(quick_btn_style)
        self.sub_button.clicked.connect(lambda: self.adjust_time(-1, -5))

        self.add_button = QPushButton("+", self)
        self.add_button.setFixedSize(18, 10)
        self.add_button.setToolTip("+1 min (Shift/Ctrl: +5 min)")
        self.add_button.setStyleSheet(quick_btn_style)
        self.add_button.clicked.connect(lambda: self.adjust_time(1, 5))

        # Секундомер: Лейбл
        self.sw_label = QLabel("00:00.0", self)
        self.sw_label.setStyleSheet(DIGIT_STYLE)
        self.sw_label.setFixedHeight(15)
        self.sw_label.hide()

        # Часы: Лейбл
        self.clock_label = QLabel(self)
        self.clock_label.setStyleSheet(DIGIT_STYLE)
        self.clock_label.setFixedHeight(15)
        self.clock_label.hide()

        # 3. Боковые элементы
        # Note button (слева во всех режимах)
        self.note_button = NoteButton(self)
        self.note_button.clicked.connect(self.toggle_note)

        # Action button (Play / Pause / Confirm)
        self.action_button = ActionButton(self)
        self.action_button.setText("▶")
        self.action_button.clicked.connect(self.action_clicked)

        # Stop button
        self.stop_button = QPushButton("■", self)
        self.stop_button.setFixedSize(18, 18)
        self.stop_button.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                color: rgba(220, 225, 230, 180);
                font-size: 12px;
                padding: 0px;
            }
            QPushButton:hover {
                color: rgba(255, 255, 255, 255);
            }
            QPushButton:pressed {
                color: white;
            }
            QPushButton:disabled {
                color: rgba(120, 125, 130, 80);
            }
        """)
        self.stop_button.clicked.connect(self.stop_clicked)
        self.stop_button.hide()

        # Close button
        self.close_button = QPushButton("×", self)
        self.close_button.setFixedSize(10, 10)
        self.close_button.setStyleSheet("""
            QPushButton {
                background: transparent;
                border: none;
                color: rgba(180, 185, 190, 150);
                font-size: 12px;
                font-weight: normal;
                padding: 0px;
                margin: 0px;
            }
            QPushButton:hover {
                color: rgba(240, 240, 240, 230);
            }
            QPushButton:pressed {
                color: white;
            }
            QPushButton:disabled {
                color: rgba(100, 105, 110, 70);
            }
        """)
        self.close_button.clicked.connect(self.close_or_cancel)

        # Инициализация режимов и времени
        self.update_time_display()
        self.clock_tick()
        self.set_mode(self.active_mode, play_sound=False)
        self.restore_window_position()

    # ========================================================
    # Управление всплывающим меню и блокировками
    # ========================================================

    def is_mode_switch_locked(self) -> bool:
        """Переключение заблокировано, если запущен отсчет таймера или секундомера"""
        return self.running or self.sw_running

    def update_mode_tabs_state(self):
        locked = self.is_mode_switch_locked()
        self.chevron_btn.setEnabled(not locked)
        if locked and self.mode_popup.isVisible():
            self.hide_mode_popup()

    def toggle_mode_popup(self):
        if self.is_mode_switch_locked():
            return
        self.play_click()
        if self.mode_popup.isVisible():
            self.hide_mode_popup()
        else:
            self.show_mode_popup()

    def show_mode_popup(self):
        if self.is_mode_switch_locked():
            return
        self.mode_popup.show_popup()
        self.chevron_btn.set_open(True)
        self.position_timer.start()

    def hide_mode_popup(self):
        self.mode_popup.hide_popup()
        self.chevron_btn.set_open(False)

    def switch_mode_from_user(self, mode_idx: int):
        if self.is_mode_switch_locked() or self.active_mode == mode_idx:
            return
        self.play_click()
        self.set_mode(mode_idx)

    def set_mode(self, mode_idx: int, play_sound: bool = True):
        if self.is_mode_switch_locked():
            return

        self.active_mode = mode_idx
        self.config["active_mode"] = self.active_mode
        self.save_config_timer.start()

        self.update_mode_tabs_state()

        if mode_idx == MODE_TIMER:
            self.time_label.setVisible(not self.editing)
            self.time_edit.setVisible(self.editing)
            self.sub_button.show()
            self.add_button.show()
            self.sw_label.hide()
            self.clock_label.hide()
            self.action_button.show()
            self.action_button.setPauseMode(self.running)
            if self.finished:
                self.action_button.setText("↻")
            elif self.editing:
                self.action_button.setText("✓")
            elif not self.running:
                self.action_button.setText("▶")
            self.stop_button.setVisible(self.paused)
            self.clock_timer.stop()
            self.update_time_display()

        elif mode_idx == MODE_STOPWATCH:
            self.time_label.hide()
            self.time_edit.hide()
            self.sub_button.hide()
            self.add_button.hide()
            self.sw_label.show()
            self.clock_label.hide()
            self.action_button.show()
            self.action_button.setPauseMode(self.sw_running)
            if not self.sw_running:
                self.action_button.setText("▶")
            self.stop_button.setVisible(self.sw_paused and self.sw_accumulated_ms > 0)
            self.clock_timer.stop()

        elif mode_idx == MODE_CLOCK:
            self.time_label.hide()
            self.time_edit.hide()
            self.sub_button.hide()
            self.add_button.hide()
            self.sw_label.hide()
            self.clock_label.show()
            self.action_button.hide()
            self.stop_button.hide()
            self.clock_tick()
            if not self.clock_timer.isActive():
                self.clock_timer.start()

        self.update_layout()

    def wheelEvent(self, event):
        """Прокрутка колесика мыши над виджетом переключает режимы 0 ↔ 1 ↔ 2"""
        if self.editing or self.is_mode_switch_locked():
            event.ignore()
            return

        delta = event.angleDelta().y()
        if delta == 0:
            event.ignore()
            return

        if delta > 0:
            next_mode = (self.active_mode - 1) % 3
        else:
            next_mode = (self.active_mode + 1) % 3

        self.play_click()
        self.set_mode(next_mode)
        event.accept()

    # ========================================================
    # Quick Adjust Control (Таймер)
    # ========================================================

    def set_adjust_buttons_enabled(self, enabled: bool):
        self.sub_button.setEnabled(enabled)
        self.add_button.setEnabled(enabled)

    def adjust_time(self, default_step_min: int, fast_step_min: int):
        if self.editing or self.running or self.active_mode != MODE_TIMER:
            return

        self.play_click()

        modifiers = QApplication.keyboardModifiers()
        if modifiers & (Qt.ShiftModifier | Qt.ControlModifier):
            step = fast_step_min
        else:
            step = default_step_min

        # Если таймер завершился или был на паузе — возвращаемся в режим готовности
        if self.finished or self.paused:
            self.stop_done_sound()
            self.finished = False
            self.paused = False
            self.action_button.setPauseMode(False)
            self.action_button.setText("▶")
            self.stop_button.hide()
            self.close_button.setEnabled(True)

        new_minutes = max(1, self.minutes + step)
        self.minutes = new_minutes
        self.configured_seconds = self.minutes * 60
        self.remaining_seconds = self.configured_seconds
        self.config["minutes"] = self.minutes

        self.update_time_display()
        self.update_layout()

        # Сохранение с debounce, без фризов
        self.save_config_timer.start()

    # ========================================================
    # Note
    # ========================================================

    def toggle_note(self):
        self.play_click()
        if not self.note_visible:
            self.note_visible = True
            self.note_editing = True
            self.note_window.editor.setText(self.note_text)
            self.note_window.show_note()
            self.position_timer.start()
            return
        self.hide_note()

    def hide_note(self):
        if not self.note_visible:
            return
        self.note_visible = False
        self.note_editing = False
        self.note_window.hide_note()
        self.position_timer.stop()
        self.note_text = ""
        self.note_window.editor.clear()

    def update_note_position(self):
        if not self.note_visible:
            return
        self.note_window.update_position()

    def on_position_timer_tick(self):
        self.update_note_position()
        if self.mode_popup.isVisible():
            self.mode_popup.update_position()

    # ========================================================
    # Sounds
    # ========================================================

    def play_click(self):
        if not self.button_sound_enabled or not CLICK_SOUND.exists():
            return
        self.click_sound.play()

    def play_done_sound(self):
        if not self.timer_sound_enabled or not DONE_SOUND.exists():
            return
        self.stop_done_sound()
        self.done_sound.play()
        if self.timer_sound_loop:
            self.done_sound_loop_active = True
            self.schedule_done_sound_loop()

    def schedule_done_sound_loop(self):
        if not self.done_sound_loop_active:
            return
        self.done_sound_loop_timer.start(500)

    def restart_done_sound(self):
        if not self.done_sound_loop_active or not self.timer_sound_enabled or not self.timer_sound_loop:
            self.stop_done_sound()
            return
        if not self.done_sound.isPlaying():
            self.done_sound.play()
        self.schedule_done_sound_loop()

    def stop_done_sound(self):
        self.done_sound_loop_active = False
        self.done_sound_loop_timer.stop()
        if self.done_sound.isPlaying():
            self.done_sound.stop()

    # ========================================================
    # Zero-Jump Layout (Фиксированная координатная сетка)
    # ========================================================

    def update_layout(self):
        width = TIMER_WIDTH
        height = self.height()
        center_y = height // 2

        # 1. Боковые кнопки (всегда на одном месте)
        self.note_button.move(6, center_y - self.note_button.height() // 2)
        self.action_button.move(width - 46, center_y - self.action_button.height() // 2)
        self.stop_button.move(width - 30, center_y - self.stop_button.height() // 2)
        self.close_button.move(width - self.close_button.width() - 4, 3)
        self.close_button.raise_()

        DIGIT_Y = 12  # Единая строго зафиксированная базовая линия цифр (поднята для зазора с кнопками +/-)

        # 2. Top Bar: Кнопка-шеврон (строго по математическому центру плашки)
        chevron_w = self.chevron_btn.width()
        chevron_x = (width - chevron_w) // 2
        self.chevron_btn.move(chevron_x, 1)

        # 3. Цифры времени и элементы управления (Строго по центру плашки)
        if self.active_mode == MODE_TIMER:
            self.time_label.adjustSize()
            lbl_x = (width - self.time_label.width()) // 2
            self.time_label.move(lbl_x, DIGIT_Y)
            self.time_edit.move(
                (width - self.time_edit.width()) // 2,
                (height - self.time_edit.height()) // 2,
            )

            # Кнопки '-' и '+' (нижний ярус, Y=28, строго по центру капсулы)
            btn_y = 28
            spacing = 6
            total_btns_w = self.sub_button.width() + spacing + self.add_button.width()
            start_btns_x = (width - total_btns_w) // 2
            self.sub_button.move(start_btns_x, btn_y)
            self.add_button.move(start_btns_x + self.sub_button.width() + spacing, btn_y)

        elif self.active_mode == MODE_STOPWATCH:
            self.sw_label.adjustSize()
            lbl_x = (width - self.sw_label.width()) // 2
            self.sw_label.move(lbl_x, DIGIT_Y)

        elif self.active_mode == MODE_CLOCK:
            self.clock_label.adjustSize()
            lbl_x = (width - self.clock_label.width()) // 2
            self.clock_label.move(lbl_x, DIGIT_Y)

    # ========================================================
    # Main button & Control
    # ========================================================

    def action_clicked(self):
        self.play_click()

        if self.active_mode == MODE_TIMER:
            if self.editing:
                self.confirm_edit()
                return
            if self.finished:
                self.reset_finished_timer()
                return
            if self.running:
                self.pause_timer()
                return
            if self.paused:
                self.resume_timer()
                return
            self.start_timer()

        elif self.active_mode == MODE_STOPWATCH:
            if self.sw_running:
                self.sw_pause()
            else:
                self.sw_start()

    def stop_clicked(self):
        self.play_click()
        if self.active_mode == MODE_TIMER:
            self.stop_and_reset()
        elif self.active_mode == MODE_STOPWATCH:
            self.sw_reset()

    # ========================================================
    # Таймер (Движок)
    # ========================================================

    def start_timer(self):
        if self.remaining_seconds <= 0:
            return
        self.stop_done_sound()
        self.running = True
        self.paused = False
        self.finished = False
        self.timer.start()

        self.set_adjust_buttons_enabled(False)
        self.update_mode_tabs_state()

        self.action_button.setPauseMode(True)
        self.stop_button.hide()
        self.stop_button.setEnabled(False)
        self.close_button.setEnabled(False)
        self.update_layout()

    def pause_timer(self):
        if not self.running:
            return
        self.running = False
        self.paused = True
        self.timer.stop()

        self.set_adjust_buttons_enabled(True)
        self.update_mode_tabs_state()

        self.action_button.setPauseMode(False)
        self.action_button.setText("▶")
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        self.close_button.setEnabled(True)
        self.update_layout()

    def resume_timer(self):
        if not self.paused or self.remaining_seconds <= 0:
            return
        self.running = True
        self.paused = False
        self.timer.start()

        self.set_adjust_buttons_enabled(False)
        self.update_mode_tabs_state()

        self.action_button.setPauseMode(True)
        self.stop_button.setEnabled(False)
        self.stop_button.hide()
        self.close_button.setEnabled(False)
        self.update_layout()

    def stop_and_reset(self):
        if self.running:
            return
        self.stop_done_sound()
        self.timer.stop()
        self.running = False
        self.paused = False
        self.finished = False
        self.remaining_seconds = self.configured_seconds

        self.set_adjust_buttons_enabled(True)
        self.update_mode_tabs_state()

        self.action_button.setPauseMode(False)
        self.action_button.setText("▶")
        self.stop_button.setEnabled(True)
        self.stop_button.hide()
        self.close_button.setEnabled(True)

        self.update_time_display()
        self.update_layout()

    def reset_finished_timer(self):
        self.stop_done_sound()
        self.timer.stop()
        self.running = False
        self.paused = False
        self.finished = False
        self.remaining_seconds = self.configured_seconds

        self.set_adjust_buttons_enabled(True)
        self.update_mode_tabs_state()

        self.action_button.setPauseMode(False)
        self.action_button.setText("▶")
        self.stop_button.setEnabled(True)
        self.stop_button.hide()
        self.close_button.setEnabled(True)

        self.update_time_display()
        self.update_layout()

    def tick(self):
        if self.remaining_seconds <= 0:
            self.finish_timer()
            return
        self.remaining_seconds -= 1
        self.update_countdown_display()
        if self.remaining_seconds <= 0:
            self.finish_timer()

    def finish_timer(self):
        self.remaining_seconds = 0
        self.running = False
        self.paused = False
        self.finished = True
        self.timer.stop()

        self.set_adjust_buttons_enabled(True)
        self.update_mode_tabs_state()

        self.stop_button.hide()
        self.stop_button.setEnabled(False)
        self.close_button.setEnabled(True)
        self.action_button.setPauseMode(False)
        self.action_button.setText("↻")

        self.update_countdown_display()
        self.play_done_sound()
        self.update_layout()

    def update_countdown_display(self):
        total_seconds = self.remaining_seconds
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        seconds = total_seconds % 60

        if hours > 0:
            text = f"{hours}:{minutes:02d}:{seconds:02d}"
        else:
            text = f"{minutes}:{seconds:02d}"

        self.time_label.setText(text)
        self.update_layout()

    def update_time_display(self):
        total_seconds = self.remaining_seconds if hasattr(self, "remaining_seconds") else self.minutes * 60
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        seconds = total_seconds % 60

        if hours > 0:
            text = f"{hours}:{minutes:02d}:{seconds:02d}"
        else:
            text = f"{minutes}:{seconds:02d}"

        self.time_label.setText(text)
        self.update_layout()

    def start_editing(self):
        if self.editing or self.running or self.paused or self.finished or self.active_mode != MODE_TIMER:
            return
        self.play_click()
        self.editing = True
        self.old_minutes = self.minutes
        self.old_configured_seconds = self.configured_seconds

        total_seconds = max(0, self.remaining_seconds)
        hh = total_seconds // 3600
        mm = (total_seconds % 3600) // 60
        ss = total_seconds % 60
        self.time_edit.set_hms(hh, mm, ss)

        self.time_label.hide()
        self.chevron_btn.hide()
        self.sub_button.hide()
        self.add_button.hide()
        self.time_edit.show()

        self.set_adjust_buttons_enabled(False)

        self.action_button.setPauseMode(False)
        self.action_button.setText("✓")
        self.time_edit.focus_first()
        self.update_layout()

    def confirm_edit(self):
        if not self.editing:
            return
        hh, mm, ss = self.time_edit.get_hms()
        total_seconds = hh * 3600 + mm * 60 + ss
        if total_seconds <= 0:
            return

        self.configured_seconds = total_seconds
        self.remaining_seconds = total_seconds
        self.minutes = max(1, (total_seconds + 59) // 60)
        self.running = False
        self.paused = False
        self.finished = False
        self.timer.stop()
        self.stop_done_sound()

        self.config["minutes"] = self.minutes
        save_config(self.config)

        self.editing = False
        self.time_edit.hide()
        self.chevron_btn.show()
        self.sub_button.show()
        self.add_button.show()
        self.time_label.show()

        self.set_adjust_buttons_enabled(True)
        self.update_mode_tabs_state()

        self.action_button.setPauseMode(False)
        self.action_button.setText("▶")
        self.stop_button.setEnabled(True)
        self.stop_button.hide()
        self.close_button.setEnabled(True)

        self.update_time_display()
        self.update_layout()

    def cancel_edit(self):
        if not self.editing:
            return
        self.play_click()
        self.minutes = self.old_minutes
        self.configured_seconds = self.old_configured_seconds
        self.remaining_seconds = self.old_configured_seconds
        self.editing = False
        self.time_edit.hide()
        self.chevron_btn.show()
        self.sub_button.show()
        self.add_button.show()
        self.time_label.show()
        self.set_adjust_buttons_enabled(True)
        self.action_button.setPauseMode(False)
        self.action_button.setText("▶")
        self.stop_button.setEnabled(True)
        self.stop_button.hide()
        self.update_time_display()
        self.update_layout()

    # ========================================================
    # Секундомер (Движок QElapsedTimer)
    # ========================================================

    def format_sw_time(self, ms: int) -> str:
        total_tenths = ms // 100
        tenths = total_tenths % 10
        total_seconds = ms // 1000
        seconds = total_seconds % 60
        total_minutes = total_seconds // 60
        minutes = total_minutes % 60
        hours = total_minutes // 60

        if hours > 0:
            return f"{hours}:{minutes:02d}:{seconds:02d}.{tenths}"
        return f"{minutes:02d}:{seconds:02d}.{tenths}"

    def sw_tick(self):
        if not self.sw_running:
            return
        current_ms = self.sw_accumulated_ms + self.sw_elapsed_timer.elapsed()
        self.sw_label.setText(self.format_sw_time(current_ms))
        self.update_layout()

    def sw_start(self):
        self.sw_running = True
        self.sw_paused = False
        self.sw_elapsed_timer.start()
        self.sw_update_timer.start()

        self.update_mode_tabs_state()
        self.action_button.setPauseMode(True)
        self.stop_button.hide()
        self.stop_button.setEnabled(False)
        self.close_button.setEnabled(False)
        self.update_layout()

    def sw_pause(self):
        if not self.sw_running:
            return
        self.sw_accumulated_ms += self.sw_elapsed_timer.elapsed()
        self.sw_running = False
        self.sw_paused = True
        self.sw_update_timer.stop()

        self.sw_label.setText(self.format_sw_time(self.sw_accumulated_ms))
        self.update_mode_tabs_state()

        self.action_button.setPauseMode(False)
        self.action_button.setText("▶")
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        self.close_button.setEnabled(True)
        self.update_layout()

    def sw_reset(self):
        self.sw_running = False
        self.sw_paused = False
        self.sw_update_timer.stop()
        self.sw_accumulated_ms = 0

        self.sw_label.setText("00:00.0")
        self.update_mode_tabs_state()

        self.action_button.setPauseMode(False)
        self.action_button.setText("▶")
        self.stop_button.hide()
        self.stop_button.setEnabled(False)
        self.close_button.setEnabled(True)
        self.update_layout()

    # ========================================================
    # Часы (Движок QTime)
    # ========================================================

    def clock_tick(self):
        self.clock_label.setText(QTime.currentTime().toString("hh:mm:ss"))
        self.update_layout()

    # ========================================================
    # Закрытие и события окна
    # ========================================================

    def close_or_cancel(self):
        if self.is_mode_switch_locked():
            return
        if self.editing:
            self.cancel_edit()
            return
        self.play_click()

        self.stop_done_sound()
        self.timer.stop()
        self.sw_update_timer.stop()
        self.clock_timer.stop()
        self.hide_note()
        self.hide_mode_popup()
        self.save_window_position(immediate=True)
        QApplication.quit()

    def keyPressEvent(self, event):
        if self.editing:
            if event.key() == Qt.Key_Escape:
                self.cancel_edit()
                event.accept()
                return
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.confirm_edit()
                event.accept()
                return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.LeftButton or self.active_mode != MODE_TIMER:
            return
        if self.running or self.paused or self.finished:
            return
        if self.time_label.geometry().contains(event.position().toPoint()):
            self.start_editing()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # Закрыть меню режимов при клике на основное окно
            if self.mode_popup.isVisible():
                self.hide_mode_popup()

            # Клик по времени секундомера в паузе для сброса
            if self.active_mode == MODE_STOPWATCH and self.sw_paused:
                if self.sw_label.geometry().contains(event.position().toPoint()):
                    self.play_click()
                    self.sw_reset()
                    event.accept()
                    return

            self.drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton and self.drag_position is not None:
            new_pos = event.globalPosition().toPoint() - self.drag_position
            geometry = self.get_work_area_for_window()
            if geometry is not None:
                x = max(geometry.left(), min(new_pos.x(), geometry.right() - self.width() + 1))
                y = max(geometry.top(), min(new_pos.y(), geometry.bottom() - self.height() + 1))
                new_pos = QPoint(x, y)
            self.move(new_pos)
            self.on_position_timer_tick()
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_position = None
            self.save_window_position(immediate=False)
            self.on_position_timer_tick()
            event.accept()

    def contextMenuEvent(self, event):
        if self.is_mode_switch_locked():
            event.accept()
            return

        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background: #181D22;
                color: #F0F2F4;
                border: 1px solid #3D454D;
                padding: 4px;
            }
            QMenu::item {
                padding: 2px 24px 2px 12px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background: #30373F;
            }
            QMenu::separator {
                height: 1px;
                background: #343B42;
                margin: 4px 8px;
            }
        """)

        settings_action = menu.addAction("Settings")
        action = menu.exec(event.globalPos())
        if action == settings_action:
            self.open_settings()

    def open_settings(self):
        if self.is_mode_switch_locked():
            return

        dialog = SettingsDialog(
            self.button_sound_enabled,
            self.timer_sound_enabled,
            self.timer_sound_loop,
            self.autostart_enabled,
            self.note_opacity,
            self,
        )

        if dialog.exec() != QDialog.Accepted:
            return

        settings = dialog.get_settings()
        self.button_sound_enabled = settings["button_sound"]
        self.timer_sound_enabled = settings["timer_sound"]
        self.timer_sound_loop = settings["timer_sound_loop"]
        self.note_opacity = settings["note_opacity"]

        requested_autostart = settings["autostart"]
        if requested_autostart != self.autostart_enabled:
            success = set_autostart(requested_autostart)
            self.autostart_enabled = requested_autostart if success else is_autostart_enabled()

        self.config["minutes"] = self.minutes
        self.config["button_sound"] = self.button_sound_enabled
        self.config["timer_sound"] = self.timer_sound_enabled
        self.config["timer_sound_loop"] = self.timer_sound_loop
        self.config["autostart"] = self.autostart_enabled
        self.config["note_opacity"] = self.note_opacity
        self.config["active_mode"] = self.active_mode
        save_config(self.config)

        self.note_window.update_opacity()

        if not self.timer_sound_enabled:
            self.stop_done_sound()
        elif not self.timer_sound_loop:
            self.done_sound_loop_active = False
            self.done_sound_loop_timer.stop()

    def restore_window_position(self):
        x = self.config.get("window_x")
        y = self.config.get("window_y")
        if x is not None and y is not None:
            self.move(int(x), int(y))
            self.keep_inside_work_area()
            return

        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geometry = screen.availableGeometry()
        x = geometry.left() + (geometry.width() - self.width()) // 2
        y = geometry.top() + (geometry.height() - self.height()) // 2
        self.move(x, y)

    def save_window_position(self, immediate: bool = False):
        self.config["window_x"] = self.x()
        self.config["window_y"] = self.y()
        if immediate:
            save_config(self.config)
        else:
            self.save_config_timer.start()

    def get_work_area_for_window(self):
        screen = self.screen() or QApplication.primaryScreen()
        return screen.availableGeometry() if screen else None

    def keep_inside_work_area(self):
        geometry = self.get_work_area_for_window()
        if geometry is None:
            return
        x = max(geometry.left(), min(self.x(), geometry.right() - self.width() + 1))
        y = max(geometry.top(), min(self.y(), geometry.bottom() - self.height() + 1))
        if x != self.x() or y != self.y():
            self.move(x, y)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        w = self.width()
        h = self.height()

        # Shadow
        for i in range(4):
            alpha = 18 - i * 4
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QColor(0, 0, 0, max(alpha, 2)))
            painter.drawRoundedRect(i, i, w - 1 - i * 2, h - 1 - i * 2, self.radius, self.radius)

        # Background
        painter.setBrush(QColor(21, 25, 30, 245))
        # Outer border
        painter.setPen(QColor(60, 67, 75, 255))
        painter.drawRoundedRect(1, 1, w - 3, h - 3, self.radius, self.radius)

        # Тонкая полупрозрачная внутренняя обводка (1px solid rgba(255, 255, 255, 0.12))
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 31), 1.0))
        painter.drawRoundedRect(
            2, 2, w - 5, h - 5,
            max(1, self.radius - 1), max(1, self.radius - 1)
        )


# ============================================================
# Application Entry Point
# ============================================================

def main():
    MUTEX_NAME = "MTimer_App_Instance_Mutex_Unique"
    app_mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)

    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        hwnd = user32.FindWindowW(None, "MTimer")
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
        sys.exit(0)

    myappid = "mycompany.mtimer.app.1.0"
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("MTimer")
    app.setApplicationDisplayName("MTimer")

    if ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(ICON_PATH)))

    window = MTimer()
    window.show()
    window.keep_inside_work_area()

    def force_topmost():
        try:
            hwnd = int(window.winId())
            user32.SetWindowPos(
                hwnd,
                HWND_TOPMOST,
                0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            )

            if window.note_visible:
                note_hwnd = int(window.note_window.winId())
                user32.SetWindowPos(
                    note_hwnd,
                    HWND_TOPMOST,
                    0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )

            if window.mode_popup.isVisible():
                popup_hwnd = int(window.mode_popup.winId())
                user32.SetWindowPos(
                    popup_hwnd,
                    HWND_TOPMOST,
                    0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )
        except Exception:
            pass

    force_topmost()

    topmost_timer = QTimer(window)
    topmost_timer.setInterval(1000)
    topmost_timer.timeout.connect(force_topmost)
    topmost_timer.start()

    exit_code = app.exec()

    if app_mutex:
        kernel32.CloseHandle(app_mutex)

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
