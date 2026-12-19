"""Check Munich's passport widget API without logging application details."""

import json
import os
import re
import sys
from pathlib import Path

import requests

ORIGIN = "https://mpdz-passverfolgung.muenchen.de"
STATUS_URL = "https://stadt.muenchen.de/infos/status-personalausweis-reisepass.html"
STATE_PATH = Path(".passport-state/state.json")
STATUS_MESSAGES = {
    "IN_BEARBEITUNG": "Your passport application is in process.",
    "BEREIT_ZUR_ABHOLUNG": "Your passport is complete and ready for collection!",
    "AUSGEHAENDIGT": "Your passport has been collected.",
    "UNBEKANNT": "The service has no application status information yet.",
    "DOKUMENT_UNBEKANNT": "The service does not recognise the application code. Check your secret.",
    "IN_DIREKTVERSAND": "Your passport has been dispatched.",
    "DIREKTVERSAND_FEHLGESCHLAGEN": "Passport delivery failed. Check the status page for collection instructions.",
    "DIREKTVERSAND_ZUGESTELLT": "Your passport has been delivered!",
}


def check_status(session, code):
    """Return (availability, status), using the public widget's request format.

    The widget displays its maintenance notice on info-endpoint failures or
    server errors. HTTP/network failures are never treated as passport statuses.
    """
    response = session.get(f"{ORIGIN}/actuator/info", timeout=30, allow_redirects=False)
    if response.status_code != 200:
        return "unavailable", None
    info = response.json()
    prefixes = info.get("docTypePraefix", {}).get("reisepass")
    if not isinstance(prefixes, str):
        return "error", None
    if code[:4] not in prefixes.split(","):
        return "available", "DOKUMENT_UNBEKANNT"
    headers = {"Content-Type": "application/json", "Origin": ORIGIN}
    token = session.cookies.get("XSRF-TOKEN")
    if token:
        headers["X-XSRF-TOKEN"] = token
    response = session.post(
        f"{ORIGIN}/api/passstatusabfrage-backend-service/rest/ausweisstatus/search",
        json={"nummer": code, "typ": "REISEPASS"},
        headers=headers, timeout=30, allow_redirects=False,
    )
    if response.status_code >= 500:
        return "unavailable", None
    if response.status_code == 404:
        return "available", "DOKUMENT_UNBEKANNT"
    if response.status_code != 200:
        return "error", None
    status = response.json().get("status")
    if status not in STATUS_MESSAGES:
        return "error", None
    return "available", status


def transition(previous, availability, status):
    """Build privacy-safe persisted state and messages; retain last good status."""
    state = dict(previous)
    messages = []
    failed = availability != "available"
    failures = previous.get("failures", 0) + 1 if failed else 0
    state.update(availability=availability, failures=failures)
    if failed:
        if previous.get("availability") is None:
            messages.append(
                "First passport check: the service is currently unavailable "
                "(possibly maintenance)."
                if availability == "unavailable" else
                "First passport check: a network error or unexpected response "
                "prevented checking your application status."
            )
        elif failures == 3:
            messages.append(
                "Passport checker: three consecutive checks failed. The service may "
                "be under maintenance, unavailable, or returning an unexpected response."
            )
    else:
        if previous.get("availability") in {"unavailable", "error"}:
            messages.append("The passport status service is responding again.")
        if status != previous.get("status"):
            messages.append(STATUS_MESSAGES[status])
        state["status"] = status
    return state, messages


def send_alert(message, token, chat_id):
    """Do not surface Telegram exceptions, which can contain the bot token."""
    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": f"{message}\n\n{STATUS_URL}",
              "disable_web_page_preview": True},
        timeout=30,
    )
    response.raise_for_status()
    if response.json().get("ok") is not True:
        raise RuntimeError("Telegram rejected the alert")


def main():
    code = os.environ.get("PASSPORT_APPLICATION_CODE", "").strip().upper()
    token = os.environ.get("TELEGRAM_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
    if not re.fullmatch(r"[A-Z0-9]{10}", code) or not token or not chat_id:
        print("Configure PASSPORT_APPLICATION_CODE (10 letters/digits), TELEGRAM_TOKEN and TELEGRAM_CHAT_ID secrets.")
        return 1
    previous = json.loads(STATE_PATH.read_text()) if STATE_PATH.exists() else {}
    try:
        with requests.Session() as session:
            availability, status = check_status(session, code)
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        availability, status = "error", None
    state, messages = transition(previous, availability, status)
    try:
        if messages:
            send_alert("\n\n".join(messages), token, chat_id)
    except (requests.RequestException, ValueError, RuntimeError):
        print("Telegram delivery failed; state was not advanced so the next run retries.")
        return 1
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state) + "\n")
    print(f"Passport check: {availability}; consecutive failures: {state['failures']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
