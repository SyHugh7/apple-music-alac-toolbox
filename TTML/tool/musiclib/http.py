"""http.py — 轻量 HTTP（urllib，支持代理/重试/状态码）。"""
from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request

CTX = ssl._create_unverified_context()


class Http:
    def __init__(self, proxy: str = "", timeout: int = 25, retries: int = 3,
                 headers: dict | None = None):
        self.proxy = (proxy or "").strip()
        self.timeout = timeout
        self.retries = retries
        self.headers = dict(headers or {})

    def _opener(self):
        handlers = []
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy}))
        handlers.append(urllib.request.HTTPSHandler(context=CTX))
        return urllib.request.build_opener(*handlers)

    def request(self, url: str, headers: dict | None = None, data: bytes | None = None,
                method: str | None = None, timeout: int | None = None
                ) -> tuple[int, dict, bytes]:
        """返回 (status, headers, body)；4xx/5xx 不抛异常，网络错误重试后抛。"""
        merged = dict(self.headers)
        merged.update(headers or {})
        last = None
        for i in range(max(1, self.retries)):
            try:
                req = urllib.request.Request(url, data=data, headers=merged, method=method)
                with self._opener().open(req, timeout=timeout or self.timeout) as r:
                    return r.status, dict(r.headers or {}), r.read()
            except urllib.error.HTTPError as e:
                return e.code, dict(e.headers or {}), e.read()
            except Exception as e:                       # noqa: BLE001
                last = e
                time.sleep(1.2 * (i + 1))
        raise last  # type: ignore[misc]

    def raw(self, url: str, headers: dict | None = None, data: bytes | None = None,
            method: str | None = None) -> bytes:
        status, _h, body = self.request(url, headers, data, method)
        if status >= 400:
            raise RuntimeError(f"HTTP {status}: {url}\n{body[:200]!r}")
        return body

    def json(self, url: str, headers: dict | None = None, data: bytes | None = None,
             method: str | None = None) -> dict:
        body = self.raw(url, headers, data, method)
        text = body.decode("utf-8", "replace")
        if not text.strip():
            return {}
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"JSON 解析失败: {e}\n{text[:300]}") from e
