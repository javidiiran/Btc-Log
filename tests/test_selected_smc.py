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
    monkeypatch.setattr(selected_smc, "build_report", lambda event, timeframe: "report")
    sent = []
    monkeypatch.setattr(selected_smc, "_send_report", lambda report, symbol, attach_button=True: sent.append((report, symbol, attach_button)) or {"ok": True})
    state = {"selection": {"symbol": "PF_ETHUSD", "timeframe": "15m"}, "smc": {"last_alerted_event": {}}}
    selected_smc.scan_selected(state, lambda s: None, threading.RLock())
    assert captured == {"symbol": "PF_ETHUSD", "lookback": 1, "timeframe": "15m"}
    assert selected_smc.source_smc.TF == "30m"
    assert sent == [("report", "PF_ETHUSD", True)]


def test_duplicate_event_is_not_sent_twice(monkeypatch):
    event = {"symbol": "PF_ETHUSD", "direction": "BUY", "kind": "swing",
             "low": 10.0, "high": 11.0, "close": 11.5,
             "candle_time": 900000, "event_id": "event-1"}
    monkeypatch.setattr(selected_smc.source_smc, "_scan_symbol", lambda *a, **k: event)
    monkeypatch.setattr(selected_smc, "build_report", lambda *a: "report")
    sent = []
    monkeypatch.setattr(selected_smc, "_send_report", lambda report, symbol, attach_button=True: sent.append((report, symbol, attach_button)) or {"ok": True})
    state = {"selection": {"symbol": "PF_ETHUSD", "timeframe": "15m"},
             "smc": {"last_alerted_event": {"PF_ETHUSD:15m": "PF_ETHUSD:15m:event-1"}}}
    assert selected_smc.scan_selected(state, lambda s: None, None) is False
    assert sent == []
