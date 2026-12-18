# -*- coding: utf-8 -*-
"""配置管理：读写脚本同目录下的 config.json。"""
import copy
import json
import os
import sys
import uuid

from modes import DEFAULT_ROLES

# PyInstaller onefile 下 __file__ 指向临时解压目录；配置必须落在 exe 旁才能持久化
APP_DIR = (os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False)
           else os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")

DEFAULT_CONFIG = {
    "ollama_url": "http://127.0.0.1:11434",  # Ollama 服务地址
    "model": "",                              # 空字符串 = 使用第一个已安装模型
    "vision_model": "",                       # 图片处理专用视觉模型（空=用当前模型）
    "source_lang": "auto",                    # 翻译源语言：auto=自动识别
    "target_lang": "auto",                    # 翻译目标语言：auto=中文->英文，其它->中文
    "source_mode": "auto",                    # 取词来源：auto/selection/clipboard/manual
    "hotkey": "ctrl+middle",                  # 主快捷键（默认 Ctrl+鼠标中键）
    "quick_translate": True,                  # 便捷翻译：按快捷键自动抓取选中文字/剪贴板并翻译；False=只唤出窗口
    "always_on_top": True,                    # 窗口默认悬浮置顶
    "opacity": 96,                            # 窗口不透明度(40-100)
    "font_size": 14,                          # 输出字号
    "http_enabled": False,                    # 是否开启对外 HTTP 翻译接口
    "http_port": 8765,                        # HTTP 接口端口
    "http_bind": "127.0.0.1",                 # 默认仅本机；改为 0.0.0.0 对外
    "geometry": None,                         # 主窗口位置尺寸，由 GUI 保存
    "ball_pos": None,                         # 悬浮球位置，由 GUI 保存
    # ---- 对话 / 基础 ----
    "translate_temperature": 0.2,             # 翻译温度（低=稳定）
    "chat_temperature": 0.4,                  # 追问 / 对话温度
    "disable_thinking": True,                 # 关闭思考模型(qwen3 等)的思考链，大幅提速；关掉后翻译/OCR默认秒回
    "context_rounds": 6,                      # 多轮对话保留的历史轮数（0=不限）
    "custom_instruction": "",                 # 追加到系统提示词的自定义要求
    "history_enabled": True,                  # 是否保存历史记录
    "max_history": 100,                       # 历史记录上限
    # ---- 通用对话角色 ----
    "active_role": "assistant",               # 当前选中的角色 id
    "roles": copy.deepcopy(DEFAULT_ROLES),    # [{id, name, prompt, builtin}]
    # ---- 自定义常用追问（快捷 chips）----
    # [{id, name, prompt, tab}]  tab: translate/ocr/both
    "custom_chips": [],
}


DEFAULT_CUSTOM_CHIPS = [
    {"id": "vocab", "name": "核心词汇对照",
     "prompt": "请提取原文中的关键词汇及对应的译文词汇，形成两列表格（原文词汇 | 译文词汇），方便学习记忆，只输出表格。",
     "tab": "translate"},
    {"id": "bilingual", "name": "双语逐句对照",
     "prompt": "请把原文和译文按句子逐句对齐，形成表格（原句 | 译句），保留原有语序，只输出表格。",
     "tab": "translate"},
    {"id": "study", "name": "学习模式",
     "prompt": "请逐句讲解这段文字：先给出原句，再给出译文，然后简要说明其中值得学习的词汇和语法点。",
     "tab": "translate"},
]


def _normalize_chips(raw):
    out = []
    if isinstance(raw, list):
        for c in raw:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            prompt = str(c.get("prompt") or "").strip()
            if not name or not prompt:
                continue
            cid = str(c.get("id") or "").strip() or ("c" + uuid.uuid4().hex[:8])
            if any(x["id"] == cid for x in out):
                cid = "c" + uuid.uuid4().hex[:8]
            tab = str(c.get("tab") or "both").strip()
            if tab not in ("translate", "ocr", "both"):
                tab = "both"
            out.append({"id": cid, "name": name, "prompt": prompt, "tab": tab})
    return out


def _normalize_roles(raw):
    out = []
    if isinstance(raw, list):
        for r in raw:
            if not isinstance(r, dict):
                continue
            name = str(r.get("name") or "").strip()
            if not name:
                continue
            rid = str(r.get("id") or "").strip() or ("r" + uuid.uuid4().hex[:8])
            if any(x["id"] == rid for x in out):
                rid = "r" + uuid.uuid4().hex[:8]
            out.append({
                "id": rid,
                "name": name,
                "prompt": str(r.get("prompt") or "").strip(),
                "builtin": bool(r.get("builtin", False)),
            })
    return out


def load_config():
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                user = json.load(f)
            if isinstance(user, dict):
                for k, v in user.items():
                    if k in DEFAULT_CONFIG and k not in ("roles", "custom_chips"):
                        cfg[k] = v
                if "roles" in user:
                    rs = _normalize_roles(user["roles"])
                    if rs:
                        cfg["roles"] = rs
                if "custom_chips" in user:
                    cfg["custom_chips"] = _normalize_chips(user["custom_chips"])
                else:
                    cfg["custom_chips"] = copy.deepcopy(DEFAULT_CUSTOM_CHIPS)
        except Exception:
            pass
    if not cfg.get("roles"):
        cfg["roles"] = copy.deepcopy(DEFAULT_ROLES)
    ids = [r["id"] for r in cfg["roles"]]
    if cfg.get("active_role") not in ids:
        cfg["active_role"] = ids[0]
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False
