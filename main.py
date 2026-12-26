import argparse

from playwright.sync_api import Error as PlaywrightError

from booking_inspector import inspect_current_booking_page
from browser_manager import LoginStatus, get_edge_page_info
from homepage_inspector import inspect_public_homepage
from seat_map_inspector import (
    SeatMapInspectionStatus,
    inspect_current_seat_map,
)
from seat_selection import (
    RecommendationStatus,
    SeatMapEligibility,
    assess_seat_map_eligibility,
)


def _console_text(value: str) -> str:
    return value.encode("ascii", errors="backslashreplace").decode("ascii")


def _print_connection_check() -> int:
    print("1. Browser connection")
    print("Checking Microsoft Edge at http://127.0.0.1:9222...")
    try:
        url, title = get_edge_page_info()
    except (PlaywrightError, RuntimeError) as error:
        print(f"NOT_CONNECTED: {_console_text(str(error))}")
        print("Start Edge with: .\\start_edge.ps1")
        print("Keep it running, then retry this command.")
        return 1

    print("Connected successfully.")
    print(f"Current URL: {_console_text(url)}")
    print(f"Current page title: {_console_text(title)}")
    print("Edge remains open; the Playwright client is disconnected.")
    return 0


def _print_homepage_inspection() -> int:
    print("Connecting to Microsoft Edge at http://127.0.0.1:9222...")
    try:
        inspection = inspect_public_homepage()
    except (PlaywrightError, RuntimeError) as error:
        print(f"Connection or inspection failed: {_console_text(str(error))}")
        return 1

    print("Connected successfully!")
    print(f"Current URL: {inspection.url}")
    print(f"Current page title: {_console_text(inspection.title)}")
    print(
        "Official HTTPS homepage: verified"
        if inspection.official_origin_verified
        else "Official HTTPS homepage: not verified"
    )
    print("Authentication status: UNKNOWN (homepage inspection does not verify login)")
    print(inspection.message)

    if inspection.controls:
        print("Visible public booking controls:")
        for control in inspection.controls:
            identifier = control.name or control.element_id or "(no name/id)"
            print(f"  {control.label}: {control.control_type} ({identifier})")
            if control.options:
                options = ", ".join(
                    _console_text(option) for option in control.options
                )
                print(f"    Already-visible options: {options}")
            if control.kind == "passenger_count":
                support = (
                    "yes"
                    if inspection.passenger_count_supports_four is True
                    else "no"
                    if inspection.passenger_count_supports_four is False
                    else "unknown"
                )
                print(f"    Can represent four passengers: {support}")
    else:
        print("Visible public booking controls: none")

    print(
        "Passenger-count control:",
        "available" if inspection.passenger_count_available else "not found",
    )
    print(
        "Visible Search Trains button:",
        inspection.search_button_label or "not found",
    )
    print("Disconnected from Edge. Edge remains open.")
    return 0


def _print_booking_inspection() -> int:
    print("1. Browser connection")
    print("Connecting to Microsoft Edge at http://127.0.0.1:9222...")
    try:
        inspection = inspect_current_booking_page()
    except (PlaywrightError, RuntimeError) as error:
        print(f"Connection failed: {_console_text(str(error))}")
        return 1

    print("Connected successfully!")
    print("2. Website verification")
    print(
        "Official HTTPS domain: verified"
        if inspection.official_site
        else "Official HTTPS domain: not verified"
    )
    print("3. Page/workflow detection")
    print(f"Login/workflow status: {inspection.login_status.name}")
    if inspection.login_status is LoginStatus.LOGGED_IN:
        print(
            "Authentication limitation: visible workflow matched; "
            "authentication was not independently cryptographically verified."
        )
    if inspection.url:
        print(f"Current URL: {inspection.url}")
    if inspection.title:
        print(f"Current page title: {_console_text(inspection.title)}")

    if not inspection.inspected:
        print(inspection.message)
        if inspection.login_status is LoginStatus.LOGGED_OUT:
            print("Please log in manually in Edge and solve CAPTCHA.")
        print("Disconnected from Edge. Edge remains open.")
        return 0

    print("Official HTTPS domain: verified")
    print(inspection.message)
    print("Visible booking fields:")
    if inspection.fields:
        for field in inspection.fields:
            selector = field.name or field.element_id or "(no name/id)"
            print(f"  {field.kind}: {field.control_type} ({selector})")
    else:
        print("  None on the current page")
    print(
        "Visible search button:",
        inspection.search_button_label or "not found",
    )

    if inspection.train_results:
        print("Visible train results:")
        for train in inspection.train_results:
            print(f"  Train: {_console_text(train.name)}")
            print(
                "    Departure: "
                f"{_console_text(train.departure_station or 'not available')} | "
                f"{_console_text(train.departure_datetime or 'not available')}"
            )
            print(
                "    Arrival: "
                f"{_console_text(train.arrival_station or 'not available')} | "
                f"{_console_text(train.arrival_datetime or 'not available')}"
            )
            print(
                f"    Duration: {_console_text(train.duration or 'not available')}"
            )
            if train.classes:
                print("    Classes:")
                for seat_class in train.classes:
                    print(
                        f"      {_console_text(seat_class.name)}: "
                        f"fare={_console_text(seat_class.fare or 'not displayed')}; "
                        "displayed availability="
                        f"{_console_text(seat_class.availability or 'not displayed')}"
                    )
                    enabled_book_now = any(
                        not control.disabled
                        for control in seat_class.book_now_controls
                    )
                    eligibility = assess_seat_map_eligibility(
                        seat_class.availability,
                        enabled_book_now,
                    )
                    if eligibility is SeatMapEligibility.ZERO_AVAILABILITY:
                        print("        Seat-map review: skipped (zero displayed tickets).")
                        continue
                    if eligibility is SeatMapEligibility.FEWER_THAN_FOUR:
                        print(
                            "        Seat-map review: skipped (fewer than four "
                            "displayed tickets)."
                        )
                        continue
                    if eligibility is SeatMapEligibility.UNKNOWN_AVAILABILITY:
                        print(
                            "        Seat-map review: skipped (availability "
                            "could not be verified)."
                        )
                        continue
                    if eligibility is SeatMapEligibility.NO_ENABLED_BOOK_NOW:
                        print(
                            "        Seat-map review: skipped (no enabled "
                            "BOOK NOW option for this eligible count)."
                        )
                        for control in seat_class.book_now_controls:
                            print(
                                "        BOOK NOW control: "
                                f"{control.tag}, role={control.role or 'none'}, "
                                f"disabled={control.disabled}"
                            )
                        continue

                    print(
                        "        Seat-map review: eligible for user navigation "
                        "only; displayed count does not guarantee selectable seats."
                    )
                    for control in seat_class.book_now_controls:
                        print(
                            "        BOOK NOW control: "
                            f"{control.tag}, role={control.role or 'none'}, "
                            f"disabled={control.disabled}"
                        )
            else:
                print("    Classes: not available")
    else:
        print("Visible train results: none")

    print(
        "Displayed result counts are not coach/seat-map availability and do not "
        "guarantee four seats."
    )
    print("Disconnected from Edge. Edge remains open.")
    return 0


def _print_seat_map_inspection(
    train_name: str | None,
    travel_class: str,
    journey_date: str | None,
) -> int:
    print("Connecting to Microsoft Edge at http://127.0.0.1:9222...")
    try:
        inspection = inspect_current_seat_map(
            requested_train=train_name,
            requested_class=travel_class,
            journey_date=journey_date,
        )
    except (PlaywrightError, RuntimeError) as error:
        print(f"Connection or inspection failed: {_console_text(str(error))}")
        return 1

    print("Connected successfully.")
    print(f"Current URL: {inspection.url or '(not shown for safety)'}")
    print(f"Inspection status: {inspection.status.value}")
    print("Official HTTPS domain: verified" if inspection.official_site else
          "Official HTTPS domain: not verified")
    print(f"Login status: {inspection.login_status.name}")
    print(inspection.message)
    if inspection.displayed_class_availability is not None:
        print(
            "Displayed class availability: "
            f"{inspection.displayed_class_availability}"
        )

    if inspection.inspected:
        print(f"Train: {_console_text(inspection.train_name or 'not verified')}")
        print(
            "Journey date: "
            f"{_console_text(inspection.journey_date or 'not verified')}"
        )
        print(
            f"Class: {_console_text(inspection.travel_class or 'not verified')} "
            f"({inspection.travel_class_source or 'source unknown'})"
        )
        print(
            "Visible status legend:",
            ", ".join(inspection.visible_legend) or "not identified",
        )
        print(
            "Coach coverage:",
            "all listed coaches observed"
            if inspection.coach_coverage_complete
            else "incomplete or not verifiable",
        )
        print(
            "Seat-state consistency across two observations:",
            "verified" if inspection.consistency_verified else
            "not verified; recommendation withheld",
        )
        print(
            "Inspected AVAILABLE seat count:",
            inspection.observed_available_seat_count,
        )
        if inspection.availability_mismatch:
            print(
                "WARNING: displayed class availability differs from the "
                "inspected seat count. This may reflect a concurrent update "
                "or stale/inconsistent observation; it does not prove another "
                "user is booking."
            )
        if inspection.coaches:
            print("Coach and seat observations:")
            for coach in inspection.coaches:
                displayed = (
                    str(coach.displayed_seat_count)
                    if coach.displayed_seat_count is not None
                    else "not displayed"
                )
                print(
                    f"  {coach.coach}: selector shows {displayed}; "
                    f"available={coach.available_count}, "
                    f"unavailable={coach.unavailable_count}, "
                    f"booked={coach.booked_count}, "
                    f"selected={coach.selected_count}, "
                    f"in progress={coach.in_progress_count}, "
                    f"unknown={coach.unknown_count}"
                )
                if coach.count_mismatch:
                    print(
                        "    Coach selector count differs from enabled seats. "
                        "This may reflect a concurrent update or stale/"
                        "inconsistent observation; it is not proof of another "
                        "user booking."
                    )
                for seat in coach.seats:
                    identifier = seat.seat_id or "(identifier unavailable)"
                    print(
                        f"    {_console_text(identifier)}: "
                        f"{seat.status.value.upper()}"
                    )
        else:
            print("No coach-grouped seats were identified.")
        unassigned_seats = [
            seat for seat in inspection.seats if seat.coach is None
        ]
        if unassigned_seats:
            print("Unassigned seat observations (not eligible for recommendation):")
            for seat in unassigned_seats:
                identifier = seat.seat_id or "(identifier unavailable)"
                print(
                    f"  {_console_text(identifier)}: "
                    f"{seat.status.value.upper()}"
                )

        recommendation = inspection.recommendation
        if recommendation is None:
            print("Four-seat recommendation: withheld.")
        elif recommendation.status is RecommendationStatus.INSUFFICIENT_AVAILABILITY:
            print("Four-seat recommendation: INSUFFICIENT_AVAILABILITY")
            print(recommendation.explanation)
        elif recommendation.status is RecommendationStatus.INVALID_SEAT_MAP:
            print("Four-seat recommendation: withheld (invalid seat records).")
            print(recommendation.explanation)
        else:
            grouping = (
                "one coach"
                if recommendation.status is RecommendationStatus.SINGLE_COACH
                else "multiple coaches"
            )
            print(f"Four-seat recommendation for review ({grouping}):")
            for seat in recommendation.seats:
                print(
                    f"  {_console_text(seat.coach)} - "
                    f"{_console_text(seat.seat_id)}"
                )
            print(recommendation.explanation)
            print(
                "This is a read-only snapshot, not a booking guarantee; "
                "the user must verify and select seats manually."
            )
    elif inspection.status is SeatMapInspectionStatus.CLASS_NOT_ELIGIBLE:
        print("The seat map was not read because the class-level gate failed.")

    print(
        "No page controls were clicked or changed. Payment, OTP, and final "
        "confirmation remain manual."
    )
    print("Disconnected from Edge. Edge remains open.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only Bangladesh Railway interface inspection."
    )
    parser.add_argument(
        "--check-connection",
        "--check-edge",
        action="store_true",
        help="Check the existing Edge CDP connection without changing the page.",
    )
    parser.add_argument(
        "--inspect-results",
        action="store_true",
        help="Inspect visible train results (default when no mode is selected).",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help=(
            "Run read-only booking/result inspection, then seat-map inspection "
            "when --class is supplied."
        ),
    )
    parser.add_argument(
        "--inspect-homepage",
        action="store_true",
        help=(
            "Inspect the visible public homepage metadata; does not verify login "
            "or change the current tab."
        ),
    )
    parser.add_argument(
        "--inspect-seat-map",
        action="store_true",
        help=(
            "Read the currently visible coach/seat map only; never navigates "
            "or clicks controls."
        ),
    )
    parser.add_argument(
        "--train",
        help="Exact visible train name when more than one result may match.",
    )
    parser.add_argument(
        "--class",
        dest="travel_class",
        help="Class manually opened in Edge (required for seat-map inspection).",
    )
    parser.add_argument(
        "--journey-date",
        help=(
            "Optional journey date to cross-check against the current page "
            "(for example 04-Jan-2027)."
        ),
    )
    args = parser.parse_args(argv)

    if args.check_connection:
        return _print_connection_check()
    if args.full:
        result = _print_booking_inspection()
        if result != 0:
            return result
        if args.travel_class:
            return _print_seat_map_inspection(
                args.train,
                args.travel_class,
                args.journey_date,
            )
        print(
            "Full workflow stopped before seat-map inspection: "
            "supply --class to specify the manually opened travel class."
        )
        return 0
    if args.inspect_seat_map:
        if not args.travel_class:
            parser.error("--inspect-seat-map requires --class")
        return _print_seat_map_inspection(
            args.train,
            args.travel_class,
            args.journey_date,
        )
    if args.inspect_homepage:
        return _print_homepage_inspection()
    return _print_booking_inspection()


if __name__ == "__main__":
    raise SystemExit(main())
