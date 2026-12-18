# -*- coding: utf-8 -*-
"""语言识别与目标语言决策。纯本地识别，不消耗模型 token。"""
import re

# 支持在界面中选择的语言（auto 表示自动）
LANGUAGES = {
    "auto": "自动识别",
    "zh": "中文",
    "en": "英文",
    "ja": "日文",
    "ko": "韩文",
    "fr": "法文",
    "de": "德文",
    "es": "西班牙文",
    "ru": "俄文",
    "ar": "阿拉伯文",
    "pt": "葡萄牙文",
    "it": "意大利文",
}

# 用于发给模型的提示词名称
_PROMPT_NAME = {
    "zh": "简体中文", "en": "英语", "ja": "日语", "ko": "韩语",
    "fr": "法语", "de": "德语", "es": "西班牙语", "ru": "俄语",
    "ar": "阿拉伯语", "pt": "葡萄牙语", "it": "意大利语",
}

_RANGES = [
    ("zh", r"[\u4e00-\u9fff]"),
    ("ja", r"[\u3040-\u30ff]"),          # 平假名/片假名
    ("ko", r"[\uac00-\ud7af\u1100-\u11ff]"),
    ("ru", r"[\u0400-\u04ff]"),
    ("ar", r"[\u0600-\u06ff]"),
    ("de", r"[äöüßÄÖÜ]"),
    ("fr", r"[àâçéèêëîïôûùüÿœæÀÂÇÉÈÊËÎÏÔÛÙÜŸŒÆ]"),
    ("es", r"[ñáíóúü¿¡ÑÁÍÓÚÜ]"),
    ("pt", r"[ãõçáíóúâêôÁÕÇÃÍÓÚÂÊÔ]"),
    ("it", r"[àèéìòùÀÈÉÌÒÙ]"),
]


def detect_language(text):
    """返回语言代码。日文假名优先于汉字，汉字视为中文。"""
    if not text or not text.strip():
        return "en"
    ja = len(re.findall(_RANGES[1][1], text))
    if ja > 0:
        return "ja"
    ko = len(re.findall(_RANGES[2][1], text))
    if ko > 3:
        return "ko"
    zh = len(re.findall(_RANGES[0][1], text))
    if zh > 0:
        return "zh"
    ru = len(re.findall(_RANGES[3][1], text))
    if ru > 2:
        return "ru"
    ar = len(re.findall(_RANGES[4][1], text))
    if ar > 2:
        return "ar"
    # 拉丁语系：用特征字母粗略区分
    for code in ("de", "fr", "es", "pt", "it"):
        if len(re.findall(dict(_RANGES)[code], text)) > 0:
            return code
    return "en"


def decide_target(source):
    """目标语言为 auto 时的默认策略：中文->英文，其它->中文。"""
    return "en" if source == "zh" else "zh"


def resolve(source_setting, target_setting, text):
    """根据设置与文本，解析出最终的 (源语言, 目标语言)。"""
    src = detect_language(text) if source_setting == "auto" else source_setting
    tgt = decide_target(src) if target_setting == "auto" else target_setting
    # 源语言和目标语言相同则自动切换，避免无意义翻译
    if tgt == src:
        tgt = decide_target(src)
    return src, tgt


def prompt_name(code):
    return _PROMPT_NAME.get(code, code)
