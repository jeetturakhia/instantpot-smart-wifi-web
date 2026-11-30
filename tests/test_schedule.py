"""Offline tests for scheduled starts (server clock, stub pot)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from potweb.app import create_app
from potweb.history import History
from potweb.pot_service import PotError, PotService, StubBackend
from potweb.scheduler import ScheduleError, plan

TZ = timezone(timedelta(hours=-8))
NOON = datetime(2026, 11, 30, 12, 0, tzinfo=TZ)
HDR = {"X-Pot-Web": "1"}


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


# -- time math ----------------------------------------------------------------
def test_start_in():
    start, ready = plan(now=NOON, mode="in", cook_time=20, preheat=15, start_in=90)
    assert start == NOON + timedelta(minutes=90)
    assert ready == start + timedelta(minutes=35)


def test_ready_by_same_day():
    start, ready = plan(now=NOON, mode="ready_by", cook_time=30, preheat=15,
                        ready_at="18:00")
    assert ready == NOON.replace(hour=18)
    assert start == NOON.replace(hour=17, minute=15)


def test_ready_by_earlier_clock_time_means_tomorrow():
    start, ready = plan(now=NOON, mode="ready_by", cook_time=10, preheat=0,
                        ready_at="07:30")
    assert ready == NOON.replace(hour=7, minute=30) + timedelta(days=1)
    assert start == ready - timedelta(minutes=10)


@pytest.mark.parametrize("kwargs, message", [
    (dict(mode="ready_by", ready_at="12:30", cook_time=30, preheat=15), "Too soon"),
    (dict(mode="ready_by", ready_at="25:00", cook_time=5, preheat=0), "18:30"),
    (dict(mode="ready_by", ready_at="soon", cook_time=5, preheat=0), "18:30"),
    (dict(mode="in", start_in=0, cook_time=5, preheat=0), "between"),
    (dict(mode="in", start_in=24 * 60 + 1, cook_time=5, preheat=0), "between"),
    (dict(mode="in", start_in=None, cook_time=5, preheat=0), "between"),
    (dict(mode="in", start_in=30, cook_time=5, preheat=90), "allowance"),
    (dict(mode="later", cook_time=5, preheat=0), "Unknown"),
])
def test_plan_rejects(kwargs, message):
    with pytest.raises(ScheduleError, match=message):
        plan(now=NOON, **kwargs)


# -- service --------------------------------------------------------------------
@pytest.fixture
def svc(tmp_path):
    clock = Clock(NOON)
    service = PotService(StubBackend(), History(tmp_path / "h.sqlite3"), clock=clock)
    service.refresh()
    return service, clock


def test_schedule_runs_when_due_and_only_once(svc):
    service, clock = svc
    item = service.schedule_start(preset="soup", cook_time=20, mode="in", start_in=60)
    assert item["params"]["preheat"] == 15
    service.run_due_schedules()
    assert service.backend.state["command_type"] == "standby"  # not yet

    clock.now = NOON + timedelta(minutes=61)
    service.run_due_schedules()
    assert service.backend.state["command_type"] == "execute"
    assert service.backend.state["preset"] == "soup"
    assert not service.db.pending_schedules()
    assert service.db.recent_schedules()[0]["state"] == "started"

    service.backend.stop()
    service.refresh()
    service.run_due_schedules()
    assert service.backend.state["command_type"] == "standby"  # not started twice


def test_schedule_survives_restart(svc, tmp_path):
    service, clock = svc
    service.schedule_start(preset="bean", cook_time=40, mode="ready_by",
                           ready_at="20:00")
    reopened = PotService(StubBackend(), History(tmp_path / "h.sqlite3"),
                          clock=Clock(NOON.replace(hour=19, minute=6)))
    reopened.refresh()
    reopened.run_due_schedules()  # start was 19:05 (20:00 - 40 - 15)
    assert reopened.backend.state["command_type"] == "execute"


def test_missed_when_server_was_off(svc):
    service, clock = svc
    service.schedule_start(preset="rice", cook_time=12, mode="in", start_in=30)
    clock.now = NOON + timedelta(minutes=30 + 11)
    service.run_due_schedules()
    assert service.backend.state["command_type"] == "standby"
    assert service.db.recent_schedules()[0]["state"] == "missed"


def test_waits_while_pot_unreachable_then_starts(svc):
    service, clock = svc
    service.schedule_start(preset="rice", cook_time=12, mode="in", start_in=30)
    clock.now = NOON + timedelta(minutes=31)
    good_status = service.backend.status
    service.backend.status = lambda: (_ for _ in ()).throw(TimeoutError("timed out"))
    service.refresh()
    service.run_due_schedules()
    assert service.db.pending_schedules()  # still waiting, nothing sent
    service.backend.status = good_status
    service.refresh()
    service.run_due_schedules()
    assert service.backend.state["command_type"] == "execute"


def test_busy_pot_is_not_restarted(svc):
    service, clock = svc
    service.schedule_start(preset="rice", cook_time=12, mode="in", start_in=30)
    service.start_preset("soup", 5)
    clock.now = NOON + timedelta(minutes=31)
    service.run_due_schedules()
    assert service.backend.state["preset"] == "soup"
    assert service.db.recent_schedules()[0]["state"] == "failed"


def test_one_pending_at_a_time_and_cancel(svc):
    service, clock = svc
    item = service.schedule_start(preset="rice", cook_time=12, mode="in", start_in=30)
    with pytest.raises(PotError, match="already scheduled"):
        service.schedule_start(preset="soup", cook_time=12, mode="in", start_in=60)
    assert service.cancel_schedule(item["id"])
    assert not service.cancel_schedule(item["id"])
    clock.now = NOON + timedelta(minutes=31)
    service.run_due_schedules()
    assert service.backend.state["command_type"] == "standby"


def test_pot_delay_field_is_never_sent(svc):
    service, _ = svc
    with pytest.raises(TypeError):
        service.start_preset("rice", 10, delay_time=60)


# -- HTTP -------------------------------------------------------------------------
def test_schedule_api(svc):
    service, clock = svc
    client = create_app(service).test_client()
    body = dict(preset="soup", cook_time=20, mode="ready_by", ready_at="18:00")
    assert client.post("/api/schedules", json=body, headers=HDR).status_code == 400
    r = client.post("/api/schedules", json=dict(body, confirm=True), headers=HDR)
    assert r.status_code == 200, r.get_json()
    data = r.get_json()
    assert datetime.fromtimestamp(data["start_ts"], TZ) == NOON.replace(hour=17, minute=25)

    pending = client.get("/api/schedules").get_json()["pending"]
    assert [p["id"] for p in pending] == [data["id"]]
    r = client.post("/api/schedules", json=dict(body, confirm=True, ready_at="12:10"),
                    headers=HDR)
    assert r.status_code == 400
    r = client.post(f"/api/schedules/{data['id']}/cancel", headers=HDR)
    assert r.status_code == 200 and not r.get_json()["pending"]
    assert client.post(f"/api/schedules/{data['id']}/cancel", headers=HDR).status_code == 409
    assert client.post("/api/schedules/1/cancel").status_code == 403  # header required
