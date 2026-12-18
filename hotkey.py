# -*- coding: utf-8 -*-
"""全局快捷键监听（pynput）。

支持两类热键：
  1) 键盘组合：ctrl+shift+t / alt+space / ctrl+alt+f ...
  2) 鼠标组合：ctrl+middle / ctrl+right / alt+middle ...

关键坑：Windows 下按住 Ctrl 时，pynput 把字母键的 char 报成控制字符
（ctrl+b -> '\\x02'、ctrl+t -> '\\x14'），必须改用虚拟键码(vk)还原成字母，
否则所有带 Ctrl 的热键永远不会触发。
"""
import ctypes

from pynput import keyboard, mouse

_MOD_KEYS = {
    keyboard.Key.ctrl: "ctrl", keyboard.Key.ctrl_l: "ctrl", keyboard.Key.ctrl_r: "ctrl",
    keyboard.Key.shift: "shift", keyboard.Key.shift_l: "shift", keyboard.Key.shift_r: "shift",
    keyboard.Key.alt: "alt", keyboard.Key.alt_l: "alt", keyboard.Key.alt_gr: "alt",
    keyboard.Key.cmd: "win", keyboard.Key.cmd_l: "win", keyboard.Key.cmd_r: "win",
}
_NAMED = {
    keyboard.Key.space: "space", keyboard.Key.enter: "enter", keyboard.Key.tab: "tab",
    keyboard.Key.backspace: "backspace", keyboard.Key.delete: "delete",
    keyboard.Key.esc: "esc", keyboard.Key.home: "home", keyboard.Key.end: "end",
    keyboard.Key.page_up: "pageup", keyboard.Key.page_down: "pagedown",
    keyboard.Key.up: "up", keyboard.Key.down: "down",
    keyboard.Key.left: "left", keyboard.Key.right: "right",
    keyboard.Key.insert: "insert", keyboard.Key.pause: "pause",
}
for _i in range(1, 13):
    _NAMED[getattr(keyboard.Key, "f%d" % _i)] = "f%d" % _i

_MOUSE_BTN = {
    mouse.Button.left: "left", mouse.Button.right: "right", mouse.Button.middle: "middle",
}
MOUSE_BUTTONS = set(_MOUSE_BTN.values())
MOD_NAMES = {"ctrl", "shift", "alt", "win"}


def _norm_key(key):
    """把 pynput 的按键对象归一化成小写键名。"""
    try:
        if key in _MOD_KEYS:
            return _MOD_KEYS[key]
        if key in _NAMED:
            return _NAMED[key]
    except Exception:
        pass
    # Ctrl 按住时字母 char 变成控制字符(ord<32)，用虚拟键码还原
    vk = getattr(key, "vk", None)
    if vk is not None:
        if 0x41 <= vk <= 0x5A:      # A-Z
            return chr(vk).lower()
        if 0x30 <= vk <= 0x39:      # 0-9
            return chr(vk)
        if 0x70 <= vk <= 0x7B:      # F1-F12
            return "f%d" % (vk - 0x6F)
        if vk == 0x20:
            return "space"
        if vk == 0x0D:
            return "enter"
    ch = getattr(key, "char", None)
    if ch:
        c = ch.lower()
        # 控制字符无法直接匹配，忽略（此时理应已由 vk 处理）
        if ord(c) < 32:
            return ""
        return c
    try:
        return str(key).lower()
    except Exception:
        return ""


def _mods_down():
    """用 Win32 查询当前修饰键状态（比纯记录更可靠，鼠标点击时尤其需要）。"""
    try:
        u = ctypes.windll.user32
        return {
            "ctrl": bool(u.GetKeyState(0x11) & 0x8000),
            "shift": bool(u.GetKeyState(0x10) & 0x8000),
            "alt": bool(u.GetKeyState(0x12) & 0x8000),
            "win": bool(u.GetKeyState(0x5B) & 0x8000) or bool(u.GetKeyState(0x5C) & 0x8000),
        }
    except Exception:
        return set()


def parse_hotkey(combo):
    """解析 'ctrl+shift+t' -> (修饰键集合, 主键字符串)。"""
    parts = [p.strip().lower() for p in (combo or "").split("+") if p.strip()]
    mods, key = set(), None
    for p in parts:
        if p in ("ctrl", "control"):
            mods.add("ctrl")
        elif p in ("alt",):
            mods.add("alt")
        elif p in ("shift",):
            mods.add("shift")
        elif p in ("win", "super", "meta", "cmd"):
            mods.add("win")
        elif p in ("middle", "middleclick", "mclick"):
            key = "middle"
        elif p in ("left", "leftclick"):
            key = "left"
        elif p in ("right", "rightclick"):
            key = "right"
        else:
            key = p
    return mods, key


class HotkeyManager:
    """回调签名: callback()，在监听线程中触发，调用方需自行切回 GUI 线程。"""

    def __init__(self, combo, callback):
        self.combo = combo
        self.callback = callback
        self.mods, self.key = parse_hotkey(combo)
        self.is_mouse = self.key in MOUSE_BUTTONS
        self._pressed = set()
        self._kb_listener = None
        self._mouse_listener = None

    def _fire(self):
        try:
            self.callback()
        except Exception:
            pass

    def _mods_ok(self):
        # 只用 pynput 键盘监听记录到的修饰键，稳定且跨线程可靠
        return self.mods.issubset(self._pressed)

    def _on_press(self, key):
        n = _norm_key(key)
        if not n:
            return
        self._pressed.add(n)
        # 仅在主键（非修饰键）按下的那一刻触发
        if self.key and not self.is_mouse and n == self.key and n not in MOD_NAMES and self._mods_ok():
            self._fire()

    def _on_release(self, key):
        n = _norm_key(key)
        if n:
            self._pressed.discard(n)

    def _on_click(self, x, y, button, pressed):
        if not pressed or not self.is_mouse:
            return
        bn = _MOUSE_BTN.get(button)
        if bn == self.key and self._mods_ok():
            self._fire()

    def start(self):
        if self._kb_listener is not None:
            return
        # 始终启动键盘监听：键盘热键靠它触发，鼠标热键靠它记录 Ctrl/Alt/Shift 状态
        self._kb_listener = keyboard.Listener(on_press=self._on_press,
                                              on_release=self._on_release)
        self._kb_listener.daemon = True
        self._kb_listener.start()
        if self.is_mouse:
            self._mouse_listener = mouse.Listener(on_click=self._on_click)
            self._mouse_listener.daemon = True
            self._mouse_listener.start()

    def stop(self):
        if self._kb_listener is not None:
            self._kb_listener.stop()
            self._kb_listener = None
        if getattr(self, "_mouse_listener", None) is not None:
            self._mouse_listener.stop()
            self._mouse_listener = None
