"""Telegram controls for independently enabling and managing Kraken symbols."""
import json
import logging
import requests

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from services.market_data import get_all_tradeable_symbols
from services.telegram import _post

LOG = logging.getLogger("alarm_coin.telegram_control")
API = "https://api.telegram.org"
TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h", "12h", "1d")
PAGE_SIZE = 20


def _allowed(chat_id):
    return str(chat_id) == str(TELEGRAM_CHAT_ID)


def _coin_configs(state):
    coins = state.setdefault("coins", {})
    legacy = state.get("selection") or {}
    if legacy.get("symbol") and legacy.get("timeframe"):
        coins.setdefault(str(legacy["symbol"]).upper(), {"enabled": True, "timeframe": legacy["timeframe"]})
    return coins


def _selection_markup(page=0, symbol=None):
    return {"inline_keyboard": [
        [{"text": "➕ انتخاب / فعال‌سازی ارز", "callback_data": "choose_coin:0"}],
        [{"text": "🗑 حذف ارز از چرخه اسکن", "callback_data": "action:remove:0"}],
        [{"text": "📋 آخرین وضعیت", "callback_data": "action:status:0"}],
    ]}


def _edit_control(chat_id, message_id, text, markup):
    return _post("editMessageText", data={"chat_id": chat_id, "message_id": message_id,
        "text": text, "reply_markup": json.dumps(markup, ensure_ascii=False)})


def _send_selection_button(state=None):
    state = state or {}
    active = [s for s, c in _coin_configs(state).items() if c.get("enabled")]
    result = _post("sendMessage", data={"chat_id": TELEGRAM_CHAT_ID,
        "text": ("کنترل چندارزی اسکنر فعال است؛ سبز = فعال و قرمز = غیرفعال. "
                 f"تعداد ارزهای فعال: {len(active)}"),
        "reply_markup": json.dumps(_selection_markup(), ensure_ascii=False)})
    _show_coins(0, state=state)
    return result


def _show_coins(page=0, chat_id=None, message_id=None, state=None, mode="toggle"):
    state = state or {}
    configs = _coin_configs(state)
    if mode == "remove":
        symbols = sorted(s for s, c in configs.items() if c.get("enabled"))
        title = "برای حذف از چرخه اسکن، ارز فعال را انتخاب کنید:"
    elif mode == "status":
        symbols = sorted(set(configs) | set((state.get("coin_states") or {}).keys()))
        title = "برای دریافت آخرین وضعیت ذخیره‌شده، ارز را انتخاب کنید:"
    else:
        symbols = sorted(set(get_all_tradeable_symbols()))
        title = "برای فعال/غیرفعال‌کردن، دکمه مستقل همان ارز را بزنید:"
    if not symbols:
        message, markup = "ارزی در این فهرست وجود ندارد.", _selection_markup()
        if message_id:
            _edit_control(chat_id, message_id, message, markup)
        else:
            _post("sendMessage", data={"chat_id": chat_id or TELEGRAM_CHAT_ID, "text": message,
                "reply_markup": json.dumps(markup, ensure_ascii=False)})
        return
    page_count = (len(symbols) + PAGE_SIZE - 1) // PAGE_SIZE
    page = max(0, min(int(page), page_count - 1))
    chunk = symbols[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    rows = []
    for i in range(0, len(chunk), 2):
        row = []
        for symbol in chunk[i:i + 2]:
            active = bool(configs.get(symbol, {}).get("enabled"))
            if mode == "remove":
                label, callback = f"🗑 {symbol}", f"remove_coin:{symbol}"
            elif mode == "status":
                label, callback = f"📋 {symbol}", f"status_coin:{symbol}"
            else:
                label, callback = f"{'🟢' if active else '🔴'} {symbol}", f"toggle_coin:{symbol}"
            row.append({"text": label, "callback_data": callback})
        rows.append(row)
    prefix = "choose_coin" if mode == "toggle" else f"action:{mode}"
    nav = []
    if page:
        nav.append({"text": "⬅️ قبلی", "callback_data": f"{prefix}:{page-1}"})
    if page + 1 < page_count:
        nav.append({"text": "بعدی ➡️", "callback_data": f"{prefix}:{page+1}"})
    if nav:
        rows.append(nav)
    rows.append([{"text": "بازگشت به کنترل", "callback_data": "controls"}])
    text = f"{title}\nصفحه {page+1} از {page_count}"
    markup = {"inline_keyboard": rows}
    if message_id:
        _edit_control(chat_id, message_id, text, markup)
    else:
        _post("sendMessage", data={"chat_id": chat_id or TELEGRAM_CHAT_ID, "text": text,
            "reply_markup": json.dumps(markup, ensure_ascii=False)})


def _show_timeframes(symbol, chat_id=None, message_id=None):
    rows = [[{"text": tf, "callback_data": f"tf:{symbol}:{tf}"} for tf in TIMEFRAMES]]
    text = f"ارز: {symbol}\nتایم‌فریم SMC را برای فعال‌سازی انتخاب کنید؛ خستگی مستقل همیشه 1h است."
    markup = {"inline_keyboard": rows}
    if message_id:
        _edit_control(chat_id, message_id, text, markup)
    else:
        _post("sendMessage", data={"chat_id": chat_id or TELEGRAM_CHAT_ID, "text": text,
            "reply_markup": json.dumps(markup, ensure_ascii=False)})


def _run_background(target, *args, name):
    from threading import Thread
    def runner():
        try:
            target(*args)
        except Exception:
            LOG.exception("Background Telegram action failed: %s", name)
    Thread(target=runner, name=name, daemon=True).start()


def _get_updates(offset):
    response = requests.get(f"{API}/bot{TELEGRAM_BOT_TOKEN}/getUpdates",
        params={"timeout": 20, "offset": offset,
                "allowed_updates": json.dumps(["message", "callback_query"])}, timeout=25)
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
        callback, message = update.get("callback_query"), update.get("message")
        chat_id = callback.get("message", {}).get("chat", {}).get("id") if callback else (
            message.get("chat", {}).get("id") if message else None)
        if not _allowed(chat_id):
            continue
        if message and str(message.get("text", "")).strip() in ("/start", "/choose", "انتخاب ارز"):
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
            if data == "controls":
                _edit_control(chat_id, message_id, "کنترل چندارزی اسکنر:", _selection_markup())
            elif data in ("latest_status", "action:status:0"):
                _show_coins(0, chat_id, message_id, state, "status")
            elif data in ("remove_selected", "action:remove:0"):
                _show_coins(0, chat_id, message_id, state, "remove")
            elif data.startswith("action:"):
                _, mode, page = data.split(":", 2)
                _show_coins(int(page), chat_id, message_id, state, mode)
            elif data.startswith("choose_coin:"):
                _show_coins(int(data.split(":", 1)[1]), chat_id, message_id, state, "toggle")
            elif data.startswith("toggle_coin:"):
                symbol = data.split(":", 1)[1].upper()
                if symbol not in set(get_all_tradeable_symbols()):
                    _edit_control(chat_id, message_id, "این نماد دیگر قابل معامله نیست.", _selection_markup())
                    continue
                configs = _coin_configs(state)
                config = configs.get(symbol, {})
                if config.get("enabled"):
                    config["enabled"] = False
                    configs[symbol] = config
                    save_state(state)
                    _edit_control(chat_id, message_id, f"🔴 {symbol} غیرفعال شد؛ اسکن آن متوقف شد.",
                        {"inline_keyboard": [[{"text": "بازگشت به فهرست ارزها", "callback_data": "choose_coin:0"}]]})
                elif config.get("timeframe"):
                    config["enabled"] = True
                    configs[symbol] = config
                    save_state(state)
                    _edit_control(chat_id, message_id, f"🟢 {symbol} فعال شد؛ در چرخه بعدی اسکن می‌شود.",
                        {"inline_keyboard": [[{"text": "بازگشت به فهرست ارزها", "callback_data": "choose_coin:0"}]]})
                else:
                    state["selection_pending_symbol"] = symbol
                    save_state(state)
                    _show_timeframes(symbol, chat_id, message_id)
            elif data.startswith("tf:"):
                _, symbol, timeframe = data.split(":", 2)
                symbol = symbol.upper()
                if timeframe not in TIMEFRAMES or state.get("selection_pending_symbol") != symbol:
                    _edit_control(chat_id, message_id, "درخواست فعال‌سازی منقضی شده؛ دوباره ارز را انتخاب کنید.",
                                  _selection_markup())
                    continue
                _coin_configs(state)[symbol] = {"enabled": True, "timeframe": timeframe}
                state.pop("selection_pending_symbol", None)
                state["selection"] = {"symbol": symbol, "timeframe": timeframe}
                save_state(state)
                _edit_control(chat_id, message_id, f"🟢 {symbol} فعال شد | SMC: {timeframe} | خستگی: 1h",
                    {"inline_keyboard": [[{"text": "فهرست ارزها", "callback_data": "choose_coin:0"}]]})
                from selected_smc import send_selection_report
                _run_background(send_selection_report, symbol, timeframe, name=f"telegram-selection-{symbol}")
            elif data.startswith("remove_coin:"):
                symbol = data.split(":", 1)[1].upper()
                config = _coin_configs(state).get(symbol)
                if not config or not config.get("enabled"):
                    _edit_control(chat_id, message_id, f"{symbol} در چرخه اسکن فعال نیست.", _selection_markup())
                    continue
                config["enabled"] = False
                _coin_configs(state)[symbol] = config
                save_state(state)
                _edit_control(chat_id, message_id, f"🗑 {symbol} از چرخه اسکن حذف شد.", _selection_markup())
                LOG.info("Removed %s from scan cycle", symbol)
            elif data.startswith("status_coin:"):
                symbol = data.split(":", 1)[1].upper()
                snapshot = (state.get("coin_states") or {}).get(symbol)
                if not snapshot:
                    snapshot = {"selection": {"symbol": symbol,
                        "timeframe": (_coin_configs(state).get(symbol) or {}).get("timeframe")}}
                else:
                    from copy import deepcopy
                    snapshot = deepcopy(snapshot)
                if not (snapshot.get("selection") or {}).get("symbol"):
                    snapshot["selection"] = {"symbol": symbol,
                        "timeframe": (_coin_configs(state).get(symbol) or {}).get("timeframe")}
                from selected_smc import send_latest_status_report
                _run_background(send_latest_status_report, snapshot, name=f"telegram-latest-{symbol}")
        except Exception:
            LOG.exception("Telegram multi-coin callback failed")
    return offset


def send_startup_prompt(state=None):
    return _send_selection_button(state)
