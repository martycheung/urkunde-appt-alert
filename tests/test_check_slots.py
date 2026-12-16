import base64
import hashlib
import json
from unittest.mock import MagicMock, patch

import pytest

import check_slots
from check_slots import (
    APPOINTMENT_TARGETS,
    AltSolver,
    AppointmentTarget,
    build_api_url,
)


def test_appointment_targets_include_personalausweis_service() -> None:
    """Configure the combined service as disabled alongside KVR Urkunde."""
    target = next(
        target for target in APPOINTMENT_TARGETS if target.captcha_required
    )

    assert target.name == "Personalausweis and Reisepass"
    assert target.office_ids == (10502,)
    assert target.service_ids == (1063441, 1063453)
    assert target.service_counts == (1, 1)
    assert target.booking_url.endswith("#/services/1063441")
    assert target.enabled is False


def test_build_api_url_preserves_services_counts_and_captcha() -> None:
    """Build the exact multi-service query used by the new target."""
    target = AppointmentTarget(
        name="Personalausweis and Reisepass",
        office_ids=(10502,),
        service_ids=(1063441, 1063453),
        service_counts=(1, 1),
        booking_url=(
            "https://stadt.muenchen.de/buergerservice/"
            "terminvereinbarung.html#/services/1063441"
        ),
        captcha_required=True,
    )

    url = build_api_url(
        "https://example.test/appointments/",
        target,
        start_date="2026-12-07",
        end_date="2027-06-07",
        captcha_token="captcha-value",
    )

    assert url == (
        "https://example.test/appointments/"
        "?startDate=2026-12-07&endDate=2027-06-07"
        "&officeIds=10502&serviceIds=1063441%2C1063453"
        "&serviceCounts=1%2C1&captchaToken=captcha-value"
        "&slotsStartDate=2026-12-07&slotsEndDate=2026-12-07"
    )


def test_alt_solver_hash_challenge_computes_expected_digest() -> None:
    """Compute hex digest matching SHA-256 of salt concatenated with number."""
    solver = AltSolver()
    expected = hashlib.sha256(b"test-salt42").hexdigest()

    actual = solver.hash_challenge("test-salt", 42, "SHA-256")

    assert actual == expected


def test_alt_solver_encode_solution_returns_compact_base64_json() -> None:
    """Base64-encode a compact JSON payload with no extra whitespace."""
    solver = AltSolver()
    payload = {"number": 7, "salt": "abc"}

    encoded = solver.encode_solution(payload)
    decoded_raw = base64.b64decode(encoded).decode("utf-8")

    assert decoded_raw == '{"number":7,"salt":"abc"}'


def test_alt_solver_solve_captcha_finds_valid_solution() -> None:
    """Solve an ALTCHA challenge and return a valid Base64-encoded token."""
    solver = AltSolver()
    salt = "my-salt"
    secret_number = 37
    challenge = hashlib.sha256(f"{salt}{secret_number}".encode()).hexdigest()
    captcha = {
        "algorithm": "SHA-256",
        "challenge": challenge,
        "salt": salt,
        "signature": "sig-123",
        "maxnumber": 100,
    }

    token = solver.solve_captcha(captcha)

    assert token is not None
    decoded = json.loads(base64.b64decode(token).decode("utf-8"))
    assert decoded["algorithm"] == "SHA-256"
    assert decoded["challenge"] == challenge
    assert decoded["number"] == secret_number
    assert decoded["salt"] == salt
    assert decoded["signature"] == "sig-123"
    assert isinstance(decoded["took"], int)
    assert decoded["took"] >= 0


def test_alt_solver_solve_captcha_returns_none_when_unsolved() -> None:
    """Return None when no number up to maxnumber matches the challenge."""
    solver = AltSolver()
    captcha = {
        "algorithm": "SHA-256",
        "challenge": "0" * 64,
        "salt": "salt",
        "signature": "sig",
        "maxnumber": 10,
    }

    assert solver.solve_captcha(captcha) is None


def test_alt_solver_get_captcha_returns_json_on_200() -> None:
    """Fetch and return the challenge JSON when the endpoint returns 200."""
    mock_session = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {"challenge": "abc"}
    mock_session.get.return_value = mock_response

    solver = AltSolver(session=mock_session)
    result = solver.get_captcha("https://example.test/captcha", timeout=15)

    assert result == {"challenge": "abc"}
    mock_session.get.assert_called_once_with(
        "https://example.test/captcha", timeout=15
    )


def test_alt_solver_get_captcha_raises_on_non_200() -> None:
    """Raise RuntimeError when the CAPTCHA endpoint returns non-200."""
    mock_session = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 503
    mock_session.get.return_value = mock_response

    solver = AltSolver(session=mock_session)

    with pytest.raises(RuntimeError, match="503"):
        solver.get_captcha("https://example.test/captcha")


def test_alt_solver_solve_captcha_v2_finds_valid_solution() -> None:
    """Solve an ALTCHA v2 challenge and return a Base64-encoded payload."""
    solver = AltSolver()
    captcha = {
        "parameters": {
            "algorithm": "SHA-256",
            "nonce": "01020304",
            "salt": "05060708",
            "cost": 2,
            "keyLength": 32,
            "keyPrefix": "0",
        },
        "signature": "sig-v2",
    }

    encoded = solver.solve_captcha(captcha)

    assert encoded is not None
    decoded = json.loads(base64.b64decode(encoded).decode("utf-8"))
    assert decoded["challenge"] == captcha
    solution = decoded["solution"]
    assert isinstance(solution["counter"], int)
    assert solution["derivedKey"].startswith("0")
    assert isinstance(solution["time"], int)
    assert solution["time"] >= 0


def test_alt_solver_verify_captcha_returns_token() -> None:
    """POST the solved payload to the verify endpoint and return the token."""
    mock_session = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "meta": {"success": True},
        "data": {"valid": True},
        "token": "verified-token",
    }
    mock_session.post.return_value = mock_response

    solver = AltSolver(session=mock_session)
    token = solver.verify_captcha(
        "https://example.test/verify", "encoded-payload", timeout=15
    )

    assert token == "verified-token"
    mock_session.post.assert_called_once_with(
        "https://example.test/verify",
        json={"payload": "encoded-payload"},
        timeout=15,
    )


def test_alt_solver_verify_captcha_raises_on_invalid_response() -> None:
    """Raise RuntimeError when verification does not succeed."""
    mock_session = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = {
        "meta": {"success": False},
        "data": {"valid": False},
    }
    mock_session.post.return_value = mock_response

    solver = AltSolver(session=mock_session)

    with pytest.raises(RuntimeError, match="verification failed"):
        solver.verify_captcha("https://example.test/verify", "encoded-payload")


def test_main_solves_captcha_only_for_captcha_required_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Solve and verify ALTCHA only when enabled target needs CAPTCHA."""
    monkeypatch.setattr(
        check_slots, "BASE_API_URL", "https://example.test/slots"
    )
    monkeypatch.setattr(check_slots, "TELEGRAM_TOKEN", "tg-token")
    monkeypatch.setattr(check_slots, "TELEGRAM_CHAT_ID", "chat-id")
    monkeypatch.setattr(check_slots, "START_DATE", "2026-12-17")
    monkeypatch.setattr(
        check_slots, "CAPTCHA_API_URL", "https://example.test/captcha"
    )
    monkeypatch.setattr(
        check_slots, "CAPTCHA_VERIFY_URL", "https://example.test/verify"
    )
    monkeypatch.setattr(
        check_slots,
        "APPOINTMENT_TARGETS",
        (
            AppointmentTarget(
                name="KVR Urkunde",
                office_ids=(10471,),
                service_ids=(1071907,),
                service_counts=(1,),
                booking_url="https://muenchen.de",
            ),
            AppointmentTarget(
                name="Personalausweis and Reisepass",
                office_ids=(10502,),
                service_ids=(1063441, 1063453),
                service_counts=(1, 1),
                booking_url="https://muenchen.de",
                captcha_required=True,
                enabled=True,
            ),
        ),
    )

    mock_session = MagicMock()
    slot_response = MagicMock()
    slot_response.status_code = 200
    slot_response.json.return_value = {"availableDays": []}
    mock_session.get.return_value = slot_response

    with (
        patch("check_slots.requests.Session", return_value=mock_session),
        patch.object(
            AltSolver, "get_captcha", return_value={"parameters": {}}
        ) as mock_get_captcha,
        patch.object(
            AltSolver, "solve_captcha", return_value="solved-payload"
        ) as mock_solve_captcha,
        patch.object(
            AltSolver, "verify_captcha", return_value="verified-token"
        ) as mock_verify_captcha,
    ):
        check_slots.main()

    mock_get_captcha.assert_called_once_with(
        "https://example.test/captcha", timeout=15
    )
    mock_solve_captcha.assert_called_once_with({"parameters": {}})
    mock_verify_captcha.assert_called_once_with(
        "https://example.test/verify", "solved-payload", timeout=15
    )

    called_urls = [call.args[0] for call in mock_session.get.call_args_list]
    assert called_urls[0] == "https://stadt.muenchen.de"
    assert "captchaToken=" not in called_urls[1]
    assert "captchaToken=verified-token" in called_urls[2]
    assert "startDate=2026-12-17" in called_urls[2]


def test_main_skips_disabled_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip disabled targets without solving CAPTCHA or calling slot API."""
    monkeypatch.setattr(
        check_slots, "BASE_API_URL", "https://example.test/slots"
    )
    monkeypatch.setattr(check_slots, "TELEGRAM_TOKEN", "tg-token")
    monkeypatch.setattr(check_slots, "TELEGRAM_CHAT_ID", "chat-id")

    mock_session = MagicMock()
    slot_response = MagicMock()
    slot_response.status_code = 200
    slot_response.json.return_value = {"availableDays": []}
    mock_session.get.return_value = slot_response

    with (
        patch("check_slots.requests.Session", return_value=mock_session),
        patch.object(AltSolver, "get_captcha") as mock_get_captcha,
    ):
        check_slots.main()

    mock_get_captcha.assert_not_called()
    called_urls = [call.args[0] for call in mock_session.get.call_args_list]
    assert len(called_urls) == 2
    assert called_urls[0] == "https://stadt.muenchen.de"
    assert "officeIds=10471" in called_urls[1]


def test_main_skips_target_when_captcha_cannot_be_solved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip querying the slot API for a target if AltSolver returns None."""
    monkeypatch.setattr(
        check_slots, "BASE_API_URL", "https://example.test/slots"
    )
    monkeypatch.setattr(check_slots, "TELEGRAM_TOKEN", "tg-token")
    monkeypatch.setattr(check_slots, "TELEGRAM_CHAT_ID", "chat-id")
    monkeypatch.setattr(
        check_slots,
        "APPOINTMENT_TARGETS",
        (
            AppointmentTarget(
                name="KVR Urkunde",
                office_ids=(10471,),
                service_ids=(1071907,),
                service_counts=(1,),
                booking_url="https://muenchen.de",
            ),
            AppointmentTarget(
                name="Personalausweis and Reisepass",
                office_ids=(10502,),
                service_ids=(1063441, 1063453),
                service_counts=(1, 1),
                booking_url="https://muenchen.de",
                captcha_required=True,
                enabled=True,
            ),
        ),
    )

    mock_session = MagicMock()
    slot_response = MagicMock()
    slot_response.status_code = 200
    slot_response.json.return_value = {"availableDays": []}
    mock_session.get.return_value = slot_response

    with (
        patch("check_slots.requests.Session", return_value=mock_session),
        patch.object(
            AltSolver, "get_captcha", return_value={"challenge": "c"}
        ),
        patch.object(AltSolver, "solve_captcha", return_value=None),
    ):
        check_slots.main()

    called_urls = [call.args[0] for call in mock_session.get.call_args_list]
    assert len(called_urls) == 2
    assert called_urls[0] == "https://stadt.muenchen.de"
    assert "officeIds=10471" in called_urls[1]
