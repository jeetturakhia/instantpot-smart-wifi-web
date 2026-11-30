"""Background access to one Instant Pot, built on the instantpot_local package.

The service owns the only connection to the pot. A poller thread refreshes the
status every few seconds, and commands from the web page go through the same
lock so the pot never sees two TCP sessions at once.

Nothing in here returns, logs or stores the MAC address, serial number,
Secret Key, Wi-Fi password, token or local key. Those values stay inside the
instantpot_local objects.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from . import scheduler
from .scheduler import ScheduleError

log = logging.getLogger("potweb")

APPLIANCE_TYPE = 0xEC

# Fields from PotStatus that are safe and useful to show. raw_hex, diy and the
# unknown bytes are left out on purpose.
STATUS_FIELDS = (
    "command_type", "preset", "error_code", "cook_time", "pressure_time",
    "warm_time", "delay_time", "adjust", "pressure", "is_pressure",
    "above_temp", "below_temp", "lid_is_open", "is_burning",
    "is_saute_heating", "is_yogurt_done", "is_muted", "timer1", "timer2",
)

PRESETS = ("rice", "porridge", "soup", "meat", "bean", "steam", "multigrain",
           "slow_cook", "saute", "yogurt", "manual", "cake", "keep_warm")
ADJUSTS = ("normal", "more", "less")
PRESSURES = ("high", "low")


class PotError(RuntimeError):
    """A user-facing error. Its message never contains secrets."""


@dataclass
class Snapshot:
    ok: bool = False
    status: dict[str, Any] = field(default_factory=dict)
    host: Optional[str] = None
    error: Optional[str] = None
    updated: Optional[float] = None
    last_ok: Optional[float] = None


def friendly_error(exc: BaseException) -> str:
    text = str(exc)
    if "key agreement rejected" in text:
        return ("The pot rejected the saved local key. Run "
                "'instantpot-local provision' again, then restart this server.")
    if "needs saved credentials" in text:
        return ("No saved local key for this pot. Run 'instantpot-local "
                "provision' as the same user that runs this server.")
    if isinstance(exc, PermissionError):
        return "This server can't read the saved key file (permission denied)."
    if isinstance(exc, (TimeoutError, ConnectionError)) or "timed out" in text:
        return "The pot didn't answer in time."
    if isinstance(exc, PotError):
        return text
    return f"{type(exc).__name__}: {text}"[:200]


class RealBackend:
    """Talks to the pot through instantpot_local."""

    def __init__(self, host: Optional[str], credentials: Optional[Path],
                 timeout: float = 5.0):
        self.fixed_host = host
        self.credentials = credentials
        self.timeout = timeout
        self._pot = None
        self._device_id: Optional[int] = None
        self.host: Optional[str] = None

    def _discover(self):
        from instantpot_local import discover

        targets = [self.fixed_host] if self.fixed_host else ["255.255.255.255"]
        if self.host and not self.fixed_host:
            targets.insert(0, self.host)
        for target in targets:
            found = [d for d in discover(host=target, timeout=3.0)
                     if d.appliance_type in (APPLIANCE_TYPE, None)]
            if self._device_id is not None:
                same = [d for d in found if d.device_id == self._device_id]
                found = same or found
            if found:
                if len(found) > 1 and self._device_id is None:
                    raise PotError("More than one Instant Pot answered; start the "
                                   "server with --host to pick one.")
                return found[0]
        raise PotError("No Instant Pot answered discovery on this network.")

    def connect(self):
        from instantpot_local import InstantPot
        from instantpot_local.credentials import load_bootstrap_key

        device = self._discover()
        bootstrap = None
        if device.protocol == 3:
            if not device.mac:
                raise PotError("Discovery did not report the pot's hardware address.")
            bootstrap = load_bootstrap_key(device.mac, self.credentials)
            if bootstrap is None:
                raise PotError("No saved local key for this pot. Run "
                               "'instantpot-local provision' first.")
        self._pot = InstantPot(device.host, device.device_id, timeout=self.timeout,
                               protocol=device.protocol, mac=device.mac,
                               bootstrap_key=bootstrap)
        if self._device_id is not None and device.host != self.host:
            log.info("Pot moved to %s", device.host)
        self._device_id = device.device_id
        self.host = device.host

    def _call(self, fn: Callable[[Any], Any], *, retry: bool = True):
        if self._pot is None:
            self.connect()
        try:
            return fn(self._pot)
        except OSError:
            # Network failure: the IP may have changed (no DHCP reservation).
            # Re-discover, and retry once for commands that are safe to repeat.
            self._pot = None
            if not retry:
                raise
            self.connect()
            return fn(self._pot)

    def status(self) -> dict[str, Any]:
        return self._call(lambda p: p.status().as_dict())

    def stop(self):
        self._call(lambda p: p.stop())

    def set_sound(self, enabled: bool):
        self._call(lambda p: p.set_sound(enabled))

    def start_preset(self, **kwargs):
        # Never resend a start automatically: the first one may have landed.
        self._call(lambda p: p.start_preset(**kwargs), retry=False)


class StubBackend:
    """A fake pot for testing the page without hardware."""

    host = "stub"

    def __init__(self):
        self.state = {
            "command_type": "standby", "preset": "rice", "error_code": "no_error",
            "cook_time": 0, "pressure_time": 0, "warm_time": 0, "delay_time": 0,
            "adjust": "normal", "pressure": "low", "is_pressure": 0,
            "above_temp": 0, "below_temp": 24, "lid_is_open": False,
            "is_burning": False, "is_saute_heating": False,
            "is_yogurt_done": False, "is_muted": False, "timer1": 1030, "timer2": 0,
        }

    def connect(self):
        pass

    def status(self):
        return dict(self.state)

    def stop(self):
        self.state.update(command_type="standby", cook_time=0, pressure_time=0,
                          is_pressure=0, below_temp=24)

    def set_sound(self, enabled: bool):
        self.state["is_muted"] = not enabled

    def start_preset(self, preset, adjust, pressure, cook_time, keep_warm):
        self.state.update(command_type="execute", preset=preset, adjust=adjust,
                          pressure=pressure, cook_time=cook_time,
                          pressure_time=cook_time, below_temp=60)


class PotService:
    def __init__(self, backend, db, poll_seconds: float = 3.0,
                 clock: Callable[[], datetime] = lambda: datetime.now().astimezone()):
        self.backend = backend
        self.clock = clock
        self.db = db
        self.poll_seconds = poll_seconds
        self.snapshot = Snapshot()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- polling -----------------------------------------------------------
    def start(self):
        self._thread = threading.Thread(target=self._run, name="pot-poller",
                                        daemon=True)
        self._thread.start()

    def shutdown(self):
        self._stop.set()

    def _run(self):
        while not self._stop.is_set():
            self.refresh()
            try:
                self.run_due_schedules()
            except Exception:  # never let a scheduling bug stop polling
                log.exception("Scheduled start check failed")
            self._stop.wait(self.poll_seconds)

    def refresh(self) -> Snapshot:
        with self._lock:
            now = time.time()
            try:
                raw = self.backend.status()
                status = {k: raw.get(k) for k in STATUS_FIELDS}
                self.snapshot = Snapshot(ok=True, status=status,
                                         host=self.backend.host, updated=now,
                                         last_ok=now)
                self.db.record_status(status)
            except Exception as exc:  # keep polling whatever happens
                message = friendly_error(exc)
                if message != self.snapshot.error:
                    log.warning("Status failed: %s", message)
                self.snapshot = Snapshot(ok=False, status=self.snapshot.status,
                                         host=self.backend.host, error=message,
                                         updated=now, last_ok=self.snapshot.last_ok)
            return self.snapshot

    # -- commands ----------------------------------------------------------
    def _command(self, name: str, params: dict[str, Any], fn: Callable[[], Any]):
        with self._lock:
            try:
                fn()
            except Exception as exc:
                message = friendly_error(exc)
                self.db.record_command(name, params, ok=False, error=message)
                raise PotError(message) from exc
            self.db.record_command(name, params, ok=True)
        return self.refresh()

    def stop(self):
        return self._command("stop", {}, self.backend.stop)

    def set_sound(self, enabled: bool):
        return self._command("unmute" if enabled else "mute", {},
                             lambda: self.backend.set_sound(enabled))

    @staticmethod
    def _preset_params(preset: str, cook_time: int, pressure: str, adjust: str,
                       keep_warm: bool) -> dict[str, Any]:
        if preset not in PRESETS:
            raise PotError(f"Unknown preset {preset!r}.")
        if pressure not in PRESSURES or adjust not in ADJUSTS:
            raise PotError("Unknown pressure or adjust value.")
        if not 0 <= cook_time <= 24 * 60:
            raise PotError("Cook time must be between 0 and 1440 minutes.")
        return dict(preset=preset, cook_time=cook_time, pressure=pressure,
                    adjust=adjust, keep_warm=bool(keep_warm))

    def start_preset(self, preset: str, cook_time: int, pressure: str = "high",
                     adjust: str = "normal", keep_warm: bool = False):
        # The pot's own delay field is never used: it is a time of day on the
        # pot's clock. Delayed starts go through schedule_start() instead.
        params = self._preset_params(preset, cook_time, pressure, adjust, keep_warm)
        return self._command("preset", params,
                             lambda: self.backend.start_preset(**params))

    # -- scheduled starts (server clock, not the pot's) ---------------------
    def schedule_start(self, *, preset: str, cook_time: int, pressure: str = "high",
                       adjust: str = "normal", keep_warm: bool = False,
                       mode: str = "in", start_in: Optional[int] = None,
                       ready_at: Optional[str] = None,
                       preheat: Optional[int] = None) -> dict[str, Any]:
        params = self._preset_params(preset, cook_time, pressure, adjust, keep_warm)
        if preheat is None:
            preheat = scheduler.default_preheat(preset)
        try:
            start, ready = scheduler.plan(now=self.clock(), mode=mode,
                                          cook_time=cook_time, preheat=preheat,
                                          start_in=start_in, ready_at=ready_at)
        except ScheduleError as exc:
            raise PotError(str(exc)) from None
        if self.db.pending_schedules():
            raise PotError("A start is already scheduled. Cancel it first.")
        params = dict(params, mode=mode, preheat=preheat)
        schedule_id = self.db.add_schedule(start.timestamp(), ready.timestamp(), params)
        self.db.record_command("schedule", dict(params, id=schedule_id,
                               start=start.isoformat(timespec="minutes")), ok=True)
        log.info("Scheduled %s for %s", preset, start.isoformat(timespec="minutes"))
        return {"id": schedule_id, "start_ts": start.timestamp(),
                "ready_ts": ready.timestamp(), "params": params, "state": "pending"}

    def cancel_schedule(self, schedule_id: int) -> bool:
        ok = self.db.finish_schedule(schedule_id, "cancelled")
        if ok:
            self.db.record_command("cancel schedule", {"id": schedule_id}, ok=True)
        return ok

    def schedules(self) -> dict[str, Any]:
        return {"pending": self.db.pending_schedules(),
                "recent": self.db.recent_schedules(),
                "now": self.clock().timestamp()}

    def run_due_schedules(self):
        """Send any scheduled start that is due.

        A start is only sent when the latest status reading succeeded and shows
        the pot idle, so a retry can never start the pot twice. If the pot
        can't be reached, the start keeps retrying until the grace period ends,
        then it's marked missed.
        """
        now = self.clock().timestamp()
        for item in self.db.pending_schedules():
            if item["start_ts"] > now:
                break
            late = now - item["start_ts"]
            if late > scheduler.GRACE.total_seconds():
                reason = (
                    f"Nothing was sent: the server couldn't reach the pot within "
                    f"{int(scheduler.GRACE.total_seconds() // 60)} minutes of the "
                    "start time (was the server off or asleep?).")
                self.db.finish_schedule(item["id"], "missed", reason)
                continue
            snap = self.snapshot
            if not snap.ok:
                continue  # wait for a good status reading
            if snap.status.get("command_type") != "standby":
                self.db.finish_schedule(item["id"], "failed",
                                        "The pot wasn't idle at the start time, so "
                                        "nothing new was sent. Check the pot.")
                continue
            p = item["params"]
            try:
                self.start_preset(p["preset"], p["cook_time"], p["pressure"],
                                  p["adjust"], p["keep_warm"])
            except PotError as exc:
                log.warning("Scheduled start %s failed, will retry: %s", item["id"], exc)
                continue
            self.db.finish_schedule(item["id"], "started")
