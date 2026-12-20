from unittest.mock import Mock

import pytest
import requests

import check_passport_status as checker


def session_with_status(status):
    session = Mock()
    session.cookies.get.return_value = "csrf-token"
    session.get.return_value = Mock(
        status_code=200,
        json=Mock(return_value={"docTypePraefix": {"reisepass": "TEST"}}),
    )
    session.post.return_value = Mock(
        status_code=200, json=Mock(return_value={"status": status}),
    )
    return session


def test_widget_request_format():
    session = session_with_status("IN_BEARBEITUNG")
    assert checker.check_status(session, "TEST123456") == ("available", "IN_BEARBEITUNG")
    kwargs = session.post.call_args.kwargs
    assert kwargs["json"] == {"nummer": "TEST123456", "typ": "REISEPASS"}
    assert kwargs["headers"]["X-XSRF-TOKEN"] == "csrf-token"
    assert kwargs["allow_redirects"] is False


def test_info_outage_does_not_submit_code():
    session = session_with_status("IN_BEARBEITUNG")
    session.get.return_value.status_code = 503
    assert checker.check_status(session, "TEST123456") == ("unavailable", None)
    session.post.assert_not_called()


@pytest.mark.parametrize("http_status,availability,status", [
    (503, "unavailable", None),
    (403, "error", None),
    (302, "error", None),
    (404, "available", "DOKUMENT_UNBEKANNT"),
])
def test_response_codes(http_status, availability, status):
    session = session_with_status("IN_BEARBEITUNG")
    session.post.return_value.status_code = http_status
    assert checker.check_status(session, "TEST123456") == (availability, status)


def test_unrecognised_response_is_not_a_passport_status():
    session = session_with_status("NEW_UNDOCUMENTED_STATUS")
    assert checker.check_status(session, "TEST123456") == ("error", None)


def test_outage_recovery_and_completion_deduplication():
    state = {}
    for count in range(1, 5):
        state, messages = checker.transition(state, "unavailable", None)
        assert messages == []
        assert state["failures"] == count
    state, messages = checker.transition(state, "available", "IN_BEARBEITUNG")
    assert messages == [checker.STATUS_MESSAGES["IN_BEARBEITUNG"]]
    assert state["failures"] == 0
    state, messages = checker.transition(state, "available", "IN_BEARBEITUNG")
    assert messages == []
    state, messages = checker.transition(state, "available", "BEREIT_ZUR_ABHOLUNG")
    assert "ready for collection" in messages[0]
    state, messages = checker.transition(state, "available", "BEREIT_ZUR_ABHOLUNG")
    assert messages == []


@pytest.mark.parametrize("status", ["IN_BEARBEITUNG", "BEREIT_ZUR_ABHOLUNG"])
def test_recovery_alerts_only_if_status_changed(status):
    state = {"availability": "available", "status": "IN_BEARBEITUNG"}
    state, messages = checker.transition(state, "error", None)
    assert state["status"] == "IN_BEARBEITUNG"
    assert messages == []
    _, messages = checker.transition(state, "available", status)
    expected = [] if status == "IN_BEARBEITUNG" else [checker.STATUS_MESSAGES[status]]
    assert messages == expected


@pytest.mark.parametrize("status", ["IN_BEARBEITUNG", "BEREIT_ZUR_ABHOLUNG"])
def test_first_status_alerts_then_identical_check_is_quiet(status):
    state, messages = checker.transition({}, "available", status)
    assert len(messages) == 1
    _, messages = checker.transition(state, "available", status)
    assert messages == []


def test_failed_alert_does_not_advance_state(tmp_path, monkeypatch, capsys):
    path = tmp_path / "state.json"
    monkeypatch.setattr(checker, "STATE_PATH", path)
    for key, value in {"PASSPORT_APPLICATION_CODE": "TEST123456",
                       "TELEGRAM_TOKEN": "private-token", "TELEGRAM_CHAT_ID": "123"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(checker, "check_status", lambda *_: ("available", "IN_BEARBEITUNG"))
    sender = Mock(side_effect=requests.RequestException("private-token TEST123456"))
    monkeypatch.setattr(checker, "send_alert", sender)
    assert checker.main() == 1
    assert not path.exists()
    output = capsys.readouterr().out
    assert "private-token" not in output
    assert "TEST123456" not in output


def test_persisted_state_contains_no_application_code(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    monkeypatch.setattr(checker, "STATE_PATH", path)
    for key, value in {"PASSPORT_APPLICATION_CODE": "TEST123456",
                       "TELEGRAM_TOKEN": "private-token", "TELEGRAM_CHAT_ID": "123"}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(checker, "check_status", lambda *_: ("available", "IN_BEARBEITUNG"))
    sender = Mock()
    monkeypatch.setattr(checker, "send_alert", sender)
    assert checker.main() == 0
    assert "TEST123456" not in path.read_text()
    assert "private-token" not in path.read_text()
    assert "TEST123456" not in sender.call_args.args[0]
