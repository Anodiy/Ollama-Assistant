# -*- coding: utf-8 -*-
"""Ollama HTTP 客户端：模型列表 + 流式对话（支持文本/图片/多轮上下文）。"""
import base64
import json

import requests

from langutil import prompt_name


class OllamaClient:
    def __init__(self, host="http://127.0.0.1:11434", timeout=180):
        self.host = host.rstrip("/")
        self.timeout = timeout

    def list_models(self):
        """返回已安装模型名列表。失败时抛出异常，由调用方处理。"""
        r = requests.get(self.host + "/api/tags", timeout=6)
        r.raise_for_status()
        data = r.json()
        return [m.get("name", "") for m in data.get("models", []) if m.get("name")]

    def test_connection(self):
        self.list_models()
        return True

    @staticmethod
    def translation_system(target, source, is_auto_source, extra=None, has_image=False):
        """翻译系统提示词。extra 为用户自定义系统指令（追加）。
        has_image=True 时使用图片 OCR+翻译专用提示词。"""
        tgt_name = prompt_name(target)
        if is_auto_source:
            src_line = "图中/原文的语言请自动识别（不要输出识别结果）。"
        else:
            src_line = "源语言：%s。" % prompt_name(source)
        if has_image:
            # 图片场景：强调先忠实 OCR，再翻译，禁止臆造内容
            base = (
                "你是一个专业的「图片文字识别 + 翻译」引擎。用户会提供一张图片。\n"
                "工作流程：\n"
                "第一步：逐字、忠实地识别图片中出现的所有文字，保持原有行序与结构；\n"
                "第二步：把识别出的文字完整翻译成%s。\n"
                "严格规则：\n"
                "1. 只输出译文正文，不要输出识别过程、说明、注释、引号或源语言复述。\n"
                "2. 必须基于图片里真实存在的文字翻译，绝对不要编造、猜测或补充图中没有的内容。\n"
                "3. 若图片中确实没有任何文字，只输出：图片中未检测到文字。\n"
                "4. 保留原文的段落、换行、列表与标点风格。\n"
                "5. %s\n"
                "6. 译文要自然地道，符合目标语言表达习惯。"
            ) % (tgt_name, src_line)
        else:
            base = (
                "你是一个专业翻译引擎。把用户提供的「原文」完整翻译成%s。\n"
                "严格规则：\n"
                "1. 只输出译文正文，不要输出任何说明、注释、引号、前缀或源语言复述。\n"
                "2. 保留原文的段落、换行、列表与标点风格。\n"
                "3. %s\n"
                "4. 译文要自然地道，符合目标语言表达习惯。"
            ) % (tgt_name, src_line)
        if extra and extra.strip():
            base += "\n补充要求：%s" % extra.strip()
        return base

    def chat_stream(self, model, messages, image_bytes=None, image_mime="image/png",
                    temperature=0.2, keep_alive=None, think=None, on_thinking=None):
        """生成器：传入完整 messages 列表（含 system/user/assistant 历史），逐段 yield 回复文本。

        messages 形如 [{"role":"system","content":...},{"role":"user","content":...}, ...]
        图片会附加到最后一条 user 消息的 images 字段（Ollama 要求纯 base64，无 data: 前缀）。
        think=False 关闭思考模型的思考链；on_thinking 回调收到流式思考文本（若有）。
        """
        msgs = []
        for i, m in enumerate(messages):
            item = {"role": m.get("role", "user"), "content": m.get("content", "")}
            msgs.append(item)
        if image_bytes:
            b64 = base64.b64encode(image_bytes).decode("ascii")
            # 挂到最后一条 user 消息
            for m in reversed(msgs):
                if m["role"] == "user":
                    m["images"] = [b64]
                    break
        payload = {
            "model": model,
            "messages": msgs,
            "stream": True,
            "options": {"temperature": temperature, "top_p": 0.9},
        }
        if keep_alive is not None:
            payload["keep_alive"] = keep_alive
        if think is not None:
            # qwen3 等 thinking 模型：think=False 可关闭思考链，大幅提速
            payload["think"] = think
        with requests.post(self.host + "/api/chat", json=payload,
                           stream=True, timeout=self.timeout) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines(decode_unicode=True):
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if obj.get("error"):
                    raise RuntimeError(str(obj["error"]))
                msg = obj.get("message") or {}
                # 思考模型(qwen3/deepseek-r1 等)的思考文本在 thinking 字段，
                # 不显示出来用户会误以为"卡住/没响应"。有回调就转发，否则忽略。
                thinking = msg.get("thinking", "")
                if thinking and on_thinking:
                    try:
                        on_thinking(thinking)
                    except Exception:
                        pass
                chunk = msg.get("content", "")
                if chunk:
                    yield chunk
                if obj.get("done"):
                    break

    # ---- 便捷封装：单轮翻译（供 HTTP 接口 / 外部调用）----
    def translate_stream(self, model, text, image_bytes=None, target="zh", source="auto",
                         image_mime="image/png", extra=None, temperature=0.2, think=None):
        is_auto = source == "auto"
        system = self.translation_system(target, source, is_auto, extra,
                                         has_image=bool(image_bytes))
        user_content = text if text else "请识别并翻译这张图片中的所有文字。"
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ]
        yield from self.chat_stream(model, messages, image_bytes, image_mime,
                                    temperature=temperature, think=think)

    def translate(self, model, text, image_bytes=None, target="zh", source="auto",
                  image_mime="image/png", extra=None, temperature=0.2, think=None):
        """一次性返回完整译文。"""
        parts = []
        for chunk in self.translate_stream(model, text, image_bytes, target, source,
                                           image_mime=image_mime, extra=extra,
                                           temperature=temperature, think=think):
            parts.append(chunk)
        return "".join(parts).strip()
