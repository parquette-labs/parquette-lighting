"""HTTP health endpoint: answers over TCP, and reports the OSC listener's
thread rather than assuming it.

Uses a real OSCManager on an ephemeral port (so the listener thread is real)
with stand-ins for DMX and the client tracker.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, Optional, Tuple, cast

import pytest

from parquette.lights.dmx import DMXManager
from parquette.lights.health import HealthServer
from parquette.lights.osc import OSCManager
from parquette.lights.util.client_tracker import ClientTracker


class FakeDMX:
    active_port: Optional[str] = "/dev/tty.usbserial-TEST"
    last_status: Optional[str] = "Connected: /dev/tty.usbserial-TEST"


class FakeTracker:
    client_count = 2


@pytest.fixture
def stack() -> Iterator[Tuple[OSCManager, HealthServer]]:
    osc = OSCManager()
    osc.set_local("127.0.0.1", 0)
    osc.serve(threaded=True)
    health = HealthServer(
        osc,
        cast(DMXManager, FakeDMX()),
        cast(ClientTracker, FakeTracker()),
        host="127.0.0.1",
        port=0,
    )
    health.start()
    try:
        yield osc, health
    finally:
        health.close()
        osc.close()


def get(health: HealthServer, path: str) -> Tuple[int, Dict[str, Any]]:
    url = "http://127.0.0.1:{}{}".format(health.port, path)
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read()
        return e.code, json.loads(body) if body.startswith(b"{") else {}


def test_healthy(stack: Tuple[OSCManager, HealthServer]) -> None:
    osc, health = stack
    code, body = get(health, "/health")
    assert code == 200
    assert body["ok"] is True and body["error"] is None
    assert body["osc_listener"] == {
        "alive": True,
        "port": osc.server.server_address[1],
    }
    assert body["dmx"] == {
        "active_port": "/dev/tty.usbserial-TEST",
        "status": "Connected: /dev/tty.usbserial-TEST",
    }
    assert body["ui_clients"] == 2
    assert isinstance(body["uptime_s"], int)


def test_dead_osc_listener_is_503(stack: Tuple[OSCManager, HealthServer]) -> None:
    osc, health = stack
    osc.close()
    assert osc.server_thread is not None
    osc.server_thread.join(timeout=2)
    code, body = get(health, "/health")
    assert code == 503
    assert body["ok"] is False
    assert body["osc_listener"]["alive"] is False


def test_other_paths_404(stack: Tuple[OSCManager, HealthServer]) -> None:
    _, health = stack
    code, _ = get(health, "/")
    assert code == 404


def test_dmx_records_last_status() -> None:
    sent = []

    class RecordingOSC:
        def send_osc(self, addr: str, args: Any) -> None:
            sent.append((addr, args))

    dmx = DMXManager.__new__(DMXManager)
    dmx.osc = cast(OSCManager, RecordingOSC())
    dmx.send_status("Error: simulated")
    assert dmx.last_status == "Error: simulated"
    assert sent == [("/dmx/status", ["Error: simulated"])]
