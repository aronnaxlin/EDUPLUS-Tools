#!/usr/bin/env python3
"""本地 EDUPLUS mock 开发服务器：GET 回放 fixtures，写请求只记录不外发。

用法：python3 -m tools.mock_eduplus（或直接 python3 tools/mock_eduplus.py）
- GET  /api/...  → 回放 tools/fixtures/<路径转下划线>.json（支持 {id} 模板），未命中返回成功壳
- 写请求         → 追加到 tools/requests.jsonl，返回成功壳；绝不访问真实 EDUPLUS
- 路径/参数含 fail401 → 返回 HTTP 401 + 4010000 未登录壳，用于测失效分支
- 路径/参数含 fail500 → 返回 HTTP 500 纯文本，用于测非 JSON 异常分支
fixtures 抓包后请把真实 token 与个人信息脱敏后再入库。
"""
from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"
LOG = ROOT / "requests.jsonl"

SUCCESS = {"code": 2000000, "data": None, "success": True, "message": "OK(mock)", "status": 200}
WRITE_SUCCESS = {"code": 2000000, "data": True, "success": True, "message": "OK(mock)", "status": 200}
EXPIRED = {"code": 4010000, "data": None, "success": False, "message": "not logged in", "status": 401}


def _find_fixture(fixtures_dir: Path, raw_path: str) -> Path | None:
    path_only = raw_path.split("?", 1)[0]
    parts = [segment for segment in path_only.strip("/").split("/") if segment]
    if not parts or any(segment in {".", ".."} for segment in parts):
        return None
    joined = "_".join(parts)
    resolved_dir = fixtures_dir.resolve()

    exact = (fixtures_dir / f"{joined}.json").resolve()
    if exact.parent == resolved_dir and exact.is_file():
        return exact

    placeholder = re.escape("{id}")
    for candidate in sorted(fixtures_dir.glob("*.json")):
        if "{id}" not in candidate.stem:
            continue
        pattern = "^" + re.escape(candidate.stem).replace(placeholder, r"[^_]+") + "$"
        if re.match(pattern, joined):
            resolved = candidate.resolve()
            if resolved.parent == resolved_dir and resolved.is_file():
                return resolved
    return None


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[BaseHTTPRequestHandler],
        *,
        fixtures_dir: Path = FIXTURES,
        log_path: Path = LOG,
    ) -> None:
        self.fixtures_dir = Path(fixtures_dir)
        self.log_path = Path(log_path)
        self.log_lock = threading.Lock()
        super().__init__(server_address, handler_class)


class Handler(BaseHTTPRequestHandler):
    server: Server  # type: ignore[assignment]

    def _reply(self, obj: dict[str, Any], code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _reply_text(self, text: str, code: int) -> None:
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _expired(self) -> bool:
        # 路径或任意参数值里带 fail401 就返回未登录壳，方便测失效分支
        return "fail401" in self.path

    def _server_error(self) -> bool:
        return "fail500" in self.path

    def do_GET(self) -> None:
        if self._expired():
            return self._reply(EXPIRED, code=401)
        if self._server_error():
            return self._reply_text("Internal Server Error (mock)", code=500)
        fixture = _find_fixture(self.server.fixtures_dir, self.path)
        if fixture is not None:
            return self._reply(json.loads(fixture.read_text(encoding="utf-8")))
        return self._reply(SUCCESS)

    def _capture(self) -> None:
        n = int(self.headers.get("Content-Length") or 0)
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "method": self.command,
            "path": self.path,
            "content_type": self.headers.get("Content-Type") or "",
            "body": self.rfile.read(n).decode("utf-8", "replace") if n else "",
        }
        with self.server.log_lock:
            self.server.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.server.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def do_POST(self) -> None:
        self._capture()
        if self._expired():
            return self._reply(EXPIRED, code=401)
        if self._server_error():
            return self._reply_text("Internal Server Error (mock)", code=500)
        return self._reply(WRITE_SUCCESS)

    do_PUT = do_PATCH = do_DELETE = do_POST

    def log_message(self, *args: object) -> None:  # 静默
        pass


def make_server(
    port: int = 8765,
    *,
    fixtures_dir: Path = FIXTURES,
    log_path: Path = LOG,
) -> Server:
    return Server(("127.0.0.1", port), Handler, fixtures_dir=fixtures_dir, log_path=log_path)


if __name__ == "__main__":
    print(f"mock EDUPLUS on http://127.0.0.1:8765  (fixtures: {FIXTURES}, log: {LOG})")
    make_server().serve_forever()
