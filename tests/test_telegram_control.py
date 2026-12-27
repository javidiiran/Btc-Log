import services.telegram_control as control


def _callback(data, update_id=1):
    return {
        "update_id": update_id,
        "callback_query": {
            "id": "callback-1",
            "data": data,
            "message": {"message_id": 42, "chat": {"id": 123}},
        },
    }


def test_remove_coin_clears_active_selection_and_saves(monkeypatch):
    state = {
        "selection": {"symbol": "PF_TAOUSD", "timeframe": "30m"},
        "selection_pending_symbol": "PF_TAOUSD",
    }
    saved = []
    edited = []
    monkeypatch.setattr(control, "TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(control, "_get_updates", lambda offset: [_callback("remove_coin:PF_TAOUSD")])
    monkeypatch.setattr(control, "_post", lambda *args, **kwargs: {"ok": True})
    monkeypatch.setattr(control, "_edit_control",
                        lambda chat, message, text, markup: edited.append((text, markup)))
    offset = control.poll_once(0, state, lambda current: saved.append(dict(current)))

    assert offset == 2
    assert state["selection"] == {}
    assert "selection_pending_symbol" not in state
    assert saved and saved[-1]["selection"] == {}
    assert "از چرخه اسکن و گزارش حذف شد" in edited[-1][0]


def test_stale_remove_button_cannot_remove_different_active_coin(monkeypatch):
    state = {"selection": {"symbol": "PF_ETHUSD", "timeframe": "1h"}}
    saved = []
    edited = []
    monkeypatch.setattr(control, "TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(control, "_get_updates", lambda offset: [_callback("remove_coin:PF_TAOUSD")])
    monkeypatch.setattr(control, "_post", lambda *args, **kwargs: {"ok": True})
    monkeypatch.setattr(control, "_edit_control",
                        lambda chat, message, text, markup: edited.append((text, markup)))
    control.poll_once(0, state, lambda current: saved.append(dict(current)))

    assert state["selection"] == {"symbol": "PF_ETHUSD", "timeframe": "1h"}
    assert saved == []
    assert "دیگر انتخاب فعال نیست" in edited[-1][0]


def test_latest_status_callback_sends_manual_snapshot_without_scanning(monkeypatch):
    import threading
    import services.telegram_control as control
    sent = []

    class ImmediateThread:
        def __init__(self, target, args=(), kwargs=None, **options):
            self.target, self.args, self.kwargs = target, args, kwargs or {}
        def start(self):
            self.target(*self.args, **self.kwargs)

    monkeypatch.setattr(threading, "Thread", ImmediateThread)
    monkeypatch.setattr(control, "_get_updates", lambda offset: [{
        "update_id": 11,
        "callback_query": {
            "id": "cb-1",
            "data": "latest_status",
            "message": {"chat": {"id": control.TELEGRAM_CHAT_ID}, "message_id": 55},
        },
    }])
    monkeypatch.setattr(control, "_post", lambda method, data=None, files=None: {"ok": True})
    monkeypatch.setattr("selected_smc.send_latest_status_report", lambda state: sent.append(dict(state)))
    state = {"selection": {"symbol": "PF_TAOUSD", "timeframe": "30m"}}
    control.poll_once(0, state, lambda value: None)
    assert sent == [state]


def test_startup_prompt_shows_controls_and_active_coin_removal(monkeypatch):
    import json
    sent = []
    monkeypatch.setattr(control, "TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(control, "_post", lambda method, data: sent.append(data) or {"ok": True})
    control.send_startup_prompt({"selection": {"symbol": "PF_TAOUSD", "timeframe": "30m"}})
    assert len(sent) == 1
    markup = json.loads(sent[0]["reply_markup"])
    callbacks = [button["callback_data"] for row in markup["inline_keyboard"] for button in row]
    assert callbacks == ["choose_coin:0", "remove_coin:PF_TAOUSD", "latest_status"]


def test_startup_prompt_shows_choose_and_latest_status_without_selection(monkeypatch):
    import json
    sent = []
    monkeypatch.setattr(control, "TELEGRAM_CHAT_ID", "123")
    monkeypatch.setattr(control, "_post", lambda method, data: sent.append(data) or {"ok": True})
    control.send_startup_prompt({"selection": {}})
    markup = json.loads(sent[0]["reply_markup"])
    callbacks = [button["callback_data"] for row in markup["inline_keyboard"] for button in row]
    assert callbacks == ["choose_coin:0", "remove_selected", "latest_status"]


def test_selection_menu_always_shows_remove_control_without_active_coin():
    markup = control._selection_markup()
    callbacks = [button["callback_data"] for row in markup["inline_keyboard"] for button in row]
    assert callbacks == ["choose_coin:0", "remove_selected", "latest_status"]


def test_selection_menu_remove_control_targets_active_coin_when_known():
    markup = control._selection_markup(symbol="PF_TAOUSD")
    callbacks = [button["callback_data"] for row in markup["inline_keyboard"] for button in row]
    assert callbacks == ["choose_coin:0", "remove_coin:PF_TAOUSD", "latest_status"]
