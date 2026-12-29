import unittest

from seat_selection import (
    RecommendationStatus,
    SeatMapEligibility,
    SeatRecord,
    SeatStatus,
    assess_seat_map_eligibility,
    classify_seat_button_state,
    parse_displayed_availability_count,
    recommend_four_seats,
)


TRAIN = "PARJOTAK EXPRESS (816)"
JOURNEY_DATE = "2026-12-30"
TRAVEL_CLASS = "AC_S"


def seat(
    coach: str,
    seat_id: str,
    *,
    train: str = TRAIN,
    journey_date: str = JOURNEY_DATE,
    travel_class: str = TRAVEL_CLASS,
    enabled: bool | None = True,
    status: str | SeatStatus | None = None,
) -> dict[str, object]:
    return {
        "train": train,
        "journey_date": journey_date,
        "travel_class": travel_class,
        "coach": coach,
        "seat_id": seat_id,
        "enabled": enabled,
        "status": status,
    }


class SeatButtonStateTests(unittest.TestCase):
    def test_enabled_and_disabled_buttons_define_availability(self):
        self.assertIs(
            classify_seat_button_state(True),
            SeatStatus.AVAILABLE,
        )
        self.assertIs(
            classify_seat_button_state(False),
            SeatStatus.UNAVAILABLE,
        )

    def test_indeterminate_button_state_is_unknown(self):
        self.assertIs(
            classify_seat_button_state(None),
            SeatStatus.UNKNOWN,
        )

    def test_known_nonavailability_statuses_are_preserved(self):
        for label, expected in (
            ("Selected", SeatStatus.SELECTED),
            ("In Progress", SeatStatus.IN_PROGRESS),
            ("Booked", SeatStatus.BOOKED),
        ):
            with self.subTest(label=label):
                self.assertIs(
                    classify_seat_button_state(False, label),
                    expected,
                )

    def test_unknown_explicit_status_falls_back_to_button_state(self):
        self.assertIs(
            classify_seat_button_state(True, "not a known state"),
            SeatStatus.AVAILABLE,
        )
        self.assertIs(
            classify_seat_button_state(None, "not a known state"),
            SeatStatus.UNKNOWN,
        )
        self.assertIs(
            classify_seat_button_state(None, "Available"),
            SeatStatus.UNKNOWN,
        )

    def test_conflicting_enabled_state_and_status_are_unknown(self):
        self.assertIs(
            classify_seat_button_state(True, "Booked"),
            SeatStatus.UNKNOWN,
        )
        self.assertIs(
            classify_seat_button_state(False, "Available"),
            SeatStatus.UNKNOWN,
        )

    def test_disabled_attribute_marks_a_seat_unavailable(self):
        record = seat("A", "A1")
        record.pop("enabled")
        record["disabled"] = True

        result = recommend_four_seats([record], TRAIN, JOURNEY_DATE, TRAVEL_CLASS)

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.available_count, 0)


class SeatMapEligibilityTests(unittest.TestCase):
    def test_displayed_availability_count_parser_keeps_unreadable_as_unknown(self):
        self.assertEqual(parse_displayed_availability_count("3"), 3)
        self.assertEqual(
            parse_displayed_availability_count("Available Tickets: 12"),
            12,
        )
        self.assertEqual(
            parse_displayed_availability_count(
                "Available Tickets (Counter + Online) 164"
            ),
            164,
        )
        self.assertIsNone(parse_displayed_availability_count(None))
        self.assertIsNone(parse_displayed_availability_count("unknown"))

    def test_zero_availability_is_skipped_without_requiring_book_now(self):
        result = assess_seat_map_eligibility("Available Tickets: 0", False)

        self.assertIs(result, SeatMapEligibility.ZERO_AVAILABILITY)

    def test_one_to_three_tickets_are_skipped_even_if_book_now_is_enabled(self):
        for count in ("1", "2", "3"):
            with self.subTest(count=count):
                result = assess_seat_map_eligibility(count, True)
                self.assertIs(result, SeatMapEligibility.FEWER_THAN_FOUR)

    def test_four_or_more_with_enabled_book_now_is_manual_review_candidate(self):
        result = assess_seat_map_eligibility("4", True)

        self.assertIs(
            result,
            SeatMapEligibility.READY_FOR_MANUAL_INSPECTION,
        )

    def test_railway_counter_and_online_count_accepts_visible_book_now(self):
        result = assess_seat_map_eligibility(
            "Available Tickets (Counter + Online) 164",
            True,
        )

        self.assertIs(
            result,
            SeatMapEligibility.READY_FOR_MANUAL_INSPECTION,
        )

    def test_four_or_more_without_enabled_book_now_is_not_a_candidate(self):
        result = assess_seat_map_eligibility("Available Tickets: 12", False)

        self.assertIs(result, SeatMapEligibility.NO_ENABLED_BOOK_NOW)

    def test_class_eligibility_uses_requested_passenger_count(self):
        for passenger_count in range(1, 5):
            with self.subTest(passenger_count=passenger_count):
                result = assess_seat_map_eligibility(
                    str(passenger_count),
                    True,
                    passenger_count,
                )
                self.assertIs(
                    result,
                    SeatMapEligibility.READY_FOR_MANUAL_INSPECTION,
                )

                if passenger_count > 1:
                    fewer = assess_seat_map_eligibility(
                        str(passenger_count - 1),
                        True,
                        passenger_count,
                    )
                    self.assertIs(fewer, SeatMapEligibility.FEWER_THAN_FOUR)

    def test_missing_or_unrecognized_availability_stops(self):
        for value in (None, "", "availability unknown"):
            with self.subTest(value=value):
                result = assess_seat_map_eligibility(value, True)
                self.assertIs(result, SeatMapEligibility.UNKNOWN_AVAILABILITY)


class FourSeatRecommendationTests(unittest.TestCase):
    def test_requested_counts_one_through_four_return_exactly_that_many(self):
        records = [seat("A", f"A-{number}") for number in range(1, 7)]

        for passenger_count in range(1, 5):
            with self.subTest(passenger_count=passenger_count):
                result = recommend_four_seats(
                    records,
                    TRAIN,
                    JOURNEY_DATE,
                    TRAVEL_CLASS,
                    passenger_count,
                )
                self.assertIs(result.status, RecommendationStatus.ADJACENT_SEATS)
                self.assertEqual(len(result.seats), passenger_count)
                self.assertEqual(
                    [item.seat_id for item in result.seats],
                    [f"A-{number}" for number in range(1, passenger_count + 1)],
                )

    def test_requested_count_insufficient_availability_returns_no_seats(self):
        result = recommend_four_seats(
            [seat("A", "A-1"), seat("A", "A-2")],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
            3,
        )

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.seats, ())
        self.assertIn("3 are required", result.explanation)

    def test_four_adjacent_seats_have_highest_priority(self):
        result = recommend_four_seats(
            [
                seat("A", "A-10"),
                seat("A", "A-11"),
                seat("A", "A-12"),
                seat("A", "A-13"),
                seat("A", "A-20"),
            ],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )
        self.assertIs(result.status, RecommendationStatus.ADJACENT_SEATS)
        self.assertEqual(
            [item.seat_id for item in result.seats],
            ["A-10", "A-11", "A-12", "A-13"],
        )

    def test_malformed_seat_identifier_is_rejected(self):
        malformed = seat("A", "seat with spaces")

        result = recommend_four_seats(
            [malformed],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(result.status, RecommendationStatus.INVALID_SEAT_MAP)
        self.assertEqual(result.seats, ())

    def test_same_seat_identifier_in_different_coaches_is_rejected(self):
        result = recommend_four_seats(
            [
                seat("A", "1"),
                seat("A", "2"),
                seat("B", "1"),
                seat("B", "2"),
            ],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(result.status, RecommendationStatus.INVALID_SEAT_MAP)
        self.assertEqual(result.seats, ())

    def test_exactly_four_in_one_coach_are_recommended(self):
        result = recommend_four_seats(
            [seat("A", f"A{i}") for i in range(1, 5)],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(result.status, RecommendationStatus.ADJACENT_SEATS)
        self.assertEqual(len(result.seats), 4)
        self.assertEqual({selected.coach for selected in result.seats}, {"A"})

    def test_nonadjacent_single_coach_recommendation_is_not_labeled_adjacent(self):
        result = recommend_four_seats(
            [seat("A", f"A{number}") for number in (1, 3, 5, 7)],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(result.status, RecommendationStatus.SINGLE_COACH)

    def test_more_than_four_in_one_coach_still_recommends_exactly_four(self):
        result = recommend_four_seats(
            [seat("A", f"A{i}") for i in range(1, 7)],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(result.status, RecommendationStatus.ADJACENT_SEATS)
        self.assertEqual(len(result.seats), 4)
        self.assertEqual(
            [selected.seat_id for selected in result.seats],
            ["A1", "A2", "A3", "A4"],
        )

    def test_combines_coaches_when_no_single_coach_has_four(self):
        records = [
            seat("A", "A1"),
            seat("A", "A2"),
            seat("B", "B1"),
            seat("B", "B2"),
        ]

        result = recommend_four_seats(
            records,
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(result.status, RecommendationStatus.MULTIPLE_COACHES)
        self.assertEqual(len(result.seats), 4)
        self.assertEqual({selected.coach for selected in result.seats}, {"A", "B"})
        self.assertEqual(
            {(selected.coach, selected.seat_id) for selected in result.seats},
            {("A", "A1"), ("A", "A2"), ("B", "B1"), ("B", "B2")},
        )

    def test_three_available_seats_are_insufficient(self):
        result = recommend_four_seats(
            [seat("A", f"A{i}") for i in range(1, 4)],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.seats, ())
        self.assertEqual(result.available_count, 3)

    def test_empty_seat_map_is_insufficient(self):
        result = recommend_four_seats([], TRAIN, JOURNEY_DATE, TRAVEL_CLASS)

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.seats, ())

    def test_duplicate_seat_records_do_not_inflate_availability(self):
        records = [
            seat("A", "A1"),
            seat("A", "A1"),
            seat("A", "A2"),
            seat("A", "A3"),
        ]

        result = recommend_four_seats(
            records,
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.available_count, 3)

    def test_conflicting_duplicate_records_fail_closed(self):
        result = recommend_four_seats(
            [
                seat("A", "A1"),
                seat("A", "A1", enabled=False),
                seat("A", "A2"),
                seat("A", "A3"),
                seat("A", "A4"),
            ],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(result.status, RecommendationStatus.INVALID_SEAT_MAP)
        self.assertEqual(result.seats, ())

    def test_malformed_seat_record_fails_closed(self):
        malformed = {
            "train": TRAIN,
            "journey_date": JOURNEY_DATE,
            "travel_class": TRAVEL_CLASS,
            "coach": "",
            "seat_id": "A1",
            "available": True,
        }
        result = recommend_four_seats(
            [malformed],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(result.status, RecommendationStatus.INVALID_SEAT_MAP)
        self.assertEqual(result.seats, ())

    def test_train_date_and_class_records_are_never_mixed(self):
        records = [
            seat("A", "A1"),
            seat("A", "A2"),
            seat("B", "B1"),
            seat("B", "B2", train="Different train"),
            seat("C", "C1", journey_date="2026-12-31"),
            seat("C", "C2", travel_class="SNIGDHA"),
        ]

        result = recommend_four_seats(
            records,
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.available_count, 3)
        self.assertTrue(
            all(
                selected.coach in {"A"}
                for selected in result.seats
            )
        )

    def test_unavailable_seats_do_not_count(self):
        result = recommend_four_seats(
            [
                seat("A", "A1", enabled=False),
                seat("A", "A2", enabled=False),
                seat("A", "A3", enabled=False),
                seat("A", "A4", enabled=False),
            ],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.available_count, 0)

    def test_unknown_status_buttons_never_count_as_available(self):
        result = recommend_four_seats(
            [
                seat("A", "A1", enabled=True),
                seat("A", "A2", enabled=True),
                seat("A", "A3", enabled=True),
                seat("A", "A4", enabled=None),
            ],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.available_count, 3)

    def test_explicit_unknown_record_status_is_not_reclassified(self):
        result = recommend_four_seats(
            [
                SeatRecord(
                    TRAIN,
                    JOURNEY_DATE,
                    TRAVEL_CLASS,
                    "A",
                    f"A{i}",
                    i < 4,
                    SeatStatus.AVAILABLE if i < 4 else SeatStatus.UNKNOWN,
                )
                for i in range(1, 5)
            ],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.available_count, 3)
        self.assertEqual(len(result.seats), 0)

    def test_selected_in_progress_and_booked_seats_are_not_available(self):
        result = recommend_four_seats(
            [
                seat("A", "A1"),
                seat("A", "A2"),
                seat("A", "A3"),
                seat("A", "A4", enabled=False, status="Selected"),
                seat("A", "A5", enabled=False, status="In Progress"),
                seat("A", "A6", enabled=False, status="Booked"),
            ],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(
            result.status,
            RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        )
        self.assertEqual(result.available_count, 3)

    def test_legacy_available_records_remain_supported(self):
        result = recommend_four_seats(
            [
                SeatRecord(TRAIN, JOURNEY_DATE, TRAVEL_CLASS, "A", f"A{i}", True)
                for i in range(1, 5)
            ],
            TRAIN,
            JOURNEY_DATE,
            TRAVEL_CLASS,
        )

        self.assertIs(result.status, RecommendationStatus.ADJACENT_SEATS)


if __name__ == "__main__":
    unittest.main()
