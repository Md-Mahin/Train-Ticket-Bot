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
    SeatMapInspectionStatus,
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


def _seat(seat_id, enabled, status=None, *, conflict=False, coach="KHA"):
    return {
        "seatId": seat_id,
        "coach": coach,
        "enabled": enabled,
        "explicitStatus": status,
        "conflictingState": conflict,
    }


def seat_map_snapshot(seats=None, *, coaches=None, **overrides):
    snapshot = {
        "headingVisible": True,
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
    }
    snapshot.update(overrides)
    return snapshot


def booking_inspection(
    *,
    train=TRAIN,
    travel_class=TRAVEL_CLASS,
    availability="Available Tickets: 7",
    enabled_book_now=True,
    extra_results=(),
    login_status=LoginStatus.LOGGED_IN,
):
    controls = (
        (BookNowControl("button", "", False),)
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
    def inspect(self, page, booking=None, **kwargs):
        with patch(
            "seat_map_inspector.inspect_booking_page",
            return_value=booking or booking_inspection(),
        ):
            return inspect_seat_map_page(
                page,
                requested_class=TRAVEL_CLASS,
                **kwargs,
            )

    def test_four_enabled_seats_are_recommended_and_count_mismatch_is_informational(self):
        page = FakePage(OFFICIAL_URL, seat_map_snapshot())

        result = self.inspect(page)

        self.assertIs(result.status, SeatMapInspectionStatus.INSPECTED)
        self.assertTrue(result.coach_coverage_complete)
        self.assertEqual(result.coaches[0].displayed_seat_count, 5)
        self.assertEqual(result.coaches[0].available_count, 4)
        self.assertTrue(result.coaches[0].count_mismatch)
        self.assertEqual(result.displayed_class_availability, 7)
        self.assertEqual(result.observed_available_seat_count, 4)
        self.assertTrue(result.availability_mismatch)
        self.assertTrue(result.consistency_verified)
        self.assertIn("does not prove another user is booking", result.message)
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.SINGLE_COACH,
        )
        self.assertEqual(len(result.recommendation.seats), 4)
        self.assertEqual(page.evaluate_calls, 2)
        self.assertEqual(
            result.visible_legend,
            ("Available", "Selected", "In Progress", "Booked"),
        )

    def test_combines_coaches_only_when_every_listed_coach_is_inspected(self):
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

        self.assertTrue(result.coach_coverage_complete)
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.MULTIPLE_COACHES,
        )
        self.assertEqual(len(result.recommendation.seats), 4)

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
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )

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
        self.assertIs(
            result.recommendation.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )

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


if __name__ == "__main__":
    unittest.main()
