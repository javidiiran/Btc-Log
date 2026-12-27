"""Telegram coin/timeframe selector attached to the latest report message."""
import json
import logging
import requests

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from services.market_data import get_all_tradeable_symbols
from services.telegram import _post

LOG = logging.getLogger("alarm_coin.telegram_control")
API = "https://api.telegram.org"
TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h", "12h", "1d")
PAGE_SIZE = 24


def _allowed(chat_id):
    return str(chat_id) == str(TELEGRAM_CHAT_ID)


def _selection_markup(page=0, symbol=None):
    rows = [[{"text": "انتخاب ارز", "callback_data": f"choose_coin:{page}"}]]
    # Always show this control; resolve the active symbol at click time if needed.
    rows.append([{"text": "🗑 حذف ارز از چرخه اسکن", "callback_data": f"remove_coin:{symbol}" if symbol else "remove_selected"}])
    rows.append([{"text": "📋 آخرین وضعیت", "callback_data": "latest_status"}])
    return {"inline_keyboard": rows}


def _remove_markup(symbol, include_choose=True):
    rows = []
    if include_choose:
        rows.append([{"text": "انتخاب ارز", "callback_data": "choose_coin:0"}])
    rows.append([{"text": "🗑 حذف ارز از چرخه اسکن", "callback_data": f"remove_coin:{symbol}"}])
    return {"inline_keyboard": rows}


def _send_selection_button(state=None):
    # Publish controls immediately on startup and on /start, not only after reports.
    selection = (state or {}).get("selection") or {}
    symbol = str(selection.get("symbol", "")).upper() or None
    if symbol:
        message = f"کنترل پایش فعال | ارز: {symbol} | SMC: {selection.get('timeframe', 'نامشخص')}"
    else:
        message = "هنوز ارزی برای پایش انتخاب نشده است. برای شروع، ارز را انتخاب کنید."
    return _post("sendMessage", data={
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "reply_markup": json.dumps(_selection_markup(symbol=symbol), ensure_ascii=False),
    })


def _edit_control(chat_id, message_id, text, markup):
    return _post("editMessageText", data={
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "reply_markup": json.dumps(markup, ensure_ascii=False),
    })


def _show_coins(page=0, chat_id=None, message_id=None):
    symbols = get_all_tradeable_symbols()
    if not symbols:
        text = "در حال حاضر نماد قابل معامله‌ای از Kraken دریافت نشد."
        if message_id:
            _edit_control(chat_id, message_id, text, _selection_markup())
        else:
            _post("sendMessage", data={"chat_id": chat_id or TELEGRAM_CHAT_ID, "text": text,
                                       "reply_markup": json.dumps(_selection_markup(), ensure_ascii=False)})
        return
    page_count = (len(symbols) + PAGE_SIZE - 1) // PAGE_SIZE
    page = max(0, min(int(page), page_count - 1))
    start = page * PAGE_SIZE
    rows = []
    chunk = symbols[start:start + PAGE_SIZE]
    for index in range(0, len(chunk), 2):
        rows.append([{"text": symbol, "callback_data": "coin:" + symbol}
                     for symbol in chunk[index:index + 2]])
    nav = []
    if page > 0:
        nav.append({"text": "⬅️ قبلی", "callback_data": f"choose_coin:{page-1}"})
    if page + 1 < page_count:
        nav.append({"text": "بعدی ➡️", "callback_data": f"choose_coin:{page+1}"})
    if nav:
        rows.append(nav)
    text = f"ارز را انتخاب کنید (صفحه {page+1} از {page_count}):"
    markup = {"inline_keyboard": rows}
    if message_id:
        _edit_control(chat_id, message_id, text, markup)
    else:
        _post("sendMessage", data={"chat_id": chat_id or TELEGRAM_CHAT_ID, "text": text,
                                   "reply_markup": json.dumps(markup, ensure_ascii=False)})


def _show_timeframes(symbol, chat_id=None, message_id=None):
    rows = [[{"text": tf, "callback_data": f"tf:{symbol}:{tf}"} for tf in TIMEFRAMES]]
    text = f"ارز انتخاب‌شده: {symbol}\nتایم‌فریم شکست SMC را انتخاب کنید؛ خستگی مستقل همیشه روی ۱ ساعت بررسی می‌شود:"
    markup = {"inline_keyboard": rows}
    if message_id:
        _edit_control(chat_id, message_id, text, markup)
    else:
        _post("sendMessage", data={"chat_id": chat_id or TELEGRAM_CHAT_ID, "text": text,
                                   "reply_markup": json.dumps(markup, ensure_ascii=False)})


def _run_background(target, *args, name):
    """Run slow report rendering outside the long-poll callback loop."""
    from threading import Thread

    def runner():
        try:
            target(*args)
        except Exception:
            LOG.exception("Background Telegram action failed: %s", name)

    Thread(target=runner, name=name, daemon=True).start()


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
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        raise RuntimeError("Telegram bot token/chat id is not configured")
    updates = _get_updates(offset)
    for update in updates:
        offset = max(offset, int(update["update_id"]) + 1)
        callback = update.get("callback_query")
        message = update.get("message")
        chat_id = callback.get("message", {}).get("chat", {}).get("id") if callback else (
            message.get("chat", {}).get("id") if message else None)
        if not _allowed(chat_id):
            continue
        if message:
            text = str(message.get("text", "")).strip()
            if text in ("/start", "/choose", "انتخاب ارز"):
                _send_selection_button(state)
        if not callback:
            continue
        data = str(callback.get("data", ""))
        source_message = callback.get("message", {})
        message_id = source_message.get("message_id")
        try:
            _post("answerCallbackQuery", data={"callback_query_id": callback["id"]})
        except Exception:
            LOG.exception("Could not acknowledge Telegram callback")
        try:
            if data == "latest_status":
                from copy import deepcopy
                from selected_smc import send_latest_status_report
                snapshot = deepcopy(state)
                _run_background(send_latest_status_report, snapshot, name="telegram-latest-status")
            elif data.startswith("choose_coin:"):
                _show_coins(int(data.split(":", 1)[1]), chat_id, message_id)
            elif data.startswith("coin:"):
                symbol = data.split(":", 1)[1].upper()
                if symbol not in set(get_all_tradeable_symbols()):
                    _edit_control(chat_id, message_id,
                                  "این نماد دیگر قابل معامله نیست؛ دوباره ارز را انتخاب کنید.",
                                  _selection_markup())
                    continue
                state["selection_pending_symbol"] = symbol
                state["selection"] = {}
                save_state(state)
                _show_timeframes(symbol, chat_id, message_id)
            elif data == "remove_selected" or data.startswith("remove_coin:"):
                current = state.get("selection") or {}
                current_symbol = str(current.get("symbol", "")).upper()
                symbol = current_symbol if data == "remove_selected" else data.split(":", 1)[1].upper()
                if not current_symbol:
                    _edit_control(chat_id, message_id,
                                  "⏸️ هیچ ارزی در حال حاضر در چرخه اسکن فعال نیست.",
                                  _selection_markup())
                    continue
                if current_symbol != symbol:
                    _edit_control(chat_id, message_id,
                                  f"این دکمه مربوط به {symbol} است، اما این ارز دیگر انتخاب فعال نیست.",
                                  _selection_markup(symbol=current_symbol))
                    continue
                state["selection"] = {}
                if str(state.get("selection_pending_symbol", "")).upper() == symbol:
                    state.pop("selection_pending_symbol", None)
                save_state(state)
                _edit_control(chat_id, message_id,
                              f"🗑 {symbol} از چرخه اسکن و گزارش حذف شد. پایش متوقف است.",
                              _selection_markup())
                LOG.info("Selected symbol removed from monitoring: %s", symbol)
            elif data.startswith("tf:"):
                _, symbol, timeframe = data.split(":", 2)
                symbol = symbol.upper()
                if timeframe not in TIMEFRAMES:
                    continue
                if state.get("selection_pending_symbol") != symbol:
                    _edit_control(chat_id, message_id,
                                  "انتخاب ارز منقضی شده است؛ دوباره ارز را انتخاب کنید.",
                                  _selection_markup())
                    continue
                previous = state.get("selection", {})
                state["selection"] = {"symbol": symbol, "timeframe": timeframe}
                state.pop("selection_pending_symbol", None)
                state.setdefault("smc", {}).setdefault("last_alerted_event", {})
                save_state(state)
                _edit_control(
                    chat_id, message_id,
                    f"✅ انتخاب ثبت شد: {symbol} | SMC: {timeframe}\nخستگی مستقل: 1h\nهر گزارش، آخرین وضعیت موتور دیگر را نیز پیوست می‌کند.",
                    {"inline_keyboard": []},
                )
                from selected_smc import send_selection_report
                _run_background(send_selection_report, symbol, timeframe,
                                 name="telegram-selection-report")
                LOG.info("Selection changed from %s to %s", previous, state["selection"])
        except Exception:
            LOG.exception("Telegram selection callback failed")
    return offset


def send_startup_prompt(state=None):
    return _send_selection_button(state)
