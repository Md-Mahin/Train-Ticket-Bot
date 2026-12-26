import io
import unittest
from contextlib import nullcontext, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

import main
from booking_config import validate_booking_config
from browser_manager import LoginStatus
from seat_map_inspector import (
    CoachInspectionState,
    SeatMapInspectionStatus,
)
from seat_selection import (
    RecommendationStatus,
    RecommendedSeat,
    SeatRecommendation,
)
from seat_selector import SeatSelectionResult, SelectionStatus
from train_search import TrainMatchStatus


OFFICIAL_URL = "https://eticket.railway.gov.bd/booking/train/search"


def workflow_config():
    return validate_booking_config({
        "from": "Dhaka",
        "to": "Cox's Bazar",
        "journey_date": "30-Jan-2027",
        "booking_open_date": "20-Jan-2027",
        "booking_open_time": "08:00:00",
        "timezone": "Asia/Dhaka",
        "train_name": "COX'S BAZAR EXPRESS",
        "travel_class": "AC_S",
        "passenger_count": 4,
    })


def map_inspection(status, *, coverage_complete, recommendation=None):
    return SimpleNamespace(
        status=status,
        complete=True,
        consistency_verified=True,
        coach_coverage_complete=coverage_complete,
        coach_coverage=(
            SimpleNamespace(
                state=(
                    CoachInspectionState.FULLY_INSPECTED
                    if coverage_complete
                    else CoachInspectionState.UNINSPECTED
                )
            ),
        ),
        train_name="COX'S BAZAR EXPRESS",
        travel_class="AC_S",
        journey_date="30-Jan-2027",
        coaches=(),
        recommendation=recommendation,
        message="mock seat map",
    )


def recommendation(
    *,
    train="COX'S BAZAR EXPRESS",
    journey_date="30-Jan-2027",
    travel_class="AC_S",
):
    seats = tuple(
        RecommendedSeat("GA", f"GA-{number}")
        for number in range(1, 5)
    )
    return SeatRecommendation(
        status=RecommendationStatus.ADJACENT_SEATS,
        train=train,
        journey_date=journey_date,
        travel_class=travel_class,
        seats=seats,
        available_count=4,
        explanation="Four adjacent seats are available.",
    )


class ScheduledWorkflowIntegrationTests(unittest.TestCase):
    def test_manual_map_open_and_incomplete_coach_coverage_block_selection(self):
        config = workflow_config()
        page = SimpleNamespace(url=OFFICIAL_URL)
        booking = SimpleNamespace(inspected=True)
        match = SimpleNamespace(
            status=TrainMatchStatus.MATCHED,
            message="Exact train and class match found.",
        )
        inspections = (
            map_inspection(
                SeatMapInspectionStatus.NOT_VISIBLE,
                coverage_complete=False,
            ),
            map_inspection(
                SeatMapInspectionStatus.INSPECTED,
                coverage_complete=False,
            ),
        )
        output = io.StringIO()

        with (
            patch("main.load_booking_config", return_value=config),
            patch("main.connected_edge_page", return_value=nullcontext(page)),
            patch("main.is_official_railway_page", return_value=True),
            patch(
                "main.inspect_page_login",
                return_value=SimpleNamespace(status=LoginStatus.LOGGED_IN),
            ),
            patch("main.wait_until_opening") as wait_until_opening,
            patch("main.perform_visible_search") as perform_search,
            patch("main.inspect_booking_page", return_value=booking),
            patch("main.match_exact_train", return_value=match),
            patch(
                "main.inspect_seat_map_page",
                side_effect=inspections,
            ) as inspect_seat_map,
            patch("main.select_recommended_seats") as select_seats,
            patch("builtins.input", side_effect=["y", ""]),
            redirect_stdout(output),
        ):
            result = main._run_scheduled_workflow("booking.json", confirm=True)

        self.assertEqual(result, 1)
        wait_until_opening.assert_called_once()
        perform_search.assert_called_once_with(page, config)
        self.assertEqual(inspect_seat_map.call_count, 2)
        select_seats.assert_not_called()
        self.assertIn("Open it manually in Edge", output.getvalue())
        self.assertIn("SELECTION_STOPPED", output.getvalue())

    def test_exact_context_recommendation_is_selected_and_handed_off(self):
        config = workflow_config()
        page = SimpleNamespace(url=OFFICIAL_URL)
        booking = SimpleNamespace(inspected=True)
        match = SimpleNamespace(
            status=TrainMatchStatus.MATCHED,
            message="Exact train and class match found.",
        )
        recommended = recommendation()
        inspection = map_inspection(
            SeatMapInspectionStatus.INSPECTED,
            coverage_complete=True,
            recommendation=recommended,
        )
        selected = SeatSelectionResult(
            status=SelectionStatus.SUCCESS,
            selected=recommended.seats,
            message="Four seats selected.",
        )
        output = io.StringIO()

        with (
            patch("main.load_booking_config", return_value=config),
            patch("main.connected_edge_page", return_value=nullcontext(page)),
            patch("main.is_official_railway_page", return_value=True),
            patch(
                "main.inspect_page_login",
                return_value=SimpleNamespace(status=LoginStatus.LOGGED_IN),
            ),
            patch("main.wait_until_opening") as wait_until_opening,
            patch("main.perform_visible_search") as perform_search,
            patch("main.inspect_booking_page", return_value=booking),
            patch("main.match_exact_train", return_value=match),
            patch("main.inspect_seat_map_page", return_value=inspection) as inspect_map,
            patch(
                "main.select_recommended_seats",
                return_value=selected,
            ) as select_seats,
            patch("builtins.input", return_value="y"),
            redirect_stdout(output),
        ):
            result = main._run_scheduled_workflow("booking.json", confirm=True)

        self.assertEqual(result, 0)
        wait_until_opening.assert_called_once()
        perform_search.assert_called_once_with(page, config)
        inspect_map.assert_called_once_with(
            page,
            requested_train=config.train_name,
            requested_class=config.travel_class,
            journey_date="30-Jan-2027",
        )
        select_seats.assert_called_once_with(page, recommended.seats)
        self.assertIn("GA-1", output.getvalue())
        self.assertNotIn("GA-GA-1", output.getvalue())
        self.assertIn("Complete OTP, payment, and final confirmation manually.", output.getvalue())

    def test_recommendation_context_mismatch_blocks_selection(self):
        config = workflow_config()
        mismatches = (
            ("train", {"train": "DIFFERENT TRAIN"}),
            ("date", {"journey_date": "31-Jan-2027"}),
            ("class", {"travel_class": "ECONOMY"}),
        )
        for name, changed_context in mismatches:
            with self.subTest(context=name):
                page = SimpleNamespace(url=OFFICIAL_URL)
                booking = SimpleNamespace(inspected=True)
                match = SimpleNamespace(
                    status=TrainMatchStatus.MATCHED,
                    message="Exact train and class match found.",
                )
                inspection = map_inspection(
                    SeatMapInspectionStatus.INSPECTED,
                    coverage_complete=True,
                    recommendation=recommendation(**changed_context),
                )
                output = io.StringIO()

                with (
                    patch("main.load_booking_config", return_value=config),
                    patch(
                        "main.connected_edge_page",
                        return_value=nullcontext(page),
                    ),
                    patch("main.is_official_railway_page", return_value=True),
                    patch(
                        "main.inspect_page_login",
                        return_value=SimpleNamespace(
                            status=LoginStatus.LOGGED_IN
                        ),
                    ),
                    patch("main.wait_until_opening"),
                    patch("main.perform_visible_search"),
                    patch("main.inspect_booking_page", return_value=booking),
                    patch("main.match_exact_train", return_value=match),
                    patch(
                        "main.inspect_seat_map_page",
                        return_value=inspection,
                    ),
                    patch("main.select_recommended_seats") as select_seats,
                    patch("builtins.input", return_value="y"),
                    redirect_stdout(output),
                ):
                    result = main._run_scheduled_workflow(
                        "booking.json",
                        confirm=True,
                    )

                self.assertEqual(result, 1)
                select_seats.assert_not_called()
                self.assertIn(
                    "RECOMMENDATION_CONTEXT_CHANGED",
                    output.getvalue(),
                )


if __name__ == "__main__":
    unittest.main()
