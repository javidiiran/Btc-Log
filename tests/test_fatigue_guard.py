import math
from fatigue_guard import evaluate_hourly_fatigue

def candles_from_closes(closes):
    rows = []
    for i, close in enumerate(closes):
        previous = closes[i - 1] if i else close
        rows.append({"time": i * 3_600_000, "open": previous,
                     "high": max(previous, close) + 0.2,
                     "low": min(previous, close) - 0.2,
                     "close": close, "volume": 1000.0})
    return rows

def test_healthy_trend_is_not_blocked_by_extension_or_macd_alone():
    result = evaluate_hourly_fatigue(candles_from_closes([100+i*0.5 for i in range(100)]), "bullish")
    assert not result["blocked"]
    assert result["evidence_group_count"] == 1

def test_convergent_bullish_top_rejection_is_blocked():
    closes = [100+i*0.4 for i in range(100)]
    rows = candles_from_closes(closes)
    last = closes[-1]
    for row in [
        {"open":last,"high":last+0.3,"low":last-0.2,"close":last+0.1,"volume":1000.0},
        {"open":last+0.1,"high":last+0.4,"low":last-0.1,"close":last+0.2,"volume":1000.0},
        {"open":last+0.2,"high":last+0.6,"low":last-0.2,"close":last+0.05,"volume":1000.0},
        {"open":last+0.25,"high":last+0.65,"low":last-0.15,"close":last+0.15,"volume":1000.0},
    ]:
        rows.append({"time":len(rows)*3_600_000,**row})
    result = evaluate_hourly_fatigue(rows, "bullish")
    assert result["score"] >= 60
    assert result["evidence_group_count"] >= 2
    assert result["blocked"]

def test_missing_history_returns_unknown():
    result = evaluate_hourly_fatigue(candles_from_closes([100+i for i in range(30)]), "bullish")
    assert result["status"] == "unknown"
    assert result["score"] is None

def test_invalid_direction_returns_unknown():
    result = evaluate_hourly_fatigue(candles_from_closes([100+i*0.1 for i in range(80)]), "neutral")
    assert result["status"] == "unknown"
