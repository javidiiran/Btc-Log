import selected_smc
import threading


def test_scan_uses_only_selected_symbol_and_selected_timeframe(monkeypatch):
    captured = {}
    event = {
        "symbol": "PF_ETHUSD", "direction": "BUY", "kind": "swing",
        "low": 10.0, "high": 11.0, "close": 11.5,
        "candle_time": 900000, "event_id": "event-1",
    }
    monkeypatch.setattr(selected_smc.source_smc, "_scan_symbol",
                        lambda symbol, lookback=1: captured.update(symbol=symbol, lookback=lookback, timeframe=selected_smc.source_smc.TF) or event)
    monkeypatch.setattr(selected_smc, "build_report", lambda event, timeframe, state=None: "report")
    monkeypatch.setattr(selected_smc, "_run_hourly_fatigue_report", lambda *args: {})
    sent = []
    monkeypatch.setattr(selected_smc, "_send_report", lambda report, symbol, attach_button=True: sent.append((report, symbol, attach_button)) or {"ok": True})
    state = {"selection": {"symbol": "PF_ETHUSD", "timeframe": "1h"}, "smc": {"last_alerted_event": {}}}
    selected_smc.scan_selected(state, lambda s: None, threading.RLock())
    assert captured == {"symbol": "PF_ETHUSD", "lookback": 1, "timeframe": "1h"}
    assert selected_smc.source_smc.TF == "30m"
    assert sent == [("report", "PF_ETHUSD", True)]


def test_duplicate_event_is_not_sent_twice(monkeypatch):
    event = {"symbol": "PF_ETHUSD", "direction": "BUY", "kind": "swing",
             "low": 10.0, "high": 11.0, "close": 11.5,
             "candle_time": 900000, "event_id": "event-1"}
    monkeypatch.setattr(selected_smc.source_smc, "_scan_symbol", lambda *a, **k: event)
    monkeypatch.setattr(selected_smc, "build_report", lambda *a, **k: "report")
    monkeypatch.setattr(selected_smc, "_run_hourly_fatigue_report", lambda *args: {})
    sent = []
    monkeypatch.setattr(selected_smc, "_send_report", lambda report, symbol, attach_button=True: sent.append((report, symbol, attach_button)) or {"ok": True})
    state = {"selection": {"symbol": "PF_ETHUSD", "timeframe": "1h"},
             "smc": {"last_alerted_event": {"PF_ETHUSD:1h": "PF_ETHUSD:1h:event-1"}}}
    assert selected_smc.scan_selected(state, lambda s: None, threading.RLock()) is False
    assert sent == []


def test_hourly_fatigue_report_is_sent_once_per_status_and_uses_closed_1h(monkeypatch):
    rows = []
    for i in range(100):
        close = 100 + i * 0.5
        previous = 100 + (i - 1) * 0.5 if i else close
        rows.append({"time": 1_700_000_000_000 + i * 3_600_000, "open": previous,
                     "high": max(previous, close) + 0.2,
                     "low": min(previous, close) - 0.2,
                     "close": close, "volume": 1000.0})
    calls = []
    monkeypatch.setattr(selected_smc, "get_candles",
                        lambda symbol, timeframe, limit, closed_only: calls.append((symbol, timeframe, closed_only)) or rows)
    monkeypatch.setattr(selected_smc, "_send_report",
                        lambda report, symbol, attach_button=False: calls.append((report, symbol)))
    # Make the transition deterministic: first healthy observations are intentionally silent,
    # while an initial caution state must be reported exactly once.
    monkeypatch.setattr(selected_smc, "evaluate_hourly_fatigue",
                        lambda candles, direction: {
                            "status": "caution" if direction == "bullish" else "healthy",
                            "score": 35 if direction == "bullish" else 0,
                            "evidence_group_count": 1, "reversal_confirmed": False,
                            "rsi14": 65.0 if direction == "bullish" else 50.0,
                            "reason": "test_transition" if direction == "bullish" else None,
                        })
    state = {"selection": {"symbol": "PF_ETHUSD", "timeframe": "1h"}, "fatigue": {}}
    lock = threading.RLock()
    selected_smc._run_hourly_fatigue_report(state, lambda s: None, lock, "PF_ETHUSD")
    first_count = len([item for item in calls if isinstance(item, tuple) and len(item) == 2])
    selected_smc._run_hourly_fatigue_report(state, lambda s: None, lock, "PF_ETHUSD")
    second_count = len([item for item in calls if isinstance(item, tuple) and len(item) == 2])
    assert calls[0] == ("PF_ETHUSD", "1h", True)
    assert first_count >= 1
    assert second_count == first_count
    assert "PF_ETHUSD:bullish" in state["fatigue"]
    assert "PF_ETHUSD:bearish" in state["fatigue"]



def test_smc_uses_selected_timeframe_while_fatigue_stays_hourly(monkeypatch):
    candle_rows = [
        {"time": 1_700_000_000_000 + i * 3_600_000, "open": 100.0,
         "high": 101.0, "low": 99.0, "close": 100.0, "volume": 1000.0}
        for i in range(80)
    ]
    candle_calls = []
    monkeypatch.setattr(
        selected_smc, "get_candles",
        lambda symbol, timeframe, limit, closed_only:
            candle_calls.append((symbol, timeframe, closed_only)) or candle_rows,
    )
    monkeypatch.setattr(
        selected_smc, "evaluate_hourly_fatigue",
        lambda candles, direction: {
            "status": "healthy", "score": 0, "evidence_group_count": 0,
            "reversal_confirmed": False, "rsi14": 50.0, "reason": None,
        },
    )
    captured = {}
    monkeypatch.setattr(
        selected_smc.source_smc, "_scan_symbol",
        lambda symbol, lookback=1:
            captured.update(symbol=symbol, timeframe=selected_smc.source_smc.TF) or None,
    )
    state = {
        "selection": {"symbol": "PF_ETHUSD", "timeframe": "15m"},
        "smc": {"last_alerted_event": {}, "last_alerted_at": {}},
        "fatigue": {},
    }
    selected_smc.scan_selected(state, lambda current: None, threading.RLock())

    assert ("PF_ETHUSD", "1h", True) in candle_calls
    assert captured == {"symbol": "PF_ETHUSD", "timeframe": "15m"}
    assert selected_smc.source_smc.TF == "30m"
    assert state["smc"]["monitor_status"]["timeframe"] == "15m"
    assert state["smc"]["monitor_status"]["status"] == "no_break"
    assert "PF_ETHUSD:bullish" in state["fatigue"]
    assert "PF_ETHUSD:bearish" in state["fatigue"]


def test_reports_append_latest_status_of_the_other_engine():
    state = {
        "fatigue": {
            "PF_ETHUSD:bullish": {"status": "caution", "score": 42, "candle_time": 1_700_000_000_000, "checked_at": 1_700_000_000_000},
            "PF_ETHUSD:bearish": {"status": "healthy", "score": 0, "candle_time": 1_700_000_000_000, "checked_at": 1_700_000_000_000},
        },
        "smc": {
            "monitor_status": {"symbol": "PF_ETHUSD", "timeframe": "15m", "status": "no_break", "checked_at": 1_700_000_000_000},
            "latest_event": {"PF_ETHUSD": {"direction": "BUY", "timeframe": "15m", "candle_time": 1_700_000_000_000, "kind": "swing"}},
        },
    }
    smc_lines = "\\n".join(selected_smc._latest_other_status_lines(state, "PF_ETHUSD", "smc"))
    fatigue_lines = "\\n".join(selected_smc._latest_other_status_lines(state, "PF_ETHUSD", "fatigue"))
    assert "خستگی صعودی BUY: caution" in smc_lines
    assert "خستگی نزولی SELL: healthy" in smc_lines
    assert "آخرین وضعیت موتور مستقل دیگر" in fatigue_lines
    assert "15m" in fatigue_lines
    assert "شکست جدیدی نبود" in fatigue_lines



def test_latest_status_uses_selected_smc_timeframe_and_saved_latest_break():
    state = {
        "selection": {"symbol": "PF_ETHUSD", "timeframe": "15m"},
        "smc": {
            "monitor_status": {"symbol": "PF_ETHUSD", "timeframe": "15m",
                               "status": "no_break", "checked_at": 1_700_000_100_000},
            "latest_event": {
                "PF_ETHUSD:15m": {"symbol": "PF_ETHUSD", "direction": "SELL",
                                  "timeframe": "15m", "candle_time": 1_700_000_000_000,
                                  "kind": "swing", "event_id": "evt-15m"},
                "PF_ETHUSD:1h": {"symbol": "PF_ETHUSD", "direction": "BUY",
                                 "timeframe": "1h", "candle_time": 1_700_000_200_000,
                                 "kind": "internal", "event_id": "evt-1h"},
            },
        },
        "fatigue": {
            "PF_ETHUSD:bullish": {"status": "caution", "score": 35, "timeframe": "1h",
                                  "candle_time": 1_700_000_000_000, "checked_at": 1_700_000_100_000},
            "PF_ETHUSD:bearish": {"status": "healthy", "score": 0, "timeframe": "1h",
                                  "candle_time": 1_700_000_000_000, "checked_at": 1_700_000_100_000},
        },
        "last_cycle": {"symbol": "PF_ETHUSD", "timeframe": "15m",
                       "completed_at": 1_700_000_100_000, "status": "verified"},
    }
    report = selected_smc.build_latest_status_report(state)
    assert "تایم‌فریم SMC تنظیم‌شده: 15m" in report
    assert "جهت آخرین شکست: SELL" in report
    assert "evt-15m" in report
    assert "evt-1h" not in report
    assert "خستگی صعودی BUY: caution" in report
    assert "خستگی نزولی SELL: healthy" in report


def test_latest_smc_break_is_saved_even_when_duplicate_alert_is_suppressed(monkeypatch):
    event = {"symbol": "PF_ETHUSD", "direction": "BUY", "kind": "swing",
             "low": 10.0, "high": 11.0, "close": 11.5,
             "candle_time": 1_700_000_000_000, "event_id": "event-1"}
    monkeypatch.setattr(selected_smc.source_smc, "_scan_symbol", lambda *a, **k: event)
    monkeypatch.setattr(selected_smc, "_run_hourly_fatigue_report", lambda *args: {})
    state = {"selection": {"symbol": "PF_ETHUSD", "timeframe": "1h"},
             "smc": {"last_alerted_event": {"PF_ETHUSD:1h": "PF_ETHUSD:1h:event-1"}}}
    selected_smc.scan_selected(state, lambda current: None, threading.RLock())
    saved = state["smc"]["latest_event"]["PF_ETHUSD:1h"]
    assert saved["event_id"] == "event-1"
    assert saved["timeframe"] == "1h"



def test_manual_latest_status_sends_report_then_selected_asset_and_btc_charts(monkeypatch):
    order = []
    monkeypatch.setattr(selected_smc, "_post",
                        lambda method, data: order.append(("text", method, data["text"])) or {"ok": True})
    monkeypatch.setattr(selected_smc, "_send_nexus_charts",
                        lambda symbol: order.append(("charts", symbol)))
    state = {"selection": {"symbol": "PF_ETHUSD", "timeframe": "15m"}}
    result = selected_smc.send_latest_status_report(state)
    assert result == {"ok": True}
    assert order[0][0] == "text"
    assert "گزارش دستی" in order[0][2]
    assert order[1] == ("charts", "PF_ETHUSD")


def test_latest_status_report_labels_both_hourly_fatigue_directions():
    state = {
        "selection": {"symbol": "PF_ETHUSD", "timeframe": "1h"},
        "fatigue": {
            "PF_ETHUSD:bullish": {"status": "caution", "score": 35},
            "PF_ETHUSD:bearish": {"status": "healthy", "score": 0},
        },
    }
    report = selected_smc.build_latest_status_report(state)
    assert "خستگی صعودی BUY: caution" in report
    assert "خستگی نزولی SELL: healthy" in report



def test_latest_status_report_includes_saved_cycle_validation_and_event():
    state = {
        "selection": {"symbol": "PF_ETHUSD", "timeframe": "15m"},
        "smc": {
            "latest_event": {
                "PF_ETHUSD:15m": {
                    "symbol": "PF_ETHUSD", "direction": "SELL", "timeframe": "15m",
                    "candle_time": 1_700_000_000_000, "kind": "swing", "event_id": "evt-cycle",
                }
            },
            "monitor_status": {
                "symbol": "PF_ETHUSD", "timeframe": "15m",
                "status": "break_detected", "checked_at": 1_700_000_100_000,
            },
        },
        "fatigue": {
            "PF_ETHUSD:bullish": {"status": "healthy", "score": 0, "checked_at": 1_700_000_100_000},
            "PF_ETHUSD:bearish": {"status": "caution", "score": 35, "checked_at": 1_700_000_100_000},
        },
        "last_cycle": {
            "symbol": "PF_ETHUSD", "timeframe": "15m", "status": "verified",
            "started_at": 1_700_000_000_000, "completed_at": 1_700_000_100_000,
            "smc": {"symbol": "PF_ETHUSD", "timeframe": "15m", "status": "break_detected"},
            "latest_event": {"direction": "SELL", "timeframe": "15m", "candle_time": 1_700_000_000_000},
            "validation": {
                "fatigue_bullish_fresh": True, "fatigue_bearish_fresh": True,
                "smc_fresh": True, "same_selection": True,
            },
        },
    }
    report = selected_smc.build_latest_status_report(state)
    assert "جزئیات چرخه ذخیره‌شده" in report
    assert "وضعیت چرخه: verified" in report
    assert "آخرین شکست ثبت‌شده در snapshot چرخه: SELL" in report
    assert "خستگی BUY تازه: ✓" in report
    assert "SMC تازه: ✓" in report
