import argparse

from playwright.sync_api import Error as PlaywrightError

from booking_inspector import inspect_current_booking_page
from booking_config import (
    BookingConfigError,
    DEFAULT_CONFIG_PATH,
    load_booking_config,
)
from browser_manager import (
    LoginStatus,
    connected_edge_page,
    get_edge_page_info,
    inspect_page_login,
    is_official_railway_page,
)
from booking_inspector import inspect_booking_page
from scheduler import wait_until_opening
from seat_selector import SelectionStatus, select_recommended_seats
from train_search import TrainMatchStatus, match_exact_train, perform_visible_search
from homepage_inspector import inspect_public_homepage
from seat_map_inspector import (
    CoachInspectionState,
    SeatMapInspectionStatus,
    inspect_seat_map_page,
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
            "Displayed class availability (coarse maximum): "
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
                "INFO: displayed class maximum differs from the visible seat "
                "button count. Individual seat states determine recommendation "
                "candidates; the class-level number is not an exact seat count."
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
                "four adjacent seats in one coach"
                if recommendation.status is RecommendationStatus.ADJACENT_SEATS
                else "one coach"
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
        "No seat or BOOK NOW control was clicked. Coach navigation may have "
        "changed the visible selector and was restored when possible. Payment, "
        "OTP, and final confirmation remain manual."
    )
    print("Disconnected from Edge. Edge remains open.")
    return 0


def _print_config(config) -> None:
    print("=" * 41)
    print(" BANGLADESH RAILWAY SMART TICKET ASSISTANT")
    print("=" * 41)
    for key, label in (
        ("from", "Origin"),
        ("to", "Destination"),
        ("journey_date", "Journey Date"),
        ("booking_open_date", "Booking Date"),
        ("booking_open_time", "Booking Opens"),
        ("timezone", "Timezone"),
        ("train_name", "Train"),
        ("travel_class", "Class"),
        ("passenger_count", "Required Seats"),
    ):
        value = config.display_dict()[key]
        print(f"{label}: {value}")


def _run_scheduled_workflow(config_path: str, confirm: bool) -> int:
    try:
        config = load_booking_config(config_path)
    except BookingConfigError as error:
        print(f"INVALID_CONFIGURATION: {_console_text(str(error))}")
        return 2

    _print_config(config)
    if confirm:
        try:
            answer = input("Start the scheduled workflow? [y/N]: ").strip()
        except KeyboardInterrupt:
            print("\nCancelled by Ctrl+C.")
            return 130
        if answer.casefold() not in {"y", "yes"}:
            print("Scheduled workflow cancelled.")
            return 0

    print("1. Browser connection")
    try:
        with connected_edge_page() as page:
            if not is_official_railway_page(page.url):
                print("WRONG_WEBSITE: Navigate manually to the official HTTPS Railway origin.")
                return 1

            login = inspect_page_login(page)
            print(
                "Railway Workflow:",
                login.status.name,
            )
            if login.status is LoginStatus.LOGGED_OUT:
                print(
                    "SESSION_EXPIRED: visible login/session workflow is not verified. "
                    "Log in manually and rerun."
                )
                return 1
            if login.status is LoginStatus.UNKNOWN:
                print(
                    "Authentication is not independently verified. The workflow "
                    "will continue only if the required visible search form is present."
                )

            print("Waiting for booking time...")
            try:
                wait_until_opening(
                    config,
                    update=lambda remaining: print(
                        f"\rCountdown: {max(0, remaining):.0f} seconds",
                        end="",
                        flush=True,
                    ),
                )
            except KeyboardInterrupt:
                print("\nCancelled by Ctrl+C.")
                return 130
            print("\nConfigured booking time reached.")

            login = inspect_page_login(page)
            if login.status is LoginStatus.LOGGED_OUT:
                print(
                    "SESSION_EXPIRED: visible Railway workflow could not be "
                    "verified after the wait. Log in manually and restart."
                )
                return 1

            print("Searching with the normal visible search form...")
            perform_visible_search(page, config)

            booking = inspect_booking_page(page)
            if not booking.inspected:
                print(f"TRAIN_SEARCH_FAILED: {booking.message}")
                return 1

            match = match_exact_train(booking, config)
            if match.status is not TrainMatchStatus.MATCHED:
                print(f"{match.status.name}: {match.message}")
                return 1
            print(match.message)

            print("Inspecting the requested class and visible seat map...")
            inspection = inspect_seat_map_page(
                page,
                requested_train=config.train_name,
                requested_class=config.travel_class,
                journey_date=config.journey_date.strftime("%d-%b-%Y"),
            )
            if inspection.status is SeatMapInspectionStatus.NOT_VISIBLE:
                print(
                    "The seat map is not visible. Open it manually in Edge "
                    "(the assistant will not click BOOK NOW), then press Enter."
                )
                try:
                    input()
                except (KeyboardInterrupt, EOFError):
                    print("\nSeat-map inspection cancelled; no seats were selected.")
                    return 130
                inspection = inspect_seat_map_page(
                    page,
                    requested_train=config.train_name,
                    requested_class=config.travel_class,
                    journey_date=config.journey_date.strftime("%d-%b-%Y"),
                )
            print(f"Seat-map status: {inspection.status.value}")
            print(inspection.message)

            coverage_states = {
                CoachInspectionState.FULLY_INSPECTED,
                CoachInspectionState.GENUINELY_EMPTY,
            }
            if (
                inspection.status is not SeatMapInspectionStatus.INSPECTED
                or not inspection.complete
                or not inspection.consistency_verified
                or not inspection.coach_coverage_complete
                or any(
                    coach.state not in coverage_states
                    for coach in inspection.coach_coverage
                )
                or inspection.train_name is None
                or inspection.train_name.strip().casefold()
                != config.train_name.strip().casefold()
                or inspection.travel_class is None
                or inspection.travel_class.strip().casefold()
                != config.travel_class.strip().casefold()
                or inspection.journey_date is None
                or inspection.journey_date.strip().casefold()
                != config.journey_date.strftime("%d-%b-%Y").casefold()
                or any(coach.selected_count for coach in inspection.coaches)
            ):
                print(
                    "SELECTION_STOPPED: train/date/class context, stable map, "
                    "coach coverage, or existing seat selection did not pass "
                    "the safety checks."
                )
                return 1

            recommendation = inspection.recommendation
            if recommendation is None:
                print("SEAT_SELECTION_STOPPED: no safe four-seat selection was made.")
                return 1
            if (
                recommendation.train.strip().casefold()
                != config.train_name.strip().casefold()
                or recommendation.journey_date.strip().casefold()
                != config.journey_date.strftime("%d-%b-%Y").casefold()
                or recommendation.travel_class.strip().casefold()
                != config.travel_class.strip().casefold()
            ):
                print(
                    "RECOMMENDATION_CONTEXT_CHANGED: recommendation does not "
                    "match the configured train, date, and class."
                )
                return 1
            if len(recommendation.seats) != 4:
                print("INSUFFICIENT_SEATS: recommendation did not contain exactly four seats.")
                return 1

            candidates = tuple(recommendation.seats)
            current_booking = inspect_booking_page(page)
            current_match = match_exact_train(current_booking, config)
            if (
                not current_booking.inspected
                or current_match.status is not TrainMatchStatus.MATCHED
                or not is_official_railway_page(page.url)
            ):
                print(
                    "CONTEXT_CHANGED: current Railway page no longer matches "
                    "the requested official train context."
                )
                return 1
            print("Selecting the four verified seat buttons...")
            selection = select_recommended_seats(page, candidates)
            if selection.status is not SelectionStatus.SUCCESS:
                print(f"{selection.status.value.upper()}: {selection.message}")
                return 1

            print("=" * 41)
            print(" FOUR SEATS SUCCESSFULLY SELECTED")
            print("=" * 41)
            print(f"Train: {config.train_name}")
            print(f"Class: {config.travel_class}")
            print(f"Journey Date: {config.journey_date.strftime('%d-%b-%Y')}")
            print("Selected Seats:")
            for seat in selection.selected:
                print(seat.seat_id)
            print("Automation stopped.")
            print("Complete OTP, payment, and final confirmation manually.")
            return 0
    except (PlaywrightError, RuntimeError) as error:
        print(f"BROWSER_ERROR: {_console_text(str(error))}")
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Bangladesh Railway four-seat assistant."
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help=(
            "Start the scheduled search and four-seat selection workflow; "
            "booking confirmation and payment remain manual."
        ),
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="Path to booking configuration JSON.",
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
            "Inspect booking/results and the seat map when --class is supplied; "
            "may change and restore the coach selector, but never selects seats."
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
            "Inspect the visible seat map; may change and restore the coach "
            "selector, but never clicks seats or BOOK NOW."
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

    if args.run:
        return _run_scheduled_workflow(args.config, confirm=True)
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
