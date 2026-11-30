"""Flask web server for local Instant Pot control."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from .history import History
from .pot_service import (ADJUSTS, PRESETS, PRESSURES, PotError, PotService,
                          RealBackend, StubBackend)

HERE = Path(__file__).resolve().parent


def default_data_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        return base / "instantpot-web"
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "instantpot-web"


def create_app(service: PotService) -> Flask:
    app = Flask(__name__, template_folder=str(HERE / "templates"),
                static_folder=str(HERE / "static"))

    def snapshot_json(snap):
        return {"ok": snap.ok, "status": snap.status, "host": snap.host,
                "error": snap.error, "updated": snap.updated,
                "last_ok": snap.last_ok}

    @app.before_request
    def require_page_header():
        # The page sends this header with every command. A different website
        # open on a phone can't add it without a CORS preflight, which this
        # server never approves, so it can't send commands to the pot.
        if request.method == "POST" and request.headers.get("X-Pot-Web") != "1":
            return jsonify(error="Missing X-Pot-Web header."), 403

    @app.after_request
    def no_cache(resp):
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        return resp

    @app.get("/")
    def index():
        return render_template("index.html", presets=PRESETS, adjusts=ADJUSTS,
                               pressures=PRESSURES)

    @app.get("/api/status")
    def status():
        return jsonify(snapshot_json(service.snapshot))

    @app.get("/api/history")
    def history():
        return jsonify(service.db.recent())

    def run(fn, *args, **kwargs):
        try:
            return jsonify(snapshot_json(fn(*args, **kwargs)))
        except PotError as exc:
            return jsonify(error=str(exc)), 502

    @app.post("/api/stop")
    def stop():
        return run(service.stop)

    @app.post("/api/sound")
    def sound():
        body = request.get_json(silent=True) or {}
        if not isinstance(body.get("enabled"), bool):
            return jsonify(error="Send {\"enabled\": true|false}."), 400
        return run(service.set_sound, body["enabled"])

    def preset_fields(body):
        return dict(preset=str(body.get("preset", "")),
                    cook_time=int(body.get("cook_time", 0)),
                    pressure=str(body.get("pressure", "high")),
                    adjust=str(body.get("adjust", "normal")),
                    keep_warm=bool(body.get("keep_warm", False)))

    def optional_int(value):
        return None if value in (None, "") else int(value)

    @app.post("/api/preset")
    def preset():
        body = request.get_json(silent=True) or {}
        if body.get("confirm") is not True:
            return jsonify(error="Start must be confirmed."), 400
        try:
            fields = preset_fields(body)
        except (TypeError, ValueError):
            return jsonify(error="Times must be whole minutes."), 400
        return run(service.start_preset, **fields)

    @app.get("/api/schedules")
    def schedules():
        return jsonify(service.schedules())

    @app.post("/api/schedules")
    def add_schedule():
        body = request.get_json(silent=True) or {}
        if body.get("confirm") is not True:
            return jsonify(error="Schedule must be confirmed."), 400
        try:
            fields = preset_fields(body)
            extra = dict(mode=str(body.get("mode", "in")),
                         start_in=optional_int(body.get("start_in")),
                         ready_at=body.get("ready_at") or None,
                         preheat=optional_int(body.get("preheat")))
        except (TypeError, ValueError):
            return jsonify(error="Times must be whole minutes."), 400
        try:
            return jsonify(service.schedule_start(**fields, **extra))
        except PotError as exc:
            return jsonify(error=str(exc)), 400

    @app.post("/api/schedules/<int:schedule_id>/cancel")
    def cancel_schedule(schedule_id):
        if not service.cancel_schedule(schedule_id):
            return jsonify(error="That schedule isn't pending any more."), 409
        return jsonify(service.schedules())

    return app


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Phone-friendly local web control for the Instant Pot Smart WiFi")
    parser.add_argument("--host", help="pot IP address; discovered when omitted")
    parser.add_argument("--bind", default="0.0.0.0",
                        help="address to listen on (default 0.0.0.0, all interfaces)")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--poll", type=float, default=3.0,
                        help="seconds between status checks (default 3)")
    parser.add_argument("--credentials", type=Path,
                        help="credentials.json written by 'instantpot-local "
                             "provision' (default: its usual location)")
    parser.add_argument("--data-dir", type=Path, default=default_data_dir(),
                        help="folder for the SQLite history database")
    parser.add_argument("--stub", action="store_true",
                        help="use a fake pot (for testing without hardware)")
    parser.add_argument("--dev", action="store_true",
                        help="use Flask's development server instead of waitress")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    db = History(args.data_dir / ("history-stub.sqlite3" if args.stub
                                  else "history.sqlite3"))
    backend = StubBackend() if args.stub else RealBackend(args.host, args.credentials)
    service = PotService(backend, db, poll_seconds=args.poll)
    service.start()
    app = create_app(service)

    shown = "localhost" if args.bind in ("0.0.0.0", "::") else args.bind
    logging.info("Instant Pot web: http://%s:%d/ (history in %s)", shown,
                 args.port, db.path)
    try:
        if args.dev:
            app.run(host=args.bind, port=args.port, threaded=True)
        else:
            from waitress import serve
            serve(app, host=args.bind, port=args.port, threads=4)
    except KeyboardInterrupt:
        pass
    finally:
        service.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
