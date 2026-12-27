import json
import services.telegram_control as control


def _callback(data, update_id=1):
    return {"update_id": update_id, "callback_query": {
        "id": "callback-1", "data": data,
        "message": {"message_id": 42, "chat": {"id": 123}},
    }}


def _run(monkeypatch, state, data):
    saved, edited = [], []
    monkeypatch.setattr(control, "TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(control, "TELEGRAM_BOT_TOKEN", "token")
    monkeypatch.setattr(control, "_get_updates", lambda offset: [_callback(data)])
    monkeypatch.setattr(control, "_post", lambda *args, **kwargs: {"ok": True})
    monkeypatch.setattr(control, "_edit_control",
                        lambda chat, message, text, markup: edited.append((text, markup)))
    control.poll_once(0, state, lambda current: saved.append(json.loads(json.dumps(current))))
    return saved, edited


def test_toggle_one_coin_off_preserves_other_active_coin(monkeypatch):
    state = {"coins": {
        "PF_ETHUSD": {"enabled": True, "timeframe": "30m"},
        "PF_TAOUSD": {"enabled": True, "timeframe": "1h"},
    }}
    saved, edited = _run(monkeypatch, state, "toggle_coin:PF_ETHUSD")
    assert state["coins"]["PF_ETHUSD"]["enabled"] is False
    assert state["coins"]["PF_TAOUSD"]["enabled"] is True
    assert saved and "غیرفعال شد" in edited[-1][0]


def test_new_coin_requests_timeframe_without_active_coin_limit(monkeypatch):
    symbols = [f"PF_COIN{i}USD" for i in range(100)]
    monkeypatch.setattr(control, "get_all_tradeable_symbols", lambda: symbols)
    state = {"coins": {f"PF_ACTIVE{i}USD": {"enabled": True, "timeframe": "30m"}
                       for i in range(150)}}
    saved, edited = _run(monkeypatch, state, "toggle_coin:PF_COIN99USD")
    assert state["selection_pending_symbol"] == "PF_COIN99USD"
    assert len([c for c in state["coins"].values() if c.get("enabled")]) == 150
    assert "تایم‌فریم" in edited[-1][0]


def test_timeframe_selection_adds_coin_without_disabling_existing(monkeypatch):
    state = {"coins": {"PF_ETHUSD": {"enabled": True, "timeframe": "15m"}},
             "selection_pending_symbol": "PF_TAOUSD"}
    saved, edited = _run(monkeypatch, state, "tf:PF_TAOUSD:1h")
    assert state["coins"]["PF_ETHUSD"]["enabled"] is True
    assert state["coins"]["PF_TAOUSD"] == {"enabled": True, "timeframe": "1h"}
    assert "فعال شد" in edited[-1][0]


def test_remove_button_first_opens_coin_picker(monkeypatch):
    state = {"coins": {"PF_ETHUSD": {"enabled": True, "timeframe": "1h"}}}
    saved, edited = _run(monkeypatch, state, "action:remove:0")
    callbacks = [b["callback_data"] for row in edited[-1][1]["inline_keyboard"] for b in row]
    assert "remove_coin:PF_ETHUSD" in callbacks
    assert state["coins"]["PF_ETHUSD"]["enabled"] is True
    assert saved == []


def test_remove_selected_coin_only(monkeypatch):
    state = {"coins": {
        "PF_ETHUSD": {"enabled": True, "timeframe": "1h"},
        "PF_TAOUSD": {"enabled": True, "timeframe": "30m"},
    }}
    saved, edited = _run(monkeypatch, state, "remove_coin:PF_ETHUSD")
    assert state["coins"]["PF_ETHUSD"]["enabled"] is False
    assert state["coins"]["PF_TAOUSD"]["enabled"] is True
    assert saved


def test_latest_status_first_opens_coin_picker(monkeypatch):
    state = {"coins": {"PF_ETHUSD": {"enabled": True, "timeframe": "1h"}},
             "coin_states": {"PF_ETHUSD": {"selection": {"symbol": "PF_ETHUSD", "timeframe": "1h"}}}}
    saved, edited = _run(monkeypatch, state, "latest_status")
    callbacks = [b["callback_data"] for row in edited[-1][1]["inline_keyboard"] for b in row]
    assert "status_coin:PF_ETHUSD" in callbacks
    assert saved == []


def test_coin_list_buttons_show_green_and_red_status(monkeypatch):
    sent = []
    monkeypatch.setattr(control, "get_all_tradeable_symbols", lambda: ["PF_ETHUSD", "PF_TAOUSD"])
    monkeypatch.setattr(control, "_post", lambda method, data: sent.append(data) or {"ok": True})
    control._show_coins(state={"coins": {"PF_ETHUSD": {"enabled": True, "timeframe": "1h"}}})
    markup = json.loads(sent[-1]["reply_markup"])
    labels = [b["text"] for row in markup["inline_keyboard"] for b in row]
    assert "🟢 PF_ETHUSD" in labels
    assert "🔴 PF_TAOUSD" in labels


def test_startup_prompt_sends_control_and_coin_buttons(monkeypatch):
    sent = []
    monkeypatch.setattr(control, "TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(control, "get_all_tradeable_symbols", lambda: ["PF_ETHUSD"])
    monkeypatch.setattr(control, "_post", lambda method, data: sent.append(data) or {"ok": True})
    control.send_startup_prompt({"coins": {"PF_ETHUSD": {"enabled": True, "timeframe": "1h"}}})
    assert len(sent) == 2
    assert "کنترل چندارزی" in sent[0]["text"]
    markup = json.loads(sent[1]["reply_markup"])\n    labels = [b["text"] for row in markup["inline_keyboard"] for b in row]\n    assert "🟢 PF_ETHUSD" in labels
