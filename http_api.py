# -*- coding: utf-8 -*-
"""可选的对外 HTTP 翻译接口。

POST /translate   JSON: {text, source, target, model?}  ->  {ok, text, source, target, model}
GET  /health      健康检查
GET  /models      已安装模型列表

默认仅绑定 127.0.0.1；如需对外，把配置 http_bind 改为 0.0.0.0 并放行防火墙。
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from langutil import resolve


class TranslateHTTPServer:
    def __init__(self, get_client, get_default_model, log=print, get_think=None):
        self._get_client = get_client
        self._get_default_model = get_default_model
        self._log = log
        self._get_think = get_think  # 回调：返回 think 值(False=关闭思考, None=不指定)
        self._httpd = None
        self._thread = None

    def start(self, host, port):
        if self._httpd is not None:
            return True
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass  # 静默访问日志

            def _cors(self):
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

            def _send(self, code, obj):
                body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self._cors()
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self.send_response(204)
                self._cors()
                self.end_headers()

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/health":
                    self._send(200, {"ok": True, "service": "ollama-translator"})
                elif path == "/models":
                    try:
                        self._send(200, {"ok": True,
                                         "models": outer._get_client().list_models()})
                    except Exception as e:
                        self._send(502, {"ok": False, "error": str(e)})
                else:
                    self._send(404, {"ok": False, "error": "not found"})

            def do_POST(self):
                path = self.path.split("?")[0]
                if path != "/translate":
                    self._send(404, {"ok": False, "error": "not found"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    data = json.loads(self.rfile.read(length).decode("utf-8"))
                    text = (data.get("text") or "").strip()
                    if not text:
                        self._send(400, {"ok": False, "error": "text is required"})
                        return
                    source = data.get("source", "auto")
                    target = data.get("target", "auto")
                    src, tgt = resolve(source, target, text)
                    model = data.get("model") or outer._get_default_model()
                    think = outer._get_think() if outer._get_think else None
                    result = outer._get_client().translate(model, text,
                                                           target=tgt, source=src,
                                                           think=think)
                    self._send(200, {"ok": True, "text": result, "source": src,
                                     "target": tgt, "model": model})
                except Exception as e:
                    self._send(500, {"ok": False, "error": str(e)})

        try:
            self._httpd = ThreadingHTTPServer((host, port), Handler)
        except Exception as e:
            self._log("HTTP 接口启动失败: %s" % e)
            return False
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        self._log("HTTP 翻译接口已启动: http://%s:%d/translate" % (host, port))
        return True

    def stop(self):
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
            self._thread = None
