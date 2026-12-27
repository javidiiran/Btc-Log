#!/usr/bin/env python3
"""Telegram-controlled, single-symbol Kraken Futures SMC monitor."""
import json
import logging
import os
import signal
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


def _default_state():
    return {"version": 1, "selection": {}, "smc": {"last_alerted_event": {}, "last_alerted_at": {}}}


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


signal.signal(signal.SIGINT, _shutdown)
signal.signal(signal.SIGTERM, _shutdown)


def main():
    if not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID"):
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in repository Actions secrets")
    state = load_state()
    try:
        send_startup_prompt()
    except Exception:
        LOG.exception("Could not send startup selection button")
    offset = 0
    started = time.monotonic()
    next_scan = 0.0
    while RUNNING and time.monotonic() - started < MAX_RUNTIME:
        try:
            offset = poll_once(offset, state, save_state)
        except Exception:
            LOG.exception("Telegram polling failed; retrying")
            time.sleep(3)
        now = time.monotonic()
        if now >= next_scan:
            selection = state.get("selection") or {}
            if selection.get("symbol") and selection.get("timeframe"):
                try:
                    scan_selected(state, save_state, LOCK)
                except Exception as exc:
                    LOG.exception("Selected SMC scan failed")
                    try:
                        send_message(f"⚠️ خطای پایش {selection.get('symbol')} {selection.get('timeframe')}: {str(exc)[:1200]}")
                    except Exception:
                        LOG.exception("Could not send scan error to Telegram")
            next_scan = now + SCAN_SECONDS
    LOG.info("Runtime window ended; state will be committed by GitHub Actions")


if __name__ == "__main__":
    main()
