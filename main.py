import argparse
from collections.abc import Callable

from playwright.sync_api import Error as PlaywrightError

from booking_inspector import inspect_current_booking_page
from booking_config import (
    BookingConfig,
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
from booking_inspector import inspect_booking_page, normalize_train_name
from scheduler import opening_status, wait_until_opening
from seat_selector import SelectionStatus, select_recommended_seats
from train_search import (
    TrainMatchStatus,
    match_exact_train,
    open_exact_train_class_seat_map,
    perform_visible_search,
    wait_for_exact_class_book_now,
    wait_for_visible_train_results,
)
from homepage_inspector import inspect_public_homepage
from seat_map_inspector import (
    CoachInspectionState,
    SeatMapInspectionStatus,
    inspect_seat_map_page,
    inspect_current_seat_map,
)
from seat_selection import (
    RecommendationStatus,
    RecommendedSeat,
    SeatMapEligibility,
    assess_seat_map_eligibility,
)


def _console_text(value: str) -> str:
    return value.encode("ascii", errors="backslashreplace").decode("ascii")


def _are_consecutive_seats(
    seats: tuple[RecommendedSeat, ...],
    requested_count: int,
) -> bool:
    if len(seats) != requested_count or not seats or not seats[0].coach.strip():
        return False

    coach = seats[0].coach
    seat_numbers = []
    for seat in seats:
        prefix, separator, number = seat.seat_id.rpartition("-")
        if (
            seat.coach.casefold() != coach.casefold()
            or not separator
            or prefix.casefold() != seat.coach.casefold()
            or not number.isdecimal()
        ):
            return False
        seat_numbers.append(int(number))

    return (
        len(set(seat_numbers)) == requested_count
        and max(seat_numbers) - min(seat_numbers) == requested_count - 1
    )


def _print_connection_check() -> int:
    print("1. Browser connection")
    print("Checking the detected default browser at http://127.0.0.1:9222...")
    try:
        url, title = get_edge_page_info()
    except (PlaywrightError, RuntimeError) as error:
        print(f"NOT_CONNECTED: {_console_text(str(error))}")
        print("Start the detected default browser with: .\\start_edge.ps1")
        print("Keep it running, then retry this command.")
        return 1

    print("Connected successfully.")
    print(f"Current URL: {_console_text(url)}")
    print(f"Current page title: {_console_text(title)}")
    print("The default browser remains open; the Playwright client is disconnected.")
    return 0


def _print_homepage_inspection() -> int:
    print("Connecting to the detected default browser at http://127.0.0.1:9222...")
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
    print("Disconnected from the default browser. It remains open.")
    return 0


def _print_booking_inspection(passenger_count: int = 4) -> int:
    print("1. Browser connection")
    print("Connecting to the detected default browser at http://127.0.0.1:9222...")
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
            print("Please log in manually in the default browser and solve CAPTCHA.")
        print("Disconnected from the default browser. It remains open.")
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
                        passenger_count,
                    )
                    if eligibility is SeatMapEligibility.ZERO_AVAILABILITY:
                        print("        Seat-map review: skipped (zero displayed tickets).")
                        continue
                    if eligibility is SeatMapEligibility.FEWER_THAN_REQUIRED:
                        print(
                            "        Seat-map review: skipped (fewer than "
                            f"{passenger_count} displayed tickets)."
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
        "guarantee the requested number of seats."
    )
    print("Disconnected from the default browser. It remains open.")
    return 0


def _print_seat_map_inspection(
    train_name: str | None,
    travel_class: str,
    journey_date: str | None,
    passenger_count: int = 4,
) -> int:
    print("Connecting to the detected default browser at http://127.0.0.1:9222...")
    try:
        inspection = inspect_current_seat_map(
            requested_train=train_name,
            requested_class=travel_class,
            journey_date=journey_date,
            passenger_count=passenger_count,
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
            print("Seat recommendation: withheld.")
        elif recommendation.status is RecommendationStatus.INSUFFICIENT_AVAILABILITY:
            print("Seat recommendation: INSUFFICIENT_AVAILABILITY")
            print(recommendation.explanation)
        elif recommendation.status is RecommendationStatus.INVALID_SEAT_MAP:
            print("Seat recommendation: withheld (invalid seat records).")
            print(recommendation.explanation)
        else:
            grouping = (
                f"{passenger_count} adjacent seat(s) in one coach"
                if recommendation.status is RecommendationStatus.ADJACENT_SEATS
                else "one coach"
                if recommendation.status is RecommendationStatus.SINGLE_COACH
                else "multiple coaches"
            )
            print(
                f"{passenger_count}-seat recommendation for review "
                f"({grouping}):"
            )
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
    print("Disconnected from the default browser. It remains open.")
    return 0


def _print_config(config) -> None:
    print("=" * 41)
    print(" BANGLADESH RAILWAY SMART TICKET ASSISTANT")
    print("=" * 41)
    for key, label in (
        ("from", "Origin"),
        ("to", "Destination"),
        ("journey_date", "Journey Date"),
        ("booking_open_date", "Ticket Release Date"),
        ("booking_open_time", "Ticket Release Time"),
        ("timezone", "Timezone"),
        ("train_name", "Train"),
        ("travel_class", "Class"),
        ("passenger_count", "Required Seats"),
    ):
        value = config.display_dict()[key]
        print(f"{label}: {value}")


def _configured_passenger_count(config_path: str) -> int | None:
    try:
        return load_booking_config(config_path).passenger_count
    except BookingConfigError as error:
        print(f"CONFIGURATION_ERROR: {_console_text(str(error))}")
        return None


def _run_scheduled_workflow(
    config_path: str,
    confirm: bool,
    *,
    runtime_config: BookingConfig | None = None,
    status_callback: Callable[[str], None] | None = None,
) -> int:
    def report(message: str) -> None:
        if status_callback is not None:
            status_callback(message)

    if runtime_config is None:
        try:
            config = load_booking_config(config_path)
        except BookingConfigError as error:
            print(f"INVALID_CONFIGURATION: {_console_text(str(error))}")
            report(f"Invalid configuration: {error}")
            return 2
    else:
        config = runtime_config

    _print_config(config)
    release_text = config.booking_opening.strftime(
        "%d-%b-%Y at %I:%M %p Asia/Dhaka"
    )
    report(f"Calculated ticket release: {release_text}.")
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
    report("Connecting to the detected default browser session...")
    try:
        with connected_edge_page(
            launch_if_missing=runtime_config is None,
        ) as page:
            if not is_official_railway_page(page.url):
                print("WRONG_WEBSITE: Navigate manually to the official HTTPS Railway origin.")
                report("Workflow stopped: the current page is not the official Railway site.")
                return 1

            login = inspect_page_login(page)
            print(
                "Railway Workflow:",
                login.status.name,
            )
            if login.status is not LoginStatus.LOGGED_IN:
                print(
                    "LOGIN_NOT_VERIFIED: visible login status is "
                    f"{login.status.name}. Log in manually and rerun."
                )
                report("Login is not verified. Log in manually, then retry.")
                return 1

            print(f"Ticket release: {release_text}")
            report(f"Login verified. Ticket release is {release_text}.")
            try:
                wait_until_opening(
                    config,
                    update=lambda remaining: (
                        print(
                            f"\r{opening_status(config, remaining)}",
                            end="",
                            flush=True,
                        ),
                        report(opening_status(config, remaining)),
                    ),
                )
            except KeyboardInterrupt:
                print("\nCancelled by Ctrl+C.")
                report("Workflow cancelled while waiting for booking time.")
                return 130
            print("\nTicket release time reached.")
            report("Ticket release time reached. Searching for the configured train...")

            login = inspect_page_login(page)
            if login.status is not LoginStatus.LOGGED_IN:
                print(
                    "LOGIN_NOT_VERIFIED: visible login status after the wait is "
                    f"{login.status.name}. Log in manually and restart."
                )
                report("Login verification was lost while waiting. Workflow stopped.")
                return 1

            print("Searching with the normal visible search form...")
            perform_visible_search(page, config)
            if not wait_for_visible_train_results(page):
                print(
                    "No visible train result cards appeared after search; "
                    "inspecting the current page state."
                )

            booking = inspect_booking_page(page)
            if not booking.inspected:
                print(f"TRAIN_SEARCH_FAILED: {booking.message}")
                report(f"Train results could not be inspected: {booking.message}")
                return 1

            match = match_exact_train(booking, config)
            if match.status is not TrainMatchStatus.MATCHED:
                stopped_message = f"{match.status.name}: {match.message}"
                print(stopped_message)
                report(stopped_message)
                return 1
            print(match.message)
            report("Exact train matched. Inspecting class and seat availability...")

            if not wait_for_exact_class_book_now(
                page,
                config.train_name,
                config.travel_class,
            ):
                print(
                    "The exact class BOOK NOW control did not appear before "
                    "seat-map eligibility inspection."
                )

            print("Inspecting the requested class and visible seat map...")
            inspection = inspect_seat_map_page(
                page,
                requested_train=config.train_name,
                requested_class=config.travel_class,
                journey_date=config.journey_date.strftime("%d-%b-%Y"),
                booking=booking,
                passenger_count=config.passenger_count,
            )
            if inspection.status is SeatMapInspectionStatus.NOT_VISIBLE:
                print(
                    "Opening the exact configured train/class seat panel..."
                )
                current_booking = inspect_booking_page(page)
                current_match = match_exact_train(current_booking, config)
                if (
                    not current_booking.inspected
                    or current_match.status is not TrainMatchStatus.MATCHED
                    or not is_official_railway_page(page.url)
                ):
                    print(
                        "CONTEXT_CHANGED: exact official train/class context "
                        "was not verified before opening the seat panel."
                    )
                    report("Train context changed before opening the seat panel.")
                    return 1
                try:
                    open_exact_train_class_seat_map(
                        page,
                        current_booking,
                        config,
                    )
                except (PlaywrightError, RuntimeError) as error:
                    print(f"SEAT_PANEL_FAILED: {_console_text(str(error))}")
                    report(f"Seat panel could not be opened: {error}")
                    return 1
                inspection = inspect_seat_map_page(
                    page,
                    requested_train=config.train_name,
                    requested_class=config.travel_class,
                    journey_date=config.journey_date.strftime("%d-%b-%Y"),
                    booking=current_booking,
                    book_now_clicked=True,
                    passenger_count=config.passenger_count,
                )
            print(f"Seat-map status: {inspection.status.value}")
            print(inspection.message)
            for coach in inspection.coach_coverage:
                if coach.state not in {
                    CoachInspectionState.FULLY_INSPECTED,
                    CoachInspectionState.GENUINELY_EMPTY,
                }:
                    print(
                        f"Coach inspection failed: {coach.coach} "
                        f"({coach.state.value}) — {coach.reason}"
                    )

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
                or normalize_train_name(inspection.train_name)
                != normalize_train_name(config.train_name)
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
                report("Seat-map safety checks failed; no seats were selected.")
                return 1

            recommendation = inspection.recommendation
            if recommendation is None:
                print(
                    "SEAT_SELECTION_STOPPED: no safe recommendation for "
                    f"{config.passenger_count} passenger(s) was made."
                )
                report("No safe seat recommendation was available.")
                return 1
            if (
                normalize_train_name(recommendation.train)
                != normalize_train_name(config.train_name)
                or recommendation.journey_date.strip().casefold()
                != config.journey_date.strftime("%d-%b-%Y").casefold()
                or recommendation.travel_class.strip().casefold()
                != config.travel_class.strip().casefold()
            ):
                print(
                    "RECOMMENDATION_CONTEXT_CHANGED: recommendation does not "
                    "match the configured train, date, and class."
                )
                report("Recommendation context did not match the configuration.")
                return 1
            allowed_groupings = {
                RecommendationStatus.ADJACENT_SEATS,
                RecommendationStatus.SINGLE_COACH,
                RecommendationStatus.MULTIPLE_COACHES,
            }
            if recommendation.status not in allowed_groupings:
                print(
                    "SELECTION_STOPPED: recommendation grouping is not "
                    "eligible for selection."
                )
                report("Seat recommendation grouping failed safety checks.")
                return 1
            if len(recommendation.seats) != config.passenger_count:
                print(
                    "INSUFFICIENT_SEATS: recommendation did not contain "
                    f"exactly {config.passenger_count} seat(s)."
                )
                report("Recommended seats did not match the passenger count.")
                return 1
            if (
                recommendation.status is RecommendationStatus.ADJACENT_SEATS
                and not _are_consecutive_seats(
                    recommendation.seats,
                    config.passenger_count,
                )
            ):
                print(
                    "SELECTION_STOPPED: adjacent recommendation must contain "
                    f"{config.passenger_count} consecutive seats in the same "
                    "coach."
                )
                report("Adjacent seat recommendation failed safety checks.")
                return 1
            recommendation_coaches = {
                seat.coach.strip().casefold()
                for seat in recommendation.seats
            }
            if (
                recommendation.status is RecommendationStatus.SINGLE_COACH
                and len(recommendation_coaches) != 1
            ) or (
                recommendation.status is RecommendationStatus.MULTIPLE_COACHES
                and len(recommendation_coaches) < 2
            ):
                print(
                    "SELECTION_STOPPED: recommendation seats do not match "
                    "their verified coach grouping."
                )
                report("Recommended coach grouping failed safety checks.")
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
                report("Train context changed before seat selection.")
                return 1
            print(
                f"Selecting the {config.passenger_count} verified seat "
                "button(s)..."
            )
            report(f"Selecting {config.passenger_count} verified seat(s)...")
            selection = select_recommended_seats(page, candidates)
            if selection.status is not SelectionStatus.SUCCESS:
                print(f"{selection.status.value.upper()}: {selection.message}")
                report(f"Seat selection stopped: {selection.message}")
                if selection.status is SelectionStatus.PARTIAL_SELECTION:
                    observations = {
                        observation.seat.seat_id.upper(): observation
                        for observation in selection.observations
                    }
                    for label, seats in (
                        ("Confirmed STILL_SELECTED", selection.still_selected),
                        ("Confirmed CLEARED", selection.cleared),
                        ("UNKNOWN", selection.unknown),
                    ):
                        reports = []
                        for seat in seats:
                            observation = observations.get(seat.seat_id.upper())
                            if observation is None:
                                state_text = "UNKNOWN (no observation)"
                            else:
                                observed = " -> ".join(
                                    state.value.upper()
                                    for state in observation.observed_states
                                )
                                state_text = observed or "UNKNOWN"
                                if not observation.stable:
                                    state_text += " (not stable)"
                            reports.append(f"{seat.seat_id} [{state_text}]")
                        print(f"{label}: {', '.join(reports) or 'none'}")
                    print(
                        "Selection stopped. Do not continue to confirmation or "
                        "payment until the seat map is reviewed manually."
                    )
                return 1

            print("=" * 41)
            print(
                f" {config.passenger_count} SEATS SUCCESSFULLY SELECTED"
            )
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
        report(f"Browser workflow failed: {error}")
        return 1


def run_runtime_workflow(
    config: BookingConfig,
    *,
    status_callback: Callable[[str], None] | None = None,
) -> int:
    """Run the existing workflow with a validated in-memory GUI config."""
    return _run_scheduled_workflow(
        str(DEFAULT_CONFIG_PATH),
        confirm=False,
        runtime_config=config,
        status_callback=status_callback,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Bangladesh Railway seat selection assistant."
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help=(
            "Start the scheduled search and configured seat selection workflow; "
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
        help="Check the detected default browser CDP connection without changing the page.",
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
        help="Class manually opened in the default browser (required for seat-map inspection).",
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
        passenger_count = _configured_passenger_count(args.config)
        if passenger_count is None:
            return 1
        result = _print_booking_inspection(passenger_count)
        if result != 0:
            return result
        if args.travel_class:
            return _print_seat_map_inspection(
                args.train,
                args.travel_class,
                args.journey_date,
                passenger_count,
            )
        print(
            "Full workflow stopped before seat-map inspection: "
            "supply --class to specify the manually opened travel class."
        )
        return 0
    if args.inspect_seat_map:
        if not args.travel_class:
            parser.error("--inspect-seat-map requires --class")
        passenger_count = _configured_passenger_count(args.config)
        if passenger_count is None:
            return 1
        return _print_seat_map_inspection(
            args.train,
            args.travel_class,
            args.journey_date,
            passenger_count,
        )
    if args.inspect_homepage:
        return _print_homepage_inspection()
    passenger_count = _configured_passenger_count(args.config)
    if passenger_count is None:
        return 1
    return _print_booking_inspection(passenger_count)


if __name__ == "__main__":
    raise SystemExit(main())
