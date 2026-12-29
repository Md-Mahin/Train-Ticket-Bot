import unittest
from unittest.mock import patch

from booking_inspector import (
    BookingInspection,
    BookNowControl,
    SeatClassAvailability,
    TrainResult,
)
from browser_manager import LoginStatus
from seat_map_inspector import (
    CoachInspectionState,
    CoachOption,
    CoachSeatSummary,
    SeatMapInspectionStatus,
    assess_coach_coverage,
    _dates_match,
    inspect_visible_coach_maps,
    inspect_seat_map_page,
)
from seat_selection import (
    RecommendationStatus,
    SeatMapEligibility,
    SeatStatus,
)


TRAIN = "PARJOTAK EXPRESS (816)"
TRAVEL_CLASS = "AC_S"
JOURNEY_DATE = "04-Jan-2027"
OFFICIAL_URL = (
    "https://eticket.railway.gov.bd/booking/train/search?doj=04-Jan-2027"
)


class JourneyDateNormalizationTests(unittest.TestCase):
    def test_equivalent_date_formats_match_including_visible_time_label(self):
        self.assertTrue(_dates_match("05-Jan-2027", "2027-01-05"))
        self.assertTrue(_dates_match("05-Jan-2027", "05 Jan 2027"))
        self.assertTrue(_dates_match("05-Jan-2027", "05 JAN, 07:00 AM"))
        self.assertTrue(_dates_match("29-Feb-2028", "29 FEB, 07:00 AM"))

    def test_missing_or_unrecognized_dates_do_not_match(self):
        self.assertFalse(_dates_match("", "05-Jan-2027"))
        self.assertFalse(_dates_match("05-Jan-2027", ""))
        self.assertFalse(_dates_match("05-Jan-2027", "not a date"))

    def test_genuine_date_mismatch_does_not_match(self):
        self.assertFalse(_dates_match("05-Jan-2027", "06 JAN, 07:00 AM"))
        self.assertFalse(_dates_match("05-Jan-2027", "05-Jan-2028"))


class FakePage:
    def __init__(self, url, snapshot=None, confirmation_snapshot=None):
        self.url = url
        self.snapshot = snapshot
        self.confirmation_snapshot = (
            snapshot if confirmation_snapshot is None else confirmation_snapshot
        )
        self.evaluate_calls = 0
        self.last_script = None
        self.last_selector = None

    def evaluate(self, script, selector):
        self.evaluate_calls += 1
        self.last_script = script
        self.last_selector = selector
        if self.evaluate_calls == 1:
            return self.snapshot
        return self.confirmation_snapshot


def _seat(
    seat_id,
    enabled,
    status=None,
    *,
    conflict=False,
    coach="KHA",
    class_names=None,
):
    result = {
        "seatId": seat_id,
        "coach": coach,
        "enabled": enabled,
        "explicitStatus": status,
        "conflictingState": conflict,
    }
    if class_names is not None:
        result["classNames"] = list(class_names)
    return result


def seat_map_snapshot(seats=None, *, coaches=None, **overrides):
    snapshot = {
        "headingVisible": True,
        "seatMapContextVisible": True,
        "coachControlVisible": True,
        "coachOptions": coaches
        if coaches is not None
        else [{"label": "KHA - 5 Seat(s)", "selected": True}],
        "selectedCoachLabel": "KHA - 5 Seat(s)",
        "coachLabel": "KHA",
        "seatButtons": seats
        if seats is not None
        else [_seat(f"KHA-{index}", True) for index in range(1, 5)],
        "floorCount": 1,
        "trainName": None,
        "journeyDateLabel": JOURNEY_DATE,
        "travelClass": None,
        "legend": ["Available", "Selected", "In Progress", "Booked"],
        "emptyStateVisible": False,
    }
    snapshot.update(overrides)
    return snapshot


def booking_inspection(
    *,
    train=TRAIN,
    travel_class=TRAVEL_CLASS,
    availability="Available Tickets: 7",
    enabled_book_now=True,
    book_now_disabled=False,
    extra_results=(),
    login_status=LoginStatus.LOGGED_IN,
):
    controls = (
        (BookNowControl("button", "", book_now_disabled),)
        if enabled_book_now
        else ()
    )
    result = TrainResult(
        name=train,
        departure_station="Dhaka",
        departure_datetime=JOURNEY_DATE,
        arrival_station="Coxs Bazar",
        arrival_datetime=None,
        duration=None,
        classes=(
            SeatClassAvailability(
                travel_class,
                "৳1000",
                availability,
                controls,
            ),
        ),
    )
    return BookingInspection(
        url=OFFICIAL_URL,
        title="Train Search Result | Bangladesh Railway E-ticketing Service",
        official_site=True,
        login_status=login_status,
        inspected=True,
        fields=(),
        search_button_label=None,
        train_results=(result, *extra_results),
        message="mocked result",
    )


class SeatMapInspectionSafetyTests(unittest.TestCase):
    def test_temporary_disabled_book_now_after_click_does_not_block_map_inspection(self):
        page = FakePage(OFFICIAL_URL, seat_map_snapshot())
        captured_booking = booking_inspection(
            enabled_book_now=True,
            book_now_disabled=True,
        )

        result = inspect_seat_map_page(
            page,
            requested_train=TRAIN,
            requested_class=TRAVEL_CLASS,
            journey_date=JOURNEY_DATE,
            booking=captured_booking,
            book_now_clicked=True,
        )

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertTrue(result.consistency_verified)
        self.assertTrue(result.coach_coverage_complete)
        self.assertEqual(page.evaluate_calls, 2)

    def test_disabled_book_now_still_blocks_before_click(self):
        page = FakePage(OFFICIAL_URL, seat_map_snapshot())
        captured_booking = booking_inspection(
            enabled_book_now=True,
            book_now_disabled=True,
        )

        result = inspect_seat_map_page(
            page,
            requested_train=TRAIN,
            requested_class=TRAVEL_CLASS,
            booking=captured_booking,
        )

        self.assertIs(
            result.status,
            SeatMapInspectionStatus.CLASS_NOT_ELIGIBLE,
        )
        self.assertIs(
            result.class_eligibility,
            SeatMapEligibility.NO_ENABLED_BOOK_NOW,
        )
        self.assertEqual(page.evaluate_calls, 0)

    def test_supplied_booking_snapshot_is_reused_without_reinspection(self):
        page = FakePage(
            OFFICIAL_URL,
            seat_map_snapshot(
                headingVisible=False,
                seatMapContextVisible=False,
                coachControlVisible=False,
                coachOptions=[],
                selectedCoachLabel=None,
                coachLabel=None,
                seatButtons=[],
                floorCount=0,
            ),
        )
        captured_booking = booking_inspection()

        with patch(
            "seat_map_inspector.inspect_booking_page",
            side_effect=AssertionError("supplied snapshot should be reused"),
        ) as inspect_booking:
            result = inspect_seat_map_page(
                page,
                requested_train=TRAIN,
                requested_class=TRAVEL_CLASS,
                booking=captured_booking,
            )

        self.assertIs(result.status, SeatMapInspectionStatus.NOT_VISIBLE)
        inspect_booking.assert_not_called()
        self.assertEqual(page.evaluate_calls, 1)

    def test_http_and_external_origins_are_rejected_before_page_inspection(self):
        for url in (
            OFFICIAL_URL.replace("https://", "http://"),
            "https://eticket.railway.gov.bd.example/booking/train/search",
            "https://user@eticket.railway.gov.bd/booking/train/search",
            "https://eticket.railway.gov.bd:444/booking/train/search",
        ):
            with self.subTest(url=url):
                page = FakePage(url, seat_map_snapshot())
                with patch("seat_map_inspector.inspect_booking_page") as inspect:
                    result = inspect_seat_map_page(
                        page,
                        requested_class=TRAVEL_CLASS,
                    )
                self.assertIs(result.status, SeatMapInspectionStatus.NOT_OFFICIAL)
                inspect.assert_not_called()
                self.assertEqual(page.evaluate_calls, 0)

    def test_class_context_is_required(self):
        page = FakePage(OFFICIAL_URL, seat_map_snapshot())

        result = inspect_seat_map_page(page)

        self.assertIs(result.status, SeatMapInspectionStatus.CONTEXT_REQUIRED)
        self.assertEqual(page.evaluate_calls, 0)

    def test_results_page_without_visible_seat_map_is_not_misidentified(self):
        page = FakePage(
            OFFICIAL_URL,
            seat_map_snapshot(
                headingVisible=False,
                seatMapContextVisible=False,
                coachControlVisible=False,
                coachOptions=[],
                selectedCoachLabel=None,
                coachLabel=None,
                seatButtons=[],
                floorCount=0,
            ),
        )
        with patch(
            "seat_map_inspector.inspect_booking_page",
            return_value=booking_inspection(),
        ):
            result = inspect_seat_map_page(
                page,
                requested_class=TRAVEL_CLASS,
            )

        self.assertIs(result.status, SeatMapInspectionStatus.NOT_VISIBLE)
        self.assertFalse(result.seat_map_visible)
        self.assertIsNone(result.recommendation)

    def test_unknown_login_status_keeps_existing_login_gate(self):
        page = FakePage(OFFICIAL_URL, seat_map_snapshot())
        booking = booking_inspection(login_status=LoginStatus.UNKNOWN)
        booking = BookingInspection(
            **{**booking.__dict__, "inspected": False}
        )
        with patch(
            "seat_map_inspector.inspect_booking_page",
            return_value=booking,
        ):
            result = inspect_seat_map_page(
                page,
                requested_class=TRAVEL_CLASS,
            )

        self.assertIs(
            result.status,
            SeatMapInspectionStatus.LOGIN_NOT_VERIFIED,
        )
        self.assertEqual(page.evaluate_calls, 0)

    def test_ambiguous_result_context_stops_safely(self):
        second = TrainResult(
            name="OTHER EXPRESS",
            departure_station=None,
            departure_datetime=None,
            arrival_station=None,
            arrival_datetime=None,
            duration=None,
            classes=(
                SeatClassAvailability(
                    TRAVEL_CLASS,
                    None,
                    "4",
                    (BookNowControl("button", "", False),),
                ),
            ),
        )
        page = FakePage(OFFICIAL_URL, seat_map_snapshot())
        with patch(
            "seat_map_inspector.inspect_booking_page",
            return_value=booking_inspection(extra_results=(second,)),
        ):
            result = inspect_seat_map_page(
                page,
                requested_class=TRAVEL_CLASS,
            )

        self.assertIs(result.status, SeatMapInspectionStatus.AMBIGUOUS_CONTEXT)
        self.assertEqual(page.evaluate_calls, 0)


class SeatMapInspectionTests(unittest.TestCase):
    def test_64_available_vs_72_displayed_is_informational(self):
        snapshot = seat_map_snapshot(
            coaches=[{"label": "KHA - 72 Seat(s)", "selected": True}],
            seats=[_seat(f"KHA-{number}", True) for number in range(1, 65)],
        )

        result = self.inspect(FakePage(OFFICIAL_URL, snapshot))

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertTrue(result.coach_coverage_complete)
        self.assertTrue(result.consistency_verified)
        self.assertTrue(result.availability_mismatch)
        self.assertEqual(result.coaches[0].displayed_seat_count, 72)
        self.assertEqual(result.coaches[0].available_count, 64)
        self.assertIsNotNone(result.recommendation)

    def test_inspection_recommends_configured_passenger_count(self):
        snapshot = seat_map_snapshot(
            seats=[_seat(f"KHA-{number}", True) for number in range(1, 5)]
        )

        result = self.inspect(
            FakePage(OFFICIAL_URL, snapshot),
            passenger_count=2,
        )

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertIsNotNone(result.recommendation)
        self.assertEqual(len(result.recommendation.seats), 2)
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.ADJACENT_SEATS,
        )

    def test_railway_available_css_class_is_inspected_as_available(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat(
                    "KHA-1",
                    True,
                    class_names=("btn-seat", "seat-available"),
                ),
                _seat("KHA-2", True, "Available"),
                _seat("KHA-3", True, "Available"),
                _seat("KHA-4", True, "Available"),
            ]
        )

        result = self.inspect(FakePage(OFFICIAL_URL, snapshot))

        self.assertIs(result.seats[0].status, SeatStatus.AVAILABLE)
        self.assertEqual(result.observed_available_seat_count, 4)
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.ADJACENT_SEATS,
        )

    def test_railway_selected_and_available_classes_mean_selected(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat(
                    "KHA-1",
                    True,
                    class_names=(
                        "btn-seat",
                        "seat-selected",
                        "seat-available",
                    ),
                ),
                _seat("KHA-2", True, "Available"),
                _seat("KHA-3", True, "Available"),
                _seat("KHA-4", True, "Available"),
            ]
        )

        result = self.inspect(FakePage(OFFICIAL_URL, snapshot))

        self.assertIs(result.seats[0].status, SeatStatus.SELECTED)
        self.assertEqual(result.coaches[0].selected_count, 1)

    def test_conflicting_css_and_explicit_statuses_are_unknown(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat(
                    "KHA-1",
                    True,
                    class_names=("seat-available", "seat-booked"),
                ),
                _seat("KHA-2", True, "Available"),
                _seat("KHA-3", True, "Available"),
                _seat("KHA-4", True, "Available"),
            ]
        )

        result = self.inspect(FakePage(OFFICIAL_URL, snapshot))

        self.assertIs(result.seats[0].status, SeatStatus.UNKNOWN)
        self.assertIsNone(result.recommendation)

    def test_non_available_railway_css_classes_keep_explicit_states(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat("KHA-1", False, class_names=("seat-unavailable",)),
                _seat("KHA-2", False, class_names=("seat-selected",)),
                _seat("KHA-3", False, class_names=("seat-progress",)),
                _seat("KHA-4", False, class_names=("seat-booked",)),
            ]
        )

        result = self.inspect(FakePage(OFFICIAL_URL, snapshot))

        self.assertEqual(
            [seat.status for seat in result.seats],
            [
                SeatStatus.UNAVAILABLE,
                SeatStatus.SELECTED,
                SeatStatus.IN_PROGRESS,
                SeatStatus.BOOKED,
            ],
        )
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )

    def test_uninspected_coach_is_not_called_empty(self):
        options = (
            CoachOption("GA", 6, True),
            CoachOption("GHA", 0, False),
        )
        summaries = (
            CoachSeatSummary(
                "GA", 6, (), 6, 27, 0, 0, 0, 0, False
            ),
        )
        coverage = assess_coach_coverage(
            options,
            summaries,
            {"GA"},
        )
        states = {item.coach: item.state for item in coverage}
        self.assertIs(
            states["GA"],
            CoachInspectionState.FULLY_INSPECTED,
        )
        self.assertIs(
            states["GHA"],
            CoachInspectionState.UNINSPECTED,
        )

    def inspect(self, page, booking=None, **kwargs):
        kwargs.setdefault("requested_class", TRAVEL_CLASS)
        with patch(
            "seat_map_inspector.inspect_booking_page",
            return_value=booking or booking_inspection(),
        ):
            return inspect_seat_map_page(
                page,
                **kwargs,
            )

    def test_coach_selector_count_mismatch_is_informational(self):
        page = FakePage(OFFICIAL_URL, seat_map_snapshot())

        result = self.inspect(page)

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertTrue(result.coach_coverage_complete)
        self.assertEqual(result.coaches[0].displayed_seat_count, 5)
        self.assertEqual(result.coaches[0].available_count, 4)
        self.assertTrue(result.coaches[0].count_mismatch)
        self.assertEqual(result.displayed_class_availability, 7)
        self.assertEqual(result.observed_available_seat_count, 4)
        self.assertTrue(result.coaches[0].count_mismatch)
        self.assertTrue(result.availability_mismatch)
        self.assertTrue(result.consistency_verified)
        self.assertIn("informational", result.message)
        self.assertIn("individual seat states", result.message)
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.ADJACENT_SEATS,
        )
        self.assertEqual(len(result.recommendation.seats), 4)
        self.assertEqual(page.evaluate_calls, 2)
        self.assertEqual(
            result.visible_legend,
            ("Available", "Selected", "In Progress", "Booked"),
        )

    def test_heading_selector_failure_uses_verified_result_card_context(self):
        snapshot = seat_map_snapshot(
            headingVisible=False,
            trainName=TRAIN,
            travelClass=TRAVEL_CLASS,
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertTrue(result.complete)
        self.assertTrue(result.consistency_verified)
        self.assertIsNotNone(result.recommendation)

    def test_heading_disappearing_between_snapshots_does_not_break_verified_context(self):
        first = seat_map_snapshot(
            trainName=TRAIN,
            travelClass=TRAVEL_CLASS,
        )
        confirmation = seat_map_snapshot(
            headingVisible=False,
            trainName=TRAIN,
            travelClass=TRAVEL_CLASS,
        )
        page = FakePage(OFFICIAL_URL, first, confirmation)

        result = self.inspect(page)

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertTrue(result.consistency_verified)
        self.assertIsNotNone(result.recommendation)

    def test_requested_train_matches_visible_selected_result_context(self):
        train = "SONAR BANGLA EXPRESS (788)"
        travel_class = "S_CHAIR"
        page = FakePage(
            OFFICIAL_URL,
            seat_map_snapshot(
                trainName=train,
                travelClass=travel_class,
            ),
        )

        result = self.inspect(
            page,
            booking=booking_inspection(
                train=train,
                travel_class=travel_class,
            ),
            requested_train=train,
            requested_class=travel_class,
            journey_date=JOURNEY_DATE,
        )

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertEqual(result.train_name, train)
        self.assertEqual(result.travel_class, travel_class)
        self.assertIsNotNone(result.recommendation)

    def test_visible_seat_map_for_different_train_fails_closed(self):
        requested_train = "SONAR BANGLA EXPRESS (788)"
        page = FakePage(
            OFFICIAL_URL,
            seat_map_snapshot(
                trainName="DIFFERENT TRAIN (999)",
                travelClass="S_CHAIR",
            ),
        )

        result = self.inspect(
            page,
            booking=booking_inspection(
                train=requested_train,
                travel_class="S_CHAIR",
            ),
            requested_train=requested_train,
            requested_class="S_CHAIR",
            journey_date=JOURNEY_DATE,
        )

        self.assertIs(result.status, SeatMapInspectionStatus.AMBIGUOUS_CONTEXT)
        self.assertIsNone(result.recommendation)
        self.assertEqual(
            result.message,
            "The visible seat-map train 'DIFFERENT TRAIN (999)' does not "
            "match the requested result train 'SONAR BANGLA EXPRESS (788)'.",
        )

    def test_missing_heading_and_unverifiable_result_card_context_fail_closed(self):
        snapshot = seat_map_snapshot(
            headingVisible=False,
            seatMapContextVisible=False,
            trainName=None,
            travelClass=None,
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertIs(result.status, SeatMapInspectionStatus.INCOMPLETE)
        self.assertFalse(result.complete)
        self.assertIsNone(result.recommendation)
        self.assertIn("could not link the visible coach selector", result.message)

    def test_class_availability_343_vs_338_does_not_block_recommendation(self):
        snapshot = seat_map_snapshot(
            seats=[_seat(f"KHA-{index}", True) for index in range(1, 339)]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(
            page,
            booking=booking_inspection(availability="Available Tickets: 343"),
        )

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertTrue(result.complete)
        self.assertTrue(result.consistency_verified)
        self.assertEqual(result.displayed_class_availability, 343)
        self.assertEqual(result.observed_available_seat_count, 338)
        self.assertTrue(result.availability_mismatch)
        self.assertIsNotNone(result.recommendation)
        self.assertEqual(len(result.recommendation.seats), 4)
        self.assertIn("differs from 338 AVAILABLE seats", result.message)

    def test_class_availability_338_vs_343_does_not_block_recommendation(self):
        snapshot = seat_map_snapshot(
            seats=[_seat(f"KHA-{index}", True) for index in range(1, 344)]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(
            page,
            booking=booking_inspection(availability="Available Tickets: 338"),
        )

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertTrue(result.consistency_verified)
        self.assertEqual(result.displayed_class_availability, 338)
        self.assertEqual(result.observed_available_seat_count, 343)
        self.assertTrue(result.availability_mismatch)
        self.assertEqual(len(result.recommendation.seats), 4)

    def test_high_class_maximum_does_not_infer_unseen_available_seats(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat("KHA-1", True),
                _seat("KHA-2", True),
                _seat("KHA-3", True),
                _seat("KHA-4", False),
            ]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(
            page,
            booking=booking_inspection(availability="Available Tickets: 343"),
        )

        self.assertEqual(result.observed_available_seat_count, 3)
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.recommendation.seats, ())

    def test_in_progress_seats_are_not_counted_or_recommended(self):
        snapshot = seat_map_snapshot(
            seats=[
                *[_seat(f"KHA-{index}", True) for index in range(1, 5)],
                _seat("KHA-5", False, "In Progress"),
            ]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertEqual(result.observed_available_seat_count, 4)
        self.assertIs(result.seats[-1].status, SeatStatus.IN_PROGRESS)
        self.assertEqual(
            {seat.seat_id for seat in result.recommendation.seats},
            {f"KHA-{index}" for index in range(1, 5)},
        )

    def test_unknown_seat_state_blocks_recommendation_for_its_coach(self):
        snapshot = seat_map_snapshot(
            seats=[
                *[_seat(f"KHA-{index}", True) for index in range(1, 5)],
                _seat("KHA-5", None),
            ]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertTrue(result.consistency_verified)
        self.assertEqual(result.observed_available_seat_count, 4)
        self.assertIs(result.seats[-1].status, SeatStatus.UNKNOWN)
        self.assertIs(result.coach_coverage[0].state, CoachInspectionState.CONFLICTING)
        self.assertIsNone(result.recommendation)

    def test_visible_seat_ids_do_not_prove_other_coaches_were_opened(self):
        snapshot = seat_map_snapshot(
            coaches=[
                {"label": "KHA - 8 Seat(s)", "selected": True},
                {"label": "GA - 10 Seat(s)", "selected": False},
            ],
            seats=[
                _seat("KHA-1", True, coach="KHA"),
                _seat("KHA-2", True, coach="KHA"),
                _seat("GA-1", True, coach="GA"),
                _seat("GA-2", True, coach="GA"),
            ],
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertFalse(result.coach_coverage_complete)
        self.assertIsNone(result.recommendation)


    def test_four_seats_in_current_coach_do_not_override_incomplete_coverage(self):
        snapshot = seat_map_snapshot(
            coaches=[
                {"label": "KHA - 8 Seat(s)", "selected": True},
                {"label": "GA - 10 Seat(s)", "selected": False},
            ],
            seats=[_seat(f"KHA-{index}", True) for index in range(1, 5)],
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertFalse(result.coach_coverage_complete)
        self.assertIsNone(result.recommendation)

    def test_uninspected_coach_blocks_cross_coach_recommendation(self):
        snapshot = seat_map_snapshot(
            coaches=[
                {"label": "KHA - 8 Seat(s)", "selected": True},
                {"label": "GA - 10 Seat(s)", "selected": False},
            ],
            seats=[
                _seat("KHA-1", True),
                _seat("KHA-2", True),
                _seat("KHA-3", True),
            ],
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertFalse(result.coach_coverage_complete)
        self.assertIsNone(result.recommendation)
        self.assertIn("Some coaches were not inspected", result.message)
        self.assertIn("GA (uninspected)", result.message)
        self.assertIn("seat DOM was not explicitly inspected", result.message)

    def test_three_verified_seats_are_insufficient_when_coach_coverage_is_complete(self):
        snapshot = seat_map_snapshot(
            seats=[_seat(f"KHA-{index}", True) for index in range(1, 4)]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertTrue(result.consistency_verified)
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.observed_available_seat_count, 3)
        self.assertEqual(result.recommendation.seats, ())

    def test_button_state_and_explicit_statuses_are_preserved(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat("KHA-1", False),
                _seat("KHA-2", False, "Booked"),
                _seat("KHA-3", False, "Selected"),
                _seat("KHA-4", False, "In Progress"),
                _seat("KHA-5", None),
                _seat("KHA-6", True, "Booked"),
                _seat("KHA-7", False, "Available"),
                _seat("KHA-8", True, conflict=True),
            ]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertEqual(
            [seat.status for seat in result.seats],
            [
                SeatStatus.UNAVAILABLE,
                SeatStatus.BOOKED,
                SeatStatus.SELECTED,
                SeatStatus.IN_PROGRESS,
                SeatStatus.UNKNOWN,
                SeatStatus.UNKNOWN,
                SeatStatus.UNKNOWN,
                SeatStatus.UNKNOWN,
            ],
        )
        coach = result.coaches[0]
        self.assertEqual(coach.unavailable_count, 1)
        self.assertEqual(coach.booked_count, 1)
        self.assertEqual(coach.selected_count, 1)
        self.assertEqual(coach.in_progress_count, 1)
        self.assertEqual(coach.unknown_count, 4)
        self.assertIsNone(result.recommendation)

    def test_changed_seat_state_becomes_unknown_and_withholds_recommendation(self):
        changed_states = (
            (False, None),
            (False, "Selected"),
            (False, "In Progress"),
            (False, "Booked"),
            (None, None),
        )
        for enabled, status in changed_states:
            with self.subTest(enabled=enabled, status=status):
                first = seat_map_snapshot(
                    seats=[_seat(f"KHA-{index}", True) for index in range(1, 6)]
                )
                second = seat_map_snapshot(
                    seats=[
                        _seat("KHA-1", enabled, status),
                        *[_seat(f"KHA-{index}", True) for index in range(2, 6)],
                    ]
                )
                page = FakePage(OFFICIAL_URL, first, second)

                result = self.inspect(page)

                self.assertFalse(result.consistency_verified)
                self.assertIs(result.seats[0].status, SeatStatus.UNKNOWN)
                self.assertIsNone(result.recommendation)
                self.assertIn("no recommendation was made", result.message)

    def test_seat_appearing_or_disappearing_between_snapshots_is_unknown(self):
        first = seat_map_snapshot(
            seats=[_seat(f"KHA-{index}", True) for index in range(1, 5)]
        )
        second = seat_map_snapshot(
            seats=[_seat(f"KHA-{index}", True) for index in range(2, 6)]
        )
        page = FakePage(OFFICIAL_URL, first, second)

        result = self.inspect(page)

        self.assertFalse(result.consistency_verified)
        self.assertEqual(
            [seat.status for seat in result.seats],
            [
                SeatStatus.UNKNOWN,
                SeatStatus.AVAILABLE,
                SeatStatus.AVAILABLE,
                SeatStatus.AVAILABLE,
                SeatStatus.UNKNOWN,
            ],
        )
        self.assertIsNone(result.recommendation)

    def test_seat_map_disappearing_between_snapshots_withholds_recommendation(self):
        first = seat_map_snapshot()
        second = seat_map_snapshot(
            headingVisible=False,
            seatMapContextVisible=False,
            coachControlVisible=False,
            coachOptions=[],
            selectedCoachLabel=None,
            coachLabel=None,
            seatButtons=[],
            floorCount=0,
        )
        page = FakePage(OFFICIAL_URL, first, second)

        result = self.inspect(page)

        self.assertIs(result.status, SeatMapInspectionStatus.INCOMPLETE)
        self.assertIsNone(result.recommendation)
        self.assertFalse(result.consistency_verified)

    def test_coach_context_change_between_snapshots_withholds_recommendation(self):
        first = seat_map_snapshot()
        second = seat_map_snapshot(
            coaches=[{"label": "GA - 5 Seat(s)", "selected": True}],
            selectedCoachLabel="GA - 5 Seat(s)",
            coachLabel="GA",
            seats=[_seat(f"GA-{index}", True, coach="GA") for index in range(1, 5)],
        )
        page = FakePage(OFFICIAL_URL, first, second)

        result = self.inspect(page)

        self.assertFalse(result.consistency_verified)
        self.assertIsNone(result.recommendation)

    def test_missing_identifier_is_unknown_and_never_recommended(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat("KHA-1", True),
                _seat("KHA-2", True),
                _seat("KHA-3", True),
                _seat(None, True),
            ]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertIsNone(result.seats[-1].seat_id)
        self.assertIs(result.seats[-1].status, SeatStatus.UNKNOWN)
        self.assertEqual(result.coaches[0].unknown_count, 1)
        self.assertFalse(result.consistency_verified)
        self.assertEqual(result.observed_available_seat_count, 3)
        self.assertIsNone(result.recommendation)

    def test_conflicting_coach_and_seat_prefix_is_not_associated_by_guess(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat("KHA-1", True, coach="GA"),
                _seat("KHA-2", True),
                _seat("KHA-3", True),
                _seat("KHA-4", True),
            ]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertIsNone(result.seats[0].coach)
        self.assertIs(result.seats[0].status, SeatStatus.UNKNOWN)
        self.assertIsNone(result.recommendation)

    def test_duplicate_identifiers_with_conflicting_states_fail_closed(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat("KHA-1", True),
                _seat("KHA-1", False),
                _seat("KHA-2", True),
                _seat("KHA-3", True),
                _seat("KHA-4", True),
            ]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertIsNone(result.recommendation)
        self.assertIn("conflicting", result.message.casefold())

    def test_duplicate_identifiers_do_not_inflate_available_seats(self):
        snapshot = seat_map_snapshot(
            seats=[
                _seat("KHA-1", True),
                _seat("KHA-1", True),
                _seat("KHA-2", True),
                _seat("KHA-3", True),
            ]
        )
        page = FakePage(OFFICIAL_URL, snapshot)

        result = self.inspect(page)

        self.assertFalse(result.consistency_verified)
        self.assertEqual(result.observed_available_seat_count, 2)
        self.assertIsNone(result.recommendation)

    def test_unexpected_or_incomplete_dom_never_produces_recommendation(self):
        malformed_page = FakePage(OFFICIAL_URL, {"unexpected": True})
        result = self.inspect(malformed_page)
        self.assertIs(result.status, SeatMapInspectionStatus.UNEXPECTED_DOM)

        incomplete_page = FakePage(
            OFFICIAL_URL,
            seat_map_snapshot(floorCount=0),
        )
        result = self.inspect(incomplete_page)
        self.assertIs(result.status, SeatMapInspectionStatus.INCOMPLETE)
        self.assertIsNone(result.recommendation)
        self.assertIn("Initial snapshot has no visible seat-map floor", result.message)
        self.assertNotIn("Unknown entries were not counted", result.message)

        empty_page = FakePage(
            OFFICIAL_URL,
            seat_map_snapshot(seats=[]),
        )
        result = self.inspect(empty_page)
        self.assertIs(result.status, SeatMapInspectionStatus.INCOMPLETE)
        self.assertIsNone(result.recommendation)

    def test_zero_and_one_to_three_availability_skip_map_inspection(self):
        for availability in ("0", "1", "2", "3"):
            with self.subTest(availability=availability):
                page = FakePage(OFFICIAL_URL, seat_map_snapshot())
                booking = booking_inspection(
                    availability=f"Available Tickets: {availability}",
                    enabled_book_now=False,
                )
                result = self.inspect(page, booking=booking)
                expected = (
                    SeatMapEligibility.ZERO_AVAILABILITY
                    if availability == "0"
                    else SeatMapEligibility.FEWER_THAN_FOUR
                )
                self.assertIs(
                    result.class_eligibility,
                    expected,
                )
                self.assertIs(
                    result.status,
                    SeatMapInspectionStatus.CLASS_NOT_ELIGIBLE,
                )
                self.assertIsNone(result.recommendation)
                self.assertEqual(page.evaluate_calls, 0)

    def test_four_or_more_with_enabled_book_now_is_eligible(self):
        page = FakePage(OFFICIAL_URL, seat_map_snapshot())

        result = self.inspect(page)

        self.assertIs(
            result.class_eligibility,
            SeatMapEligibility.READY_FOR_MANUAL_INSPECTION,
        )
        self.assertEqual(page.evaluate_calls, 2)

    def test_unreadable_class_availability_is_not_treated_as_four(self):
        page = FakePage(OFFICIAL_URL, seat_map_snapshot())

        result = self.inspect(
            page,
            booking=booking_inspection(
                availability=None,
                enabled_book_now=False,
            ),
        )

        self.assertIs(
            result.class_eligibility,
            SeatMapEligibility.UNKNOWN_AVAILABILITY,
        )
        self.assertIsNone(result.displayed_class_availability)
        self.assertEqual(page.evaluate_calls, 0)

    def test_conflicting_visible_class_or_journey_date_withholds_recommendation(self):
        class_page = FakePage(
            OFFICIAL_URL,
            seat_map_snapshot(travelClass="SNIGDHA"),
        )
        result = self.inspect(class_page)
        self.assertIs(result.status, SeatMapInspectionStatus.AMBIGUOUS_CONTEXT)

        date_page = FakePage(OFFICIAL_URL, seat_map_snapshot())
        result = self.inspect(date_page, journey_date="2027-01-05")
        self.assertIsNone(result.journey_date)
        self.assertIsNone(result.recommendation)

    def test_visible_date_with_time_matches_requested_date(self):
        journey_date = "05-Jan-2027"
        page = FakePage(
            OFFICIAL_URL.replace("04-Jan-2027", journey_date),
            seat_map_snapshot(
                trainName=TRAIN,
                travelClass=TRAVEL_CLASS,
                journeyDateLabel="05 JAN, 07:00 AM",
            ),
        )

        result = self.inspect(page, journey_date=journey_date)

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertEqual(result.journey_date, journey_date)
        self.assertIsNotNone(result.recommendation)

    def test_visible_date_mismatch_withholds_recommendation(self):
        journey_date = "05-Jan-2027"
        page = FakePage(
            OFFICIAL_URL.replace("04-Jan-2027", journey_date),
            seat_map_snapshot(
                trainName=TRAIN,
                travelClass=TRAVEL_CLASS,
                journeyDateLabel="06 JAN, 07:00 AM",
            ),
        )

        result = self.inspect(page, journey_date=journey_date)

        self.assertIs(result.status, SeatMapInspectionStatus.AMBIGUOUS_CONTEXT)
        self.assertIsNone(result.journey_date)
        self.assertIsNone(result.recommendation)

    def test_missing_date_sources_fail_closed(self):
        page = FakePage(
            OFFICIAL_URL.split("?", maxsplit=1)[0],
            seat_map_snapshot(
                trainName=TRAIN,
                travelClass=TRAVEL_CLASS,
                journeyDateLabel=None,
            ),
        )

        result = self.inspect(page)

        self.assertIs(result.status, SeatMapInspectionStatus.AMBIGUOUS_CONTEXT)
        self.assertIsNone(result.journey_date)
        self.assertIsNone(result.recommendation)

    def test_yearless_visible_date_needs_a_verified_page_year(self):
        page = FakePage(
            OFFICIAL_URL.split("?", maxsplit=1)[0],
            seat_map_snapshot(
                trainName=TRAIN,
                travelClass=TRAVEL_CLASS,
                journeyDateLabel="05 JAN, 07:00 AM",
            ),
        )

        result = self.inspect(page, journey_date="05-Jan-2027")

        self.assertIs(result.status, SeatMapInspectionStatus.AMBIGUOUS_CONTEXT)
        self.assertIsNone(result.journey_date)
        self.assertIsNone(result.recommendation)

    def test_missing_visible_date_can_use_verified_page_query(self):
        page = FakePage(
            OFFICIAL_URL,
            seat_map_snapshot(
                trainName=TRAIN,
                travelClass=TRAVEL_CLASS,
                journeyDateLabel=None,
            ),
        )

        result = self.inspect(page)

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertEqual(result.journey_date, JOURNEY_DATE)
        self.assertIsNotNone(result.recommendation)


class FakeCoachSelect:
    def __init__(self, page):
        self.page = page

    def evaluate(self, script):
        return "SELECT" if "element => element.tagName" in script else "Select Coach"

    def input_value(self):
        return self.page.selected_value

    def select_option(self, *, label=None, value=None):
        if label is not None:
            self.page.selected_label = label
            self.page.selected_value = self.page.values_by_label[label]
        else:
            self.page.selected_value = value
            self.page.selected_label = self.page.labels_by_value[value]


class FakeCoachControls:
    def __init__(self, page):
        self.page = page

    def count(self):
        return 1

    def nth(self, index):
        _ = index
        return FakeCoachSelect(self.page)


class FakeNativeCoachPage:
    def __init__(
        self,
        options,
        original_label,
        *,
        empty_coaches=(),
        unreadable_coaches=(),
        duplicate_coaches=(),
    ):
        self.options = options
        self.empty_coaches = set(empty_coaches)
        self.unreadable_coaches = set(unreadable_coaches)
        self.duplicate_coaches = set(duplicate_coaches)
        self.values_by_label = {
            f"{item.coach} - {item.displayed_seat_count} Seat(s)": f"value-{item.coach}"
            for item in options
        }
        self.labels_by_value = {
            value: label for label, value in self.values_by_label.items()
        }
        self.selected_label = original_label
        self.selected_value = self.values_by_label[original_label]
        self.url = OFFICIAL_URL

    def locator(self, selector):
        _ = selector
        return FakeCoachControls(self)

    def wait_for_function(self, script, *, arg, timeout):
        _ = (script, timeout)
        if arg.startswith("value-"):
            assert self.selected_value == arg
        else:
            assert self.selected_label.startswith(f"{arg} - ")

    def evaluate(self, script, selector):
        _ = (script, selector)
        coach = self.selected_label.split(" - ", 1)[0]
        if coach in self.unreadable_coaches:
            return {"unexpected": True}
        empty = coach in self.empty_coaches
        seat_buttons = [] if empty else [
            {
                "seatId": f"{coach}-{index}",
                "coach": coach,
                "enabled": True,
                "explicitStatus": "Available",
                "conflictingState": False,
            }
            for index in range(1, 5)
        ]
        if coach in self.duplicate_coaches:
            seat_buttons.append(seat_buttons[0].copy())
        return {
            "headingVisible": True,
            "seatMapContextVisible": True,
            "coachControlVisible": True,
            "coachOptions": [
                {
                    "label": (
                        f"{option.coach} - {option.displayed_seat_count} Seat(s)"
                    ),
                    "selected": option.coach == coach,
                }
                for option in self.options
            ],
            "selectedCoachLabel": self.selected_label,
            "coachLabel": coach,
            "seatButtons": seat_buttons,
            "floorCount": 0 if empty else 1,
            "trainName": TRAIN,
            "journeyDateLabel": JOURNEY_DATE,
            "travelClass": TRAVEL_CLASS,
            "legend": ["Available", "Selected", "In Progress", "Booked"],
            "emptyStateVisible": empty,
        }


class VisibleCoachNavigationTests(unittest.TestCase):
    def test_inspects_each_listed_coach_and_restores_original_selection(self):
        options = (
            CoachOption("KHA", 5, True),
            CoachOption("GA", 4, False),
        )
        page = FakeNativeCoachPage(options, "KHA - 5 Seat(s)")

        observations = inspect_visible_coach_maps(page, options)

        self.assertEqual(len(observations), 2)
        self.assertEqual(page.selected_label, "KHA - 5 Seat(s)")
        self.assertEqual(
            {observation.coach: observation.state for observation in observations},
            {
                "KHA": CoachInspectionState.FULLY_INSPECTED,
                "GA": CoachInspectionState.FULLY_INSPECTED,
            },
        )

    def test_waits_for_each_seat_map_to_render_the_selected_coach(self):
        class DelayedCoachRenderPage(FakeNativeCoachPage):
            def __init__(self, options, original_label):
                super().__init__(options, original_label)
                self.map_ready_for = original_label.split(" - ", 1)[0]

            def wait_for_function(self, script, *, arg, timeout):
                super().wait_for_function(script, arg=arg, timeout=timeout)
                if "const roots = Array.from(document.querySelectorAll(" in script:
                    self.map_ready_for = arg

            def evaluate(self, script, selector):
                snapshot = super().evaluate(script, selector)
                selected = self.selected_label.split(" - ", 1)[0]
                if selected != self.map_ready_for:
                    stale = self.map_ready_for
                    snapshot["selectedCoachLabel"] = self.selected_label
                    snapshot["coachLabel"] = stale
                    snapshot["seatButtons"] = [
                        {
                            "seatId": f"{stale}-{index}",
                            "coach": stale,
                            "enabled": True,
                            "explicitStatus": "Available",
                            "conflictingState": False,
                        }
                        for index in range(1, 5)
                    ]
                return snapshot

        options = (
            CoachOption("KHA", 5, True),
            CoachOption("GA", 4, False),
        )
        page = DelayedCoachRenderPage(options, "KHA - 5 Seat(s)")

        observations = inspect_visible_coach_maps(page, options)

        self.assertEqual(
            {item.coach: item.state for item in observations},
            {
                "KHA": CoachInspectionState.FULLY_INSPECTED,
                "GA": CoachInspectionState.FULLY_INSPECTED,
            },
        )
        self.assertEqual(page.selected_label, "KHA - 5 Seat(s)")

    def test_explicit_empty_coach_is_covered_and_not_treated_as_uninspected(self):
        options = (
            CoachOption("KHA", 5, True),
            CoachOption("GA", 0, False),
        )
        page = FakeNativeCoachPage(
            options,
            "KHA - 5 Seat(s)",
            empty_coaches={"GA"},
        )

        with patch(
            "seat_map_inspector.inspect_booking_page",
            return_value=booking_inspection(),
        ):
            result = inspect_seat_map_page(
                page,
                requested_train=TRAIN,
                requested_class=TRAVEL_CLASS,
            )

        states = {item.coach: item.state for item in result.coach_coverage}
        self.assertTrue(result.coach_coverage_complete)
        self.assertIs(states["GA"], CoachInspectionState.GENUINELY_EMPTY)
        self.assertIsNotNone(result.recommendation)

    def test_explicitly_empty_initial_coach_does_not_make_complete_inspection_incomplete(self):
        options = (
            CoachOption("KHA", 5, False),
            CoachOption("GA", 0, True),
        )
        page = FakeNativeCoachPage(
            options,
            "GA - 0 Seat(s)",
            empty_coaches={"GA"},
        )

        with patch(
            "seat_map_inspector.inspect_booking_page",
            return_value=booking_inspection(),
        ):
            result = inspect_seat_map_page(
                page,
                requested_train=TRAIN,
                requested_class=TRAVEL_CLASS,
            )

        states = {item.coach: item.state for item in result.coach_coverage}
        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertTrue(result.complete)
        self.assertTrue(result.consistency_verified)
        self.assertTrue(result.coach_coverage_complete)
        self.assertIs(states["GA"], CoachInspectionState.GENUINELY_EMPTY)
        self.assertIsNotNone(result.recommendation)

    def test_selected_coach_with_unreadable_map_is_not_called_uninspected(self):
        options = (
            CoachOption("KHA", 5, True),
            CoachOption("GA", 4, False),
        )
        page = FakeNativeCoachPage(
            options,
            "KHA - 5 Seat(s)",
            unreadable_coaches={"GA"},
        )

        with patch(
            "seat_map_inspector.inspect_booking_page",
            return_value=booking_inspection(),
        ):
            result = inspect_seat_map_page(
                page,
                requested_train=TRAIN,
                requested_class=TRAVEL_CLASS,
            )

        states = {item.coach: item.state for item in result.coach_coverage}
        self.assertFalse(result.coach_coverage_complete)
        self.assertIs(states["GA"], CoachInspectionState.UNREADABLE)
        self.assertIsNone(result.recommendation)
        self.assertIn("GA (unreadable)", result.message)
        self.assertIn("expected structure", result.message)

    def test_duplicate_seat_ids_in_navigated_coach_fail_closed(self):
        options = (
            CoachOption("KHA", 5, True),
            CoachOption("GA", 4, False),
        )
        page = FakeNativeCoachPage(
            options,
            "KHA - 5 Seat(s)",
            duplicate_coaches={"GA"},
        )

        with patch(
            "seat_map_inspector.inspect_booking_page",
            return_value=booking_inspection(),
        ):
            result = inspect_seat_map_page(
                page,
                requested_train=TRAIN,
                requested_class=TRAVEL_CLASS,
            )

        states = {item.coach: item.state for item in result.coach_coverage}
        self.assertFalse(result.consistency_verified)
        self.assertIs(states["GA"], CoachInspectionState.CONFLICTING)
        self.assertIsNone(result.recommendation)


if __name__ == "__main__":
    unittest.main()
