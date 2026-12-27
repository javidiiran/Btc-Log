"""Telegram coin/timeframe selector for the single-symbol SMC monitor."""
import json
import logging
import time
import requests

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from services.market_data import get_all_tradeable_symbols
from services.telegram import _post

LOG = logging.getLogger("alarm_coin.telegram_control")
API = "https://api.telegram.org"

TIMEFRAMES = ("15m", "30m", "1h")
PAGE_SIZE = 24


def _allowed(chat_id):
    return str(chat_id) == str(TELEGRAM_CHAT_ID)


def _send_selection_button():
    markup = {"inline_keyboard": [[{"text": "انتخاب ارز", "callback_data": "choose_coin:0"}]]}
    _post("sendMessage", data={
        "chat_id": TELEGRAM_CHAT_ID,
        "text": "برای شروع پایش اختصاصی شکست SMC، ارز موردنظر را انتخاب کنید.",
        "reply_markup": json.dumps(markup, ensure_ascii=False),
    })


def _show_coins(page=0, chat_id=None):
    symbols = get_all_tradeable_symbols()
    if not symbols:
        _post("sendMessage", data={"chat_id": chat_id or TELEGRAM_CHAT_ID,
                                   "text": "در حال حاضر نماد قابل معامله‌ای از Kraken دریافت نشد."})
        return
    page_count = (len(symbols) + PAGE_SIZE - 1) // PAGE_SIZE
    page = max(0, min(int(page), page_count - 1))
    start = page * PAGE_SIZE
    rows = []
    chunk = symbols[start:start + PAGE_SIZE]
    for index in range(0, len(chunk), 2):
        row = []
        for symbol in chunk[index:index + 2]:
            row.append({"text": symbol, "callback_data": "coin:" + symbol})
        rows.append(row)
    nav = []
    if page > 0:
        nav.append({"text": "⬅️ قبلی", "callback_data": f"choose_coin:{page-1}"})
    if page + 1 < page_count:
        nav.append({"text": "بعدی ➡️", "callback_data": f"choose_coin:{page+1}"})
    if nav:
        rows.append(nav)
    _post("sendMessage", data={
        "chat_id": chat_id or TELEGRAM_CHAT_ID,
        "text": f"ارز را انتخاب کنید (صفحه {page+1} از {page_count}):",
        "reply_markup": json.dumps({"inline_keyboard": rows}, ensure_ascii=False),
    })


def _show_timeframes(symbol, chat_id=None):
    rows = [[{"text": tf, "callback_data": f"tf:{symbol}:{tf}"} for tf in TIMEFRAMES]]
    _post("sendMessage", data={
        "chat_id": chat_id or TELEGRAM_CHAT_ID,
        "text": f"ارز انتخاب‌شده: {symbol}\nحالا تایم‌فریم پایش SMC را انتخاب کنید:",
        "reply_markup": json.dumps({"inline_keyboard": rows}, ensure_ascii=False),
    })


def _get_updates(offset):
    response = requests.get(
        f"{API}/bot{TELEGRAM_BOT_TOKEN}/getUpdates",
        params={"timeout": 20, "offset": offset, "allowed_updates": json.dumps(["message", "callback_query"])},
        timeout=25,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description", "Telegram getUpdates failed"))
    return payload.get("result", [])


def poll_once(offset, state, save_state):
    """Process one Telegram update batch. Returns the next update offset."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise RuntimeError("Telegram bot token/chat id is not configured")
    updates = _get_updates(offset)
    for update in updates:
        offset = max(offset, int(update["update_id"]) + 1)
        callback = update.get("callback_query")
        message = update.get("message")
        chat_id = None
        if callback:
            chat_id = callback.get("message", {}).get("chat", {}).get("id")
        elif message:
            chat_id = message.get("chat", {}).get("id")
        if not _allowed(chat_id):
            continue
        if message:
            text = str(message.get("text", "")).strip()
            if text in ("/start", "/choose", "انتخاب ارز"):
                _send_selection_button()
        if not callback:
            continue
        data = str(callback.get("data", ""))
        try:
            _post("answerCallbackQuery", data={"callback_query_id": callback["id"]})
        except Exception:
            LOG.exception("Could not acknowledge Telegram callback")
        try:
            if data.startswith("choose_coin:"):
                _show_coins(int(data.split(":", 1)[1]), chat_id)
            elif data.startswith("coin:"):
                symbol = data.split(":", 1)[1].upper()
                available = set(get_all_tradeable_symbols())
                if symbol not in available:
                    _post("sendMessage", data={"chat_id": chat_id, "text": "این نماد دیگر در فهرست بازارهای قابل معامله نیست؛ دوباره انتخاب کنید."})
                    _send_selection_button()
                    continue
                state["selection_pending_symbol"] = symbol
                state["selection"] = {}  # Stop the previous symbol immediately while the new timeframe is chosen.
                save_state(state)
                _show_timeframes(symbol, chat_id)
            elif data.startswith("tf:"):
                _, symbol, timeframe = data.split(":", 2)
                symbol = symbol.upper()
                if timeframe not in TIMEFRAMES:
                    continue
                if state.get("selection_pending_symbol") != symbol:
                    _post("sendMessage", data={"chat_id": chat_id, "text": "انتخاب ارز منقضی شده است؛ دوباره از دکمه انتخاب ارز شروع کنید."})
                    _send_selection_button()
                    continue
                previous = state.get("selection", {})
                state["selection"] = {"symbol": symbol, "timeframe": timeframe}
                state.pop("selection_pending_symbol", None)
                state.setdefault("smc", {}).setdefault("last_alerted_event", {})
                save_state(state)
                _post("sendMessage", data={
                    "chat_id": chat_id,
                    "text": (f"✅ پایش فعال شد\nارز: {symbol}\nتایم‌فریم: {timeframe}\n"
                             "فقط همین ارز و همین تایم‌فریم بررسی می‌شود. انتخاب جدید، پایش قبلی را جایگزین می‌کند."),
                })
                LOG.info("Selection changed from %s to %s", previous, state["selection"])
        except Exception:
            LOG.exception("Telegram selection callback failed")
    return offset


def send_startup_prompt():
    _send_selection_button()
