"""Minimal headless-Edge driver over the Chrome DevTools Protocol, standard library only.

Used by shoot.py (full-page screenshots) and check_staging.py (computed-style DOM checks).
No third-party package: the websocket client below implements only what CDP needs
(client handshake, masked text frames out, unmasked text/continuation frames in, ping/close).
Also provides a quiet local static server for a site directory (pages use relative paths).
"""

from __future__ import annotations

import base64
import functools
import http.server
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]


def edge_path() -> str:
    for p in EDGE_CANDIDATES:
        if os.path.exists(p):
            return p
    raise SystemExit("msedge.exe not found")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ------------------------------------------------------------------ static server
class _Quiet(http.server.SimpleHTTPRequestHandler):
    # 404.html is the only page with absolute links (/sfmh-site/..., the GitHub Pages project path),
    # so the same root is also served under that prefix.
    ALIAS = "/sfmh-site/"

    def translate_path(self, path):
        if path.startswith(self.ALIAS):
            path = "/" + path[len(self.ALIAS):]
        return super().translate_path(path)

    def log_message(self, *args):  # noqa: D401 - silence
        pass


class _Server(http.server.ThreadingHTTPServer):
    def handle_error(self, request, client_address):  # browser closed a keep-alive socket
        pass


@contextmanager
def serve(directory: Path):
    """Serve `directory` at http://127.0.0.1:<port>/ (read-only)."""
    port = free_port()
    handler = functools.partial(_Quiet, directory=str(directory))
    httpd = _Server(("127.0.0.1", port), handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}/"
    finally:
        httpd.shutdown()
        httpd.server_close()


# ------------------------------------------------------------------ websocket
class WebSocket:
    def __init__(self, url: str, timeout: float = 60.0):
        assert url.startswith("ws://")
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("websocket handshake failed")
            resp += chunk
        head, _, self.buf = resp.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError(head.decode(errors="replace"))

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise ConnectionError("websocket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text: str, opcode: int = 1) -> None:
        data = text.encode()
        head = bytes([0x80 | opcode])
        n = len(data)
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 1 << 16:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self) -> str:
        parts = []
        while True:
            b0, b1 = self._read(2)
            fin, opcode = b0 & 0x80, b0 & 0x0F
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else None
            payload = self._read(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 9:  # ping
                self.send(payload.decode(errors="replace"), opcode=10)
                continue
            if opcode == 8:
                raise ConnectionError("websocket closed by peer")
            if opcode in (0, 1, 2):
                parts.append(payload)
                if fin:
                    return b"".join(parts).decode()

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


# ------------------------------------------------------------------ CDP session
class Page:
    def __init__(self, ws_url: str):
        self.ws = WebSocket(ws_url)
        self.next_id = 0
        self.events: list[dict] = []

    def call(self, method: str, **params):
        self.next_id += 1
        mid = self.next_id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)

    def wait_event(self, name: str, timeout: float = 30.0) -> dict:
        end = time.time() + timeout
        for i, ev in enumerate(self.events):
            if ev["method"] == name:
                return self.events.pop(i)
        while time.time() < end:
            msg = json.loads(self.ws.recv())
            if msg.get("method") == name:
                return msg
            if "method" in msg:
                self.events.append(msg)
        raise TimeoutError(name)

    def evaluate(self, expr: str):
        r = self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in r:
            raise RuntimeError(json.dumps(r["exceptionDetails"], ensure_ascii=False)[:800])
        return r["result"].get("value")

    def set_viewport(self, width: int, height: int) -> None:
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height,
                  deviceScaleFactor=1, mobile=width < 600)

    def goto(self, url: str, width: int, height: int = 900) -> None:
        self.set_viewport(width, height)
        self.events.clear()
        self.call("Page.navigate", url=url)
        self.wait_event("Page.loadEventFired")
        # fonts and the layout settle; pixel PNGs are tiny and local
        self.evaluate("document.fonts ? document.fonts.ready.then(() => true) : true")
        time.sleep(0.15)

    def full_page_png(self, width: int) -> bytes:
        h = int(self.evaluate("Math.ceil(Math.max(document.documentElement.scrollHeight, document.body.scrollHeight))"))
        self.set_viewport(width, h)
        time.sleep(0.2)
        h2 = int(self.evaluate("Math.ceil(Math.max(document.documentElement.scrollHeight, document.body.scrollHeight))"))
        if h2 != h:
            self.set_viewport(width, h2)
            time.sleep(0.2)
            h = h2
        r = self.call("Page.captureScreenshot", format="png", captureBeyondViewport=True,
                      clip={"x": 0, "y": 0, "width": width, "height": h, "scale": 1})
        return base64.b64decode(r["data"])

    def element_png(self, selector: str, width: int, pad: int = 8) -> bytes | None:
        """Full-page layout, then a clip around the first element matching `selector`."""
        self.full_page_png(width)  # sets the tall viewport
        box = self.evaluate("(() => { const e = document.querySelector(%s); if (!e) return null;"
                            " const r = e.getBoundingClientRect();"
                            " return [r.left + scrollX, r.top + scrollY, r.width, r.height]; })()"
                            % json.dumps(selector))
        if not box:
            return None
        x, y, w, h = box
        r = self.call("Page.captureScreenshot", format="png", captureBeyondViewport=True,
                      clip={"x": max(0, x - pad), "y": max(0, y - pad), "width": w + 2 * pad,
                            "height": h + 2 * pad, "scale": 1})
        return base64.b64decode(r["data"])

    def close(self) -> None:
        self.ws.close()


@contextmanager
def edge():
    """Launch headless Edge and yield a Page attached to its first tab."""
    port = free_port()
    profile = tempfile.mkdtemp(prefix="sfmh-staging-edge-")
    proc = subprocess.Popen([
        edge_path(), "--headless=new", f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
        "--no-first-run", "--no-default-browser-check", "--disable-gpu", "--disable-extensions",
        "--hide-scrollbars", "--force-color-profile=srgb", "--disable-features=msEdgeSidebarV2",
        "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    page = None
    try:
        targets = None
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
                    targets = [t for t in json.load(r) if t.get("type") == "page"]
                if targets:
                    break
            except OSError:
                pass
            time.sleep(0.1)
        if not targets:
            raise RuntimeError("Edge DevTools endpoint did not come up")
        page = Page(targets[0]["webSocketDebuggerUrl"])
        page.call("Page.enable")
        page.call("Runtime.enable")
        yield page
    finally:
        if page:
            page.close()
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)
