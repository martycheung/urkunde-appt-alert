from check_slots import APPOINTMENT_TARGETS, AppointmentTarget, build_api_url


def test_appointment_targets_include_personalausweis_service() -> None:
    """Configure the new combined service alongside KVR Urkunde."""
    target = next(
        target for target in APPOINTMENT_TARGETS if target.captcha_required
    )

    assert target.name == "Personalausweis and Reisepass"
    assert target.office_ids == (10502,)
    assert target.service_ids == (1063441, 1063453)
    assert target.service_counts == (1, 1)
    assert target.booking_url.endswith("#/services/1063441")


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
