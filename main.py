# -*- coding: utf-8 -*-
"""Ollama 快捷助手 —— 主程序 (PySide6)。

三个功能分区（顶部并排滑块切换）：
- 翻译：专用快捷视图（自动识别语言、快捷键取词、图片翻译）
- OCR ：专用图片 → 文字视图
- 通用：标准 AI 对话，角色可自定义提示词（润色 / 纠错 / 总结 / 解释…）

常驻托盘；收起后变为悬浮球，点击悬浮球恢复窗口。
"""
import copy
import html
import os
import sys
import time
import traceback
import uuid

from PySide6.QtCore import (Qt, QObject, Signal, QThread, QBuffer, QIODevice, QPoint,
                            QMimeData, QTimer, QUrl)
from PySide6.QtGui import (QImage, QPixmap, QPainter, QColor, QFont, QIcon, QAction,
                           QTextCursor, QBrush, QPen, QLinearGradient,
                           QDesktopServices)
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit,
    QPushButton, QComboBox, QCheckBox, QSpinBox, QDoubleSpinBox, QSlider, QDialog,
    QFormLayout, QSystemTrayIcon, QMenu, QLineEdit, QFrame, QListWidget,
    QListWidgetItem, QGraphicsDropShadowEffect, QMessageBox, QTabWidget, QTextBrowser,
    QStackedWidget, QButtonGroup, QScrollArea, QFileDialog, QProgressBar,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
)

from config import load_config, save_config, DEFAULT_CUSTOM_CHIPS
from langutil import LANGUAGES, resolve
from modes import (DEFAULT_ROLES, OCR_USER_IMAGE, ocr_system, role_system)
from ollama_client import OllamaClient
import ollama_env as env
from hotkey import HotkeyManager
from http_api import TranslateHTTPServer
import history as hist
from pynput.keyboard import Controller as KeyController, Key as PKey

# PyInstaller onefile 下 __file__ 指向临时解压目录；日志/配置必须落在 exe 旁
APP_DIR = (os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False)
           else os.path.dirname(os.path.abspath(__file__)))
LOG_PATH = os.path.join(APP_DIR, "error.log")

TABS = ("translate", "ocr", "general")

TRANSLATE_CHIPS = [
    ("换种译法", "用另一种表达方式重新翻译，保持原意"),
    ("更简洁", "让译文更简洁一些"),
    ("更正式", "用更正式、书面的语气重新翻译"),
    ("解释原文", "解释这段话的含义，用目标语言表达"),
]
OCR_CHIPS = [
    ("整理排版", "把识别出的文字整理成通顺的段落，只输出整理后的文本"),
    ("译为中文", "把识别出的文字翻译成简体中文，只输出译文"),
    ("译为英文", "把识别出的文字翻译成英文，只输出译文"),
    ("重新识别", "请重新逐字识别一遍，逐字逐句，不要遗漏"),
]


def log_error(msg):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


class ChatBrowser(QTextBrowser):
    """对话区文本浏览器。

    气泡里的「复制」是 copy:N 伪链接。QTextBrowser 默认会把它当成要跳转的
    文档并调用 setSource()，导致整个视图被清空。这里在鼠标释放时先拦截这类
    链接，直接发出信号处理复制，且不把事件交给基类，从而保留视图内容。
    """
    copyRequested = Signal(int)

    def mouseReleaseEvent(self, event):
        try:
            pos = event.position() if hasattr(event, "position") else event.pos()
            # Qt6 里 position() 返回 QPointF，而 anchorAt 只接受 QPoint
            if hasattr(pos, "toPoint"):
                pos = pos.toPoint()
            anchor = self.anchorAt(pos)
            if anchor and str(anchor).startswith("copy:"):
                try:
                    self.copyRequested.emit(int(str(anchor).split(":", 1)[1]))
                except Exception:
                    pass
                # 关键：不调用 super()，阻止 QTextBrowser 跳转到 copy:N 而清空内容
                return
        except Exception:
            pass
        super().mouseReleaseEvent(event)


DARK_QSS = """
QWidget#root { background: transparent; }
QLabel { color:#c7cddb; font-family:"Microsoft YaHei UI","Segoe UI",sans-serif; }

QFrame#card { background:#1b1e27; border:1px solid #2c3140; border-radius:16px; }
QFrame#surface { background:#222633; border:1px solid #303647; border-radius:12px; }
QFrame#segment { background:#191d27; border:1px solid #2a3040; border-radius:11px; }
QFrame#divider { background:#2b3040; height:1px; border:none; }

QLabel#appTitle { color:#f2f4fa; font-size:14px; font-weight:600; }
QLabel#guideTitle { color:#f2f4fa; font-size:16px; font-weight:700; }
QLabel#guideSub { color:#79829a; font-size:11px; }
QLabel#guideItem { color:#e6ebf5; font-size:12px; font-weight:600; }
QFrame#guideCard { background:#222633; border:1px solid #303647; border-radius:12px; }
QFrame#modelRow { background:#1d2130; border:1px solid #2c3345; border-radius:10px; }
QWidget#guideViewport, QWidget#guideBody { background:transparent; }
QProgressBar { background:#1b1f2b; border:none; border-radius:4px; }
QProgressBar::chunk { background:#5b7ae6; border-radius:4px; }
QLabel#appSub { color:#79829a; font-size:10px; }
QLabel#statusDot { color:#8b93a7; font-size:11px; }
QLabel#sectionLabel { color:#78829a; font-size:10px; font-weight:600; letter-spacing:1px; }
QLabel#hint { color:#5f6880; font-size:10px; }

QTextEdit, QTextBrowser {
    background:transparent; border:none; color:#e8ebf3;
    padding:2px 0px; selection-background-color:#3f5480;
    font-family:"Microsoft YaHei UI","Segoe UI",sans-serif;
}
QTextEdit#chat, QTextBrowser#chat { color:#dfe9ff; }
QTextEdit#followup {
    background:#1e2230; border:1px solid #333a4d; border-radius:8px;
    padding:5px 8px; color:#e8ebf3;
}
QTextEdit#chatInput {
    background:#1e2230; border:1px solid #333a4d; border-radius:9px;
    padding:6px 8px; color:#e8ebf3;
}

QPushButton#primary {
    background:#5b7ae6; color:#ffffff; border:none; border-radius:9px;
    padding:9px 12px; font-size:12px; font-weight:600;
}
QPushButton#primary:hover { background:#6d8bf0; }
QPushButton#primary:pressed { background:#4f6dd4; }
QPushButton#primary:disabled { background:#333a4c; color:#78809a; }

QPushButton#ghost {
    background:#262b3a; color:#c2c9db; border:1px solid #333a4d;
    border-radius:8px; padding:6px 10px; font-size:11px;
}
QPushButton#ghost:hover { background:#2f3547; color:#eef1f8; }
QPushButton#ghost:disabled { background:#222632; color:#6a7288; }

QPushButton#chip {
    background:#232a3c; color:#9db2e0; border:1px solid #354162;
    border-radius:12px; padding:4px 9px; font-size:10px;
}
QPushButton#chip:hover { background:#2f3b5c; color:#dbe6ff; }

QPushButton#chipCustom {
    background:#26352e; color:#8fd8b4; border:1px solid #35614d;
    border-radius:12px; padding:4px 9px; font-size:10px;
}
QPushButton#chipCustom:hover { background:#315742; color:#c8f4dd; }
QPushButton#chipAdd {
    background:transparent; color:#7b849b; border:1px dashed #3a4257;
    border-radius:12px; padding:4px 9px; font-size:10px;
}
QPushButton#chipAdd:hover { background:#2f3547; color:#c3cbe0; }

QPushButton#seg {
    background:transparent; color:#8b93a7; border:none; border-radius:8px;
    padding:6px 0px; font-size:12px; font-weight:600;
}
QPushButton#seg:hover { color:#dfe5f2; }
QPushButton#seg:checked { background:#33405f; color:#eef2ff; }

QPushButton#role {
    background:#232a3b; color:#9aa6c4; border:1px solid #303a52;
    border-radius:13px; padding:4px 11px; font-size:11px;
}
QPushButton#role:hover { color:#dfe7fb; border-color:#47557a; }
QPushButton#role:checked { background:#33405f; color:#eaf0ff; border-color:#5470c4; }

QPushButton#tool {
    background:transparent; color:#9099b0; border:none; border-radius:7px;
    font-size:14px; min-width:26px; min-height:24px;
}
QPushButton#tool:hover { background:#2b3040; color:#eef1f8; }
QPushButton#tool:checked { background:#33405f; color:#9db4ff; }
QPushButton#toolClose:hover { background:#5a2f38; color:#ffd9de; }

QComboBox {
    background:#262b3a; color:#dde3f0; border:1px solid #333a4d;
    border-radius:8px; padding:4px 8px; font-size:11px;
}
QComboBox:hover { border-color:#4a557a; }
QComboBox::drop-down { border:none; width:14px; }
QComboBox QAbstractItemView {
    background:#222634; color:#dde3f0; border:1px solid #333a4d;
    border-radius:8px; padding:4px; selection-background-color:#3f5480;
}

QCheckBox { color:#c7cddb; font-size:11px; }
QSlider::groove:horizontal { background:#333a4d; height:4px; border-radius:2px; }
QSlider::handle:horizontal { background:#5b7ae6; width:14px; margin:-5px 0; border-radius:7px; }
QSpinBox, QDoubleSpinBox, QLineEdit {
    background:#222634; color:#dde3f0; border:1px solid #333a4d;
    border-radius:8px; padding:5px 8px; font-size:11px;
}
QDialog { background:#1b1e27; }
QMenu { background:#222634; color:#dde3f0; border:1px solid #333a4d; border-radius:10px; padding:5px; }
QMenu::item { padding:7px 24px; border-radius:6px; font-size:11px; }
QMenu::item:selected { background:#33405f; }
QToolTip { background:#2b3040; color:#eef1f8; border:1px solid #3a4256; padding:5px 8px; font-size:11px; }

QListWidget { background:#1e2230; color:#dde3f0; border:1px solid #333a4d; border-radius:8px; padding:4px; }
QListWidget::item { padding:8px; border-radius:6px; }
QListWidget::item:selected { background:#33405f; }
QTabWidget::pane { border:1px solid #333a4d; border-radius:8px; }
QTabBar::tab { background:#222634; color:#9aa3b8; padding:7px 14px; border-radius:6px; margin:2px; }
QTabBar::tab:selected { background:#33405f; color:#eef1f8; }
QScrollBar:horizontal { height:4px; background:transparent; margin:0px; }
QScrollBar::handle:horizontal { background:#3a4358; border-radius:2px; min-width:20px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width:0px; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background:transparent; }
QScrollBar:vertical { width:6px; background:transparent; margin:2px 0px; }
QScrollBar::handle:vertical { background:#3a4358; border-radius:3px; min-height:24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:transparent; }
"""

DANGER_BTN_QSS = (
    "background:#8a4452;color:#ffffff;border:none;border-radius:9px;"
    "padding:9px 12px;font-size:12px;font-weight:600;")


class Bridge(QObject):
    hotkey = Signal()


class ChatWorker(QThread):
    """通用对话工作线程：把完整 messages 发给模型，流式收集回复。"""
    chunk = Signal(str)
    thinking = Signal(str)      # 思考模型的思考过程（若开启思考）
    done = Signal(str)          # 完整回复文本
    failed = Signal(str)

    def __init__(self, client, model, messages, image_bytes=None,
                 image_mime="image/png", temperature=0.2, keep_alive=None,
                 think=None, parent=None):
        super().__init__(parent)
        self.client = client
        self.model = model
        self.messages = messages
        self.image_bytes = image_bytes
        self.image_mime = image_mime
        self.temperature = temperature
        self.keep_alive = keep_alive
        self.think = think

    def run(self):
        try:
            buf = []
            def _on_thinking(t):
                self.thinking.emit(t)
            for piece in self.client.chat_stream(
                    self.model, self.messages, self.image_bytes,
                    image_mime=self.image_mime, temperature=self.temperature,
                    keep_alive=self.keep_alive, think=self.think,
                    on_thinking=_on_thinking):
                if self.isInterruptionRequested():
                    break
                buf.append(piece)
                self.chunk.emit(piece)
            self.done.emit("".join(buf).strip())
        except Exception as e:
            self.failed.emit(str(e))


_ACTIVE_WORKERS = set()


def _run_worker(worker):
    """启动后台 QThread 并保持引用；窗口关闭后线程仍可安全收尾。"""
    _ACTIVE_WORKERS.add(worker)
    worker.finished.connect(lambda: _ACTIVE_WORKERS.discard(worker))
    worker.start()
    return worker


class EnvCheckWorker(QThread):
    """后台探测 Ollama 安装 / 服务 / 模型状态。"""
    result = Signal(dict)

    def __init__(self, url):
        super().__init__()
        self.url = url

    def run(self):
        try:
            res = env.probe(self.url)
        except Exception as e:
            res = {
                "url": env.normalize_url(self.url),
                "local": env.is_local_url(self.url),
                "exe": "", "app": "", "version": "",
                "reachable": False, "models": [], "error": str(e)[:140],
            }
        self.result.emit(res)


class StartOllamaWorker(QThread):
    log = Signal(str)
    done = Signal(bool, str)

    def __init__(self, exe, app, url):
        super().__init__()
        self.exe = exe
        self.app = app
        self.url = url

    def run(self):
        try:
            ok, msg = env.start_ollama(self.exe, self.app, self.url,
                                       log=self.log.emit,
                                       cancelled=self.isInterruptionRequested)
        except Exception as e:
            ok, msg = False, str(e)
        self.done.emit(ok, msg)


class PullModelWorker(QThread):
    progress = Signal(str, object, object)   # status, completed, total
    done = Signal(str)
    failed = Signal(str, str)

    def __init__(self, url, model):
        super().__init__()
        self.url = url
        self.model = model

    def run(self):
        try:
            for obj in env.pull_stream(self.url, self.model):
                if self.isInterruptionRequested():
                    return
                self.progress.emit(str(obj.get("status") or ""),
                                   obj.get("completed"), obj.get("total"))
            self.done.emit(self.model)
        except Exception as e:
            if not self.isInterruptionRequested():
                self.failed.emit(self.model, str(e))


class WarmModelWorker(QThread):
    done = Signal(str, bool, str)

    def __init__(self, url, model):
        super().__init__()
        self.url = url
        self.model = model

    def run(self):
        try:
            env.warm_model(self.url, self.model)
            self.done.emit(self.model, True, "")
        except Exception as e:
            self.done.emit(self.model, False, str(e))


class UnloadModelWorker(QThread):
    done = Signal(str, bool, str)

    def __init__(self, url, model):
        super().__init__()
        self.url = url
        self.model = model

    def run(self):
        try:
            env.unload_model(self.url, self.model)
            self.done.emit(self.model, True, "")
        except Exception as e:
            self.done.emit(self.model, False, str(e))


class DeleteModelWorker(QThread):
    done = Signal(str, bool, str)

    def __init__(self, url, model):
        super().__init__()
        self.url = url
        self.model = model

    def run(self):
        try:
            env.delete_model(self.url, self.model)
            self.done.emit(self.model, True, "")
        except Exception as e:
            self.done.emit(self.model, False, str(e))


class ChatInput(QTextEdit):
    """按配置把 Enter / Ctrl+Enter 转成 submitted 信号。"""
    submitted = Signal()

    def __init__(self, enter_submits=False, ctrl_enter_submits=False, parent=None):
        super().__init__(parent)
        self._enter = enter_submits
        self._ctrl_enter = ctrl_enter_submits
        self.setAcceptRichText(False)

    def keyPressEvent(self, event):
        key = event.key()
        mods = event.modifiers()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if self._enter and not (mods & Qt.ShiftModifier):
                self.submitted.emit()
                event.accept()
                return
            if self._ctrl_enter and (mods & Qt.ControlModifier):
                self.submitted.emit()
                event.accept()
                return
        super().keyPressEvent(event)


class ImageDrop(QLabel):
    """OCR 图片投放区：显示预览，点击选择图片。"""
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("dropzone")
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(150)
        self.setWordWrap(True)
        self.setText("点击选择图片\n或粘贴截图（Ctrl+V）/ 拖入图片")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
            event.accept()


class FloatingBall(QWidget):
    """收起后的悬浮球：可拖动，点击恢复主窗口，右键菜单可退出。"""
    clicked = Signal()
    moved = Signal(QPoint)

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedSize(56, 56)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Ollama 快捷助手（点击展开）")
        self._press_global = QPoint()
        self._press_off = QPoint()
        self._dragging = False

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        # 柔和的底部阴影
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 95))
        p.drawEllipse(6, 7, self.width() - 12, self.height() - 12)
        # 渐变圆
        grad = QLinearGradient(0, 3, 0, self.height() - 5)
        grad.setColorAt(0.0, QColor("#7391f5"))
        grad.setColorAt(1.0, QColor("#4c68d8"))
        p.setBrush(QBrush(grad))
        p.setPen(QPen(QColor(255, 255, 255, 70), 1))
        p.drawEllipse(4, 3, self.width() - 9, self.height() - 10)
        # 字
        f = QFont("Microsoft YaHei UI", 17)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#ffffff"))
        p.drawText(self.rect(), Qt.AlignCenter, "译")
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            gp = event.globalPosition().toPoint()
            self._press_global = gp
            self._press_off = gp - self.frameGeometry().topLeft()
            self._dragging = True
            event.accept()

    def mouseMoveEvent(self, event):
        if self._dragging and (event.buttons() & Qt.LeftButton):
            self.move(event.globalPosition().toPoint() - self._press_off)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            delta = event.globalPosition().toPoint() - self._press_global
            if delta.manhattanLength() < 5:
                self.clicked.emit()
            else:
                self.moved.emit(self.pos())
            event.accept()

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.setStyleSheet(DARK_QSS)
        menu.addAction(QAction("打开主窗口", self, triggered=lambda *_: self.clicked.emit()))
        menu.addSeparator()
        menu.addAction(QAction("退出", self, triggered=lambda *_: QApplication.quit()))
        menu.exec(event.globalPos())


def make_tray_icon():
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#5b7ae6"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(4, 4, 56, 56, 14, 14)
    p.setPen(QColor("#ffffff"))
    font = QFont("Microsoft YaHei", 30)
    font.setBold(True)
    p.setFont(font)
    p.drawText(pix.rect(), Qt.AlignCenter, "译")
    p.end()
    return QIcon(pix)


class PaneState:
    """某个功能分区的会话状态。"""

    def __init__(self, tab):
        self.tab = tab
        self.turns = []        # UI 气泡 [{role, label, text}]
        self.messages = []     # 翻译 / OCR：发给 Ollama 的上下文（含 system）
        self.history = []      # 通用对话：不含 system 的上下文 [{role, content}]
        self.record = None     # 历史记录 dict
        self.image_bytes = None
        self.image_mime = "image/png"


class TranslatorApp(QWidget):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.client = OllamaClient(cfg["ollama_url"])
        self.model = cfg.get("model") or ""
        self.worker = None
        self._drag_pos = QPoint()
        self._big = False
        self._streaming = False
        self._stream_turn = None
        self._stream_tab = None
        self.states = {t: PaneState(t) for t in TABS}
        self.current_tab = "translate"
        self.browsers = {}
        self._role_btns = {}
        self._hotkey_mgr = None
        self._bridge = Bridge()
        self._bridge.hotkey.connect(self.on_hotkey)
        self.http = TranslateHTTPServer(lambda: self.client,
                                        lambda: self.model,
                                        log=self._log,
                                        get_think=lambda: (False if self.cfg.get(
                                            "disable_thinking", True) else None))

        self.build_ui()
        self._rebuild_roles()
        self.ball = FloatingBall()
        self.ball.clicked.connect(self.restore_window)
        self.ball.moved.connect(self._on_ball_moved)
        self.apply_config()
        self.set_tab("translate")
        for t in TABS:
            self.render_chat(t)
        self.setup_tray()
        self.start_hotkeys()
        self.refresh_models(initial=True)
        self.maybe_start_http()

    # ---------- 快捷键 ----------
    def start_hotkeys(self):
        self.stop_hotkeys()
        combo = (self.cfg.get("hotkey") or "").strip()
        if not combo:
            return
        self._hotkey_mgr = HotkeyManager(combo, self._bridge.hotkey.emit)
        self._hotkey_mgr.start()

    def stop_hotkeys(self):
        if self._hotkey_mgr is not None:
            try:
                self._hotkey_mgr.stop()
            except Exception:
                pass
            self._hotkey_mgr = None

    # ---------- UI ----------
    def _tb_btn(self, text, tip, slot, checkable=False, close=False):
        b = QPushButton(text)
        b.setObjectName("toolClose" if close else "tool")
        b.setFixedSize(24, 24)
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.clicked.connect(slot)
        return b

    def build_ui(self):
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setObjectName("root")
        self.setStyleSheet(DARK_QSS)
        self.setAcceptDrops(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(7, 7, 7, 7)
        outer.setSpacing(0)

        card = QFrame()
        card.setObjectName("card")
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 150))
        card.setGraphicsEffect(shadow)
        outer.addWidget(card)

        root = QVBoxLayout(card)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)

        # ===== 标题栏 =====
        title = QFrame()
        title.setFixedHeight(34)
        tb = QHBoxLayout(title)
        tb.setContentsMargins(2, 0, 0, 0)
        tb.setSpacing(5)

        logo = QLabel("译")
        logo.setFixedSize(28, 28)
        logo.setAlignment(Qt.AlignCenter)
        logo.setStyleSheet(
            "background:#5b7ae6; color:#fff; font-size:15px; font-weight:600;"
            "border-radius:9px;")
        brand = QVBoxLayout()
        brand.setSpacing(0)
        self.title_label = QLabel("Ollama 快捷助手")
        self.title_label.setObjectName("appTitle")
        self.app_sub = QLabel("翻译 · OCR · 通用")
        self.app_sub.setObjectName("appSub")
        brand.addWidget(self.title_label)
        brand.addWidget(self.app_sub)
        tb.addWidget(logo)
        tb.addLayout(brand)
        tb.addStretch(1)

        self.status_dot = QLabel("●")
        self.status_dot.setObjectName("statusDot")
        self.status_dot.setStyleSheet("color:#5bbf8a; font-size:12px;")
        self.status = QLabel("就绪")
        self.status.setObjectName("statusDot")
        self.status.setFixedWidth(64)
        self.status.setToolTip("当前状态")
        tb.addWidget(self.status_dot)
        tb.addWidget(self.status)
        self.btn_pin = self._tb_btn("◉", "置顶开关", self.toggle_pin, checkable=True)
        self.btn_pin.setChecked(True)
        self.btn_big = self._tb_btn("▢", "放大 / 还原", self.toggle_big)
        self.btn_fold = self._tb_btn("—", "收起为悬浮球", self.collapse)
        self.btn_history = self._tb_btn("◷", "历史记录", self.open_history)
        self.btn_settings = self._tb_btn("⚙", "设置", self.open_settings)
        self.btn_help = self._tb_btn("?", "帮助", self.open_help)
        self.btn_close = self._tb_btn("✕", "隐藏到托盘", self.hide_to_tray, close=True)
        for b in (self.btn_pin, self.btn_big, self.btn_fold, self.btn_history,
                  self.btn_settings, self.btn_help, self.btn_close):
            tb.addWidget(b)
        root.addWidget(title)
        self.title_bar = title

        div = QFrame()
        div.setObjectName("divider")
        div.setFixedHeight(1)
        root.addWidget(div)

        # ===== 顶部功能滑块（并排） =====
        seg = QFrame()
        seg.setObjectName("segment")
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(3)
        self.seg_btns = {}
        self._seg_group = QButtonGroup(self)
        self._seg_group.setExclusive(True)
        for tid, text in (("translate", "翻译"), ("ocr", "OCR"), ("general", "通用")):
            b = QPushButton(text)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, t=tid: self.set_tab(t, focus=True))
            self._seg_group.addButton(b)
            self.seg_btns[tid] = b
            sl.addWidget(b, 1)
        root.addWidget(seg)

        # ===== 模型选择（三个分区共用） =====
        mrow = QFrame()
        mrow.setObjectName("surface")
        ml = QHBoxLayout(mrow)
        ml.setContentsMargins(10, 4, 10, 4)
        ml.setSpacing(6)
        mlabel = QLabel("模型")
        mlabel.setObjectName("sectionLabel")
        self.cmb_model = QComboBox()
        self.cmb_model.setToolTip("使用的模型（翻译/对话用主模型；图片会自动用视觉模型）")
        self.cmb_model.setMinimumWidth(140)
        self.btn_refresh = QPushButton("↻")
        self.btn_refresh.setObjectName("ghost")
        self.btn_refresh.setToolTip("重新获取模型列表")
        self.btn_refresh.setFixedWidth(28)
        self.btn_refresh.clicked.connect(lambda: self.refresh_models(False))
        ml.addWidget(mlabel)
        ml.addWidget(self.cmb_model, 1)
        ml.addWidget(self.btn_refresh)
        root.addWidget(mrow)

        # ===== 三个功能页面 =====
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_translate_page())
        self.stack.addWidget(self._build_ocr_page())
        self.stack.addWidget(self._build_general_page())
        root.addWidget(self.stack, 1)

    def _fill_chips(self, layout, chips, tab):
        # 预置 chips
        for label, text in chips:
            b = QPushButton(label)
            b.setObjectName("chip")
            b.clicked.connect(lambda _=False, t=text, tb=tab: self.quick_followup(tb, t))
            layout.addWidget(b)
        # 自定义常用选项（按适用范围过滤）
        for c in (self.cfg.get("custom_chips") or []):
            cname = str(c.get("name") or "").strip()
            ctab = c.get("tab", "both")
            if not cname or ctab not in (tab, "both"):
                continue
            b = QPushButton(cname)
            b.setObjectName("chipCustom")
            b.setToolTip("自定义常用选项：点击查看/管理实际提示词")
            b.clicked.connect(lambda _=False, n=cname: self._on_custom_chip(tab, n))
            layout.addWidget(b)
        # 管理入口
        add = QPushButton("＋ 自定义")
        add.setObjectName("chipAdd")
        add.setToolTip("添加 / 编辑自定义常用选项（标题 + 实际提示词）")
        add.clicked.connect(lambda *_: self.open_chips())
        layout.addWidget(add)
        layout.addStretch(1)

    def _custom_chip_prompt(self, tab, name):
        """按标题取自定义 chip 的实际提示词。"""
        for c in (self.cfg.get("custom_chips") or []):
            if c.get("name") == name and c.get("tab", "both") in (tab, "both"):
                return str(c.get("prompt") or "")
        return ""

    def _expand_placeholders(self, text, tab):
        """把 {原文}/{译文} 替换为当前输入与结果文本。"""
        st = self.states.get(tab)
        src, dst = "", ""
        if st is not None:
            # 原文：优先 record.source_text，其次第一条 user 消息（跳过 system）
            src = ""
            rec = getattr(st, "record", None)
            if isinstance(rec, dict):
                src = rec.get("source_text") or ""
            if not src:
                for m in (getattr(st, "messages", []) or []):
                    if m.get("role") == "user":
                        src = m.get("content") or ""
                        break
            # 译文：最后一条 assistant 消息
            for m in reversed(getattr(st, "messages", []) or []):
                if m.get("role") == "assistant":
                    dst = m.get("content") or ""
                    break
        return (text or "").replace("{原文}", src).replace("{译文}", dst)

    def _on_custom_chip(self, tab, name):
        if not self.states[tab].messages:
            self.set_status("请先执行一次", "warn")
            return
        prompt = self._custom_chip_prompt(tab, name)
        if not prompt:
            self.set_status("该选项未设置提示词", "warn")
            return
        prompt = self._expand_placeholders(prompt, tab)
        self.send_followup(tab, prompt)

    def open_chips(self):
        """打开自定义常用选项管理窗口。"""
        dlg = ChipDialog(self.cfg.get("custom_chips") or [])
        if self._show_dialog(dlg) != QDialog.Accepted:
            return
        vals = dlg.get_values()
        if vals is None:
            return
        self.cfg["custom_chips"] = vals
        save_config(self.cfg)
        self.refresh_chips()
        self.set_status("已保存 %d 个自定义选项" % len(vals), "ok")

    def refresh_chips(self):
        """重建两个分区的 chips 行（配置变更后调用）。"""
        for layout, chips, tab in ((self.chips_tr, TRANSLATE_CHIPS, "translate"),
                                   (self.chips_ocr, OCR_CHIPS, "ocr")):
            while layout.count():
                item = layout.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()
            self._fill_chips(layout, chips, tab)

    def _build_translate_page(self):
        page = QWidget()
        cv = QVBoxLayout(page)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(7)

        # 语言选择
        sel = QFrame()
        sel.setObjectName("surface")
        sl = QHBoxLayout(sel)
        sl.setContentsMargins(9, 4, 9, 4)
        sl.setSpacing(5)
        self.cmb_source = QComboBox()
        self.cmb_source.setToolTip("源语言")
        for code, name in LANGUAGES.items():
            self.cmb_source.addItem(name, code)
        self.btn_swap = QPushButton("⇄")
        self.btn_swap.setObjectName("ghost")
        self.btn_swap.setToolTip("交换语言")
        self.btn_swap.setFixedWidth(28)
        self.btn_swap.clicked.connect(self.swap_langs)
        self.cmb_target = QComboBox()
        self.cmb_target.setToolTip("目标语言")
        for code, name in LANGUAGES.items():
            self.cmb_target.addItem(name, code)
        sl.addWidget(self.cmb_source, 1)
        sl.addWidget(self.btn_swap)
        sl.addWidget(self.cmb_target, 1)
        cv.addWidget(sel)

        # 原文
        in_head = QHBoxLayout()
        in_label = QLabel("原文")
        in_label.setObjectName("sectionLabel")
        self.img_flag = QLabel("")
        self.img_flag.setObjectName("sectionLabel")
        in_head.addWidget(in_label)
        in_head.addStretch(1)
        in_head.addWidget(self.img_flag)
        cv.addLayout(in_head)

        in_card = QFrame()
        in_card.setObjectName("surface")
        icv = QVBoxLayout(in_card)
        icv.setContentsMargins(11, 7, 11, 7)
        icv.setSpacing(5)
        self.input = ChatInput(ctrl_enter_submits=True)
        self.input.setPlaceholderText("选中文字后按快捷键，或粘贴文字 / 图片；也可把图片直接拖进来…")
        self.input.setFixedHeight(62)
        self.input.submitted.connect(self.on_translate_clicked)
        icv.addWidget(self.input)
        self.preview_row = QWidget()
        pr = QHBoxLayout(self.preview_row)
        pr.setContentsMargins(0, 0, 0, 0)
        pr.setSpacing(6)
        self.img_preview = QLabel()
        self.img_preview.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.btn_img_clear = QPushButton("移除图片")
        self.btn_img_clear.setObjectName("ghost")
        self.btn_img_clear.setToolTip("移除已载入的图片")
        self.btn_img_clear.clicked.connect(self._on_clear_tr_image)
        pr.addWidget(self.img_preview)
        pr.addWidget(self.btn_img_clear, 0, Qt.AlignVCenter)
        pr.addStretch(1)
        self.preview_row.setVisible(False)
        icv.addWidget(self.preview_row)
        cv.addWidget(in_card)

        # 动作行
        acts = QHBoxLayout()
        acts.setSpacing(6)
        self.btn_translate = QPushButton("翻 译")
        self.btn_translate.setObjectName("primary")
        self.btn_translate.setToolTip("翻译原文为译文（也可 Ctrl+Enter）")
        self.btn_translate.clicked.connect(self.on_translate_clicked)
        self.btn_paste = QPushButton("粘贴")
        self.btn_paste.setObjectName("ghost")
        self.btn_paste.setToolTip("从剪贴板读取文字或图片")
        self.btn_paste.clicked.connect(self.paste_translate)
        self.btn_new = QPushButton("新会话")
        self.btn_new.setObjectName("ghost")
        self.btn_new.setToolTip("清空当前翻译会话")
        self.btn_new.clicked.connect(self.new_translate_session)
        acts.addWidget(self.btn_translate, 1)
        acts.addWidget(self.btn_paste)
        acts.addWidget(self.btn_new)
        cv.addLayout(acts)

        # 结果 / 追问
        out_head = QHBoxLayout()
        self.out_label_tr = QLabel("译文 / 追问")
        self.out_label_tr.setObjectName("sectionLabel")
        self.btn_fav_tr = QPushButton("☆ 收藏")
        self.btn_fav_tr.setObjectName("ghost")
        self.btn_fav_tr.setToolTip("收藏当前会话")
        self.btn_fav_tr.clicked.connect(lambda: self.toggle_star("translate"))
        out_head.addWidget(self.out_label_tr)
        out_head.addStretch(1)
        out_head.addWidget(self.btn_fav_tr)
        cv.addLayout(out_head)

        out_card = QFrame()
        out_card.setObjectName("surface")
        ocv = QVBoxLayout(out_card)
        ocv.setContentsMargins(11, 7, 11, 7)
        self.chat_tr = ChatBrowser()
        self.chat_tr.setObjectName("chat")
        self.chat_tr.setReadOnly(True)
        self.chat_tr.setOpenLinks(False)
        self.chat_tr.copyRequested.connect(
            lambda i: self._copy_turn("translate", i))
        ocv.addWidget(self.chat_tr, 1)
        cv.addWidget(out_card, 1)
        self.browsers["translate"] = self.chat_tr

        fu = QHBoxLayout()
        fu.setSpacing(6)
        self.followup_tr = ChatInput(enter_submits=True)
        self.followup_tr.setObjectName("followup")
        self.followup_tr.setPlaceholderText("对译文追问，例如：更正式一点 / 这里用「原子核」而不是「核」…")
        self.followup_tr.setFixedHeight(34)
        self.followup_tr.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.followup_tr.submitted.connect(lambda: self.send_followup("translate"))
        self.btn_send_tr = QPushButton("发送")
        self.btn_send_tr.setObjectName("primary")
        self.btn_send_tr.setFixedWidth(56)
        self.btn_send_tr.clicked.connect(lambda: self.send_followup("translate"))
        fu.addWidget(self.followup_tr, 1)
        fu.addWidget(self.btn_send_tr)
        cv.addLayout(fu)

        chips_wrap = QWidget()
        self.chips_tr = QHBoxLayout(chips_wrap)
        self.chips_tr.setContentsMargins(0, 0, 0, 0)
        self.chips_tr.setSpacing(5)
        self._fill_chips(self.chips_tr, TRANSLATE_CHIPS, "translate")
        cv.addWidget(chips_wrap)
        return page

    def _build_ocr_page(self):
        page = QWidget()
        cv = QVBoxLayout(page)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(7)

        self.ocr_drop = ImageDrop()
        self.ocr_drop.clicked.connect(self.pick_ocr_image)
        cv.addWidget(self.ocr_drop)

        acts = QHBoxLayout()
        acts.setSpacing(6)
        self.btn_ocr = QPushButton("识 别")
        self.btn_ocr.setObjectName("primary")
        self.btn_ocr.setToolTip("识别图片中的所有文字（也可先粘贴/选择图片）")
        self.btn_ocr.clicked.connect(self.on_ocr_clicked)
        self.btn_ocr_paste = QPushButton("粘贴图片")
        self.btn_ocr_paste.setObjectName("ghost")
        self.btn_ocr_paste.clicked.connect(self.paste_ocr_image)
        self.btn_ocr_pick = QPushButton("选择图片")
        self.btn_ocr_pick.setObjectName("ghost")
        self.btn_ocr_pick.clicked.connect(self.pick_ocr_image)
        self.btn_ocr_clear = QPushButton("清空")
        self.btn_ocr_clear.setObjectName("ghost")
        self.btn_ocr_clear.setToolTip("清空图片和识别会话")
        self.btn_ocr_clear.clicked.connect(self.clear_ocr_all)
        acts.addWidget(self.btn_ocr, 1)
        acts.addWidget(self.btn_ocr_paste)
        acts.addWidget(self.btn_ocr_pick)
        acts.addWidget(self.btn_ocr_clear)
        cv.addLayout(acts)

        out_head = QHBoxLayout()
        self.out_label_ocr = QLabel("识别结果")
        self.out_label_ocr.setObjectName("sectionLabel")
        self.btn_fav_ocr = QPushButton("☆ 收藏")
        self.btn_fav_ocr.setObjectName("ghost")
        self.btn_fav_ocr.clicked.connect(lambda: self.toggle_star("ocr"))
        out_head.addWidget(self.out_label_ocr)
        out_head.addStretch(1)
        out_head.addWidget(self.btn_fav_ocr)
        cv.addLayout(out_head)

        out_card = QFrame()
        out_card.setObjectName("surface")
        ocv = QVBoxLayout(out_card)
        ocv.setContentsMargins(11, 7, 11, 7)
        self.chat_ocr = ChatBrowser()
        self.chat_ocr.setObjectName("chat")
        self.chat_ocr.setReadOnly(True)
        self.chat_ocr.setOpenLinks(False)
        self.chat_ocr.copyRequested.connect(lambda i: self._copy_turn("ocr", i))
        ocv.addWidget(self.chat_ocr, 1)
        cv.addWidget(out_card, 1)
        self.browsers["ocr"] = self.chat_ocr

        fu = QHBoxLayout()
        fu.setSpacing(6)
        self.followup_ocr = ChatInput(enter_submits=True)
        self.followup_ocr.setObjectName("followup")
        self.followup_ocr.setPlaceholderText("对识别结果追问，例如：整理成段落 / 翻译成英文…")
        self.followup_ocr.setFixedHeight(34)
        self.followup_ocr.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.followup_ocr.submitted.connect(lambda: self.send_followup("ocr"))
        self.btn_send_ocr = QPushButton("发送")
        self.btn_send_ocr.setObjectName("primary")
        self.btn_send_ocr.setFixedWidth(56)
        self.btn_send_ocr.clicked.connect(lambda: self.send_followup("ocr"))
        fu.addWidget(self.followup_ocr, 1)
        fu.addWidget(self.btn_send_ocr)
        cv.addLayout(fu)

        chips_wrap = QWidget()
        self.chips_ocr = QHBoxLayout(chips_wrap)
        self.chips_ocr.setContentsMargins(0, 0, 0, 0)
        self.chips_ocr.setSpacing(5)
        self._fill_chips(self.chips_ocr, OCR_CHIPS, "ocr")
        cv.addWidget(chips_wrap)
        return page

    def _build_general_page(self):
        page = QWidget()
        cv = QVBoxLayout(page)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(7)

        # 角色栏：并排角色标签 + 管理角色
        role_bar = QHBoxLayout()
        role_bar.setSpacing(6)
        self.role_scroll = QScrollArea()
        self.role_scroll.setWidgetResizable(True)
        self.role_scroll.setFrameShape(QFrame.NoFrame)
        self.role_scroll.setFixedHeight(36)
        self.role_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.role_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.role_scroll.setStyleSheet(
            "QScrollArea{background:transparent;border:none;} QWidget#roleInner{background:transparent;}")
        self.role_inner = QWidget()
        self.role_inner.setObjectName("roleInner")
        self.role_layout = QHBoxLayout(self.role_inner)
        self.role_layout.setContentsMargins(0, 0, 0, 2)
        self.role_layout.setSpacing(5)
        self.role_scroll.setWidget(self.role_inner)
        self.btn_roles = QPushButton("管理角色")
        self.btn_roles.setObjectName("ghost")
        self.btn_roles.setToolTip("新增 / 编辑 / 删除角色（角色 = 一段系统提示词）")
        self.btn_roles.clicked.connect(self.open_roles)
        role_bar.addWidget(self.role_scroll, 1)
        role_bar.addWidget(self.btn_roles)
        cv.addLayout(role_bar)

        out_card = QFrame()
        out_card.setObjectName("surface")
        ocv = QVBoxLayout(out_card)
        ocv.setContentsMargins(11, 7, 11, 7)
        self.chat_gen = ChatBrowser()
        self.chat_gen.setObjectName("chat")
        self.chat_gen.setReadOnly(True)
        self.chat_gen.setOpenLinks(False)
        self.chat_gen.copyRequested.connect(lambda i: self._copy_turn("general", i))
        ocv.addWidget(self.chat_gen, 1)
        cv.addWidget(out_card, 1)
        self.browsers["general"] = self.chat_gen

        in_card = QFrame()
        in_card.setObjectName("surface")
        iv = QVBoxLayout(in_card)
        iv.setContentsMargins(9, 7, 9, 7)
        iv.setSpacing(6)
        self.chat_input = ChatInput(enter_submits=True)
        self.chat_input.setObjectName("chatInput")
        self.chat_input.setPlaceholderText("输入消息，Enter 发送，Shift+Enter 换行…")
        self.chat_input.setFixedHeight(58)
        self.chat_input.submitted.connect(self.send_chat)
        iv.addWidget(self.chat_input)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_new_chat = QPushButton("新对话")
        self.btn_new_chat.setObjectName("ghost")
        self.btn_new_chat.clicked.connect(self.new_chat)
        self.btn_chat_send = QPushButton("发送")
        self.btn_chat_send.setObjectName("primary")
        self.btn_chat_send.setFixedWidth(64)
        self.btn_chat_send.clicked.connect(self.send_chat)
        row.addWidget(self.btn_new_chat)
        row.addStretch(1)
        row.addWidget(self.btn_chat_send)
        iv.addLayout(row)
        cv.addWidget(in_card)
        return page

    # ---------- 分区切换 ----------
    def set_tab(self, tid, focus=False):
        if tid not in TABS:
            tid = "translate"
        self.current_tab = tid
        self.stack.setCurrentIndex(TABS.index(tid))
        for k, b in self.seg_btns.items():
            b.setChecked(k == tid)
        if focus:
            if tid == "translate":
                self.input.setFocus()
            elif tid == "general":
                self.chat_input.setFocus()

    # ---------- 角色 ----------
    def _current_role(self):
        roles = self.cfg.get("roles") or []
        rid = self.cfg.get("active_role")
        for r in roles:
            if r.get("id") == rid:
                return r
        if roles:
            return roles[0]
        return dict(DEFAULT_ROLES[0])

    def _rebuild_roles(self):
        while self.role_layout.count():
            it = self.role_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        self._role_btns = {}
        roles = self.cfg.get("roles") or []
        if not roles:
            roles = copy.deepcopy(DEFAULT_ROLES)
            self.cfg["roles"] = roles
        ids = [r["id"] for r in roles]
        if self.cfg.get("active_role") not in ids:
            self.cfg["active_role"] = ids[0]
        for r in roles:
            b = QPushButton(r.get("name", "角色"))
            b.setObjectName("role")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            tip = (r.get("prompt") or "").strip()
            b.setToolTip(tip[:180] + ("…" if len(tip) > 180 else "") or r.get("name", ""))
            b.clicked.connect(lambda _=False, rid=r["id"]: self.set_role(rid))
            self.role_layout.addWidget(b)
            self._role_btns[r["id"]] = b
        self.role_layout.addStretch(1)
        for rid, b in self._role_btns.items():
            b.setChecked(rid == self.cfg.get("active_role"))

    def set_role(self, rid):
        roles = self.cfg.get("roles") or []
        role = next((r for r in roles if r.get("id") == rid), None)
        if role is None:
            return
        changed = rid != self.cfg.get("active_role")
        self.cfg["active_role"] = rid
        for k, b in self._role_btns.items():
            b.setChecked(k == rid)
        if changed:
            # 切换角色 → 开始新对话
            if self._busy() and self._stream_tab == "general":
                self._stop_worker()
            st = self.states["general"]
            st.turns = []
            st.history = []
            st.record = None
            self.chat_input.clear()
            self.set_status("已切换角色", "ok")
            save_config(self.cfg)
        self.render_chat("general")

    def open_roles(self):
        dlg = RoleDialog(self.cfg.get("roles") or [])
        if self._show_dialog(dlg) != QDialog.Accepted:
            return
        roles = dlg.get_values()
        if not roles:
            roles = copy.deepcopy(DEFAULT_ROLES)
        self.cfg["roles"] = roles
        ids = [r["id"] for r in roles]
        if self.cfg.get("active_role") not in ids:
            self.cfg["active_role"] = ids[0]
            if self._busy() and self._stream_tab == "general":
                self._stop_worker()
            st = self.states["general"]
            st.turns = []
            st.history = []
            st.record = None
        self._rebuild_roles()
        self.render_chat("general")
        save_config(self.cfg)
        self.set_status("角色已更新", "ok")

    # ---------- 配置 ----------
    def apply_config(self):
        c = self.cfg
        self.client.host = c["ollama_url"].rstrip("/")
        self.set_index_by_data(self.cmb_source, c["source_lang"])
        self.set_index_by_data(self.cmb_target, c["target_lang"])
        self.setWindowOpacity(max(0.4, min(1.0, c["opacity"] / 100.0)))
        self.apply_font()
        self.set_pin(c["always_on_top"])
        sw, sh = (self._big_size() if self._big else self._small_size())
        self.resize(sw, sh)

    def apply_font(self):
        f = QFont("Microsoft YaHei UI", int(self.cfg.get("font_size", 14)))
        for w in (self.input, self.followup_tr, self.followup_ocr, self.chat_input):
            w.setFont(f)
        if self.browsers:
            for tab in TABS:
                self.render_chat(tab)

    @staticmethod
    def set_index_by_data(combo, value):
        i = combo.findData(value)
        combo.setCurrentIndex(i if i >= 0 else 0)

    def _small_size(self):
        return (540, 720)

    def _big_size(self):
        return (780, 920)

    def set_status(self, text, tone="normal"):
        self.status.setText(text)
        colors = {"normal": "#79829a", "ok": "#5bbf8a",
                  "warn": "#e0b359", "error": "#e06c78"}
        self.status_dot.setStyleSheet(
            "color:%s; font-size:12px;" % colors.get(tone, "#79829a"))

    def persist(self):
        c = self.cfg
        c["model"] = self.cmb_model.currentData() or ""
        c["source_lang"] = self.cmb_source.currentData() or "auto"
        c["target_lang"] = self.cmb_target.currentData() or "auto"
        geo = self.geometry()
        c["geometry"] = [geo.x(), geo.y(), geo.width(), geo.height()]
        save_config(c)

    def persist_safe(self):
        try:
            self.persist()
        except Exception:
            pass

    # ---------- 模型 ----------
    def _cur_model(self):
        return self.cmb_model.currentData() or self.model

    def _model_for(self, has_image=False):
        if has_image:
            vision = (self.cfg.get("vision_model") or "").strip()
            if vision:
                return vision
        return self._cur_model()

    def refresh_models(self, initial=False):
        current = self.cmb_model.currentData() or self.model
        try:
            models = self.client.list_models()
        except Exception as e:
            self.set_status("连接失败", "error")
            log_error("list models failed: %s" % e)
            return
        self.cmb_model.blockSignals(True)
        self.cmb_model.clear()
        for m in models:
            self.cmb_model.addItem(m, m)
        if current and current in models:
            self.set_index_by_data(self.cmb_model, current)
        else:
            self.cmb_model.setCurrentIndex(0)
        self.cmb_model.blockSignals(False)
        self.model = self.cmb_model.currentData() or ""
        if initial:
            for tab in TABS:
                self.render_chat(tab)
        self.set_status("服务正常 · 已安装 %d 个模型" % len(models), "ok")

    def maybe_start_http(self):
        if self.cfg.get("http_enabled"):
            self.http.start(self.cfg.get("http_bind", "127.0.0.1"),
                            int(self.cfg.get("http_port", 8765)))

    # ---------- 启动环境检查 / Ollama 管理 ----------
    def startup_check(self):
        """程序启动时静默检查 Ollama；就绪则直接用，异常才弹出管理中心。"""
        if getattr(self, "_guide_open", False):
            return
        self.set_status("检查环境…", "warn")
        w = EnvCheckWorker(self.cfg.get("ollama_url", env.DEFAULT_URL))
        w.result.connect(self._on_startup_checked)
        _run_worker(w)

    def _on_startup_checked(self, res):
        ready = bool(res.get("reachable")) and bool(res.get("models"))
        if ready:
            self.refresh_models(False)
            return
        if getattr(self, "_guide_open", False):
            return
        self.open_guide(probe=res)

    def open_manager(self, probe=None):
        """打开 Ollama 管理中心（可从托盘随时手动打开）。"""
        return self.open_guide(probe=probe)

    def open_guide(self, probe=None):
        """打开 Ollama 管理中心窗口（启动异常时自动调用，也可从托盘手动打开）。"""
        if getattr(self, "_guide_open", False):
            return
        self._guide_open = True
        dlg = None
        try:
            if probe is None:
                try:
                    probe = env.probe(self.cfg.get("ollama_url", env.DEFAULT_URL))
                except Exception as e:
                    log_error("guide probe failed: %s" % e)
                    probe = None
            dlg = GuideDialog(self.cfg, probe=probe)
            dlg.envChanged.connect(self._on_guide_env_changed)
            self._show_dialog(dlg)
        finally:
            self._guide_open = False
            self._apply_guide_result(dlg)

    def _on_guide_env_changed(self):
        self.client.host = env.normalize_url(self.cfg.get("ollama_url", env.DEFAULT_URL))

    def _apply_guide_result(self, dlg):
        self.client.host = env.normalize_url(self.cfg.get("ollama_url", env.DEFAULT_URL))
        res = (dlg.probe_result if dlg is not None else None) or {}
        if res.get("reachable"):
            new_model = (self.cfg.get("model") or "").strip()
            self.refresh_models(False)
            if new_model:
                idx = self.cmb_model.findData(new_model)
                if idx >= 0:
                    self.cmb_model.blockSignals(True)
                    self.cmb_model.setCurrentIndex(idx)
                    self.cmb_model.blockSignals(False)
                    self.model = new_model
        else:
            self.set_status("连接失败", "error")

    # ---------- 会话渲染 ----------
    @staticmethod
    def _esc(t):
        return html.escape(t or "").replace("\n", "<br>")

    def _empty_html(self, tab):
        if tab == "translate":
            return ('<div style="color:#5f6880;font-size:11px;line-height:1.75;">'
                    '译文和追问会显示在这里…<br>输入或粘贴文字、拖入图片，点击「翻 译」或按 Ctrl+Enter。</div>')
        if tab == "ocr":
            return ('<div style="color:#5f6880;font-size:11px;line-height:1.75;">'
                    '识别结果会显示在这里…<br>点击上方区域选择图片，或粘贴截图 / 拖入图片，再点击「识 别」。</div>')
        role = self._current_role()
        prompt = (role.get("prompt") or "").strip().replace("\n", " ")
        if len(prompt) > 90:
            prompt = prompt[:90] + "…"
        return ('<div style="color:#7a8399;font-size:11px;line-height:1.85;">'
                '当前角色：<span style="color:#9db4ff;font-weight:600;">%s</span><br>'
                '<span style="color:#66708a;">%s</span><br>'
                '输入消息开始对话；Enter 发送，Shift+Enter 换行。</div>'
                % (html.escape(role.get("name", "")), html.escape(prompt)))

    def _bubble_html(self, label, text, mine=False, streaming=False, index=-1, thinking=""):
        fs = int(self.cfg.get("font_size", 14))
        text_html = self._esc(text)
        if streaming:
            text_html += '<span style="color:#7aa2f7;">▍</span>'
        if mine:
            lab, bg, fg, lc = "你", "#26324a", "#dbe6ff", "#8aa4ff"
        else:
            lab, bg, fg, lc = "AI", "#242a38", "#e6ebf5", "#7fd1a6"
        copy_link = ""
        if not mine and index >= 0 and not streaming and text.strip():
            copy_link = (
                '<a href="copy:%d" style="color:#8aa4ff;font-size:10px;'
                'text-decoration:none;float:right;">⧉ 复制</a>' % index)
        # 思考过程：灰色小字，最多显示 400 字，避免撑爆视图；仅在有思考时渲染
        think_html = ""
        if thinking and not mine:
            shown = self._esc(thinking[:400])
            more = " …（共 %d 字）" % len(thinking) if len(thinking) > 400 else ""
            think_html = (
                '<div style="background-color:#1b2130;color:#7b8499;padding:6px 9px;'
                'border-left:2px solid #4a5570;border-radius:4px;font-size:10px;'
                'line-height:1.5;margin:0 0 5px 2px;">'
                '<b>思考过程</b><br>%s%s</div>' % (shown, more))
        return (
            '<div style="margin:7px 0;">'
            '<div style="color:%s;font-size:10px;margin:0 0 3px 2px;">%s%s</div>'
            '%s'
            '<div style="background-color:%s;color:%s;padding:8px 10px;'
            'border-radius:9px;font-size:%dpx;line-height:1.65;">%s</div>'
            '</div>'
        ) % (lc, html.escape(label or lab), copy_link, think_html, bg, fg, fs, text_html)

    def render_chat(self, tab):
        browser = self.browsers.get(tab)
        if browser is None:
            return
        turns = self.states[tab].turns
        if not turns:
            browser.setHtml(self._empty_html(tab))
            return
        parts = []
        for i, t in enumerate(turns):
            is_stream = bool(self._streaming and self._stream_tab == tab
                             and t is self._stream_turn)
            parts.append(self._bubble_html(
                t.get("label", ""), t.get("text", ""),
                mine=(t.get("role") == "user"), streaming=is_stream, index=i,
                thinking=t.get("thinking", "")))
        browser.setHtml("".join(parts))
        browser.moveCursor(QTextCursor.MoveOperation.End)

    def _copy_turn(self, tab, idx):
        try:
            turns = self.states[tab].turns
            if 0 <= idx < len(turns):
                QApplication.clipboard().setText(turns[idx].get("text", ""))
                self.set_status("已复制", "ok")
        except Exception as e:
            log_error("copy bubble failed: %s" % e)

    # ---------- 工作线程 ----------
    def _busy(self):
        return self.worker is not None and self.worker.isRunning()

    def _mark_busy(self, tab):
        btn = {"translate": self.btn_translate, "ocr": self.btn_ocr,
               "general": self.btn_chat_send}[tab]
        btn.setText("停 止")
        btn.setStyleSheet(DANGER_BTN_QSS)

    def _restore_buttons(self):
        self.btn_translate.setText("翻 译")
        self.btn_translate.setStyleSheet("")
        self.btn_ocr.setText("识 别")
        self.btn_ocr.setStyleSheet("")
        self.btn_chat_send.setText("发送")
        self.btn_chat_send.setStyleSheet("")

    def _begin_worker(self, tab, messages, model, image_bytes, image_mime, temperature,
                      label, keep_alive=None, think=None):
        # 统一注入思考开关：调用方没显式指定时，按「关闭模型思考链」配置决定。
        # 默认 think=False —— qwen3 等思考模型否则会先吐上万字思考、界面看起来卡死。
        if think is None and self.cfg.get("disable_thinking", True):
            think = False
        self._streaming = True
        self._stream_tab = tab
        self._stream_turn = {"role": "assistant", "label": label, "text": "", "thinking": ""}
        self.states[tab].turns.append(self._stream_turn)
        self.render_chat(tab)
        self._mark_busy(tab)
        self.set_status("生成中…", "warn")
        self.worker = ChatWorker(self.client, model, messages, image_bytes,
                                 image_mime, temperature, keep_alive, think=think)
        self.worker.chunk.connect(self.on_chunk)
        self.worker.thinking.connect(self.on_thinking)
        self.worker.done.connect(self.on_chat_done)
        self.worker.failed.connect(self.on_failed)
        self.worker.start()

    def on_thinking(self, text):
        """把思考过程追加到当前回复气泡，避免开启思考时界面毫无反馈。"""
        turn = self._stream_turn
        if turn is not None and text:
            turn["thinking"] = (turn.get("thinking") or "") + text
            if self._stream_tab:
                self.render_chat(self._stream_tab)

    def on_chunk(self, chunk):
        if self._stream_turn is not None:
            self._stream_turn["text"] += chunk
            if self._stream_tab:
                self.render_chat(self._stream_tab)

    def on_chat_done(self, text):
        tb = self._stream_tab
        turn = self._stream_turn
        self._streaming = False
        if turn is not None:
            turn["text"] = text
        self._stream_turn = None
        if tb in self.states:
            st = self.states[tb]
            if tb == "general":
                st.history.append({"role": "assistant", "content": text})
            else:
                st.messages.append({"role": "assistant", "content": text})
            if st.record is not None:
                self._save_history(tb)
            self.render_chat(tb)
        self._stream_tab = None
        self._restore_buttons()
        self.set_status("完成", "ok")

    def on_failed(self, err):
        tb = self._stream_tab
        self._streaming = False
        if self._stream_turn is not None:
            self._stream_turn["text"] = "生成失败：%s" % err
            self._stream_turn = None
        if tb in self.states:
            self.render_chat(tb)
        self._stream_tab = None
        self._restore_buttons()
        self.set_status("生成失败", "error")
        log_error("chat failed: %s" % err)

    def _stop_worker(self):
        if self.worker:
            self.worker.requestInterruption()
        self._streaming = False
        self._restore_buttons()
        self.set_status("已停止", "warn")

    def _save_history(self, tab, force=False):
        st = self.states[tab]
        rec = st.record
        if not rec:
            return
        if not force and not self.cfg.get("history_enabled", True):
            return
        rec["turns"] = [dict(t) for t in st.turns]
        if tab == "general":
            rec["chat_history"] = [dict(m) for m in st.history]
            first = next((m.get("content", "") for m in st.history
                          if m.get("role") == "user"), "")
            if first:
                rec["source_text"] = first[:120]
        else:
            rec["messages"] = [dict(m) for m in st.messages]
        try:
            hist.upsert(rec, max_items=int(self.cfg.get("max_history", 100)))
        except Exception as e:
            log_error("save history failed: %s" % e)

    # ---------- 翻译 ----------
    def on_translate_clicked(self):
        if self._busy():
            if self._stream_tab == "translate":
                self._stop_worker()
            else:
                self.set_status("正在处理…", "warn")
            return
        self.start_translate()

    def start_translate(self, text=None, image_bytes=None, image_mime=None):
        if self._busy():
            self.set_status("正在处理…", "warn")
            return
        st = self.states["translate"]
        if text is None:
            text = self.input.toPlainText()
        text = text or ""
        if image_bytes is None:
            image_bytes = st.image_bytes
            image_mime = image_mime or st.image_mime
        image_mime = image_mime or "image/png"
        if not text.strip() and not image_bytes:
            self.set_status("没有可翻译内容", "warn")
            return
        model = self._model_for(bool(image_bytes))
        if not model:
            self.set_status("没有可用模型", "error")
            return
        src_setting = self.cmb_source.currentData() or "auto"
        tgt_setting = self.cmb_target.currentData() or "auto"
        src, tgt = resolve(src_setting, tgt_setting, text if text.strip() else "图片")
        system = self.client.translation_system(
            tgt, src, src_setting == "auto",
            self.cfg.get("custom_instruction", ""), has_image=bool(image_bytes))
        user_content = text.strip() or "请识别并翻译这张图片中的所有文字。"
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ]
        st.messages = messages
        st.turns = [{"role": "user", "label": "原文", "text": text.strip() or "[图片]"}]
        st.record = hist.new_record(
            source_text=text, source=src, target=tgt, model=model,
            has_image=bool(image_bytes), kind="translate")
        self.btn_fav_tr.setText("☆ 收藏")
        if image_bytes:
            self.img_flag.setText("🖼 含图片")
        self._begin_worker("translate", messages, model, image_bytes, image_mime,
                           float(self.cfg.get("translate_temperature", 0.2)),
                           "译文", keep_alive="10m")

    def new_translate_session(self):
        if self._busy() and self._stream_tab == "translate":
            self._stop_worker()
        st = self.states["translate"]
        st.turns = []
        st.messages = []
        st.record = None
        self.input.clear()
        self.followup_tr.clear()
        self._clear_tr_image()
        self.btn_fav_tr.setText("☆ 收藏")
        self.render_chat("translate")
        self.set_status("新会话已就绪")

    # ---------- OCR ----------
    def on_ocr_clicked(self):
        if self._busy():
            if self._stream_tab == "ocr":
                self._stop_worker()
            else:
                self.set_status("正在处理…", "warn")
            return
        self.start_ocr()

    def start_ocr(self):
        if self._busy():
            self.set_status("正在处理…", "warn")
            return
        st = self.states["ocr"]
        if not st.image_bytes:
            self.set_status("OCR 需要图片", "warn")
            return
        model = self._model_for(True)
        if not model:
            self.set_status("没有可用模型", "error")
            return
        system = ocr_system(self.cfg.get("custom_instruction", ""))
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": OCR_USER_IMAGE},
        ]
        st.messages = messages
        st.turns = [{"role": "user", "label": "图片", "text": "[图片]"}]
        st.record = hist.new_record(source_text="[图片]", model=model,
                                    has_image=True, kind="ocr")
        self.btn_fav_ocr.setText("☆ 收藏")
        self._begin_worker("ocr", messages, model, st.image_bytes,
                           st.image_mime or "image/png", 0.0, "识别结果",
                           keep_alive="10m")

    # ---------- 追问 ----------
    def send_followup(self, tab, text=None):
        st = self.states[tab]
        inp = self.followup_tr if tab == "translate" else self.followup_ocr
        if text is None:
            text = inp.toPlainText().strip()
        text = (text or "").strip()
        if not text:
            self.set_status("请输入追问", "warn")
            return
        if self._busy():
            self.set_status("正在处理…", "warn")
            return
        if not st.messages:
            self.set_status("请先执行一次", "warn")
            return
        model = self._cur_model()
        if not model:
            self.set_status("没有可用模型", "error")
            return
        inp.clear()
        st.turns.append({"role": "user", "label": "你", "text": text})
        st.messages.append({"role": "user", "content": text})
        if st.record is None:
            st.record = hist.new_record(source_text="", model=model, kind=tab)
        rounds = int(self.cfg.get("context_rounds", 6))
        msgs = list(st.messages)
        if rounds > 0 and len(msgs) > 1 + rounds * 2:
            msgs = [msgs[0]] + msgs[-(rounds * 2):]
        self._begin_worker(tab, msgs, model, None, "image/png",
                           float(self.cfg.get("chat_temperature", 0.4)), "AI")

    def quick_followup(self, tab, text):
        if not self.states[tab].messages:
            self.set_status("请先执行一次", "warn")
            return
        self.send_followup(tab, text)

    # ---------- 通用对话 ----------
    def send_chat(self):
        if self._busy():
            if self._stream_tab == "general":
                self._stop_worker()
            else:
                self.set_status("正在处理…", "warn")
            return
        text = self.chat_input.toPlainText().strip()
        if not text:
            self.set_status("请输入消息", "warn")
            return
        model = self._cur_model()
        if not model:
            self.set_status("没有可用模型", "error")
            return
        role = self._current_role()
        st = self.states["general"]
        if st.record is None:
            st.record = hist.new_record(source_text=text[:120], model=model,
                                        kind="general", role_id=role.get("id", ""),
                                        role_name=role.get("name", ""))
        st.record["role_id"] = role.get("id", "")
        st.record["role_name"] = role.get("name", "")
        self.chat_input.clear()
        st.turns.append({"role": "user", "label": "你", "text": text})
        st.history.append({"role": "user", "content": text})
        system = role_system(role.get("prompt", ""),
                             self.cfg.get("custom_instruction", ""))
        rounds = int(self.cfg.get("context_rounds", 6))
        hist_msgs = (st.history[-(rounds * 2):] if rounds > 0 else list(st.history))
        msgs = [{"role": "system", "content": system}] + [dict(m) for m in hist_msgs]
        self._begin_worker("general", msgs, model, None, "image/png",
                           float(self.cfg.get("chat_temperature", 0.4)),
                           role.get("name", "AI"))

    def new_chat(self):
        if self._busy() and self._stream_tab == "general":
            self._stop_worker()
        st = self.states["general"]
        st.turns = []
        st.history = []
        st.record = None
        self.chat_input.clear()
        self.render_chat("general")
        self.set_status("新对话已就绪")

    # ---------- 结果操作 ----------
    def toggle_star(self, tab):
        st = self.states[tab]
        rec = st.record
        if not rec or not st.turns:
            self.set_status("当前没有会话", "warn")
            return
        self._save_history(tab, force=True)
        items = hist.toggle_star(rec["id"])
        found = next((x for x in items if x.get("id") == rec["id"]), None)
        starred = bool(found and found.get("starred"))
        rec["starred"] = starred
        btn = self.btn_fav_tr if tab == "translate" else self.btn_fav_ocr
        btn.setText("★ 已收藏" if starred else "☆ 收藏")
        self.set_status("已收藏" if starred else "已取消收藏", "ok")

    def swap_langs(self):
        s = self.cmb_source.currentIndex()
        t = self.cmb_target.currentIndex()
        self.cmb_source.setCurrentIndex(t)
        self.cmb_target.setCurrentIndex(s)

    # ---------- 图片输入 ----------
    def _set_tr_image(self, image=None, data=None, mime="image/png"):
        st = self.states["translate"]
        if data is None and image is not None and not image.isNull():
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            image.save(buf, "PNG")
            data = bytes(buf.data())
            buf.close()
        if not data:
            return
        st.image_bytes = data
        st.image_mime = mime or "image/png"
        if image is None:
            image = QImage.fromData(data)
        if image is not None and not image.isNull():
            pix = QPixmap.fromImage(image).scaled(
                340, 72, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.img_preview.setPixmap(pix)
        self.preview_row.setVisible(True)
        self.img_flag.setText("🖼 含图片")

    def _clear_tr_image(self):
        st = self.states["translate"]
        st.image_bytes = None
        st.image_mime = "image/png"
        self.img_preview.clear()
        self.preview_row.setVisible(False)
        self.img_flag.setText("")

    def _on_clear_tr_image(self):
        self._clear_tr_image()
        self.set_status("已移除图片", "ok")

    def _set_ocr_image(self, image=None, data=None, mime="image/png"):
        st = self.states["ocr"]
        if data is None and image is not None and not image.isNull():
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            image.save(buf, "PNG")
            data = bytes(buf.data())
            buf.close()
        if not data:
            return
        if image is None:
            image = QImage.fromData(data)
        if image is None or image.isNull():
            self.set_status("无法识别该图片", "warn")
            return
        st.image_bytes = data
        st.image_mime = mime or "image/png"
        pix = QPixmap.fromImage(image).scaled(
            max(300, self.ocr_drop.width() - 12), 136,
            Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.ocr_drop.setPixmap(pix)
        self.set_status("图片已载入", "ok")

    def pick_ocr_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择图片", "", "图片文件 (*.png *.jpg *.jpeg *.bmp *.webp *.gif)")
        if not path:
            return
        img = QImage(path)
        if img.isNull():
            self.set_status("无法读取该图片", "warn")
            return
        img2, data, mime = self._load_image_file(path)
        if data:
            self._set_ocr_image(image=img2, data=data, mime=mime)

    def paste_ocr_image(self):
        text, img_b, mime = self._read_clipboard()
        if img_b:
            self._set_ocr_image(data=img_b, mime=mime)
        else:
            self.set_status("剪贴板没有图片", "warn")

    def clear_ocr_all(self):
        if self._busy() and self._stream_tab == "ocr":
            self._stop_worker()
        st = self.states["ocr"]
        st.turns = []
        st.messages = []
        st.record = None
        st.image_bytes = None
        st.image_mime = "image/png"
        self.ocr_drop.setPixmap(QPixmap())
        self.ocr_drop.setText("点击选择图片\n或粘贴截图（Ctrl+V）/ 拖入图片")
        self.followup_ocr.clear()
        self.btn_fav_ocr.setText("☆ 收藏")
        self.render_chat("ocr")
        self.set_status("已清空")

    def paste_translate(self):
        text, img_b, mime = self._read_clipboard()
        if img_b:
            self._set_tr_image(data=img_b, mime=mime)
            self.set_status("已读剪贴板图", "ok")
        elif text:
            self.input.setPlainText(text)
            self._clear_tr_image()
            self.set_status("已读剪贴板", "ok")
        else:
            self.set_status("剪贴板没有内容", "warn")

    # ---------- 剪贴板 / 选中文字 ----------
    def _clipboard_md(self):
        # mimeData() 在某些时刻/平台会返回 None，必须兜底成空 QMimeData
        try:
            return QApplication.clipboard().mimeData() or QMimeData()
        except Exception:
            return QMimeData()

    @staticmethod
    def _image_path_from_text(text):
        """识别 text 里的本地图片路径 / file:// URL，返回路径字符串或 None。"""
        if not text or not isinstance(text, str):
            return None
        s = text.strip()
        if len(s) >= 2 and s[0] in "\"'" and s[-1] == s[0]:
            s = s[1:-1].strip()
        if s.lower().startswith("file:///"):
            try:
                from urllib.parse import unquote, urlparse
                path = unquote(urlparse(s).path)
                # Windows: /C:/... -> C:/...
                if len(path) > 2 and path[0] == "/" and path[2] == ":":
                    path = path[1:]
                return path
            except Exception:
                return None
        if len(s) > 3 and (s[1:3] == ":/" or s.startswith("\\\\")):
            return s.replace("file:///", "")
        return None

    @staticmethod
    def _load_image_file(path):
        """从本地路径读取图片，返回 (QImage, 字节, mime)。失败返回 (None, None, None)。"""
        try:
            img = QImage(path)
            if img.isNull():
                return None, None, None
            if img.width() > 1600 or img.height() > 1600:
                img = img.scaled(1600, 1600, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            img.save(buf, "PNG")
            data = bytes(buf.data())
            buf.close()
            return img, data, "image/png"
        except Exception as e:
            log_error("load image file failed: %s" % e)
            return None, None, None

    def _extract_input_from_mime(self, md):
        """统一解析剪贴板内容 -> (text, image_bytes, mime)。

        优先级：真实图片数据 > 文件URL/路径指向的图片 > 文本。
        """
        cb = QApplication.clipboard()
        # 1) 剪贴板里直接有图片像素数据
        try:
            if md.hasImage():
                img = cb.image()
                if img is not None and not img.isNull():
                    buf = QBuffer()
                    buf.open(QIODevice.WriteOnly)
                    img.save(buf, "PNG")
                    data = bytes(buf.data())
                    buf.close()
                    return "", data, "image/png"
        except Exception as e:
            log_error("read clipboard image failed: %s" % e)
        # 2) urls 里带图片文件（资源管理器复制图片时的常见形式）
        try:
            if md.hasUrls():
                for url in md.urls():
                    p = url.toLocalFile()
                    if p and os.path.isfile(p):
                        img, data, mime = self._load_image_file(p)
                        if data:
                            return "", data, mime
        except Exception as e:
            log_error("read clipboard urls failed: %s" % e)
        # 3) text 是本地图片路径 / file:// URL
        try:
            text = md.text() if md.hasText() else ""
        except Exception:
            text = ""
        path = self._image_path_from_text(text)
        if path and os.path.isfile(path):
            img, data, mime = self._load_image_file(path)
            if data:
                return "", data, mime
        return text, None, "image/png"

    def _read_clipboard(self):
        return self._extract_input_from_mime(self._clipboard_md())

    def _snapshot_clipboard(self):
        md = self._clipboard_md()
        try:
            text = md.text() if md.hasText() else None
        except Exception:
            text = None
        try:
            if md.hasImage():
                img = QApplication.clipboard().image()
                img = img.copy() if img is not None and not img.isNull() else None
            else:
                img = None
        except Exception:
            img = None
        try:
            urls = list(md.urls()) if md.hasUrls() else []
        except Exception:
            urls = []
        return text, img, urls

    def _restore_clipboard(self, snapshot):
        md = QMimeData()
        text, img, urls = snapshot
        try:
            if text is not None:
                md.setText(text)
            if img is not None:
                md.setImage(img)
            if urls:
                md.setUrls(urls)
            QApplication.clipboard().setMimeData(md)
        except Exception as e:
            log_error("restore clipboard failed: %s" % e)

    def grab_input(self, mode=None):
        """抓取当前选中文字或剪贴板内容，返回 (text, image_bytes, mime)。"""
        mode = mode or self.cfg.get("source_mode", "auto")
        if mode == "manual":
            return None, None, None
        if mode == "clipboard":
            return self._read_clipboard()
        snapshot = self._snapshot_clipboard()
        old_text, old_img, old_urls = snapshot
        text, img_b, mime = "", None, "image/png"
        controller = KeyController()
        try:
            controller.press(PKey.ctrl)
            controller.press("c")
            controller.release("c")
            controller.release(PKey.ctrl)
            time.sleep(0.2)
            md = self._clipboard_md()
            try:
                new_text = md.text() if md.hasText() else ""
            except Exception:
                new_text = ""
            # 判定 Ctrl+C 是否真的复制了新内容（文字变化 / 有图片 / 有文件URL）
            changed = (new_text and new_text != old_text) or md.hasImage() or (
                md.hasUrls() and list(md.urls()) != old_urls)
            if changed:
                text, img_b, mime = self._extract_input_from_mime(md)
            else:
                md2 = QMimeData()
                if old_text is not None:
                    md2.setText(old_text)
                if old_img is not None:
                    md2.setImage(old_img)
                if old_urls:
                    md2.setUrls(old_urls)
                text, img_b, mime = self._extract_input_from_mime(md2)
        except Exception as e:
            log_error("grab selection failed: %s" % e)
        finally:
            self._restore_clipboard(snapshot)
        if not text and not img_b and mode == "auto":
            text, img_b, mime = self._read_clipboard()
        return text, img_b, mime

    # ---------- 全局快捷键 ----------
    def on_hotkey(self):
        try:
            if self.isVisible() and self.isActiveWindow():
                self.collapse()
                return
            if self.cfg.get("quick_translate", True):
                # 先抓取再显示窗口：窗口一旦抢到焦点，Ctrl+C 就抓不到别处的选中文字
                try:
                    text, img_b, mime = self.grab_input()
                except Exception as e:
                    log_error("grab_input failed: %s" % e)
                    text, img_b, mime = None, None, None
                self.set_tab("translate")
                self.restore_window()
                if text is None and img_b is None:
                    self.set_status("未取到内容", "warn")
                    self.input.setFocus()
                    return
                if text is not None:
                    self.input.setPlainText(text)
                if img_b:
                    self._set_tr_image(data=img_b, mime=mime)
                elif text and text.strip():
                    if self.states["translate"].image_bytes:
                        self._clear_tr_image()
                if (text and text.strip()) or img_b:
                    self.start_translate(text, img_b, mime)
                else:
                    self.set_status("未取到内容", "warn")
                    self.input.setFocus()
            else:
                # 便捷翻译关闭：快捷键只唤出窗口，由用户手动操作
                self.restore_window()
                if self.current_tab == "translate":
                    self.input.setFocus()
                elif self.current_tab == "general":
                    self.chat_input.setFocus()
        except Exception as e:
            log_error("on_hotkey error: %s" % e)
            self.restore_window()

    # ---------- 拖拽 ----------
    def dragEnterEvent(self, event):
        md = event.mimeData()
        if md.hasUrls() or md.hasImage() or md.hasText():
            event.acceptProposedAction()

    def _route_image(self, image, data, mime):
        if self.current_tab == "ocr":
            self._set_ocr_image(image=image, data=data, mime=mime)
            return
        if self.current_tab == "general":
            self.set_tab("translate")
        self._set_tr_image(image=image, data=data, mime=mime)
        # 翻译页拖入图片：若原文为空则直接翻译
        if not self.input.toPlainText().strip():
            self.start_translate()

    def _set_active_text(self, text):
        if self.current_tab == "translate":
            self.input.setPlainText(text)
            self._clear_tr_image()
            self.set_status("已载入文本", "ok")
        elif self.current_tab == "general":
            self.chat_input.setPlainText(text)
            self.chat_input.setFocus()
            self.set_status("已填入输入框", "ok")
        else:
            self.set_status("OCR 分区需要图片", "warn")

    def dropEvent(self, event):
        md = event.mimeData()
        if md.hasImage():
            img = md.image()
            if img is not None and not img.isNull():
                buf = QBuffer()
                buf.open(QIODevice.WriteOnly)
                img.save(buf, "PNG")
                data = bytes(buf.data())
                buf.close()
                self._route_image(img, data, "image/png")
            event.acceptProposedAction()
        elif md.hasUrls():
            path = md.urls()[0].toLocalFile()
            if not path or not os.path.isfile(path):
                return
            img2, data, mime = self._load_image_file(path)
            if data:
                self._route_image(img2, data, mime)
                event.acceptProposedAction()
                return
            try:
                with open(path, "r", encoding="utf-8") as f:
                    txt = f.read()
                self._set_active_text(txt)
                event.acceptProposedAction()
            except Exception:
                self.set_status("无法读取该文件", "warn")
        elif md.hasText():
            self._set_active_text(md.text())
            event.acceptProposedAction()

    # ---------- 窗口交互 ----------
    def set_pin(self, on):
        flags = self.windowFlags()
        flags = (flags | Qt.WindowStaysOnTopHint) if on else (flags & ~Qt.WindowStaysOnTopHint)
        was_visible = self.isVisible()
        self.setWindowFlags(flags)
        if was_visible:
            self.show()
        self.btn_pin.setChecked(on)

    def toggle_pin(self):
        new = self.btn_pin.isChecked()
        self.cfg["always_on_top"] = new
        self.set_pin(new)
        self.persist()
        self.set_status("已置顶" if new else "已取消置顶")

    def toggle_big(self):
        self._big = not self._big
        self.resize(*(self._big_size() if self._big else self._small_size()))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and 15 <= event.position().y() <= 56:
            if event.position().x() < self.width() - 230:
                self._drag_pos = (event.globalPosition().toPoint()
                                  - self.frameGeometry().topLeft())
                event.accept()

    def mouseMoveEvent(self, event):
        if (event.buttons() & Qt.LeftButton) and not self._drag_pos.isNull():
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = QPoint()
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            delta = 1 if event.angleDelta().y() > 0 else -1
            size = max(9, min(30, int(self.cfg.get("font_size", 14)) + delta))
            self.cfg["font_size"] = size
            self.apply_font()
            self.set_status("字号 %d" % size)
            event.accept()
        else:
            super().wheelEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.collapse()
            event.accept()
            return
        if (event.key() == Qt.Key_V and (event.modifiers() & Qt.ControlModifier)
                and self.current_tab == "ocr"):
            self.paste_ocr_image()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        self.persist()
        event.ignore()
        self.hide()
        self.ball.hide()

    # ---------- 收起 / 悬浮球 ----------
    def _default_ball_pos(self):
        scr = QApplication.primaryScreen().availableGeometry()
        return QPoint(scr.right() - 78, scr.top() + int(scr.height() * 0.42))

    @staticmethod
    def _clamp_pos(pos, w, h):
        scr = QApplication.primaryScreen().availableGeometry()
        x = min(max(pos.x(), scr.left() + 4), scr.right() - w - 4)
        y = min(max(pos.y(), scr.top() + 4), scr.bottom() - h - 4)
        return QPoint(x, y)

    def _show_ball(self):
        pos = None
        bp = self.cfg.get("ball_pos")
        if isinstance(bp, (list, tuple)) and len(bp) == 2:
            try:
                pos = QPoint(int(bp[0]), int(bp[1]))
            except Exception:
                pos = None
        if pos is None:
            pos = self._default_ball_pos()
        pos = self._clamp_pos(pos, self.ball.width(), self.ball.height())
        self.ball.move(pos)
        self.ball.show()
        self.ball.raise_()

    def collapse(self):
        """收起主窗口，只留一个可拖动的悬浮球。"""
        try:
            self.persist()
        except Exception:
            pass
        self.hide()
        self._show_ball()

    def restore_window(self):
        self.ball.hide()
        self.show()
        self.raise_()
        self.activateWindow()

    def hide_to_tray(self):
        self.hide()
        self.ball.hide()

    def _on_ball_moved(self, pos):
        self.cfg["ball_pos"] = [pos.x(), pos.y()]
        save_config(self.cfg)

    # ---------- 托盘 ----------
    def setup_tray(self):
        self.tray = QSystemTrayIcon(make_tray_icon(), self)
        self.tray.setToolTip("Ollama 快捷助手")
        menu = QMenu()
        menu.setStyleSheet(DARK_QSS)
        menu.addAction(QAction("显示 / 收起", self,
                               triggered=lambda *_: self.toggle_visible()))
        menu.addAction(QAction("历史记录", self, triggered=lambda *_: self.open_history()))
        menu.addAction(QAction("角色管理", self, triggered=lambda *_: self.open_roles()))
        menu.addAction(QAction("设置", self, triggered=lambda *_: self.open_settings()))
        menu.addAction(QAction("Ollama 管理", self, triggered=lambda *_: self.open_manager()))
        menu.addAction(QAction("帮助", self, triggered=lambda *_: self.open_help()))
        menu.addSeparator()
        menu.addAction(QAction("退出", self, triggered=lambda *_: QApplication.quit()))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.on_tray_activated)
        self.tray.show()

    def toggle_visible(self):
        if self.isVisible():
            self.collapse()
        else:
            self.restore_window()

    def on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.toggle_visible()

    # ---------- 对话框（独立顶层 + 置顶，避免被主窗遮挡） ----------
    def _show_dialog(self, dlg):
        dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowStaysOnTopHint)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        return dlg.exec()

    def open_settings(self):
        try:
            models = self.client.list_models()
        except Exception:
            models = []
        dlg = SettingsDialog(self.cfg, models=models)
        if self._show_dialog(dlg) != QDialog.Accepted:
            return
        data = dlg.get_values()
        old_hotkey = self.cfg.get("hotkey")
        old_http = (self.cfg.get("http_enabled"), self.cfg.get("http_port"),
                    self.cfg.get("http_bind"))
        self.cfg.update(data)
        self.apply_config()
        if data.get("hotkey") != old_hotkey:
            self.start_hotkeys()
        new_http = (self.cfg.get("http_enabled"), self.cfg.get("http_port"),
                    self.cfg.get("http_bind"))
        if new_http != old_http:
            self.http.stop()
            self.maybe_start_http()
        self.refresh_models(False)
        self.persist()
        self.set_status("设置已保存", "ok")

    def open_history(self):
        dlg = HistoryDialog(hist.load_history())
        self._show_dialog(dlg)
        result = dlg.result_action
        if result:
            action, payload = result
            if action == "load":
                self._load_record(payload)
            elif action == "delete":
                hist.delete_record(payload)
            elif action == "clear":
                hist.clear_all()

    @staticmethod
    def _kind_of(record):
        k = record.get("kind")
        if k in TABS:
            return k
        m = record.get("mode", "translate")
        if m == "translate":
            return "translate"
        if m == "ocr":
            return "ocr"
        return "general"

    def _load_record(self, record):
        if self._busy():
            self._stop_worker()
        kind = self._kind_of(record)
        st = self.states[kind]
        st.turns = [dict(t) for t in record.get("turns", [])]
        st.record = dict(record)
        if kind == "general":
            rid = record.get("role_id")
            roles = self.cfg.get("roles") or []
            role = next((r for r in roles if r.get("id") == rid), None)
            if role is None:
                role = next((r for r in roles
                             if r.get("name") == record.get("role_name")), None)
            if role is not None:
                self.cfg["active_role"] = role["id"]
                for k, b in self._role_btns.items():
                    b.setChecked(k == role["id"])
            st.history = [dict(m) for m in record.get("chat_history", [])]
        else:
            st.messages = [dict(m) for m in record.get("messages", [])]
            if kind == "translate":
                self.input.setPlainText(record.get("source_text", ""))
                self.set_index_by_data(self.cmb_source, record.get("source", "auto"))
                self.set_index_by_data(self.cmb_target, record.get("target", "auto"))
                self._clear_tr_image()
                self.img_flag.setText("🖼 含图片" if record.get("has_image") else "")
        self.btn_fav_tr.setText("★ 已收藏" if kind == "translate"
                                and record.get("starred") else "☆ 收藏")
        self.btn_fav_ocr.setText("★ 已收藏" if kind == "ocr"
                                 and record.get("starred") else "☆ 收藏")
        self.set_tab(kind)
        self.render_chat(kind)
        self.set_status("已载入历史", "ok")

    def open_help(self):
        self._show_dialog(HelpDialog())

    def _log(self, msg):
        self.set_status(msg[:18], "warn")
        log_error(msg)


class GuideDialog(QDialog):
    """Ollama 管理中心：实时状态、运行中模型、已安装模型、下载与管理。

    保留类名 GuideDialog 以兼容调用方；语义已从「一次性引导」升级为
    「随时可开的常驻控制台」。envChanged / probe_result 接口保持不变。
    """
    envChanged = Signal()

    def __init__(self, cfg, probe=None, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("Ollama 管理 · Ollama 快捷助手")
        self.setMinimumSize(700, 620)
        try:
            avail = QApplication.primaryScreen().availableGeometry()
            w = min(860, max(700, int(avail.width() * 0.62)))
            h = min(880, max(620, avail.height() - 90))
        except Exception:
            w, h = 760, 720
        self.resize(w, h)
        self.setStyleSheet(DARK_QSS)

        self._probe = dict(probe) if probe else {}
        self._rows = {}
        self._check_worker = None
        self._start_worker = None
        self._pull_worker = None
        self._warm_worker = None
        self._op_worker = None          # 卸载 / 删除
        self._pulling = None
        self._warming = None
        self._starting = False
        self._auto = True
        self._build_ui()
        self._apply_probe(self._probe)
        if not probe:
            self._start_check()


    @property
    def probe_result(self):
        return self._probe

    # ---------- UI ----------
    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 12)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(10)
        logo = QLabel("译")
        logo.setFixedSize(34, 34)
        logo.setAlignment(Qt.AlignCenter)
        logo.setStyleSheet("background:#5b7ae6; color:#fff; font-size:17px;"
                           "font-weight:700; border-radius:10px;")
        hb = QVBoxLayout()
        hb.setSpacing(1)
        title = QLabel("Ollama 管理中心")
        title.setObjectName("guideTitle")
        sub = QLabel("实时查看服务状态 · 运行中模型 · 已安装模型，并可直接管理")
        sub.setObjectName("guideSub")
        hb.addWidget(title)
        hb.addWidget(sub)
        head.addWidget(logo)
        head.addLayout(hb)
        head.addStretch(1)
        self.btn_refresh = QPushButton("↻ 刷新")
        self.btn_refresh.setObjectName("ghost")
        self.btn_refresh.setFixedWidth(84)
        self.btn_refresh.clicked.connect(lambda *_: self._start_check())
        head.addWidget(self.btn_refresh)
        root.addLayout(head)

        self.banner = QFrame()
        self.banner.setObjectName("banner")
        bl = QVBoxLayout(self.banner)
        bl.setContentsMargins(14, 10, 14, 10)
        bl.setSpacing(2)
        self.lbl_banner_title = QLabel("")
        self.lbl_banner_desc = QLabel("")
        self.lbl_banner_desc.setWordWrap(True)
        bl.addWidget(self.lbl_banner_title)
        bl.addWidget(self.lbl_banner_desc)
        root.addWidget(self.banner)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")
        scroll.viewport().setObjectName("guideViewport")
        body = QWidget()
        body.setObjectName("guideBody")
        bl2 = QVBoxLayout(body)
        bl2.setContentsMargins(0, 0, 4, 0)
        bl2.setSpacing(9)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # ① 服务状态
        lay = self._section(bl2, "① 服务状态")
        row = QHBoxLayout()
        row.setSpacing(8)
        al = QLabel("Ollama 地址")
        al.setObjectName("guideItem")
        self.url_edit = QLineEdit(self.cfg.get("ollama_url", env.DEFAULT_URL))
        self.url_edit.setPlaceholderText(env.DEFAULT_URL)
        self.url_edit.returnPressed.connect(self._apply_url)
        self.btn_url = QPushButton("保存并重连")
        self.btn_url.setObjectName("ghost")
        self.btn_url.clicked.connect(self._apply_url)
        row.addWidget(al)
        row.addWidget(self.url_edit, 1)
        row.addWidget(self.btn_url)
        lay.addLayout(row)

        self.lbl_server = QLabel("正在检查…")
        self.lbl_server.setWordWrap(True)
        self.lbl_server.setStyleSheet("color:#dde3f0; font-size:12px;")
        lay.addWidget(self.lbl_server)

        srow = QHBoxLayout()
        srow.setSpacing(8)
        self.btn_start = QPushButton("启动 Ollama")
        self.btn_start.setObjectName("primary")
        self.btn_start.setMinimumWidth(118)
        self.btn_start.clicked.connect(self._start_ollama)
        self.lbl_addr_hint = QLabel("")
        self.lbl_addr_hint.setWordWrap(True)
        self.lbl_addr_hint.setStyleSheet("color:#6e7891; font-size:10px;")
        srow.addWidget(self.btn_start)
        srow.addWidget(self.lbl_addr_hint, 1)
        lay.addLayout(srow)

        # ② 运行中模型
        lay = self._section(bl2, "② 运行中模型（已加载进显存，来自 /api/ps）")
        self.run_widget = QWidget()
        rl = QVBoxLayout(self.run_widget)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(5)
        self.lbl_run_empty = QLabel("当前没有模型在运行。加载模型后，或应用发起一次请求后会显示在这里。")
        self.lbl_run_empty.setStyleSheet("color:#78829a; font-size:11px;")
        rl.addWidget(self.lbl_run_empty)
        lay.addWidget(self.run_widget)

        # ③ 已安装模型
        lay = self._section(bl2, "③ 已安装模型（来自 /api/tags）")
        self.model_table = QTableWidget(0, 5)
        self.model_table.setHorizontalHeaderLabels(
            ["模型", "参数 / 量化", "大小 / 上下文", "能力", "操作"])
        self.model_table.setObjectName("modelTable")
        self.model_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.model_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.model_table.setAlternatingRowColors(True)
        self.model_table.verticalHeader().setVisible(False)
        self.model_table.setStyleSheet(
            "QTableWidget#modelTable { background:#1d2130; border:1px solid #2c3345;"
            "border-radius:10px; gridline-color:#2c3345; font-size:11px; }"
            "QHeaderView::section { background:#242a3a; color:#9aa4bd; border:none;"
            "padding:6px; font-size:11px; font-weight:600; }"
            "QTableWidget::item { padding:5px; color:#dde3f0; }"
            "QTableWidget::item:alternate { background:#202535; }")
        hh = self.model_table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.model_table.horizontalHeader().setMinimumSectionSize(70)
        self.model_table.setColumnWidth(4, 116)
        self.model_table.setMinimumHeight(160)
        lay.addWidget(self.model_table)
        self.lbl_installed = QLabel("")
        self.lbl_installed.setWordWrap(True)
        self.lbl_installed.setStyleSheet("color:#8b93a7; font-size:11px;")
        lay.addWidget(self.lbl_installed)

        # ④ 推荐下载
        lay = self._section(bl2, "④ 按功能推荐（按需下载）")
        for rec in env.RECOMMENDED_MODELS:
            box = QFrame()
            box.setObjectName("modelRow")
            rl2 = QHBoxLayout(box)
            rl2.setContentsMargins(12, 9, 12, 9)
            rl2.setSpacing(10)
            left = QVBoxLayout()
            left.setSpacing(3)
            name_row = QHBoxLayout()
            name_row.setSpacing(6)
            nm = QLabel(rec["model"])
            nm.setStyleSheet("color:#eef1f8; font-size:12px; font-weight:700;")
            tag = QLabel(rec["tag"])
            tag.setStyleSheet("background:#2a3350; color:#9db4ff; border-radius:7px;"
                              "padding:1px 7px; font-size:10px;")
            name_row.addWidget(nm)
            name_row.addWidget(tag)
            name_row.addStretch(1)
            desc = QLabel(rec["desc"] + "　" + rec["size"])
            desc.setWordWrap(True)
            desc.setStyleSheet("color:#8b93a7; font-size:11px;")
            left.addLayout(name_row)
            left.addWidget(desc)
            rl2.addLayout(left, 1)
            status = QLabel("")
            status.setStyleSheet("color:#8b93a7; font-size:11px;")
            btn = QPushButton("下载")
            btn.setObjectName("ghost")
            btn.setFixedWidth(88)
            btn.clicked.connect(lambda _r, n=rec["model"]: self._row_action(n))
            rl2.addWidget(status)
            rl2.addWidget(btn)
            self._rows[rec["model"]] = {"status": status, "btn": btn, "rec": rec}
            lay.addWidget(box)

        # 安装入口
        lay = self._section(bl2, "⑤ 未安装 Ollama？")
        self.lbl_install = QLabel("…")
        self.lbl_install.setWordWrap(True)
        self.lbl_install.setStyleSheet("color:#dde3f0; font-size:12px;")
        self.lbl_install_path = QLabel("")
        self.lbl_install_path.setWordWrap(True)
        self.lbl_install_path.setStyleSheet("color:#6e7891; font-size:10px;")
        lay.addWidget(self.lbl_install)
        lay.addWidget(self.lbl_install_path)
        irow = QHBoxLayout()
        irow.setSpacing(8)
        self.lbl_download = QLabel(
            '官网：<a href="%s" style="color:#8aa4ff;">%s</a>'
            % (env.DOWNLOAD_URL, env.DOWNLOAD_URL))
        self.lbl_download.setOpenExternalLinks(True)
        self.lbl_download.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.lbl_download.setWordWrap(True)
        self.lbl_download.setStyleSheet("font-size:11px; color:#a9b2c6;")
        self.btn_site = QPushButton("打开官网")
        self.btn_site.setObjectName("ghost")
        self.btn_site.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(env.DOWNLOAD_URL)))
        irow.addWidget(self.lbl_download, 1)
        irow.addWidget(self.btn_site)
        lay.addLayout(irow)

        self.progress = QProgressBar()
        self.progress.hide()
        root.addWidget(self.progress)

        self.lbl_action = QLabel("")
        self.lbl_action.setStyleSheet("color:#a9b2c6; font-size:11px;")
        root.addWidget(self.lbl_action)

        btns = QHBoxLayout()
        tip = QLabel("状态每 8 秒自动刷新；模型下载 / 加载期间不打断。")
        tip.setStyleSheet("color:#6e7891; font-size:10px;")
        btns.addWidget(tip)
        btns.addStretch(1)
        close = QPushButton("关闭")
        close.setObjectName("ghost")
        close.clicked.connect(self.accept)
        btns.addWidget(close)
        root.addLayout(btns)

        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(8000)
        self._auto_timer.timeout.connect(self._auto_refresh)
        self._auto_timer.start()

    @property
    def probe_result(self):
        return self._probe

    # ---------- UI helpers ----------
    def _section(self, parent, title):
        lab = QLabel(title)
        lab.setObjectName("sectionLabel")
        parent.addWidget(lab)
        return parent

    def _cell(self, text, align=None):
        it = QTableWidgetItem(str(text or ""))
        if align is not None:
            it.setTextAlignment(align)
        return it

    # ---------- 状态渲染 ----------
    def _apply_probe(self, res):
        self._probe = dict(res or {})
        r = self._probe
        url = r.get("url") or env.normalize_url(
            self.cfg.get("ollama_url", env.DEFAULT_URL))
        if r.get("url"):
            self.url_edit.setText(url)
        local = r.get("local")
        if local is None:
            local = env.is_local_url(url)
        exe = r.get("exe") or ""
        version = r.get("version") or ""
        sv = r.get("server_version") or ""
        latency = r.get("latency_ms") or 0
        reachable = bool(r.get("reachable"))
        models = r.get("models") or []
        err = r.get("error") or ""

        # 服务状态
        if reachable:
            parts = ["● 已连接 %s" % url]
            if sv:
                parts.append("服务 v%s" % sv)
            if version:
                parts.append("程序 v%s" % version)
            if latency:
                parts.append("延迟 %d ms" % latency)
            parts.append("已安装 %d 个模型" % len(models))
            self.lbl_server.setText("　·　".join(parts))
            self.lbl_server.setStyleSheet("color:#8fe3b8; font-size:12px;")
        else:
            self.lbl_server.setText("● 无法连接：%s" % (err or "服务未启动"))
            self.lbl_server.setStyleSheet("color:#f2a6b0; font-size:12px;")

        if reachable:
            self.btn_start.hide()
        elif local:
            self.btn_start.show()
            self.btn_start.setEnabled(bool(exe) and not self._starting)
            self.btn_start.setToolTip("" if exe else "未检测到 Ollama，请先安装")
        else:
            self.btn_start.hide()

        if local:
            self.lbl_addr_hint.setText("仅本机地址可代为启动；远程地址请确认已开启服务。")
            self.lbl_addr_hint.setStyleSheet("color:#6e7891; font-size:10px;")
        else:
            self.lbl_addr_hint.setText(
                "当前为非本机地址（%s）：程序不会代为启动，请确认远程服务可用。" % url)
            self.lbl_addr_hint.setStyleSheet("color:#f0cf85; font-size:10px;")

        # 安装状态
        if exe:
            self.lbl_install.setText("✓ 已安装 Ollama" + ("　程序版本 %s" % version if version else ""))
            self.lbl_install.setStyleSheet("color:#8fe3b8; font-size:12px; font-weight:600;")
            self.lbl_install_path.setText("程序位置：%s" % exe)
            self.lbl_download.hide()
            self.btn_site.hide()
        else:
            self.lbl_install.setText("✗ 未检测到 Ollama")
            self.lbl_install.setStyleSheet("color:#f2a6b0; font-size:12px; font-weight:600;")
            self.lbl_install_path.setText("下载安装后点「↻ 刷新」重新检测。")
            self.lbl_download.show()
            self.btn_site.show()

        self._render_running(r.get("running") or [])
        self._render_table(r.get("models_full") or [], reachable)
        self._refresh_rows()
        self._update_banner()

    def _render_running(self, running):
        lay = self.run_widget.layout()
        # 保留第一个 lbl_run_empty，移除其余动态行
        while lay.count() > 1:
            item = lay.takeAt(lay.count() - 1)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        if not running:
            self.lbl_run_empty.show()
            return
        self.lbl_run_empty.hide()
        for m in running:
            row = QFrame()
            row.setObjectName("modelRow")
            hl = QHBoxLayout(row)
            hl.setContentsMargins(12, 8, 12, 8)
            hl.setSpacing(10)
            info = QVBoxLayout()
            info.setSpacing(2)
            n = QLabel(m.get("name") or "")
            n.setStyleSheet("color:#eef1f8; font-size:12px; font-weight:700;")
            meta = QLabel("占用 %s%s　·　%s 后过期" % (
                m.get("size_text") or "",
                (" / 显存 " + m["vram_text"]) if m.get("vram_text") else "",
                m.get("expires_text") or "未知"))
            meta.setStyleSheet("color:#8b93a7; font-size:10px;")
            info.addWidget(n)
            info.addWidget(meta)
            hl.addLayout(info, 1)
            ub = QPushButton("卸载")
            ub.setObjectName("ghost")
            ub.setFixedWidth(72)
            ub.clicked.connect(lambda _c, name=m.get("name"): self._unload(name))
            hl.addWidget(ub)
            lay.addWidget(row)

    def _render_table(self, models_full, reachable):
        self.model_table.setRowCount(0)
        installed = {m.get("name") for m in models_full}
        for m in models_full:
            r = self.model_table.rowCount()
            self.model_table.insertRow(r)
            caps = m.get("capabilities") or []
            cap_text = "、".join(
                [c for c in ("completion", "vision", "tools", "thinking") if c in caps])
            ctx = m.get("context_length") or 0
            ctx_text = ("%dK" % (ctx // 1024)) if ctx else ""
            self.model_table.setItem(r, 0, self._cell(
                "%s\n%s" % (m.get("name") or "", m.get("modified_text") or "")))
            self.model_table.setItem(r, 1, self._cell(
                "%s / %s" % (m.get("parameter_size") or "-", m.get("quantization") or "-")))
            self.model_table.setItem(r, 2, self._cell(
                "%s%s" % (m.get("size_text") or "", (" · %s ctx" % ctx_text) if ctx_text else "")))
            self.model_table.setItem(r, 3, self._cell(cap_text or "-"))
            name = m.get("name") or ""
            ops = QWidget()
            ol = QHBoxLayout(ops)
            ol.setContentsMargins(2, 2, 2, 2)
            ol.setSpacing(4)
            load = QPushButton("加载")
            load.setObjectName("ghost")
            load.setMaximumHeight(24)
            load.clicked.connect(lambda _c, n=name: self._warm(n))
            dele = QPushButton("删除")
            dele.setObjectName("ghost")
            dele.setMaximumHeight(24)
            dele.setStyleSheet("color:#e58f9a;")
            dele.clicked.connect(lambda _c, n=name: self._delete(n))
            ol.addWidget(load)
            ol.addWidget(dele)
            self.model_table.setCellWidget(r, 4, ops)
        if models_full:
            self.lbl_installed.setText("共 %d 个已安装模型。" % len(models_full))
        else:
            self.lbl_installed.setText(
                "尚未安装模型或无法连接。" if not reachable else "尚未安装任何模型，请在下方下载。")

    def _update_banner(self):
        r = self._probe
        reachable = bool(r.get("reachable"))
        models = r.get("models") or []
        exe = bool(r.get("exe"))
        local = r.get("local")
        if local is None:
            local = env.is_local_url(self.cfg.get("ollama_url", env.DEFAULT_URL))
        if self._starting:
            self._set_banner("busy", "正在启动 Ollama…", "正在等待服务就绪，请稍候。")
        elif reachable and models:
            self._set_banner("ok", "环境就绪",
                             "服务已连接，已安装 %d 个模型，可直接使用各功能。" % len(models))
        elif reachable:
            self._set_banner("warn", "缺少可用模型",
                             "服务已连接，但还没有模型。请在下方下载至少一个推荐模型。")
        elif not local:
            self._set_banner("error", "无法连接配置地址",
                             "当前非本机地址：请确认远程服务已启动，或改回本机地址。")
        elif exe:
            self._set_banner("error", "服务未启动",
                             "已检测到 Ollama 但服务未运行，点击「启动 Ollama」代为启动。")
        else:
            self._set_banner("error", "未检测到 Ollama",
                             "请前往 %s 下载安装后刷新。" % env.DOWNLOAD_URL)

    def _set_banner(self, tone, title, desc):
        colors = {"ok": ("#1d3a2e", "#2f6b4f", "#8fe3b8"),
                  "warn": ("#3a3320", "#6b5a2f", "#f0cf85"),
                  "error": ("#3a2027", "#6b2f3a", "#f2a6b0"),
                  "busy": ("#222d3a", "#2f4a6b", "#9db4ff")}
        bg, bd, fg = colors.get(tone, colors["busy"])
        self.banner.setStyleSheet(
            "QFrame#banner { background:%s; border:1px solid %s; border-radius:12px; }" % (bg, bd))
        self.lbl_banner_title.setStyleSheet("color:%s; font-size:13px; font-weight:700;" % fg)
        self.lbl_banner_desc.setStyleSheet("color:#b7c0d4; font-size:11px;")
        self.lbl_banner_title.setText(title)
        self.lbl_banner_desc.setText(desc)

    def _set_action(self, text, tone="normal"):
        colors = {"ok": "#8fe3b8", "error": "#f2a6b0", "warn": "#f0cf85",
                  "normal": "#a9b2c6"}
        self.lbl_action.setStyleSheet("color:%s; font-size:11px;" % colors.get(tone, colors["normal"]))
        self.lbl_action.setText(text or "")

    def _busy(self):
        return self._pulling is not None or self._warming is not None or self._starting

    def _auto_refresh(self):
        if self._busy():
            return
        self._start_check(silent=True)

    # ---------- 检测 / 地址 ----------
    def _start_check(self, silent=False):
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        if not silent:
            self.setWindowTitle("Ollama 管理 · 检测中")
        u = self.cfg.get("ollama_url", env.DEFAULT_URL)
        w = EnvCheckWorker(u)
        self._check_worker = w
        w.result.connect(self._on_checked)
        _run_worker(w)

    def _on_checked(self, res):
        self._check_worker = None
        self._apply_probe(res)
        self.setWindowTitle("Ollama 管理中心")

    def _apply_url(self):
        raw = self.url_edit.text().strip()
        if not raw:
            self._set_action("请输入 Ollama 地址", "error")
            return
        url = env.normalize_url(raw)
        self.cfg["ollama_url"] = url
        save_config(self.cfg)
        self.url_edit.setText(url)
        self.envChanged.emit()
        self._set_action("地址已保存，正在重新检测…")
        self._start_check()

    # ---------- 启动服务 ----------
    def _start_ollama(self):
        if self._starting:
            return
        p = self._probe or {}
        exe = p.get("exe") or env.find_ollama()
        app = p.get("app") or env.find_app(exe)
        if not exe:
            self._set_action("未检测到 Ollama，请先安装", "error")
            return
        self._starting = True
        self.btn_start.setEnabled(False)
        self._update_banner()
        self._set_action("正在启动 Ollama…")
        w = StartOllamaWorker(exe, app,
                              self.cfg.get("ollama_url") or p.get("url") or env.DEFAULT_URL)
        w.log.connect(lambda s: self._set_action(s))
        w.done.connect(self._on_start_done)
        self._start_worker = w
        _run_worker(w)

    def _on_start_done(self, ok, msg):
        self._starting = False
        if ok:
            self._set_action(msg, "ok")
            self._start_check()
        else:
            self._set_action(msg, "error")
            self.btn_start.setEnabled(bool((self._probe or {}).get("exe")))
            self._update_banner()

    # ---------- 模型操作 ----------
    def _row_action(self, name):
        if self._busy():
            return
        if name in (self._probe.get("models") or []):
            self._warm(name)
        else:
            self._pull(name)

    def _pull(self, name):
        if not self._probe.get("reachable"):
            self._set_action("请先启动 Ollama 服务", "warn")
            return
        self._pulling = name
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.show()
        self._refresh_rows()
        self._set_action("准备下载 %s…" % name)
        w = PullModelWorker(self.cfg.get("ollama_url"), name)
        w.progress.connect(self._on_pull_progress)
        w.done.connect(self._on_pull_done)
        w.failed.connect(self._on_pull_failed)
        self._pull_worker = w
        _run_worker(w)

    def _on_pull_progress(self, status, completed, total):
        name = self._pulling
        if not name:
            return
        if isinstance(total, (int, float)) and total > 0 and isinstance(completed, (int, float)):
            pct = int(max(0, min(100, completed * 100 / total)))
            self.progress.setRange(0, 100)
            self.progress.setValue(pct)
            self._set_action("正在下载 %s … %d%%" % (name, pct))
            return
        mapping = {
            "pulling manifest": "正在获取模型清单…",
            "verifying sha256 digest": "正在校验文件…",
            "writing manifest": "正在写入模型清单…",
            "removing any unused layers": "正在清理临时文件…",
            "success": "下载完成",
        }
        self.progress.setRange(0, 0)
        self._set_action("正在下载 %s … %s" % (name, mapping.get(status or "", status or "请稍候")))

    def _on_pull_done(self, name):
        self._pulling = None
        self._pull_worker = None
        self.progress.hide()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self._set_action("模型 %s 下载完成" % name, "ok")
        self.envChanged.emit()
        self._start_check()

    def _on_pull_failed(self, name, err):
        self._pulling = None
        self._pull_worker = None
        self.progress.hide()
        self._set_action("下载 %s 失败：%s" % (name, (err or "")[:120]), "error")
        self._refresh_rows()
        self._update_banner()

    def _warm(self, name):
        if self._busy():
            return
        self._warming = name
        self._set_action("正在加载模型 %s（首次可能十几秒）…" % name)
        w = WarmModelWorker(self.cfg.get("ollama_url"), name)
        w.done.connect(self._on_warm_done)
        self._warm_worker = w
        _run_worker(w)

    def _on_warm_done(self, name, ok, err):
        self._warming = None
        self._warm_worker = None
        if ok:
            self.cfg["model"] = name
            rec = (self._rows.get(name) or {}).get("rec") or {}
            if rec.get("vision") or "vision" in self._caps_of(name):
                vm = (self.cfg.get("vision_model") or "").strip()
                installed = self._probe.get("models") or []
                if not vm or vm not in installed:
                    self.cfg["vision_model"] = name
            save_config(self.cfg)
            self.envChanged.emit()
            self._set_action("模型 %s 已加载并设为当前" % name, "ok")
        else:
            self._set_action("加载 %s 失败：%s" % (name, (err or "")[:120]), "error")
        self._start_check()

    def _caps_of(self, name):
        for m in (self._probe.get("models_full") or []):
            if m.get("name") == name:
                return m.get("capabilities") or []
        return []

    def _unload(self, name):
        if self._busy() or not name:
            return
        self._set_action("正在卸载 %s…" % name)
        w = UnloadModelWorker(self.cfg.get("ollama_url"), name)
        w.done.connect(self._on_unload_done)
        self._unload_worker = w
        _run_worker(w)

    def _on_unload_done(self, name, ok, err):
        if ok:
            self._set_action("已卸载 %s" % name, "ok")
        else:
            self._set_action("卸载 %s 失败：%s" % (name, (err or "")[:120]), "error")
        self._start_check()

    def _delete(self, name):
        if self._busy() or not name:
            return
        reply = QMessageBox.question(
            self, "确认删除",
            "确定要从本机删除模型「%s」吗？\n此操作不可撤销，需要重新下载。" % name,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if reply != QMessageBox.Yes:
            return
        self._set_action("正在删除 %s…" % name)
        w = DeleteModelWorker(self.cfg.get("ollama_url"), name)
        w.done.connect(self._on_delete_done)
        self._delete_worker = w
        _run_worker(w)

    def _on_delete_done(self, name, ok, err):
        if ok:
            self._set_action("已删除 %s" % name, "ok")
            if self.cfg.get("model") == name or self.cfg.get("vision_model") == name:
                self.cfg["model"] = ""
                self.cfg["vision_model"] = ""
                save_config(self.cfg)
                self.envChanged.emit()
        else:
            self._set_action("删除 %s 失败：%s" % (name, (err or "")[:120]), "error")
        self._start_check()

    def _refresh_rows(self):
        models = set(self._probe.get("models") or [])
        busy = self._busy()
        for name, row in self._rows.items():
            status, btn = row["status"], row["btn"]
            if self._pulling == name:
                btn.setText("下载中")
                btn.setEnabled(False)
                continue
            if self._warming == name:
                status.setText("加载中…")
                btn.setText("加载中")
                btn.setEnabled(False)
                continue
            if name in models:
                status.setText("✓ 已安装")
                status.setStyleSheet("color:#8fe3b8; font-size:11px;")
                btn.setText("加载运行")
                btn.setEnabled(not busy)
            else:
                status.setText("未安装")
                status.setStyleSheet("color:#8b93a7; font-size:11px;")
                btn.setText("下载")
                btn.setEnabled(bool(self._probe.get("reachable")) and not busy)

    def done(self, result):
        try:
            self._auto_timer.stop()
        except Exception:
            pass
        for w in (self._start_worker, self._pull_worker, getattr(self, "_unload_worker", None),
                  getattr(self, "_delete_worker", None)):
            try:
                if w is not None and w.isRunning():
                    w.requestInterruption()
            except Exception:
                pass
        super().done(result)


class ChipDialog(QDialog):
    """自定义常用追问管理：标题（按钮上显示） + 实际发出的提示词。

    每项可指定适用范围 tab：translate / ocr / both。
    """
    def __init__(self, chips, parent=None):
        super().__init__(parent)
        self.setWindowTitle("自定义常用选项")
        self.setMinimumSize(660, 470)
        self.chips = [dict(c) for c in (chips or [])]
        self._cur = -1
        self._values = None
        lay = QVBoxLayout(self)

        tip = QLabel("按钮上显示「标题」，点击后实际发送「提示词」。可用 {原文} {译文} 占位符自动代入当前内容。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9aa4bd; font-size:11px;")
        lay.addWidget(tip)

        body = QHBoxLayout()
        body.setSpacing(10)
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setFixedWidth(160)
        self.list.currentRowChanged.connect(self._on_row)
        left.addWidget(self.list, 1)
        lb = QHBoxLayout()
        add = QPushButton("新增")
        add.setObjectName("ghost")
        add.clicked.connect(self._add)
        dele = QPushButton("删除")
        dele.setObjectName("ghost")
        dele.clicked.connect(self._del)
        lb.addWidget(add)
        lb.addWidget(dele)
        left.addLayout(lb)
        body.addLayout(left)

        right = QVBoxLayout()
        right.setSpacing(5)
        right.addWidget(QLabel("显示标题（按钮文字）"))
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如：核心词汇对照")
        right.addWidget(self.name)
        right.addWidget(QLabel("实际发送的提示词"))
        self.prompt = QTextEdit()
        self.prompt.setPlaceholderText(
            "例如：请提取原文中的关键词汇及对应译文词汇，形成表格…\n"
            "可用占位符：{原文}=当前原文，{译文}=当前译文")
        self.prompt.setAcceptRichText(False)
        right.addWidget(self.prompt, 1)
        tl = QHBoxLayout()
        tl.addWidget(QLabel("适用范围"))
        self.tab = QComboBox()
        self.tab.addItem("翻译区", "translate")
        self.tab.addItem("OCR 区", "ocr")
        self.tab.addItem("两个分区", "both")
        tl.addWidget(self.tab, 1)
        right.addLayout(tl)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)

        btns = QHBoxLayout()
        restore = QPushButton("恢复示例")
        restore.setObjectName("ghost")
        restore.setToolTip("把三个示例（词汇对照 / 双语对照 / 学习模式）加回来")
        restore.clicked.connect(self._restore)
        btns.addWidget(restore)
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("ghost")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        lay.addLayout(btns)
        self._refresh(0)

    def _refresh(self, select_row=0):
        self.list.blockSignals(True)
        self.list.clear()
        for c in self.chips:
            self.list.addItem(c.get("name") or "未命名")
        self.list.blockSignals(False)
        if not self.chips:
            self._cur = -1
            self.name.clear()
            self.prompt.clear()
            return
        row = max(0, min(select_row, len(self.chips) - 1))
        self._cur = -1
        self.list.setCurrentRow(row)
        if self._cur != row:
            self._on_row(row)

    def _commit(self):
        if 0 <= self._cur < len(self.chips):
            c = self.chips[self._cur]
            c["name"] = self.name.text().strip() or c.get("name") or "未命名"
            c["prompt"] = self.prompt.toPlainText().strip()
            c["tab"] = self.tab.currentData()
            it = self.list.item(self._cur)
            if it is not None:
                it.setText(c["name"])

    def _on_row(self, row):
        if row < 0 or row >= len(self.chips):
            return
        self._commit()
        self._cur = row
        c = self.chips[row]
        self.name.setText(c.get("name", ""))
        self.prompt.setPlainText(c.get("prompt", ""))
        idx = self.tab.findData(c.get("tab", "both"))
        self.tab.setCurrentIndex(idx if idx >= 0 else 2)

    def _add(self):
        self._commit()
        self.chips.append({"id": "c" + uuid.uuid4().hex[:8], "name": "新选项",
                           "prompt": "", "tab": "both"})
        self._refresh(len(self.chips) - 1)
        self.name.setFocus()
        self.name.selectAll()

    def _del(self):
        if self._cur < 0:
            return
        self._commit()
        row = self._cur
        name = self.chips[row].get("name", "")
        if QMessageBox.question(self, "删除选项",
                                "删除「%s」？" % name) != QMessageBox.Yes:
            return
        self.chips.pop(row)
        self._cur = -1
        self._refresh(min(row, len(self.chips) - 1))

    def _restore(self):
        self._commit()
        have = {c.get("name") for c in self.chips}
        added = 0
        for d in DEFAULT_CUSTOM_CHIPS:
            if d["name"] not in have:
                self.chips.append(dict(d))
                added += 1
        if added:
            self._refresh(len(self.chips) - 1)
        else:
            QMessageBox.information(self, "提示", "示例选项都已存在。")

    def _save(self):
        self._commit()
        vals = []
        for c in self.chips:
            name = (c.get("name") or "").strip()
            prompt = (c.get("prompt") or "").strip()
            if not name or not prompt:
                continue
            vals.append({
                "id": c.get("id") or ("c" + uuid.uuid4().hex[:8]),
                "name": name,
                "prompt": prompt,
                "tab": c.get("tab", "both"),
            })
        self._values = vals
        self.accept()

    def get_values(self):
        return self._values


class RoleDialog(QDialog):
    """角色管理：新增 / 编辑 / 删除 / 恢复预置角色（角色 = 名称 + 提示词）。"""

    def __init__(self, roles, parent=None):
        super().__init__(parent)
        self.setWindowTitle("角色管理")
        self.setMinimumSize(620, 440)
        self.roles = [dict(r) for r in (roles or DEFAULT_ROLES)]
        self._cur = -1
        self._values = None
        lay = QVBoxLayout(self)

        body = QHBoxLayout()
        body.setSpacing(10)
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setFixedWidth(150)
        self.list.currentRowChanged.connect(self._on_row)
        left.addWidget(self.list, 1)
        lb = QHBoxLayout()
        add = QPushButton("新增角色")
        add.setObjectName("ghost")
        add.clicked.connect(self._add)
        dele = QPushButton("删除")
        dele.setObjectName("ghost")
        dele.clicked.connect(self._del)
        lb.addWidget(add)
        lb.addWidget(dele)
        left.addLayout(lb)
        body.addLayout(left)

        right = QVBoxLayout()
        right.setSpacing(5)
        n_lab = QLabel("角色名称")
        n_lab.setObjectName("sectionLabel")
        self.name = QLineEdit()
        self.name.setPlaceholderText("例如：润色 / 英语老师 / 代码审查…")
        p_lab = QLabel("角色提示词（System Prompt）")
        p_lab.setObjectName("sectionLabel")
        self.prompt = QTextEdit()
        self.prompt.setPlaceholderText("描述这个角色的身份、任务与输出规则…")
        self.prompt.setAcceptRichText(False)
        restore = QPushButton("恢复预置角色")
        restore.setObjectName("ghost")
        restore.setToolTip("把被删除的预置角色（润色/纠错/总结/解释/通用助手）加回来")
        restore.clicked.connect(self._restore)
        right.addWidget(n_lab)
        right.addWidget(self.name)
        right.addWidget(p_lab)
        right.addWidget(self.prompt, 1)
        right.addWidget(restore, 0, Qt.AlignLeft)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)

        btns = QHBoxLayout()
        tip = QLabel("切换角色会开始新对话；保存后在「通用」分区生效。")
        tip.setStyleSheet("color:#7b849b; font-size:11px;")
        btns.addWidget(tip)
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("ghost")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        btns.addWidget(cancel)
        btns.addWidget(save)
        lay.addLayout(btns)
        self._refresh(0)

    def _refresh(self, select_row=0):
        self.list.blockSignals(True)
        self.list.clear()
        for r in self.roles:
            self.list.addItem(r.get("name") or "未命名")
        self.list.blockSignals(False)
        if not self.roles:
            self._cur = -1
            self.name.clear()
            self.prompt.clear()
            return
        row = max(0, min(select_row, len(self.roles) - 1))
        self._cur = -1
        self.list.setCurrentRow(row)
        if self._cur != row:
            self._on_row(row)

    def _commit(self):
        if 0 <= self._cur < len(self.roles):
            r = self.roles[self._cur]
            r["name"] = self.name.text().strip() or r.get("name") or "未命名"
            r["prompt"] = self.prompt.toPlainText().strip()
            it = self.list.item(self._cur)
            if it is not None:
                it.setText(r["name"])

    def _on_row(self, row):
        if row < 0 or row >= len(self.roles):
            return
        self._commit()
        self._cur = row
        r = self.roles[row]
        self.name.setText(r.get("name", ""))
        self.prompt.setPlainText(r.get("prompt", ""))

    def _add(self):
        self._commit()
        rid = "r" + uuid.uuid4().hex[:8]
        self.roles.append({"id": rid, "name": "新角色", "prompt": "", "builtin": False})
        self._refresh(len(self.roles) - 1)
        self.name.setFocus()
        self.name.selectAll()

    def _del(self):
        if self._cur < 0:
            return
        if len(self.roles) <= 1:
            QMessageBox.information(self, "提示", "至少保留一个角色。")
            return
        self._commit()
        row = self._cur
        name = self.roles[row].get("name", "")
        if QMessageBox.question(self, "删除角色",
                                "删除角色「%s」？" % name) != QMessageBox.Yes:
            return
        self.roles.pop(row)
        self._cur = -1
        self._refresh(min(row, len(self.roles) - 1))

    def _restore(self):
        self._commit()
        have = {r.get("id") for r in self.roles}
        added = 0
        for d in DEFAULT_ROLES:
            if d["id"] not in have:
                self.roles.append(dict(d))
                added += 1
        if added:
            self._refresh(len(self.roles) - 1)
        else:
            QMessageBox.information(self, "提示", "预置角色都已存在。")

    def _save(self):
        self._commit()
        vals = []
        for r in self.roles:
            vals.append({
                "id": r.get("id") or ("r" + uuid.uuid4().hex[:8]),
                "name": (r.get("name") or "").strip() or "未命名",
                "prompt": (r.get("prompt") or "").strip(),
                "builtin": bool(r.get("builtin", False)),
            })
        if not vals:
            return
        self._values = vals
        self.accept()

    def get_values(self):
        return self._values


class SettingsDialog(QDialog):
    def __init__(self, cfg, models=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("设置 · Ollama 快捷助手")
        self.setMinimumWidth(480)
        tabs = QTabWidget(self)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)

        # 基本
        basic = QWidget()
        form = QFormLayout(basic)
        self.ollama_url = QLineEdit(cfg.get("ollama_url", ""))
        self.hotkey = QLineEdit(cfg.get("hotkey", ""))
        self.hotkey.setToolTip(
            "全局快捷键。\n默认 ctrl+middle（Ctrl+鼠标中键）\n键盘示例：ctrl+shift+t / alt+space")
        self.quick_translate = QCheckBox("启用便捷翻译（按快捷键自动抓取选中文字/剪贴板并翻译）")
        self.quick_translate.setChecked(bool(cfg.get("quick_translate", True)))
        self.quick_translate.setToolTip(
            "开启：按快捷键会切到「翻译」，自动抓取当前选中文字或剪贴板文字/图片并翻译。\n"
            "关闭：快捷键只唤出窗口，由你选择功能后手动操作。")
        self.source_mode = QComboBox()
        for code, label in [("auto", "自动（优先选中文字）"), ("selection", "仅选中文字"),
                            ("clipboard", "仅剪贴板"), ("manual", "仅手动输入")]:
            self.source_mode.addItem(label, code)
        self.set_index(self.source_mode, cfg.get("source_mode", "auto"))
        self.vision_model = QComboBox()
        self.vision_model.setEditable(True)
        self.vision_model.addItem("（跟随主模型）", "")
        for m in (models or []):
            self.vision_model.addItem(m, m)
        vm = (cfg.get("vision_model") or "").strip()
        if vm and vm not in (models or []):
            self.vision_model.addItem(vm, vm)
        vi = self.vision_model.findData(vm)
        self.vision_model.setCurrentIndex(vi if vi >= 0 else 0)
        self.vision_model.setToolTip(
            "图片翻译 / OCR 使用的模型，需支持图片输入（如 qwen3.5-rana）。\n"
            "纯翻译模型（如 translategemma）看不懂图片。留空则跟随主模型。")
        self.opacity = QSlider(Qt.Horizontal)
        self.opacity.setRange(40, 100)
        self.opacity.setValue(int(cfg.get("opacity", 96)))
        self.fontsize = QSpinBox()
        self.fontsize.setRange(9, 30)
        self.fontsize.setValue(int(cfg.get("font_size", 14)))
        self.always_top = QCheckBox("窗口置顶")
        self.always_top.setChecked(bool(cfg.get("always_on_top", True)))
        form.addRow("Ollama 地址", self.ollama_url)
        form.addRow("全局快捷键", self.hotkey)
        form.addRow("", self.quick_translate)
        form.addRow("取词来源", self.source_mode)
        form.addRow("图片视觉模型", self.vision_model)
        form.addRow("窗口透明度", self.opacity)
        form.addRow("字号", self.fontsize)
        form.addRow("", self.always_top)
        tabs.addTab(basic, "基本")

        # 对话 / 提示词
        adv = QWidget()
        af = QFormLayout(adv)
        self.t_translate = QDoubleSpinBox()
        self.t_translate.setRange(0, 1)
        self.t_translate.setSingleStep(0.1)
        self.t_translate.setValue(float(cfg.get("translate_temperature", 0.2)))
        self.t_chat = QDoubleSpinBox()
        self.t_chat.setRange(0, 1.5)
        self.t_chat.setSingleStep(0.1)
        self.t_chat.setValue(float(cfg.get("chat_temperature", 0.4)))
        self.disable_thinking = QCheckBox("关闭模型思考链（推荐开启）")
        self.disable_thinking.setChecked(bool(cfg.get("disable_thinking", True)))
        self.disable_thinking.setToolTip(
            "qwen3 等思考模型默认会先输出大量思考过程再给答案，可能要等几十秒甚至看起来卡住。\n"
            "开启此项（默认）会向模型发送 think=false，翻译/OCR/对话均秒级返回；对普通模型无影响。\n"
            "若你就是想看模型的思考过程，可关闭此项，思考内容会显示在回复上方。")
        self.context_rounds = QSpinBox()
        self.context_rounds.setRange(0, 20)
        self.context_rounds.setValue(int(cfg.get("context_rounds", 6)))
        self.context_rounds.setToolTip("多轮对话保留的历史轮数，0=保留全部")
        self.custom = QTextEdit()
        self.custom.setFixedHeight(64)
        self.custom.setAcceptRichText(False)
        self.custom.setPlaceholderText("追加到系统提示词的自定义要求（所有功能生效），例如：术语「核」译为「原子核」…")
        self.custom.setPlainText(cfg.get("custom_instruction", ""))
        self.hist_enabled = QCheckBox("保存历史记录")
        self.hist_enabled.setChecked(bool(cfg.get("history_enabled", True)))
        self.max_history = QSpinBox()
        self.max_history.setRange(10, 1000)
        self.max_history.setValue(int(cfg.get("max_history", 100)))
        af.addRow("翻译温度", self.t_translate)
        af.addRow("对话温度", self.t_chat)
        af.addRow("", self.disable_thinking)
        af.addRow("保留轮数", self.context_rounds)
        af.addRow("自定义指令", self.custom)
        af.addRow("", self.hist_enabled)
        af.addRow("历史上限", self.max_history)
        tabs.addTab(adv, "对话与提示词")

        # HTTP 接口
        net = QWidget()
        nf = QFormLayout(net)
        self.http_enabled = QCheckBox("启用对外 HTTP 翻译接口")
        self.http_enabled.setChecked(bool(cfg.get("http_enabled", False)))
        self.http_port = QSpinBox()
        self.http_port.setRange(1024, 65535)
        self.http_port.setValue(int(cfg.get("http_port", 8765)))
        self.http_bind = QComboBox()
        self.http_bind.setEditable(True)
        self.http_bind.addItems(["127.0.0.1", "0.0.0.0"])
        self.http_bind.setCurrentText(cfg.get("http_bind", "127.0.0.1"))
        hint = QLabel(
            "POST /translate  {text, source, target, model?}\n"
            "GET /health  ·  GET /models\n"
            "绑定 0.0.0.0 允许局域网访问（注意防火墙与鉴权）。")
        hint.setStyleSheet("color:#8b93a5; font-size:11px;")
        hint.setWordWrap(True)
        nf.addRow("", self.http_enabled)
        nf.addRow("HTTP 端口", self.http_port)
        nf.addRow("HTTP 绑定", self.http_bind)
        nf.addRow("", hint)
        tabs.addTab(net, "HTTP 接口")

        btn_box = QHBoxLayout()
        cancel = QPushButton("取消")
        cancel.setObjectName("ghost")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setObjectName("primary")
        save.clicked.connect(self.accept)
        btn_box.addStretch(1)
        btn_box.addWidget(cancel)
        btn_box.addWidget(save)
        lay.addLayout(btn_box)

    @staticmethod
    def set_index(combo, value):
        i = combo.findData(value)
        combo.setCurrentIndex(i if i >= 0 else 0)

    def _vision_value(self):
        text = (self.vision_model.currentText() or "").strip()
        if not text or text.startswith("（跟随主模型）"):
            return ""
        return text

    def get_values(self):
        return {
            "ollama_url": self.ollama_url.text().strip() or "http://127.0.0.1:11434",
            "hotkey": self.hotkey.text().strip() or "ctrl+middle",
            "quick_translate": self.quick_translate.isChecked(),
            "source_mode": self.source_mode.currentData() or "auto",
            "vision_model": self._vision_value(),
            "opacity": self.opacity.value(),
            "font_size": self.fontsize.value(),
            "always_on_top": self.always_top.isChecked(),
            "translate_temperature": round(self.t_translate.value(), 2),
            "chat_temperature": round(self.t_chat.value(), 2),
            "disable_thinking": self.disable_thinking.isChecked(),
            "context_rounds": self.context_rounds.value(),
            "custom_instruction": self.custom.toPlainText().strip(),
            "history_enabled": self.hist_enabled.isChecked(),
            "max_history": self.max_history.value(),
            "http_enabled": self.http_enabled.isChecked(),
            "http_port": self.http_port.value(),
            "http_bind": self.http_bind.currentText().strip() or "127.0.0.1",
        }


class HistoryDialog(QDialog):
    def __init__(self, records, parent=None):
        super().__init__(parent)
        self.setWindowTitle("历史记录")
        self.setMinimumSize(580, 460)
        self.result_action = None
        self.records = list(records)
        lay = QVBoxLayout(self)

        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda: self._act("load"))
        lay.addWidget(self.list)

        bar = QHBoxLayout()
        for text, slot in [("载入", lambda: self._act("load")),
                           ("收藏/取消", lambda: self._act("star")),
                           ("删除", lambda: self._act("delete")),
                           ("清空全部", self._clear)]:
            b = QPushButton(text)
            b.setObjectName("ghost")
            b.clicked.connect(slot)
            bar.addWidget(b)
        bar.addStretch(1)
        close = QPushButton("关闭")
        close.setObjectName("primary")
        close.clicked.connect(self.reject)
        bar.addWidget(close)
        lay.addLayout(bar)
        self._refresh()

    def _refresh(self):
        self.list.clear()
        for r in self.records:
            src = (r.get("source_text", "") or "").replace("\n", " ")
            preview = (src[:40] + "…") if len(src) > 40 else (src or "[图片]")
            last = ""
            for t in reversed(r.get("turns", [])):
                if t.get("role") == "assistant":
                    last = (t.get("text", "") or "").replace("\n", " ")
                    break
            kind = TranslatorApp._kind_of(r)
            if kind == "translate":
                tag = "翻译  %s → %s" % (r.get("source", "?"), r.get("target", "?"))
            elif kind == "ocr":
                tag = "OCR"
            else:
                tag = "通用 · %s" % (r.get("role_name") or "AI")
            label = "%s  [%s]  %s\n原文：%s\n结果：%s" % (
                "★" if r.get("starred") else "☆", tag, r.get("ts", ""),
                preview, (last[:44] + "…") if len(last) > 44 else last)
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, r.get("id"))
            self.list.addItem(item)

    def _current(self):
        item = self.list.currentItem()
        if not item:
            return None
        return next((r for r in self.records
                     if r.get("id") == item.data(Qt.UserRole)), None)

    def _act(self, action):
        r = self._current()
        if not r:
            return
        if action == "star":
            self.records = hist.toggle_star(r["id"])
            self.result_action = None
            self._refresh()
            return
        if action == "load":
            self.result_action = ("load", r)
        else:
            self.result_action = (action, r.get("id"))
        self.accept()

    def _clear(self):
        if QMessageBox.question(self, "确认", "清空全部历史记录？此操作不可撤销。") == QMessageBox.Yes:
            self.result_action = ("clear", None)
            self.accept()


class HelpDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("帮助 · Ollama 快捷助手")
        self.setMinimumSize(540, 500)
        lay = QVBoxLayout(self)
        text = QTextEdit()
        text.setReadOnly(True)
        text.setHtml("""
        <div style="color:#e6ebf5;font-size:12px;line-height:1.8;">
        <h2 style="color:#8aa4ff;font-size:15px;">Ollama 快捷助手</h2>
        <p>本地大模型驱动的悬浮快捷工具：<b>翻译</b>、<b>OCR</b>、<b>通用对话（角色可自定义）</b>。数据只在本机处理，不上传云端。</p>
        <h3 style="color:#7fd1a6;font-size:13px;">三个功能分区</h3>
        <p>• <b>翻译</b>：专用快捷视图。自动识别源语言/目标语言，支持选中文字、剪贴板文字与图片翻译，可多轮追问。<br>
        • <b>OCR</b>：图片 / 截图 → 原文文字。点击投放区选择图片、粘贴截图（Ctrl+V）或拖入图片，点击「识 别」。<br>
        • <b>通用</b>：标准 AI 对话。顶部选择角色（预置：通用助手 / 润色 / 纠错 / 总结 / 解释），「管理角色」可新增角色并自定义提示词。</p>
        <h3 style="color:#7fd1a6;font-size:13px;">快捷键与收起</h3>
        <p>• 全局快捷键默认 <b>Ctrl+鼠标中键</b>。<br>
        • 「设置 → 启用便捷翻译」开启时：按快捷键自动切到翻译，抓取当前选中文字或剪贴板内容并翻译。<br>
        • 关闭便捷翻译后：快捷键只唤出窗口，由你选择功能后手动操作。<br>
        • 点标题栏「—」或按 Esc：收起为主窗口旁的<b>悬浮球</b>；点击悬浮球恢复，悬浮球可拖动、右键退出。<br>
        • 「✕」隐藏到系统托盘；托盘菜单可重新显示。<br>
        • <b>Ctrl+Enter</b>：翻译 / 发送　• <b>Enter</b>：发送消息或追问（Shift+Enter 换行）<br>
        • 底部追问栏可点「＋ 自定义」添加常用选项：按钮显示标题，实际发送可编辑的提示词（支持 {原文} {译文} 占位符），可指定用于翻译区 / OCR 区 / 两者。<br>
        • <b>Ctrl+滚轮</b>：调整字号</p>
        <h3 style="color:#7fd1a6;font-size:13px;">Ollama 管理</h3>
        <p>程序启动时静默检查，就绪即直接用；异常时弹出「Ollama 管理中心」。托盘菜单「Ollama 管理」可随时打开，状态每 8 秒自动刷新：① 服务状态（地址 / 连接 / 服务与程序版本 / 延迟 / 本机远程 / 启动停止）；② <b>运行中模型</b>（已加载进显存、占用与过期时间，可一键卸载）；③ <b>已安装模型</b>（参数量 / 量化 / 大小 / 上下文 / 能力 / 修改时间，可加载或删除）；④ 下载推荐模型（<b>translategemma:4b</b> 文本、<b>qwen3.5:4b / 2b</b> 支持图片）。</p>
        <h3 style="color:#7fd1a6;font-size:13px;">思考模型（qwen3 等）</h3>
        <p>qwen3.5 这类「思考模型」默认会先输出大量思考再给答案，小模型（如 <b>qwen3.5:0.8b</b>）可能思考上万字、要 60 秒以上，看起来像卡住。设置 → 对话与提示词 →「<b>关闭模型思考链</b>」默认已开启，会以 <b>think=false</b> 请求，此时 0.8b 约 0.3 秒即返回译文；对普通模型无影响。想看思考过程可关掉该开关，思考内容会显示在回复上方的灰框中。</p>
        <h3 style="color:#7fd1a6;font-size:13px;">复制与历史</h3>
        <p>每条 AI 回复右上角有「⧉ 复制」可一键复制。翻译 / OCR 结果可点「☆ 收藏」；所有会话自动存入历史记录，可从标题栏「◷」查看、载入、收藏、删除。</p>
        <h3 style="color:#7fd1a6;font-size:13px;">对外接口</h3>
        <p>设置中可开启 HTTP 接口：<b>POST /translate</b>、<b>GET /health</b>、<b>GET /models</b>，默认仅本机可访问。</p>
        </div>""")
        lay.addWidget(text)
        btn = QPushButton("知道了")
        btn.setObjectName("primary")
        btn.clicked.connect(self.accept)
        lay.addWidget(btn)


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    sys.excepthook = lambda t, v, tb: log_error(
        "UNCAUGHT: %s\n%s" % (v, "".join(traceback.format_tb(tb))))
    cfg = load_config()
    win = TranslatorApp(cfg)
    geo = cfg.get("geometry")
    if geo and len(geo) == 4:
        try:
            win.setGeometry(int(geo[0]), int(geo[1]), int(geo[2]), int(geo[3]))
        except Exception:
            pass
    else:
        scr = QApplication.primaryScreen().availableGeometry()
        win.move(max(0, scr.width() - 540), 80)
    app.aboutToQuit.connect(win.persist_safe)
    win.show()
    # 程序启动时（而不是快捷键唤醒时）检查 Ollama 环境，缺失时弹出引导
    QTimer.singleShot(500, win.startup_check)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
