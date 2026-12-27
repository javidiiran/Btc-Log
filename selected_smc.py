"""Single selected-symbol runner around the Scanner-1 SMC breakout engine.

The Order Block extraction and first-post-creation breakout logic are imported
unchanged from Scanner-1. Only the timeframe selector and orchestration are
specific to this application.
"""
import json
import logging
import time
import tempfile
from pathlib import Path
from datetime import datetime, timezone

from config import TELEGRAM_CHAT_ID
from indicators.nexus_technical_ratings import fetch_technical_ratings, fetch_technical_macd, TV_INTERVAL_COLUMNS
from services.market_data import get_candles
from services.nexus_charts import render_asset_chart
from services.telegram import send_message, send_media_group, _post
import services.smc_breakout as source_smc
from fatigue_guard import evaluate_hourly_fatigue

LOG = logging.getLogger("alarm_coin.selected_smc")
TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h", "1d")
TF_INTERVAL_MS = {
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "12h": 43_200_000,
    "1d": 86_400_000,
}


def _format_time(timestamp):
    value = int(timestamp)
    if value < 946684800000:
        return "زمان نامعتبر (timestamp قدیمی/غیرواقعی)"
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _selection_matches(state, symbol, timeframe=None):
    """Match the selected symbol, and optionally its SMC timeframe.

    Hourly fatigue intentionally omits timeframe because it is always 1H,
    independently of the timeframe selected for SMC.
    """
    selection = state.get("selection") or {}
    if not selection:
        return False
    matches_symbol = str(selection.get("symbol", "")).upper() == str(symbol).upper()
    return matches_symbol and (timeframe is None or selection.get("timeframe") == timeframe)


def _rating_circle(value):
    return {"BULLISH": "🟢", "BEARISH": "🔴", "NEUTRAL": "⚪"}.get(value, "⚫")


def _indicator_snapshot(symbol):
    ratings_payload = fetch_technical_ratings([symbol]).get(symbol, {})
    macd_payload = fetch_technical_macd(symbol)
    ratings = ratings_payload.get("ratings", {})
    macd = macd_payload.get("timeframes", {})
    rating_line = "  ".join(
        f"{tf}:{_rating_circle(ratings.get(tf))}" for tf in TIMEFRAMES
    )
    macd_line = "  ".join(
        f"{tf}:{_rating_circle((macd.get(tf) or {}).get('direction'))}"
        for tf in TIMEFRAMES
    )
    return ratings, macd, rating_line, macd_line


def _send_nexus_charts(symbol):
    """Render the two canonical NEXUS charts: selected asset and BTC."""
    btc = "PF_XBTUSD"
    asset_h1 = get_candles(symbol, "1h", limit=480, closed_only=True)
    asset_m30 = get_candles(symbol, "30m", limit=480, closed_only=True)
    asset_m15 = get_candles(symbol, "15m", limit=480, closed_only=True)
    if symbol == btc:
        btc_h1, btc_m30, btc_m15 = asset_h1, asset_m30, asset_m15
    else:
        btc_h1 = get_candles(btc, "1h", limit=480, closed_only=True)
        btc_m30 = get_candles(btc, "30m", limit=480, closed_only=True)
        btc_m15 = get_candles(btc, "15m", limit=480, closed_only=True)

    asset_png = render_asset_chart(
        symbol, asset_h1, asset_m30, asset_m15,
        btc_candles_1h=btc_h1, btc_candles_30m=btc_m30,
    )
    btc_png = render_asset_chart(
        btc, btc_h1, btc_m30, btc_m15,
        btc_candles_1h=btc_h1, btc_candles_30m=btc_m30,
    )
    with tempfile.TemporaryDirectory(prefix="alarm-coin-charts-") as directory:
        asset_path = Path(directory) / "asset.png"
        btc_path = Path(directory) / "bitcoin.png"
        asset_path.write_bytes(asset_png)
        btc_path.write_bytes(btc_png)
        send_media_group([
            {"path": str(asset_path), "caption": f"NEXUS | {symbol}"},
            {"path": str(btc_path), "caption": "NEXUS | PF_XBTUSD (BTC)"},
        ])


def _send_report(text, symbol, attach_button=True):
    """Send report text first, then the two canonical NEXUS charts.

    The image pair is always the selected asset chart followed by the BTC
    chart. Both SMC-breakout and hourly-fatigue reports use this same path.
    """
    markup = {"inline_keyboard": []}
    if attach_button:
        markup["inline_keyboard"].append([{"text": "انتخاب ارز", "callback_data": "choose_coin:0"}])
    markup["inline_keyboard"].append([{"text": "🗑 حذف ارز از چرخه اسکن", "callback_data": f"remove_coin:{symbol}"}])
    markup["inline_keyboard"].append([{"text": "📋 آخرین وضعیت", "callback_data": "latest_status"}])
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text}
    if markup:
        payload["reply_markup"] = json.dumps(markup, ensure_ascii=False)
    result = _post("sendMessage", data=payload)
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("Telegram did not confirm delivery of the report text")
    _send_nexus_charts(symbol)
    return result

def _latest_other_status_lines(state, symbol, report_kind):
    lines = ["", "ℹ️ آخرین وضعیت موتور مستقل دیگر:"]
    if report_kind == "smc":
        fatigue = state.get("fatigue", {})
        for direction, label in (("bullish", "خستگی صعودی BUY"), ("bearish", "خستگی نزولی SELL")):
            item = fatigue.get(f"{symbol}:{direction}")
            if item:
                stamp = _format_time(item["candle_time"]) if item.get("candle_time") else "نامشخص"
                checked = _format_time(item["checked_at"]) if item.get("checked_at") else stamp
                score = item.get("score")
                score_text = f" | امتیاز: {score}/100" if score is not None else ""
                lines.append(f"{label}: {item.get('status', 'unknown')}{score_text} | آخرین بررسی: {checked}")
            else:
                lines.append(f"{label}: هنوز ارزیابی/ثبت نشده")
    else:
        monitor = state.get("smc", {}).get("monitor_status", {})
        if monitor:
            checked = _format_time(monitor["checked_at"]) if monitor.get("checked_at") else "نامشخص"
            label = {"no_break": "فعال؛ در آخرین بررسی شکست جدیدی نبود",
                     "break_detected": "فعال؛ شکست شناسایی شد"}.get(monitor.get("status"), monitor.get("status", "نامشخص"))
            lines.extend([f"وضعیت آخرین اسکن SMC ({monitor.get('timeframe', '؟')}): {label}",
                          f"زمان آخرین بررسی: {checked}"])
        else:
            lines.append("وضعیت اسکن SMC هنوز ثبت نشده است.")
        event = state.get("smc", {}).get("latest_event", {}).get(symbol)
        if event:
            stamp = _format_time(event["candle_time"]) if event.get("candle_time") else "نامشخص"
            lines.extend([f"آخرین شکست SMC: {event.get('direction')} در {event.get('timeframe')}",
                          f"زمان کندل شکست: {stamp}", f"نوع ساختار: {event.get('kind', 'نامشخص')}"])
    return lines

def build_report(event, timeframe, state=None):
    symbol = event["symbol"]
    _, _, rating_line, macd_line = _indicator_snapshot(symbol)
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
        "📊 Technical Rating (TradingView Recommend.All)",
        rating_line,
        "",
        "📉 MACD (TradingView)",
        macd_line,
        "",
        "ریت تکنیکال و MACD صرفاً اطلاعات تکمیلی هستند و در منطق تشخیص شکست دخالت ندارند.",
        "منبع تشخیص: موتور SMC اسکنر ۱؛ فقط کندل‌های بسته‌شده.",
    ]
    if state is not None:
        lines.extend(_latest_other_status_lines(state, symbol, "smc"))
    return "\n".join(lines)


def build_latest_status_report(state):
    """Build a manual snapshot of the latest selected-timeframe SMC break and 1H fatigue."""
    selection = state.get("selection") or {}
    symbol = str(selection.get("symbol", "")).upper()
    timeframe = selection.get("timeframe")
    if not symbol or timeframe not in TF_INTERVAL_MS:
        return "⏸️ هیچ ارز و تایم‌فریم معتبری برای پایش انتخاب نشده است."

    lines = [
        "📋 آخرین وضعیت ذخیره‌شده | گزارش دستی",
        f"ارز: {symbol}",
        f"تایم‌فریم SMC تنظیم‌شده: {timeframe}",
        "این گزارش فقط از آخرین چرخه ذخیره‌شده خوانده شده و اسکن تازه‌ای اجرا نمی‌کند.",
        "",
        f"📦 آخرین شکست SMC در تایم‌فریم {timeframe}",
    ]
    smc = state.get("smc", {})
    latest = smc.get("latest_event", {})
    event = latest.get(f"{symbol}:{timeframe}") or latest.get(symbol)
    if event and event.get("timeframe") == timeframe:
        stamp = _format_time(event["candle_time"]) if event.get("candle_time") else "نامشخص"
        lines.extend([
            f"جهت آخرین شکست: {event.get('direction', 'نامشخص')}",
            f"زمان کندل شکست: {stamp}",
            f"نوع ساختار: {event.get('kind', 'نامشخص')}",
            f"شناسه رویداد: {event.get('event_id', 'نامشخص')}",
        ])
    else:
        lines.append("برای این ارز و تایم‌فریم هنوز شکست معتبری ذخیره نشده است.")

    monitor = smc.get("monitor_status", {})
    if monitor.get("symbol") == symbol and monitor.get("timeframe") == timeframe:
        checked = _format_time(monitor["checked_at"]) if monitor.get("checked_at") else "نامشخص"
        status = {
            "no_break": "در آخرین چرخه شکست تازه‌ای رخ نداد؛ شکست ذخیره‌شدهٔ قبلی در بالا حفظ شده است.",
            "break_detected": "در آخرین چرخه شکست شناسایی شد.",
        }.get(monitor.get("status"), monitor.get("status", "نامشخص"))
        lines.extend([f"نتیجه آخرین اسکن: {status}", f"زمان آخرین اسکن: {checked}"])
    else:
        lines.append("وضعیت آخرین چرخه SMC برای این تنظیم هنوز ثبت نشده است.")

    lines.extend(["", "⏱️ آخرین وضعیت خستگی در تایم‌فریم 1H"])
    fatigue = state.get("fatigue", {})
    for direction, label in (("bullish", "صعودی BUY"), ("bearish", "نزولی SELL")):
        item = fatigue.get(f"{symbol}:{direction}")
        if not item:
            lines.append(f"{label}: هنوز داده‌ای ذخیره نشده است.")
            continue
        checked = _format_time(item["checked_at"]) if item.get("checked_at") else "نامشخص"
        candle = _format_time(item["candle_time"]) if item.get("candle_time") else "نامشخص"
        score = item.get("score")
        score_text = f" | امتیاز: {score}/100" if score is not None else ""
        lines.append(f"خستگی {label}: {item.get('status', 'نامشخص')}{score_text}")
        lines.append(f"زمان بررسی: {checked} | کندل مبنا: {candle}")

    cycle = state.get("last_cycle", {})
    if cycle.get("symbol") == symbol and cycle.get("timeframe") == timeframe:
        started = _format_time(cycle["started_at"]) if cycle.get("started_at") else "نامشخص"
        completed = _format_time(cycle["completed_at"]) if cycle.get("completed_at") else "چرخه هنوز کامل نشده"
        lines.extend([
            "",
            "🧾 جزئیات چرخه ذخیره‌شده",
            f"شروع چرخه: {started}",
            f"پایان چرخه: {completed}",
            f"وضعیت چرخه: {cycle.get('status', 'نامشخص')}",
        ])
        cycle_smc = cycle.get("smc") or {}
        if cycle_smc:
            cycle_status = {
                "no_break": "در این چرخه شکست تازه‌ای نبود",
                "break_detected": "در این چرخه شکست شناسایی شد",
            }.get(cycle_smc.get("status"), cycle_smc.get("status", "نامشخص"))
            lines.append(f"نتیجه SMC همین چرخه: {cycle_status}")
        cycle_event = cycle.get("latest_event") or {}
        if cycle_event:
            event_time = _format_time(cycle_event["candle_time"]) if cycle_event.get("candle_time") else "نامشخص"
            lines.append(
                f"آخرین شکست ثبت‌شده در snapshot چرخه: {cycle_event.get('direction', 'نامشخص')} "
                f"| {cycle_event.get('timeframe', 'نامشخص')} | {event_time}"
            )
        validation = cycle.get("validation") or {}
        if validation:
            checks = (
                ("خستگی BUY تازه", "fatigue_bullish_fresh"),
                ("خستگی SELL تازه", "fatigue_bearish_fresh"),
                ("SMC تازه", "smc_fresh"),
                ("انتخاب بدون تغییر", "same_selection"),
            )
            lines.append("اعتبارسنجی چرخه: " + " | ".join(
                f"{label}: {'✓' if validation.get(key) else '✗'}"
                for label, key in checks
            ))
        if cycle.get("error"):
            lines.append(f"خطای چرخه: {str(cycle['error'])[:500]}")
    return "\n".join(lines)


def send_latest_status_report(state):
    """Send a manual snapshot without fetching market data or starting a scan."""
    symbol = str((state.get("selection") or {}).get("symbol", "")).upper()
    report = build_latest_status_report(state)
    markup = {"inline_keyboard": []}
    if symbol:
        markup["inline_keyboard"].append([{"text": "انتخاب ارز", "callback_data": "choose_coin:0"}])
        markup["inline_keyboard"].append([{"text": "🗑 حذف ارز از چرخه اسکن", "callback_data": f"remove_coin:{symbol}"}])
    markup["inline_keyboard"].append([{"text": "📋 آخرین وضعیت", "callback_data": "latest_status"}])
    result = _post("sendMessage", data={
        "chat_id": TELEGRAM_CHAT_ID,
        "text": report,
        "reply_markup": json.dumps(markup, ensure_ascii=False),
    })
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("Telegram did not confirm delivery of the latest status report")
    # Keep the manual snapshot data-only: after the text report is delivered,
    # attach the same selected-asset and BTC charts used by automatic reports.
    if symbol:
        try:
            _send_nexus_charts(symbol)
        except Exception:
            LOG.exception("Latest-status text was delivered, but chart attachments failed for %s", symbol)
    return result


def send_selection_report(symbol, timeframe):
    """Send an immediate market snapshot after the user selects symbol and timeframe."""
    symbol = str(symbol).upper()
    candles = get_candles(symbol, timeframe, limit=3, closed_only=True)
    latest = candles[-1]
    _, _, rating_line, macd_line = _indicator_snapshot(symbol)
    lines = [
        "📊 گزارش وضعیت ارز انتخاب‌شده",
        f"ارز: {symbol}",
        f"تایم‌فریم پایش SMC: {timeframe}",
        f"آخرین قیمت بسته‌شدن {timeframe}: {float(latest['close']):.10g}",
        f"زمان کندل: {_format_time(int(latest['time']))}",
        "",
        "📊 Technical Rating (TradingView Recommend.All)",
        rating_line,
        "",
        "📉 MACD (TradingView)",
        macd_line,
        "",
        "پایش شکست SMC فقط روی همین ارز و تایم‌فریم انجام می‌شود.",
    ]
    return _send_report("\n".join(lines), symbol, attach_button=True)



def _run_hourly_fatigue_report(state, save_state, state_lock, symbol):
    """Evaluate both directional fatigue states for the selected symbol only."""
    try:
        candles = get_candles(symbol, "1h", limit=240, closed_only=True)
    except Exception:
        LOG.exception("Hourly fatigue candle fetch failed for %s", symbol)
        candles = []

    fatigue_state = state.setdefault("fatigue", {})
    results = {}
    labels = {
        "healthy": "🟢 خستگی مشاهده نشد",
        "caution": "🟡 نشانه‌های اولیه خستگی",
        "blocked": "🔴 خستگی شدید؛ جهت در معرض فرسودگی",
        "unknown": "⚪ وضعیت خستگی نامشخص؛ داده کافی/معتبر نیست",
    }
    candle_time = int(candles[-1]["time"]) if candles else None
    if not _selection_matches(state, symbol):
        LOG.info("Discarding stale fatigue result for %s; current selection is %s",
                 symbol, state.get("selection"))
        return results
    if candle_time is None or candle_time < 946684800000:
        LOG.error("Discarding fatigue result for %s: invalid closed-candle timestamp %r",
                  symbol, candle_time)
        return results

    # Bullish and bearish exhaustion are independent. Never infer one
    # direction from the recent net return and skip the other direction.
    for direction in ("bullish", "bearish"):
        result = evaluate_hourly_fatigue(candles, direction)
        results[direction] = result
        key = f"{symbol}:{direction}"
        previous = fatigue_state.get(key, {})
        status = result.get("status", "unknown")
        # First healthy observation seeds the baseline silently. An already
        # fatigued or unknown state is reported immediately; later changes in
        # either direction produce independent transition alerts.
        first_observation = "status" not in previous
        should_report = (
            previous.get("status") != status
            and not (first_observation and status == "healthy")
        )
        checked_at = int(time.time() * 1000)
        # Keep the latest 1H assessment durably, even when no alert transition occurs.
        with state_lock:
            state.setdefault("fatigue", {})[key] = {
                "status": status, "candle_time": candle_time,
                "score": result.get("score"),
                "reported_at": previous.get("reported_at"),
                "checked_at": checked_at,
                "timeframe": "1h",
            }
            save_state(state)
        if not should_report:
            continue

        score = result.get("score")
        score_text = str(score) if score is not None else "نامشخص"
        direction_fa = "صعودی (BUY)" if direction == "bullish" else "نزولی (SELL)"
        lines = [
            "⏱ گزارش خودکار خستگی NEXUS | تایم‌فریم ۱ ساعته",
            f"ارز انتخاب‌شده: {symbol}",
            f"جهت ارزیابی خستگی: {direction_fa}",
            f"وضعیت: {labels.get(status, status)}",
            f"امتیاز خستگی: {score_text}/100",
            f"گروه‌های شواهد فعال: {result.get('evidence_group_count', 0)}",
            f"تأیید برگشت ساختاری: {'بله' if result.get('reversal_confirmed') else 'خیر'}",
            f"RSI(14): {result.get('rsi14', 'نامشخص')}",
            f"علت/دلیل: {result.get('reason') or 'شواهد همگرا برای خستگی شدید وجود ندارد'}",
            f"آخرین کندل بسته‌شده ۱H: {_format_time(candle_time) if candle_time else 'نامشخص'}",
            "مبنای محاسبه: الگوریتم directional_convergent_exhaustion_v5 در NEXUS SMC؛ فقط کندل‌های بسته‌شده.",
            "تصاویر پیوست پس از گزارش: نمودار ارز انتخابی و نمودار BTC با قالب NEXUS SMC.",
        ]
        lines.extend(_latest_other_status_lines(state, symbol, "fatigue"))
        # Text is deliberately delivered first; the two NEXUS charts follow it.
        _send_report("\n".join(lines), symbol, attach_button=True)
        with state_lock:
            state.setdefault("fatigue", {})[key]["reported_at"] = int(time.time() * 1000)
            save_state(state)
    return results

def scan_selected(state, save_state, state_lock):
    selection = state.get("selection") or {}
    symbol = str(selection.get("symbol", "")).upper()
    timeframe = selection.get("timeframe")
    if not symbol or timeframe not in TF_INTERVAL_MS:
        return False

    # Engine 1: hourly fatigue always evaluates this selected symbol on 1H,
    # regardless of the timeframe selected for the independent SMC engine.
    _run_hourly_fatigue_report(state, save_state, state_lock, symbol)

    # Engine 2: SMC evaluates only the selected symbol and selected timeframe.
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
    checked_at = int(time.time() * 1000)
    if not event:
        with state_lock:
            state.setdefault("smc", {})["monitor_status"] = {
                "symbol": symbol, "timeframe": timeframe,
                "status": "no_break", "checked_at": checked_at,
            }
            save_state(state)
        return False
    event_symbol = str(event.get("symbol", "")).upper()
    if event_symbol != symbol:
        LOG.error("Discarding unrelated SMC event: selected=%s event=%s",
                  symbol, event_symbol or "<missing>")
        return False
    if not _selection_matches(state, symbol, timeframe):
        LOG.info("Discarding stale SMC event for %s; current selection is %s",
                 symbol, state.get("selection"))
        return False

    event_key = f"{symbol}:{timeframe}:{event['event_id']}"
    smc_state = state.setdefault("smc", {})
    with state_lock:
        smc_state["monitor_status"] = {
            "symbol": symbol, "timeframe": timeframe,
            "status": "break_detected", "checked_at": checked_at,
        }
        latest_events = smc_state.setdefault("latest_event", {})
        latest_events[f"{symbol}:{timeframe}"] = {
            "direction": event["direction"], "timeframe": timeframe,
            "candle_time": event["candle_time"], "kind": event.get("kind"),
            "event_id": event["event_id"], "symbol": symbol,
            "stored_at": checked_at,
        }
        save_state(state)
    last_alerted = smc_state.setdefault("last_alerted_event", {})
    if last_alerted.get(f"{symbol}:{timeframe}") == event_key:
        LOG.info("Duplicate SMC event suppressed: %s", event_key)
        return False

    report = build_report(event, timeframe, state=state)
    if not _selection_matches(state, symbol, timeframe):
        LOG.info("Discarding SMC report for %s after selection changed", symbol)
        return False
    _send_report(report, symbol, attach_button=True)
    with state_lock:
        smc_state = state.setdefault("smc", {})
        smc_state.setdefault("last_alerted_event", {})[f"{symbol}:{timeframe}"] = event_key
        smc_state.setdefault("last_alerted_at", {})[f"{symbol}:{timeframe}"] = int(time.time() * 1000)
        save_state(state)
    LOG.info("Delivered SMC breakout report for %s %s (%s)", symbol, timeframe, event["direction"])
    return True
