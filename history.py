# -*- coding: utf-8 -*-
"""会话历史：本地 JSON 持久化（原文 + 结果 + 多轮对话 + 收藏）。

kind: translate / ocr / general
"""
import json
import os
import sys
import time
import uuid

# PyInstaller onefile 下 __file__ 指向临时解压目录；历史必须落在 exe 旁才能持久化
APP_DIR = (os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False)
           else os.path.dirname(os.path.abspath(__file__)))
HISTORY_PATH = os.path.join(APP_DIR, "history.json")


def _read():
    if not os.path.exists(HISTORY_PATH):
        return []
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _write(items):
    try:
        with open(HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def load_history():
    return _read()


def save_history(items):
    return _write(items)


def new_record(source_text="", source="auto", target="auto", model="", has_image=False,
               kind="translate", role_id="", role_name=""):
    kind = kind or "translate"
    return {
        "id": uuid.uuid4().hex[:12],
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source_text": source_text,
        "source": source,
        "target": target,
        "model": model,
        "has_image": bool(has_image),
        "kind": kind,
        "mode": kind,             # 兼容旧字段
        "role_id": role_id or "",
        "role_name": role_name or "",
        "turns": [],              # [{role: user/assistant, label, text}]
        "messages": [],           # 翻译/OCR：发给 ollama 的上下文
        "chat_history": [],       # 通用对话：不含 system 的上下文 [{role, content}]
        "starred": False,
    }


def upsert(record, max_items=100):
    """新增或更新一条记录（按 id），返回最新列表。"""
    items = _read()
    replaced = False
    for i, it in enumerate(items):
        if it.get("id") == record.get("id"):
            items[i] = record
            replaced = True
            break
    if not replaced:
        items.insert(0, record)
    items = sorted(items, key=lambda x: (1 if x.get("starred") else 0,
                                         x.get("ts", "")), reverse=True)
    items = items[:max_items]
    _write(items)
    return items


def delete_record(record_id):
    items = [it for it in _read() if it.get("id") != record_id]
    _write(items)
    return items


def toggle_star(record_id):
    items = _read()
    for it in items:
        if it.get("id") == record_id:
            it["starred"] = not it.get("starred", False)
            break
    items = sorted(items, key=lambda x: (1 if x.get("starred") else 0,
                                         x.get("ts", "")), reverse=True)
    _write(items)
    return items


def clear_all():
    _write([])
