import os
import sys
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
CAPTCHA_TOKEN = os.environ.get("CAPTCHA_TOKEN")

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

    try:
        session.get("https://stadt.muenchen.de", timeout=15)

        for target in APPOINTMENT_TARGETS:
            if target.captcha_required and not CAPTCHA_TOKEN:
                print(
                    f"Skipping {target.name}: CAPTCHA_TOKEN is not available."
                )
                continue
            api_url = build_api_url(
                BASE_API_URL,
                target,
                start_date,
                end_date,
                captcha_token=CAPTCHA_TOKEN,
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
