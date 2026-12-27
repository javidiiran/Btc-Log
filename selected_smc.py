"""Single selected-symbol runner around the Scanner-1 SMC breakout engine.

The Order Block extraction and first-post-creation breakout logic are imported
unchanged from Scanner-1. Only the timeframe selector and orchestration are
specific to this application.
"""
import json
import logging
import time
from datetime import datetime, timezone

from config import TELEGRAM_CHAT_ID
from indicators.macd import calculate_macd
from indicators.technical_ratings import calculate_technical_ratings
from services.market_data import get_candles, get_rating_candles
from services.telegram import send_message, _post
import services.smc_breakout as source_smc

LOG = logging.getLogger("alarm_coin.selected_smc")
TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h", "1d")
TF_INTERVAL_MS = {
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
}


def _format_time(timestamp):
    return datetime.fromtimestamp(timestamp / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _macd_state(symbol, timeframe):
    candles = get_candles(symbol=symbol, timeframe=timeframe, limit=300, closed_only=True)
    closes = [float(row["close"]) for row in candles]
    if len(closes) < 34:
        return "ناموجود"
    line, signal, _ = calculate_macd(closes)
    if line[-1] > signal[-1]:
        return "🟢 صعودی"
    if line[-1] < signal[-1]:
        return "🔴 نزولی"
    return "⚪ خنثی"


def build_report(event, timeframe):
    symbol = event["symbol"]
    ratings = {}
    macd = {}
    for tf in TIMEFRAMES:
        try:
            ratings[tf] = calculate_technical_ratings(get_rating_candles(symbol, tf))
        except Exception as exc:
            LOG.warning("%s rating %s unavailable: %s", symbol, tf, exc)
            ratings[tf] = None
        try:
            macd[tf] = _macd_state(symbol, tf)
        except Exception as exc:
            LOG.warning("%s MACD %s unavailable: %s", symbol, tf, exc)
            macd[tf] = "ناموجود"

    def rating_mark(value):
        label = str((value or {}).get("all_rating", "UNAVAILABLE")).upper()
        if label in ("BUY", "STRONG_BUY"):
            return "🟢"
        if label in ("SELL", "STRONG_SELL"):
            return "🔴"
        if label == "NEUTRAL":
            return "⚪"
        return "⚫"

    direction = event["direction"]
    marker = "🟢" if direction == "BUY" else "🔴"
    lines = [
        "📦 گزارش شکست معتبر SMC",
        f"ارز: {symbol}",
        f"تایم‌فریم شکست: {timeframe}",
        f"جهت شکست: {marker} {direction}",
        f"قیمت بسته‌شدن شکست: {event['close']:.10g}",
        f"محدوده Order Block: {event['low']:.10g} تا {event['high']:.10g}",
        f"نوع ساختار: {event['kind']}",
        f"زمان کندل شکست: {_format_time(event['candle_time'])}",
        "",
        "📊 Technical Rating (ALL)",
        "  ".join(f"{tf}:{rating_mark(ratings[tf])}" for tf in TIMEFRAMES),
        "",
        "📉 MACD",
        "  ".join(f"{tf}:{macd[tf]}" for tf in TIMEFRAMES),
        "",
        "ریت تکنیکال و MACD صرفاً اطلاعات تکمیلی هستند و در منطق تشخیص شکست دخالت ندارند.",
        "منبع تشخیص: موتور SMC اسکنر ۱؛ فقط کندل‌های بسته‌شده.",
    ]
    return "\n".join(lines)


def scan_selected(state, save_state, state_lock):
    selection = state.get("selection") or {}
    symbol = str(selection.get("symbol", "")).upper()
    timeframe = selection.get("timeframe")
    if not symbol or timeframe not in TF_INTERVAL_MS:
        return False

    # The SMC algorithm itself is retained verbatim. These module-level
    # settings select the candle interval consumed by its existing functions.
    previous_tf = source_smc.TF
    previous_interval = source_smc.INTERVAL_MS
    source_smc.TF = timeframe
    source_smc.INTERVAL_MS = TF_INTERVAL_MS[timeframe]
    source_smc.LOG.info("Selected-only SMC scan: %s %s", symbol, timeframe)
    try:
        event = source_smc._scan_symbol(symbol, lookback=1)
    finally:
        source_smc.TF = previous_tf
        source_smc.INTERVAL_MS = previous_interval
    if not event:
        return False

    event_key = f"{symbol}:{timeframe}:{event['event_id']}"
    smc_state = state.setdefault("smc", {})
    last_alerted = smc_state.setdefault("last_alerted_event", {})
    if last_alerted.get(f"{symbol}:{timeframe}") == event_key:
        LOG.info("Duplicate SMC event suppressed: %s", event_key)
        return False

    report = build_report(event, timeframe)
    markup = {"inline_keyboard": [[{"text": "انتخاب ارز", "callback_data": "choose_coin:0"}]]}
    _post("sendMessage", data={
        "chat_id": TELEGRAM_CHAT_ID,
        "text": report,
        "reply_markup": json.dumps(markup, ensure_ascii=False),
    })
    with state_lock:
        smc_state = state.setdefault("smc", {})
        smc_state.setdefault("last_alerted_event", {})[f"{symbol}:{timeframe}"] = event_key
        smc_state.setdefault("last_alerted_at", {})[f"{symbol}:{timeframe}"] = int(time.time() * 1000)
        save_state(state)
    LOG.info("Delivered SMC breakout report for %s %s (%s)", symbol, timeframe, event["direction"])
    return True
