import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import requests

# Loaded securely from GitHub Repository Secrets
BASE_API_URL = os.environ.get("BASE_API_URL")
BOOKING_URL = os.environ.get("BOOKING_URL", "https://muenchen.de")
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
TARGET_BEFORE_DATE = os.environ.get("TARGET_BEFORE_DATE", "2027-01-27")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://muenchen.de"
}

def send_telegram_alert(dates):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    message = (
        f"🚨 <b>Earlier KVR Urkunde Slot Found!</b>\n\n"
        f"<b>Dates:</b> {', '.join(dates)}\n\n"
        f"👉 <a href='{BOOKING_URL}'>Open Booking Page Now</a>"
    )
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }
    try:
        resp = requests.post(url, json=payload, timeout=10)
        resp.raise_for_status()
        print("Telegram alert sent successfully.")
    except Exception as e:
        print(f"Failed to send Telegram alert: {e}")

def main():
    if not all([BASE_API_URL, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID]):
        print("Missing required environment variables. Check GitHub Secrets.")
        sys.exit(1)

    # Dynamic 6-month search window starting from today in Munich
    munich_now = datetime.now(ZoneInfo("Europe/Berlin"))
    start_date = munich_now.strftime("%Y-%m-%d")
    end_date = (munich_now + timedelta(days=180)).strftime("%Y-%m-%d")

    api_url = (
        f"{BASE_API_URL}"
        f"?startDate={start_date}&endDate={end_date}"
        f"&officeIds=10471&serviceIds=1071907&serviceCounts=1"
        f"&slotsStartDate={start_date}&slotsEndDate={start_date}"
    )

    session = requests.Session()
    session.headers.update(HEADERS)

    try:
        # Initialize session cookie on the citizen portal
        session.get("https://muenchen.de", timeout=15)

        response = session.get(api_url, timeout=15)
        print(f"HTTP Status: {response.status_code}")

        if response.status_code == 200:
            data = response.json()
            available_days = data.get("availableDays", [])
            
            # Extract all dates from availableDays strictly before TARGET_BEFORE_DATE
            earlier_dates = [
                day["date"]
                for day in available_days
                if day.get("date") and day["date"] < TARGET_BEFORE_DATE
            ]

            if earlier_dates:
                print(f"Earlier dates found: {earlier_dates}")
                send_telegram_alert(earlier_dates)
            else:
                print(f"No dates before {TARGET_BEFORE_DATE} right now.")
        else:
            print(f"Unexpected response: {response.text[:200]}")

    except Exception as e:
        print(f"Error checking KVR slots: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
