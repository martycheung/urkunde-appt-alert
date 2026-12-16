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
START_DATE = os.environ.get("START_DATE") or "2026-12-17"
TARGET_BEFORE_DATE = os.environ.get("TARGET_BEFORE_DATE", "2027-01-27")
CAPTCHA_API_URL = os.environ.get(
    "CAPTCHA_API_URL",
    "https://www48.muenchen.de/buergeransicht/api/citizen/captcha-challenge/",
)
CAPTCHA_VERIFY_URL = os.environ.get(
    "CAPTCHA_VERIFY_URL",
    "https://www48.muenchen.de/buergeransicht/api/citizen/captcha-verify/",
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
    :param enabled: Whether this target is actively checked
    :type enabled: bool
    :raises ValueError: If service and quantity counts differ
    """

    name: str
    office_ids: tuple[int, ...]
    service_ids: tuple[int, ...]
    service_counts: tuple[int, ...]
    booking_url: str
    captcha_required: bool = False
    enabled: bool = True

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
        captcha_required=True,
        enabled=False,
    ),
    AppointmentTarget(
        name="Personalausweis and Reisepass",
        office_ids=(10502,),
        service_ids=(1063441, 1063453),
        service_counts=(1, 1),
        booking_url=BOOKING_URL_ID_PASSPORT,
        captcha_required=True,
        enabled=True,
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

    def derive_key_v2(
        self,
        parameters: dict[str, Any],
        salt: bytes,
        password: bytes,
    ) -> bytes:
        """Derive a candidate key for an ALTCHA v2 challenge.

        Supports ``PBKDF2/SHA-*`` using ``hashlib.pbkdf2_hmac`` as well as
        iterated ``SHA-256``/``SHA-384``/``SHA-512`` hashing over
        ``salt + password`` repeated ``max(1, cost)`` times, truncated to
        ``keyLength`` bytes.

        :param parameters: ALTCHA v2 challenge parameter dictionary
        :type parameters: dict[str, Any]
        :param salt: Decoded salt bytes
        :type salt: bytes
        :param password: Nonce concatenated with big-endian uint32 counter
        :type password: bytes
        :return: Derived key bytes of length ``keyLength``
        :rtype: bytes
        """
        algorithm: str = parameters["algorithm"]
        cost = max(1, int(parameters.get("cost", 1)))
        key_length = int(parameters.get("keyLength", 32))

        if algorithm.startswith("PBKDF2/"):
            hash_name = algorithm.split("/", 1)[1].lower().replace("-", "")
            return hashlib.pbkdf2_hmac(
                hash_name, password, salt, cost, dklen=key_length
            )

        hash_name = algorithm.lower().replace("-", "")
        derived = salt + password
        for _ in range(cost):
            derived = hashlib.new(hash_name, derived).digest()
        return derived[:key_length]

    def solve_captcha_v2(
        self,
        captcha: dict[str, Any],
        timeout: float = 90.0,
    ) -> str | None:
        """Solve an ALTCHA v2 proof-of-work challenge.

        Iterates an incrementing big-endian uint32 counter appended to the
        decoded nonce, derives keys with :meth:`derive_key_v2`, and returns
        the Base64-encoded JSON payload once a derived key matches
        ``keyPrefix`` or ``None`` if ``timeout`` seconds elapse.

        :param captcha: Challenge dictionary with ``parameters`` and
            ``signature``
        :type captcha: dict[str, Any]
        :param timeout: Maximum solve duration in seconds
        :type timeout: float
        :return: Base64-encoded solution payload, or ``None`` on timeout
        :rtype: str or None
        """
        parameters: dict[str, Any] = captcha["parameters"]
        nonce_bytes = bytes.fromhex(parameters["nonce"])
        salt_bytes = bytes.fromhex(parameters["salt"])
        key_prefix = str(parameters["keyPrefix"]).lower()

        start_time = time.perf_counter()
        counter = 0

        while True:
            elapsed = time.perf_counter() - start_time
            if counter % 10 == 0 and elapsed > timeout:
                return None

            password = nonce_bytes + counter.to_bytes(4, "big")
            derived_hex = self.derive_key_v2(
                parameters, salt_bytes, password
            ).hex()

            if derived_hex.startswith(key_prefix):
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)
                payload = {
                    "challenge": {
                        "parameters": parameters,
                        "signature": captcha["signature"],
                    },
                    "solution": {
                        "counter": counter,
                        "derivedKey": derived_hex,
                        "time": elapsed_ms,
                    },
                }
                return self.encode_solution(payload)

            counter += 1

    def solve_captcha(self, captcha: dict[str, Any]) -> str | None:
        """Brute-force the proof-of-work solution for an ALTCHA challenge.

        Dispatches to :meth:`solve_captcha_v2` when ``captcha`` contains a
        ``parameters`` mapping (ALTCHA v2). Otherwise solves an ALTCHA v1
        challenge by iterating from ``0`` through ``captcha["maxnumber"]``
        inclusive until ``hash(salt + number)`` equals ``challenge``.

        :param captcha: ALTCHA v1 or v2 challenge dictionary
        :type captcha: dict[str, Any]
        :return: Base64-encoded solution string, or ``None`` if unsolved
        :rtype: str or None
        """
        if "parameters" in captcha:
            return self.solve_captcha_v2(captcha)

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

    def verify_captcha(
        self,
        verify_url: str,
        payload: str,
        **kwargs: Any,
    ) -> str:
        """Exchange a solved ALTCHA payload for a server-verified token.

        Sends an HTTP POST request with ``{"payload": payload}`` to
        ``verify_url``, checks for HTTP 200 as well as ``meta.success`` and
        ``data.valid`` flags, and returns the issued ``token``.

        :param verify_url: Endpoint URL that verifies the solved payload
        :type verify_url: str
        :param payload: Base64-encoded ALTCHA solution payload
        :type payload: str
        :param kwargs: Optional keyword arguments forwarded to the POST request
        :type kwargs: Any
        :return: Verified CAPTCHA token string
        :rtype: str
        :raises RuntimeError: If verification fails or no token is returned
        """
        poster = (
            self.session.post if self.session is not None else requests.post
        )
        response = poster(verify_url, json={"payload": payload}, **kwargs)

        if response.status_code != 200:
            raise RuntimeError(
                "CAPTCHA verify API returned non-200 status code: "
                f"{response.status_code}"
            )

        body: dict[str, Any] = response.json()
        is_valid = (
            body.get("meta", {}).get("success") is True
            and body.get("data", {}).get("valid") is True
        )
        token = body.get("token")
        if not is_valid or not token:
            raise RuntimeError("CAPTCHA verification failed")

        return str(token)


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
    start_date = START_DATE
    end_date = (munich_now + timedelta(days=180)).strftime("%Y-%m-%d")

    session = requests.Session()
    session.headers.update(HEADERS)
    solver = AltSolver(session=session)

    try:
        session.get("https://stadt.muenchen.de", timeout=15)

        for target in APPOINTMENT_TARGETS:
            if not target.enabled:
                print(f"Skipping {target.name}: alert is disabled.")
                continue
            captcha_token: str | None = None
            if target.captcha_required:
                try:
                    captcha = solver.get_captcha(CAPTCHA_API_URL, timeout=15)
                    solved_payload = solver.solve_captcha(captcha)
                    if not solved_payload:
                        print(
                            f"Skipping {target.name}: failed to solve CAPTCHA."
                        )
                        continue
                    captcha_token = solver.verify_captcha(
                        CAPTCHA_VERIFY_URL, solved_payload, timeout=15
                    )
                except RuntimeError as error:
                    print(f"Skipping {target.name}: {error}")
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
