# -*- coding: utf-8 -*-
"""Ollama 本机环境探测与管理操作。

供「Ollama 管理中心」使用：
- 探测安装状态 / 服务版本 / 连接延迟 / 已安装模型完整元数据 / 运行中模型；
- 启动 / 重启本机 Ollama 服务；
- 下载 / 预加载 / 卸载 / 删除模型；
- 提供各功能推荐模型与官网下载地址。
本模块不依赖 Qt，方便单独测试。
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlparse

import requests

DEFAULT_URL = "http://127.0.0.1:11434"
DOWNLOAD_URL = "https://ollama.com/download"

# 各功能模块推荐模型（2026-12 可用的 Ollama 官方库模型）
RECOMMENDED_MODELS = [
    {
        "model": "translategemma:4b",
        "size": "约 3.3 GB",
        "tag": "翻译 · 纠错 · 润色 · 总结",
        "desc": "翻译专用模型，文本类任务（翻译 / 纠错 / 润色 / 总结 / 解释）都可胜任，中文效果好。",
        "vision": False,
    },
    {
        "model": "qwen3.5:4b",
        "size": "约 3.4 GB",
        "tag": "OCR · 图片翻译 · 通用对话",
        "desc": "支持文本 + 图片输入（256K 上下文），可用于图片 OCR、图片翻译，也能做通用对话与润色。",
        "vision": True,
    },
    {
        "model": "qwen3.5:2b",
        "size": "约 1.9 GB",
        "tag": "低配 · 轻量通用",
        "desc": "体积更小、响应更快，同样支持图片输入，适合显存 / 内存有限的电脑。",
        "vision": True,
    },
]

MANUAL_COMMANDS = (
    "ollama serve\n"
    "ollama pull translategemma:4b\n"
    "ollama pull qwen3.5:4b\n"
    "ollama run qwen3.5:4b"
)


def normalize_url(url):
    s = (url or "").strip() or DEFAULT_URL
    if "://" not in s:
        s = "http://" + s
    return s.rstrip("/")


def is_local_url(url):
    try:
        host = (urlparse(normalize_url(url)).hostname or "").lower()
    except Exception:
        return False
    return host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")


def _candidate_paths():
    out = []
    w = shutil.which("ollama")
    if w:
        out.append(w)
    if sys.platform == "win32":
        roots = [os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles"),
                 os.environ.get("ProgramFiles(x86)")]
        for r in roots:
            if not r:
                continue
            out.append(os.path.join(r, "Programs", "Ollama", "ollama.exe"))
            out.append(os.path.join(r, "Ollama", "ollama.exe"))
    elif sys.platform == "darwin":
        out += ["/usr/local/bin/ollama", "/opt/homebrew/bin/ollama",
                "/Applications/Ollama.app/Contents/Resources/ollama"]
    else:
        out += ["/usr/local/bin/ollama", "/usr/bin/ollama", "/snap/bin/ollama"]
    return out


def find_ollama():
    """返回本机 ollama 可执行文件路径；未安装返回空字符串。"""
    seen = set()
    for p in _candidate_paths():
        if not p:
            continue
        p = os.path.normpath(p)
        if p in seen:
            continue
        seen.add(p)
        if os.path.isfile(p):
            return p
    return ""


def find_app(exe):
    """Windows 下 Ollama 托盘程序 ollama app.exe（与 ollama.exe 同目录）。"""
    if not exe or sys.platform != "win32":
        return ""
    p = os.path.join(os.path.dirname(exe), "ollama app.exe")
    return p if os.path.isfile(p) else ""


def ollama_version(exe):
    if not exe:
        return ""
    try:
        kw = {}
        if sys.platform == "win32":
            kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run([exe, "--version"], capture_output=True, timeout=5, **kw)
        txt = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
        m = re.search(r"(\d+\.\d+\.\d+)", txt)
        return m.group(1) if m else txt.strip()[:40]
    except Exception:
        return ""


def check_server(url=DEFAULT_URL, timeout=2.5):
    """检查 Ollama 服务是否可达，返回 (ok, [模型名], 错误信息)。
    保留此签名供旧调用方兼容；新代码请用 probe()。"""
    try:
        r = requests.get(normalize_url(url) + "/api/tags", timeout=timeout)
        r.raise_for_status()
        data = r.json()
        names = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
        return True, names, ""
    except requests.exceptions.ConnectionError:
        return False, [], "无法连接（服务可能未启动）"
    except requests.exceptions.Timeout:
        return False, [], "连接超时"
    except Exception as e:
        return False, [], str(e)[:140]


def server_version(url=DEFAULT_URL, timeout=2.5):
    """GET /api/version，返回服务端版本字符串（区别于 exe 文件版本）。"""
    try:
        r = requests.get(normalize_url(url) + "/api/version", timeout=timeout)
        r.raise_for_status()
        return str(r.json().get("version") or "")
    except Exception:
        return ""


def _fmt_size(num):
    """字节数转可读文本。"""
    try:
        n = float(num)
    except Exception:
        return ""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return "%.1f %s" % (n, unit) if unit != "B" else "%d B" % int(n)
        n /= 1024.0
    return ""


def _fmt_dt(s):
    """ISO 时间转简短文本。"""
    if not s:
        return ""
    return str(s).replace("T", " ")[:19].split("+")[0]


def list_models_full(url=DEFAULT_URL, timeout=3.0):
    """GET /api/tags，返回每个模型的完整元数据 dict 列表。

    字段：name, size, size_text, modified_at, modified_text, digest,
    family, parameter_size, quantization, context_length, capabilities(list)。
    失败时抛出异常，由调用方处理。
    """
    r = requests.get(normalize_url(url) + "/api/tags", timeout=timeout)
    r.raise_for_status()
    data = r.json()
    out = []
    for m in data.get("models", []) or []:
        name = m.get("name") or m.get("model") or ""
        if not name:
            continue
        details = m.get("details") or {}
        out.append({
            "name": name,
            "size": m.get("size") or 0,
            "size_text": _fmt_size(m.get("size") or 0),
            "modified_at": m.get("modified_at") or "",
            "modified_text": _fmt_dt(m.get("modified_at")),
            "digest": m.get("digest") or "",
            "family": details.get("family") or "",
            "parameter_size": details.get("parameter_size") or "",
            "quantization": details.get("quantization_level") or "",
            "context_length": details.get("context_length") or 0,
            "capabilities": list(m.get("capabilities") or []),
        })
    return out


def running_models(url=DEFAULT_URL, timeout=3.0):
    """GET /api/ps，返回当前已加载进显存的模型列表。

    字段：name, size_text, vram_text, expires_at, expires_text。
    失败返回空列表（不抛异常，避免非本机/旧版本服务导致整体探测失败）。
    """
    try:
        r = requests.get(normalize_url(url) + "/api/ps", timeout=timeout)
        r.raise_for_status()
        data = r.json()
    except Exception:
        return []
    out = []
    for m in data.get("models", []) or []:
        name = m.get("name") or m.get("model") or ""
        if not name:
            continue
        size = m.get("size") or m.get("size_vram") or 0
        vram = m.get("vram") or m.get("size_vram") or 0
        out.append({
            "name": name,
            "size_text": _fmt_size(size),
            "vram_text": _fmt_size(vram) if vram else "",
            "expires_at": m.get("expires_at") or "",
            "expires_text": _fmt_dt(m.get("expires_at")),
        })
    return out


def unload_model(url, model, timeout=30):
    """POST /api/generate {keep_alive:0} 把模型从显存卸载。"""
    r = requests.post(normalize_url(url) + "/api/generate",
                      json={"model": model, "prompt": "", "stream": False,
                            "keep_alive": 0}, timeout=timeout)
    if r.status_code >= 400:
        try:
            msg = r.json().get("error") or r.text
        except Exception:
            msg = r.text
        raise RuntimeError(str(msg)[:200])
    return True


def delete_model(url, model, timeout=60):
    """DELETE /api/delete 删除本地模型。"""
    r = requests.request("DELETE", normalize_url(url) + "/api/delete",
                         json={"name": model}, timeout=timeout)
    if r.status_code >= 400:
        try:
            msg = r.json().get("error") or r.text
        except Exception:
            msg = r.text
        raise RuntimeError(str(msg)[:200])
    return True


def probe(url=DEFAULT_URL, timeout=3.0):
    """完整探测：安装状态 + 服务状态 + 模型元数据 + 运行中模型 + 延迟。

    兼容字段：url/local/exe/app/version/reachable/models/error 均保留。
    新增字段：server_version, latency_ms, models_full, running。
    """
    url = normalize_url(url)
    exe = find_ollama()
    app = find_app(exe)
    version = ollama_version(exe) if exe else ""
    t0 = time.time()
    reachable, names, err = check_server(url, timeout=timeout)
    latency = int((time.time() - t0) * 1000)
    sv, models_full, running = "", [], []
    if reachable:
        sv = server_version(url, timeout=timeout)
        try:
            models_full = list_models_full(url, timeout=timeout)
        except Exception:
            models_full = []
        running = running_models(url, timeout=timeout)
    return {
        "url": url,
        "local": is_local_url(url),
        "exe": exe,
        "app": app,
        "version": version,
        "server_version": sv,
        "reachable": reachable,
        "latency_ms": latency if reachable else 0,
        "models": names,
        "models_full": models_full,
        "running": running,
        "error": err,
    }


def _spawn(cmd, host_env=""):
    env = os.environ.copy()
    if host_env:
        env["OLLAMA_HOST"] = host_env
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, close_fds=True, env=env)
    if sys.platform == "win32":
        kw["creationflags"] = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
                               | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        try:
            kw["cwd"] = os.path.dirname(cmd[0]) or None
        except Exception:
            pass
    return subprocess.Popen(cmd, **kw)


def start_ollama(exe, app, url, log=None, wait=20, cancelled=None):
    """启动本机 Ollama 服务并等待其可用。返回 (ok, message)。"""
    say = log or (lambda _s: None)
    url = normalize_url(url)
    if not is_local_url(url):
        return False, "当前配置的是其它地址，请确认该服务已启动，或改为本机地址"
    if not exe or not os.path.isfile(exe):
        return False, "未检测到 Ollama，请先安装"
    ok, _, _ = check_server(url, timeout=1.0)
    if ok:
        return True, "Ollama 已在运行"
    netloc = urlparse(url).netloc or "127.0.0.1:11434"
    attempts = []
    if sys.platform == "win32" and app and os.path.isfile(app):
        attempts.append(([app], "正在打开 Ollama 应用…"))
    attempts.append(([exe, "serve"], "正在启动 ollama serve…"))
    per_wait = wait if len(attempts) == 1 else max(5, wait // len(attempts))
    for cmd, desc in attempts:
        if cancelled and cancelled():
            return False, "已取消"
        say(desc)
        try:
            proc = _spawn(cmd, netloc)
        except Exception as e:
            say("启动失败：%s" % e)
            continue
        deadline = time.time() + per_wait
        while time.time() < deadline:
            if cancelled and cancelled():
                return False, "已取消"
            ok, _, _ = check_server(url, timeout=1.0)
            if ok:
                return True, "Ollama 已启动"
            if cmd[0] == exe and proc.poll() is not None:
                say("ollama serve 已退出（代码 %s）" % proc.returncode)
                break
            time.sleep(0.5)
    return False, "启动超时：请手动运行 ollama serve，或检查端口是否被占用"


def pull_stream(url, model, timeout=900):
    """通过 /api/pull 流式下载模型，逐条 yield 返回 JSON 对象。"""
    with requests.post(normalize_url(url) + "/api/pull",
                       json={"name": model, "stream": True},
                       stream=True, timeout=(8, timeout)) as resp:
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
            yield obj
            if obj.get("status") == "success":
                break


def warm_model(url, model, timeout=120, keep_alive="10m"):
    """把模型加载进内存（空 prompt 触发加载并保活）。"""
    r = requests.post(normalize_url(url) + "/api/generate",
                      json={"model": model, "prompt": "", "stream": False,
                            "keep_alive": keep_alive},
                      timeout=timeout)
    if r.status_code >= 400:
        try:
            msg = r.json().get("error") or r.text
        except Exception:
            msg = r.text
        raise RuntimeError(str(msg)[:200])
    return True
