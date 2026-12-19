# urkunde-appt-alert

The appointment search starts on December 17, 2026 by default. Set the
`START_DATE` repository variable to override this date.

## Passport application status

The separate **Check Passport Application Status** workflow runs hourly (at
17 minutes past the hour, UTC), or manually from the Actions tab. Scheduled
runs start after the workflow is pushed to the default branch; GitHub may delay
scheduled runs.

In **Settings → Secrets and variables → Actions → New repository secret**, add:

- `PASSPORT_APPLICATION_CODE`: the 10-character Ausweisnummer from your application
  information sheet. Do not commit it or share it in chat.
- `TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID`: reuse the appointment checker's secrets.

The checker uses the same public API, passport prefix validation, and status values
as Munich's `mpdz-passverfolgung` widget. It alerts on the first check, including
maintenance or errors, the first successful result,
application status changes (including in process and ready for collection), and
service recovery after an observed outage. Three consecutive failed checks produce
one warning. Failed requests are never classified as an application status.
The API is checked directly: the information page itself can load during maintenance.

Only availability, a status enum and a failure count are saved in an Actions cache.
The application code, API responses and collection details are never saved or logged.
Repeated identical results are quiet, including after completion. Checks continue
to detect later delivery/collection changes; disable the workflow when no longer needed.
Cache expiry/eviction may cause another initial alert. If you change application codes,
delete the `passport-status-v1-` caches in Actions so the new application starts fresh.

No live application lookup has been tested without your code. Unexpected API formats
produce the failure warning instead of guessing a status. To run locally, export the
three secrets in your shell and run `venv/bin/python check_passport_status.py`.

Tests: `venv/bin/python -m pytest tests/test_check_passport_status.py`.
