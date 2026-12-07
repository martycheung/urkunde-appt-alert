import base64
import hashlib
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

BASE_API_URL = os.environ.get("BASE_API_URL")
BOOKING_URL = os.environ.get("BOOKING_URL", "https://muenchen.de")
BOOKING_URL_ID_PASSPORT = os.environ.get(
    "BOOKING_URL_ID_PASSPORT",
    (
        "https://stadt.muenchen.de/buergerservice/"
        "terminvereinbarung.html#/services/1063441"
    ),
)
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
TARGET_BEFORE_DATE = os.environ.get("TARGET_BEFORE_DATE", "2027-01-27")
CAPTCHA_API_URL = os.environ.get(
    "CAPTCHA_API_URL",
    "https://www48.muenchen.de/buergeransicht/api/citizen/captcha-details/",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": (
        "https://stadt.muenchen.de/buergerservice/terminvereinbarung.html"
    ),
}


@dataclass(frozen=True)
class AppointmentTarget:
    """Describe one appointment service and the offices to monitor.

    :param name: Human-readable service name
    :type name: str
    :param office_ids: Office IDs that provide the services
    :type office_ids: tuple[int, ...]
    :param service_ids: Portal service IDs requested together
    :type service_ids: tuple[int, ...]
    :param service_counts: Quantity requested for each service
    :type service_counts: tuple[int, ...]
    :param booking_url: URL opened from the Telegram alert
    :type booking_url: str
    :param captcha_required: Whether the target needs a runtime CAPTCHA token
    :type captcha_required: bool
    :raises ValueError: If service and quantity counts differ
    """

    name: str
    office_ids: tuple[int, ...]
    service_ids: tuple[int, ...]
    service_counts: tuple[int, ...]
    booking_url: str
    captcha_required: bool = False

    def __post_init__(self) -> None:
        """Validate that every service has a corresponding quantity."""
        if len(self.service_ids) != len(self.service_counts):
            raise ValueError("Each service ID requires one service count")


APPOINTMENT_TARGETS = (
    AppointmentTarget(
        name="KVR Urkunde",
        office_ids=(10471,),
        service_ids=(1071907,),
        service_counts=(1,),
        booking_url=BOOKING_URL,
    ),
    AppointmentTarget(
        name="Personalausweis and Reisepass",
        office_ids=(10502,),
        service_ids=(1063441, 1063453),
        service_counts=(1, 1),
        booking_url=BOOKING_URL_ID_PASSPORT,
        captcha_required=True,
    ),
)


def build_api_url(
    base_url: str,
    target: AppointmentTarget,
    start_date: str,
    end_date: str,
    captcha_token: str | None = None,
) -> str:
    """Build the slot API URL for a target and inclusive search window.

    :param base_url: Appointment API endpoint
    :type base_url: str
    :param target: Services and offices to query
    :type target: AppointmentTarget
    :param start_date: First date in the appointment search window
    :type start_date: str
    :param end_date: Last date in the appointment search window
    :type end_date: str
    :param captcha_token: Optional token issued after CAPTCHA verification
    :type captcha_token: str or None
    :return: Fully encoded appointment API URL
    :rtype: str
    """
    separator = "&" if "?" in base_url else "?"
    office_ids = ",".join(str(office_id) for office_id in target.office_ids)
    service_ids = ",".join(
        str(service_id) for service_id in target.service_ids
    )
    service_counts = ",".join(
        str(service_count) for service_count in target.service_counts
    )
    parameters = {
        "startDate": start_date,
        "endDate": end_date,
        "officeIds": office_ids,
        "serviceIds": service_ids,
        "serviceCounts": service_counts,
    }
    if captcha_token:
        parameters["captchaToken"] = captcha_token
    parameters.update(
        {
            "slotsStartDate": start_date,
            "slotsEndDate": start_date,
        }
    )
    return f"{base_url}{separator}{urlencode(parameters)}"


def send_telegram_alert(target: AppointmentTarget, dates: list[str]) -> None:
    """Send a Telegram alert containing dates and the target booking link.

    :param target: Appointment target whose dates were found
    :type target: AppointmentTarget
    :param dates: ISO dates available before the configured cutoff
    :type dates: list[str]
    :return: None
    :rtype: None
    """
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    message = (
        f"🚨 <b>Earlier {target.name} Slot Found!</b>\n\n"
        f"<b>Dates:</b> {', '.join(dates)}\n\n"
        f"👉 <a href='{target.booking_url}'>Open Booking Page Now</a>"
    )
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        response = requests.post(url, json=payload, timeout=10)
        response.raise_for_status()
        print(f"Telegram alert sent successfully for {target.name}.")
    except requests.RequestException as error:
        print(f"Failed to send Telegram alert for {target.name}: {error}")


def extract_earlier_dates(data: dict[str, Any]) -> list[str]:
    """Extract available ISO dates strictly before the configured cutoff.

    :param data: Decoded appointment API response
    :type data: dict[str, Any]
    :return: Available dates before the target date
    :rtype: list[str]
    """
    return [
        day["date"]
        for day in data.get("availableDays", [])
        if day.get("date") and day["date"] < TARGET_BEFORE_DATE
    ]


class AltSolver:
    """Solver for ALTCHA proof-of-work challenges.

    :param session: Optional requests session used for fetching challenges
    :type session: requests.Session or None
    """

    def __init__(self, session: requests.Session | None = None) -> None:
        """Initialize the solver with an optional HTTP session.

        :param session: Optional requests session to reuse headers and cookies
        :type session: requests.Session or None
        :return: None
        :rtype: None
        """
        self.session = session

    def get_captcha(self, api_url: str, **kwargs: Any) -> dict[str, Any]:
        """Fetch a challenge payload from the given API URL.

        Sends an HTTP GET request to ``api_url`` using the configured session
        if available or ``requests.get`` otherwise, validates that the status
        code is 200, and returns the decoded JSON payload.

        :param api_url: Endpoint URL returning the ALTCHA challenge JSON
        :type api_url: str
        :param kwargs: Optional keyword arguments forwarded to the GET request
        :type kwargs: Any
        :return: Parsed challenge dictionary
        :rtype: dict[str, Any]
        :raises RuntimeError: If the API returns a non-200 status code
        """
        getter = self.session.get if self.session is not None else requests.get
        response = getter(api_url, **kwargs)

        if response.status_code != 200:
            raise RuntimeError(
                f"API returned non-200 status code: {response.status_code}"
            )

        return response.json()

    def hash_challenge(self, salt: str, number: int, algorithm: str) -> str:
        """Compute the hexadecimal digest of ``salt + str(number)``.

        Normalizes the algorithm name by lowercasing it and removing hyphens
        before computing the digest with ``hashlib``.

        :param salt: Challenge salt string
        :type salt: str
        :param number: Candidate integer appended to the salt
        :type number: int
        :param algorithm: Hash algorithm name such as ``"SHA-256"``
        :type algorithm: str
        :return: Hex-encoded digest
        :rtype: str
        """
        normalized_algorithm = algorithm.lower().replace("-", "")
        payload = f"{salt}{number}".encode("utf-8")
        return hashlib.new(normalized_algorithm, payload).hexdigest()

    def encode_solution(self, solution: dict[str, Any]) -> str:
        """Encode a solution dictionary as a compact Base64 JSON string.

        Serializes ``solution`` without extra whitespace and Base64-encodes
        the resulting UTF-8 bytes.

        :param solution: Solution payload dictionary
        :type solution: dict[str, Any]
        :return: Base64-encoded JSON string
        :rtype: str
        """
        raw = json.dumps(solution, separators=(",", ":")).encode("utf-8")
        return base64.b64encode(raw).decode("utf-8")

    def solve_captcha(self, captcha: dict[str, Any]) -> str | None:
        """Brute-force the proof-of-work number for an ALTCHA challenge.

        Iterates from ``0`` through ``captcha["maxnumber"]`` inclusive, hashing
        ``salt + number`` with the requested algorithm until the digest matches
        ``captcha["challenge"]``. Returns the Base64-encoded solution payload
        or ``None`` if no matching number is found.

        :param captcha: Challenge dictionary with ``algorithm``, ``challenge``,
            ``signature``, ``salt``, and ``maxnumber``
        :type captcha: dict[str, Any]
        :return: Base64-encoded solution string, or ``None`` if unsolved
        :rtype: str or None
        """
        algorithm: str = captcha["algorithm"]
        challenge: str = captcha["challenge"]
        signature: str = captcha["signature"]
        salt: str = captcha["salt"]
        max_number: int = captcha["maxnumber"]

        start_time = time.perf_counter()

        for number in range(0, max_number + 1):
            digest = self.hash_challenge(salt, number, algorithm)

            if digest == challenge:
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                solution = {
                    "algorithm": algorithm,
                    "challenge": challenge,
                    "number": number,
                    "salt": salt,
                    "signature": signature,
                    "took": elapsed_ms,
                }
                return self.encode_solution(solution)

        return None


def main() -> None:
    """Check every configured appointment target and send matching alerts.

    :return: None
    :rtype: None
    :raises SystemExit: If required secrets are missing or an API check fails
    """
    if not all([BASE_API_URL, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID]):
        print("Missing required environment variables. Check GitHub Secrets.")
        sys.exit(1)

    munich_now = datetime.now(ZoneInfo("Europe/Berlin"))
    start_date = munich_now.strftime("%Y-%m-%d")
    end_date = (munich_now + timedelta(days=180)).strftime("%Y-%m-%d")

    session = requests.Session()
    session.headers.update(HEADERS)
    solver = AltSolver(session=session)

    try:
        session.get("https://stadt.muenchen.de", timeout=15)

        for target in APPOINTMENT_TARGETS:
            captcha_token: str | None = None
            if target.captcha_required:
                try:
                    captcha = solver.get_captcha(CAPTCHA_API_URL, timeout=15)
                except RuntimeError as error:
                    print(f"Skipping {target.name}: {error}")
                    continue
                captcha_token = solver.solve_captcha(captcha)
                if not captcha_token:
                    print(f"Skipping {target.name}: failed to solve CAPTCHA.")
                    continue
            api_url = build_api_url(
                BASE_API_URL,
                target,
                start_date,
                end_date,
                captcha_token=captcha_token,
            )
            response = session.get(api_url, timeout=15)
            print(f"{target.name} HTTP Status: {response.status_code}")

            if response.status_code != 200:
                print(f"Unexpected response: {response.text[:200]}")
                continue

            earlier_dates = extract_earlier_dates(response.json())
            if earlier_dates:
                print(f"Earlier {target.name} dates found: {earlier_dates}")
                send_telegram_alert(target, earlier_dates)
            else:
                print(
                    f"No {target.name} dates before {TARGET_BEFORE_DATE} "
                    "right now."
                )
    except requests.RequestException as error:
        print(f"Error checking appointment slots: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
