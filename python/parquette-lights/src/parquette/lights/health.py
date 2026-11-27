"""HTTP JSON health endpoint for remote monitoring.

OSC over UDP cannot answer "is the server up?": no handler replies to the
sender, so a running server, an unknown address, a dead process and an
unreachable host all look like silence from outside. This serves
GET /health over HTTP (TCP) on its own port instead, so a monitor gets either
an answer or a refused / timed-out connection.

The endpoint runs on its own thread, so it reports whether the OSC listener
thread is alive rather than assuming it: the lights keep running on their last
state if that thread dies, and only the UI stops responding.

Status code: 200 when the OSC listener is alive, 503 when it is not. The body
reports state and does not judge it -- a DMX error is in the body, but is not
a 503.
"""

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any, Dict, Optional

from .dmx import DMXManager
from .osc import OSCManager
from .util.client_tracker import ClientTracker


class HealthServer:
    """Serves GET /health as JSON on a background thread."""

    PATH = "/health"

    def __init__(
        self,
        osc: OSCManager,
        dmx: DMXManager,
        client_tracker: ClientTracker,
        *,
        host: str,
        port: int,
    ) -> None:
        self.osc = osc
        self.dmx = dmx
        self.client_tracker = client_tracker
        self.started_at = time.monotonic()
        self.server = ThreadingHTTPServer((host, port), self.make_handler())
        self.server.daemon_threads = True
        self.thread: Optional[Thread] = None

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    def osc_listener_alive(self) -> bool:
        thread = self.osc.server_thread
        return thread is not None and thread.is_alive()

    def snapshot(self) -> Dict[str, Any]:
        alive = self.osc_listener_alive()
        return {
            "ok": alive,
            "error": None if alive else "OSC listener thread is not running",
            "uptime_s": round(time.monotonic() - self.started_at),
            "osc_listener": {
                "alive": alive,
                "port": self.osc.server.server_address[1],
            },
            "dmx": {
                "active_port": self.dmx.active_port,
                "status": self.dmx.last_status,
            },
            "ui_clients": self.client_tracker.client_count,
        }

    def make_handler(self) -> type:
        health = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path.partition("?")[0] != HealthServer.PATH:
                    self.send_error(404)
                    return
                snap = health.snapshot()
                body = json.dumps(snap).encode()
                self.send_response(200 if snap["ok"] else 503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            # `format` is the base class's parameter name, so it has to shadow the builtin.
            # pylint: disable-next=redefined-builtin
            def log_message(self, format: str, *args: Any) -> None:
                pass  # a monitor polls this; one log line per poll is noise

        return Handler

    def start(self) -> None:
        if self.thread is not None:
            return
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
