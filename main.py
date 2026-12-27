#!/usr/bin/env python3
"""Telegram-controlled, single-symbol Kraken Futures SMC monitor."""
import json
import logging
import os
import signal
import subprocess
import threading
import time

from config import STATE_FILE
from services.telegram import send_message
from services.telegram_control import poll_once, send_startup_prompt
from services.market_data import get_all_tradeable_symbols
from selected_smc import scan_selected

LOG = logging.getLogger("alarm_coin")
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
LOCK = threading.RLock()
RUNNING = True
POLL_SECONDS = 2
SCAN_SECONDS = int(os.getenv("SCAN_INTERVAL_SECONDS", "60"))
MAX_RUNTIME = int(os.getenv("MAX_RUNTIME_SECONDS", str(5 * 60 * 60)))
AUDIT_PUBLISH_SECONDS = int(os.getenv("AUDIT_PUBLISH_SECONDS", "300"))


def _default_state():
    return {"version": 1, "selection": {}, "smc": {"last_alerted_event": {}, "last_alerted_at": {}}, "fatigue": {}}


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as handle:
            state = json.load(handle)
        if not isinstance(state, dict):
            raise ValueError("state must be an object")
        default = _default_state()
        state.setdefault("selection", {})
        state.setdefault("smc", default["smc"])
        state["smc"].setdefault("last_alerted_event", {})
        state["smc"].setdefault("last_alerted_at", {})
        state.setdefault("fatigue", {})
        return state
    except FileNotFoundError:
        return _default_state()
    except Exception:
        LOG.exception("State file invalid; starting with defaults")
        return _default_state()


def save_state(state):
    temporary = STATE_FILE + ".tmp"
    with LOCK:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(state, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, STATE_FILE)


def _shutdown(signum, frame):
    global RUNNING
    RUNNING = False
    LOG.info("Shutdown requested: %s", signum)


def _publish_audit_checkpoint():
    """Publish the latest state.json checkpoint so external verification is not delayed until shutdown."""
    state_path = os.path.relpath(STATE_FILE)
    commands = [
        ["git", "add", state_path],
        ["git", "diff", "--cached", "--quiet"],
    ]
    try:
        subprocess.run(["git", "config", "user.name", "github-actions[bot]"], check=True, capture_output=True, text=True)
        subprocess.run(["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"], check=True, capture_output=True, text=True)
        subprocess.run(commands[0], check=True, capture_output=True, text=True)
        diff = subprocess.run(commands[1], check=False, capture_output=True, text=True)
        if diff.returncode == 0:
            return False
        if diff.returncode != 1:
            raise RuntimeError(diff.stderr or "Could not inspect staged audit changes")
        subprocess.run(["git", "commit", "-m", "Update live monitor audit checkpoint [skip ci]"],
                       check=True, capture_output=True, text=True)
        subprocess.run(["git", "push", "origin", "HEAD:main"], check=True, capture_output=True, text=True)
        LOG.info("Published live audit checkpoint to main")
        return True
    except Exception:
        LOG.exception("Could not publish live audit checkpoint; local state remains saved")
        return False


def _telegram_listener_loop(state):
    """Poll Telegram independently so long market scans cannot delay button callbacks."""
    offset = 0
    try:
        from services.telegram import _post
        _post("deleteWebhook", data={"drop_pending_updates": "false"})
        send_startup_prompt(state)
    except Exception:
        LOG.exception("Telegram listener startup failed; polling will retry")
    last_selection = dict(state.get("selection") or {})
    while RUNNING:
        try:
            offset = poll_once(offset, state, save_state)
            current_selection = dict(state.get("selection") or {})
            if current_selection != last_selection:
                save_state(state)
                _publish_audit_checkpoint()
                last_selection = current_selection
        except Exception:
            LOG.exception("Telegram listener polling failed; retrying independently of scans")
            time.sleep(2)


def _utc_ms():
    return int(time.time() * 1000)


def _record_cycle_start(state, selection):
    """Persist a compact audit record for the most recent scheduled scan cycle."""
    selected = dict(selection or {})
    state["last_cycle"] = {
        "status": "running" if selected.get("symbol") and selected.get("timeframe") else "idle_no_selection",
        "started_at": _utc_ms(),
        "completed_at": None,
        "symbol": selected.get("symbol"),
        "timeframe": selected.get("timeframe"),
        "workflow_run_id": os.getenv("GITHUB_RUN_ID"),
        "commit_sha": os.getenv("GITHUB_SHA"),
        "fatigue": {},
        "smc": {},
        "error": None,
    }


def _record_cycle_finish(state, error=None):
    """Capture verifiable engine timestamps/statuses without inferring success."""
    cycle = state.setdefault("last_cycle", {})
    cycle["completed_at"] = _utc_ms()
    selection = state.get("selection") or {}
    cycle["current_selection"] = dict(selection)
    symbol = cycle.get("symbol")
    if symbol:
        fatigue = state.get("fatigue", {})
        cycle["fatigue"] = {
            direction: dict(fatigue.get(f"{symbol}:{direction}", {}))
            for direction in ("bullish", "bearish")
        }
        smc_state = state.get("smc", {})
        monitor = smc_state.get("monitor_status", {})
        cycle["smc"] = dict(monitor) if monitor.get("symbol") == symbol else {}
        latest_events = smc_state.get("latest_event", {})
        latest_event = latest_events.get(f"{symbol}:{cycle.get('timeframe')}")
        cycle["latest_event"] = dict(latest_event) if latest_event else {}
    started_at = cycle.get("started_at") or 0
    fatigue_fresh = bool(symbol) and all(
        cycle["fatigue"].get(direction, {}).get("checked_at", 0) >= started_at
        for direction in ("bullish", "bearish")
    )
    smc_fresh = bool(
        cycle.get("smc", {}).get("symbol") == symbol
        and cycle.get("smc", {}).get("timeframe") == cycle.get("timeframe")
        and cycle.get("smc", {}).get("checked_at", 0) >= started_at
    )
    cycle["validation"] = {
        "fatigue_bullish_fresh": bool(symbol) and cycle["fatigue"].get("bullish", {}).get("checked_at", 0) >= started_at,
        "fatigue_bearish_fresh": bool(symbol) and cycle["fatigue"].get("bearish", {}).get("checked_at", 0) >= started_at,
        "smc_fresh": smc_fresh,
        "same_selection": cycle.get("current_selection") == {
            "symbol": symbol, "timeframe": cycle.get("timeframe")
        } if symbol else not cycle.get("current_selection"),
    }
    if error:
        cycle["status"] = "error"
        cycle["error"] = str(error)[:1000]
    elif not symbol:
        cycle["status"] = "idle_no_selection"
    elif not cycle["validation"]["same_selection"]:
        cycle["status"] = "selection_changed_during_cycle"
    elif fatigue_fresh and smc_fresh:
        cycle["status"] = "verified"
    else:
        cycle["status"] = "incomplete"
    state["last_cycle"] = cycle


signal.signal(signal.SIGINT, _shutdown)
signal.signal(signal.SIGTERM, _shutdown)


def main():
    if not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID"):
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in repository Actions secrets")
    state = load_state()
    listener = threading.Thread(
        target=_telegram_listener_loop,
        args=(state,),
        name="telegram-listener",
        daemon=True,
    )
    listener.start()
    LOG.info("Dedicated Telegram listener started; scan loop is independent")
    started = time.monotonic()
    next_scan = 0.0
    next_audit_publish = time.monotonic() + AUDIT_PUBLISH_SECONDS
    while RUNNING and time.monotonic() - started < MAX_RUNTIME:
        now = time.monotonic()
        if now >= next_scan:
            selection = dict(state.get("selection") or {})
            _record_cycle_start(state, selection)
            save_state(state)
            cycle_error = None
            if selection.get("symbol") and selection.get("timeframe"):
                try:
                    scan_selected(state, save_state, LOCK)
                except Exception as exc:
                    cycle_error = exc
                    LOG.exception("Selected SMC scan failed")
                    try:
                        send_message(f"⚠️ خطای پایش {selection.get('symbol')} {selection.get('timeframe')}: {str(exc)[:1200]}")
                    except Exception:
                        LOG.exception("Could not send scan error to Telegram")
            _record_cycle_finish(state, cycle_error)
            save_state(state)
            LOG.info("AUDIT_CYCLE %s", json.dumps(state["last_cycle"], ensure_ascii=False, sort_keys=True))
            next_scan = time.monotonic() + SCAN_SECONDS
        if time.monotonic() >= next_audit_publish:
            _publish_audit_checkpoint()
            next_audit_publish = time.monotonic() + AUDIT_PUBLISH_SECONDS
        time.sleep(0.25)
    LOG.info("Runtime window ended; state will be committed by GitHub Actions")


if __name__ == "__main__":
    main()
