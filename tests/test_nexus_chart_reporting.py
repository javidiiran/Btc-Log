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
