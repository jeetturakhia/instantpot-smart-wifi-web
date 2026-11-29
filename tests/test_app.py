"""Offline tests: no network traffic, no real pot."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from potweb import pot_service
from potweb.app import create_app
from potweb.history import History
from potweb.pot_service import PotService, RealBackend, StubBackend

HDR = {"X-Pot-Web": "1"}
# Made-up identifiers that must never appear in any output.
SECRETS = ("02deadbeef01", "02DEADBEEF01", "0000EC00000000000000FAKESERIAL00",
           "AA3DEC0000")


@pytest.fixture
def client(tmp_path):
    db = History(tmp_path / "h.sqlite3")
    service = PotService(StubBackend(), db)
    service.refresh()
    app = create_app(service)
    app.testing = True
    return app.test_client()


def test_page_renders(client):
    r = client.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Stop / Cancel" in html and "Slow cook" in html
    for banned in ("close-wifi", "close_wifi", "/api/raw", "/api/script"):
        assert banned not in html


def test_status_and_commands(client):
    s = client.get("/api/status").get_json()
    assert s["ok"] and s["status"]["command_type"] == "standby"
    assert "raw_hex" not in s["status"]

    r = client.post("/api/sound", json={"enabled": False}, headers=HDR)
    assert r.status_code == 200 and r.get_json()["status"]["is_muted"] is True

    r = client.post("/api/preset", json={"preset": "soup", "cook_time": 20}, headers=HDR)
    assert r.status_code == 400  # not confirmed

    r = client.post("/api/preset", json={"preset": "soup", "cook_time": 20,
                                         "confirm": True}, headers=HDR)
    assert r.status_code == 200 and r.get_json()["status"]["command_type"] == "execute"

    r = client.post("/api/stop", headers=HDR)
    assert r.get_json()["status"]["command_type"] == "standby"

    h = client.get("/api/history").get_json()
    assert [c["command"] for c in h["commands"]] == ["stop", "preset", "mute"]
    assert h["samples"]


def test_validation_and_header(client):
    assert client.post("/api/stop").status_code == 403
    r = client.post("/api/preset", json={"preset": "close_wifi", "cook_time": 5,
                                         "confirm": True}, headers=HDR)
    assert r.status_code == 502 and "Unknown preset" in r.get_json()["error"]
    r = client.post("/api/preset", json={"preset": "rice", "cook_time": 99999,
                                         "confirm": True}, headers=HDR)
    assert r.status_code == 502
    for path in ("/api/raw", "/api/script", "/api/close-wifi"):
        assert client.post(path, headers=HDR).status_code == 404


class FakeInstantPot:
    calls: list = []

    def __init__(self, host, device_id, **kw):
        self.host = host
        FakeInstantPot.calls.append((host, kw.get("bootstrap_key")))

    def status(self):
        if self.host == "10.0.0.5":
            raise ConnectionError("gone")
        from instantpot_local.protocol import parse_status
        return parse_status(bytes.fromhex(
            "AA3DEC00000000000103AA5516030000000000000000000000000000000000001820"
            "000000000000110A0000000000000000000000000000000000000068"))


def test_real_backend_rediscovers_and_hides_secrets(tmp_path, monkeypatch):
    import instantpot_local
    import instantpot_local.credentials as creds

    hosts = iter(["10.0.0.5", "10.0.0.9"])

    def fake_discover(host, timeout):
        return [SimpleNamespace(host=next(hosts), device_id=42, protocol=3,
                                appliance_type=0xEC, mac=SECRETS[0],
                                serial=SECRETS[2])]

    monkeypatch.setattr(instantpot_local, "discover", fake_discover)
    monkeypatch.setattr(instantpot_local, "InstantPot", FakeInstantPot)
    monkeypatch.setattr(creds, "load_bootstrap_key", lambda mac, path: b"k" * 32)

    db = History(tmp_path / "h.sqlite3")
    service = PotService(RealBackend(None, None), db)
    snap = service.refresh()
    assert snap.ok and snap.host == "10.0.0.9"
    assert [h for h, _ in FakeInstantPot.calls] == ["10.0.0.5", "10.0.0.9"]

    dumped = json.dumps({"snap": snap.__dict__, "hist": db.recent()})
    for secret in SECRETS:
        assert secret not in dumped
    assert "6b6b6b" not in dumped  # bootstrap key bytes never surface


def test_key_rejection_message():
    msg = pot_service.friendly_error(ValueError(
        "protocol 3 key agreement rejected: ERROR; bootstrap authentication failed"))
    assert "provision" in msg and "ERROR" not in msg
