from io import BytesIO

from PIL import Image

from indicators.nexus_technical_ratings import classify_recommendation
from services.nexus_charts import render_asset_chart
import selected_smc


def _candles(count=240, interval=3600):
    rows = []
    price = 100.0
    start = 1_700_000_000
    for index in range(count):
        open_price = price
        close = price * (1.001 if index % 3 else 0.999)
        high = max(open_price, close) * 1.002
        low = min(open_price, close) * 0.998
        rows.append({
            "time": (start + index * interval) * 1000,
            "open": open_price,
            "high": high,
            "low": low,
            "close": close,
            "volume": 1000.0 + index,
        })
        price = close
    return rows


def test_nexus_chart_renderer_creates_full_asset_btc_style_png():
    h1 = _candles(240, 3600)
    m30 = _candles(240, 1800)
    m15 = _candles(240, 900)
    png = render_asset_chart(
        "PF_ETHUSD", h1, m30, m15,
        btc_candles_1h=_candles(240, 3600),
        btc_candles_30m=_candles(240, 1800),
    )
    image = Image.open(BytesIO(png))
    assert image.format == "PNG"
    assert image.size == (1200, 1340)


def test_nexus_rating_classification_and_circle_mapping():
    assert classify_recommendation(0.25) == "BULLISH"
    assert classify_recommendation(-0.25) == "BEARISH"
    assert classify_recommendation(0.0) == "NEUTRAL"
    assert selected_smc._rating_circle("BULLISH") == "🟢"
    assert selected_smc._rating_circle("BEARISH") == "🔴"
    assert selected_smc._rating_circle("NEUTRAL") == "⚪"
    assert selected_smc._rating_circle(None) == "⚫"



def test_report_sends_text_before_both_charts_and_attaches_coin_button(monkeypatch):
    delivered = []
    monkeypatch.setattr(selected_smc, "_send_nexus_charts",
                        lambda symbol: delivered.append(("charts", symbol)))
    monkeypatch.setattr(selected_smc, "_post",
                        lambda method, data: delivered.append((method, data)) or {"ok": True})
    result = selected_smc._send_report("report body", "PF_ETHUSD", attach_button=True)
    assert result == {"ok": True}
    assert delivered[0][0] == "sendMessage"
    assert delivered[0][1]["text"] == "report body"
    assert delivered[1] == ("charts", "PF_ETHUSD")
    assert "انتخاب ارز" in delivered[0][1]["reply_markup"]

def test_report_text_is_sent_before_chart_failure(monkeypatch):
    sent = []
    def fail_charts(symbol):
        raise RuntimeError("chart generation failed")
    monkeypatch.setattr(selected_smc, "_send_nexus_charts", fail_charts)
    monkeypatch.setattr(selected_smc, "_post",
                        lambda method, data: sent.append((method, data)) or {"ok": True})
    import pytest
    with pytest.raises(RuntimeError, match="chart generation failed"):
        selected_smc._send_report("report body", "PF_ETHUSD", attach_button=True)
    assert len(sent) == 1
    assert sent[0][0] == "sendMessage"
    assert sent[0][1]["text"] == "report body"



def test_selection_report_contains_six_timeframe_rating_and_macd(monkeypatch):
    candle = {"time": 1_700_000_000_000, "close": 123.45}
    monkeypatch.setattr(selected_smc, "get_candles",
                        lambda *args, **kwargs: [candle])
    monkeypatch.setattr(
        selected_smc, "_indicator_snapshot",
        lambda symbol: (
            {tf: "BULLISH" for tf in selected_smc.TIMEFRAMES},
            {tf: {"direction": "BEARISH"} for tf in selected_smc.TIMEFRAMES},
            "  ".join(f"{tf}:🟢" for tf in selected_smc.TIMEFRAMES),
            "  ".join(f"{tf}:🔴" for tf in selected_smc.TIMEFRAMES),
        ),
    )
    sent = []
    monkeypatch.setattr(
        selected_smc, "_send_report",
        lambda report, symbol, attach_button=True:
            sent.append((report, symbol, attach_button)) or {"ok": True},
    )
    assert selected_smc.send_selection_report("PF_ETHUSD", "1h") == {"ok": True}
    report, symbol, button = sent[0]
    assert symbol == "PF_ETHUSD" and button is True
    assert "Technical Rating" in report and "MACD" in report
    for tf in ("5m", "15m", "30m", "1h", "4h", "1d"):
        assert f"{tf}:🟢" in report
        assert f"{tf}:🔴" in report


def test_hourly_fatigue_reports_both_directions_for_selected_symbol(monkeypatch):
    import threading

    candles = [{"time": 1_700_000_000_000, "close": 101.0}]
    monkeypatch.setattr(selected_smc, "get_candles",
                        lambda symbol, timeframe, **kwargs: candles)
    monkeypatch.setattr(
        selected_smc, "evaluate_hourly_fatigue",
        lambda rows, direction: {
            "status": "blocked" if direction == "bullish" else "caution",
            "score": 70 if direction == "bullish" else 40,
            "evidence_group_count": 2 if direction == "bullish" else 1,
            "reversal_confirmed": False, "reason": "test",
        },
    )
    sent = []
    monkeypatch.setattr(
        selected_smc, "_send_report",
        lambda report, symbol, attach_button=False:
            sent.append((report, symbol, attach_button)) or {"ok": True},
    )
    state = {"selection": {"symbol": "PF_ETHUSD", "timeframe": "30m"}, "fatigue": {}, "smc": {"latest_event": {"PF_ETHUSD": {
        "direction": "BUY", "timeframe": "30m", "candle_time": 1_700_000_000_000,
        "kind": "BOS",
    }}}}
    selected_smc._run_hourly_fatigue_report(
        state, lambda current: None, threading.Lock(), "PF_ETHUSD"
    )
    assert len(sent) == 2
    assert all(symbol == "PF_ETHUSD" for _, symbol, _ in sent)
    assert all(attach_button is True for _, _, attach_button in sent)
    assert "صعودی (BUY)" in sent[0][0]
    assert "نزولی (SELL)" in sent[1][0]
    assert "آخرین شکست SMC: BUY در 30m" in sent[0][0]
    assert state["fatigue"]["PF_ETHUSD:bullish"]["status"] == "blocked"
    assert state["fatigue"]["PF_ETHUSD:bearish"]["status"] == "caution"


def test_other_monitor_status_is_included_in_smc_report():
    state = {"fatigue": {
        "PF_ETHUSD:bullish": {"status": "blocked", "candle_time": 1700000000000},
        "PF_ETHUSD:bearish": {"status": "healthy", "candle_time": 1700000000000},
    }}
    lines = selected_smc._latest_other_status_lines(state, "PF_ETHUSD", "smc")
    joined = "\n".join(lines)
    assert "خستگی صعودی BUY: blocked" in joined
    assert "خستگی نزولی SELL: healthy" in joined


def test_same_fatigue_status_on_new_candle_does_not_repeat_alert(monkeypatch):
    import threading
    candles = [{"time": 1900000, "close": 101.0}]
    monkeypatch.setattr(selected_smc, "get_candles",
                        lambda symbol, timeframe, **kwargs: candles)
    monkeypatch.setattr(selected_smc, "evaluate_hourly_fatigue",
                        lambda rows, direction: {"status": "blocked", "score": 70})
    sent = []
    monkeypatch.setattr(selected_smc, "_send_report",
                        lambda *args, **kwargs: sent.append(args) or {"ok": True})
    state = {"fatigue": {
        "PF_ETHUSD:bullish": {"status": "blocked", "candle_time": 1800000},
        "PF_ETHUSD:bearish": {"status": "blocked", "candle_time": 1800000},
    }}
    selected_smc._run_hourly_fatigue_report(
        state, lambda current: None, threading.Lock(), "PF_ETHUSD"
    )
    assert sent == []
