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
    SeatStatus,
)
from seat_selector import (
    RollbackSeatObservation,
    SeatSelectionResult,
    SelectionStatus,
)
from train_search import TrainMatchStatus


OFFICIAL_URL = "https://eticket.railway.gov.bd/booking/train/search"


def workflow_config(passenger_count=4):
    return validate_booking_config({
        "from": "Dhaka",
        "to": "Cox's Bazar",
        "journey_date": "30-Jan-2027",
        "booking_open_date": "20-Jan-2027",
        "booking_open_time": "08:00:00",
        "timezone": "Asia/Dhaka",
        "train_name": "COX'S BAZAR EXPRESS",
        "travel_class": "AC_S",
        "passenger_count": passenger_count,
    })


def map_inspection(
    status,
    *,
    coverage_complete,
    recommendation=None,
    train_name="COX'S BAZAR EXPRESS",
):
    return SimpleNamespace(
        status=status,
        complete=True,
        consistency_verified=True,
        coach_coverage_complete=coverage_complete,
        coach_coverage=(
            SimpleNamespace(
                coach="GA",
                reason="mock coverage",
                state=(
                    CoachInspectionState.FULLY_INSPECTED
                    if coverage_complete
                    else CoachInspectionState.UNINSPECTED
                )
            ),
        ),
        train_name=train_name,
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
    status=RecommendationStatus.ADJACENT_SEATS,
    seats=None,
):
    if seats is None:
        seats = tuple(
            RecommendedSeat("GA", f"GA-{number}")
            for number in range(1, 5)
        )
    return SeatRecommendation(
        status=status,
        train=train,
        journey_date=journey_date,
        travel_class=travel_class,
        seats=seats,
        available_count=4,
        explanation="Four adjacent seats are available.",
    )


class ScheduledWorkflowIntegrationTests(unittest.TestCase):
    def setUp(self):
        wait_for_results = patch(
            "main.wait_for_visible_train_results",
            return_value=True,
        )
        wait_for_results.start()
        self.addCleanup(wait_for_results.stop)
        wait_for_book_now = patch(
            "main.wait_for_exact_class_book_now",
            return_value=True,
        )
        self.wait_for_book_now = wait_for_book_now.start()
        self.addCleanup(wait_for_book_now.stop)

    def test_cli_run_preserves_explicit_config_override(self):
        custom_config_path = "C:/UserData/booking-settings.json"
        with patch("main._run_scheduled_workflow", return_value=0) as run:
            result = main.main([
                "--run",
                "--config",
                custom_config_path,
            ])

        self.assertEqual(result, 0)
        run.assert_called_once_with(custom_config_path, confirm=True)

    def test_runtime_workflow_requires_existing_browser(self):
        config = workflow_config(passenger_count=1)
        page = SimpleNamespace(url="https://example.com/")
        output = io.StringIO()

        with (
            patch("main.connected_edge_page", return_value=nullcontext(page)) as connect,
            patch("main.is_official_railway_page", return_value=False),
            redirect_stdout(output),
        ):
            result = main._run_scheduled_workflow(
                "unused.json",
                confirm=False,
                runtime_config=config,
            )

        self.assertEqual(result, 1)
        connect.assert_called_once_with(launch_if_missing=False)
        self.assertIn("WRONG_WEBSITE", output.getvalue())

    def test_unknown_login_status_stops_before_search(self):
        config = workflow_config()
        page = SimpleNamespace(url=OFFICIAL_URL)
        for login_states, wait_expected in (
            ([LoginStatus.UNKNOWN], False),
            ([LoginStatus.LOGGED_IN, LoginStatus.UNKNOWN], True),
        ):
            with self.subTest(login_states=login_states):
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
                        side_effect=[
                            SimpleNamespace(status=status)
                            for status in login_states
                        ],
                    ),
                    patch("main.wait_until_opening") as wait_until_opening,
                    patch("main.perform_visible_search") as perform_search,
                    patch("builtins.input", return_value="y"),
                    redirect_stdout(output),
                ):
                    result = main._run_scheduled_workflow(
                        "booking.json",
                        confirm=True,
                    )

                self.assertEqual(result, 1)
                self.assertEqual(wait_until_opening.called, wait_expected)
                perform_search.assert_not_called()
                self.assertIn("LOGIN_NOT_VERIFIED", output.getvalue())

    def test_exact_seat_panel_opens_then_incomplete_coverage_blocks_selection(self):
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
            patch("main.open_exact_train_class_seat_map") as open_seat_panel,
            patch("main.select_recommended_seats") as select_seats,
            patch("builtins.input", return_value="y"),
            redirect_stdout(output),
        ):
            result = main._run_scheduled_workflow("booking.json", confirm=True)

        self.assertEqual(result, 1)
        wait_until_opening.assert_called_once()
        perform_search.assert_called_once_with(page, config)
        self.assertEqual(inspect_seat_map.call_count, 2)
        self.assertEqual(
            inspect_seat_map.call_args_list[1].kwargs["booking"],
            booking,
        )
        self.assertTrue(
            inspect_seat_map.call_args_list[1].kwargs["book_now_clicked"]
        )
        open_seat_panel.assert_called_once_with(page, booking, config)
        select_seats.assert_not_called()
        self.assertIn("Opening the exact configured train/class seat panel", output.getvalue())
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
        statuses = []

        def report_wait(config, *, update):
            update(600)

        with (
            patch("main.load_booking_config", return_value=config),
            patch("main.connected_edge_page", return_value=nullcontext(page)),
            patch("main.is_official_railway_page", return_value=True),
            patch(
                "main.inspect_page_login",
                return_value=SimpleNamespace(status=LoginStatus.LOGGED_IN),
            ),
            patch(
                "main.wait_until_opening",
                side_effect=report_wait,
            ) as wait_until_opening,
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
            result = main._run_scheduled_workflow(
                "booking.json",
                confirm=True,
                status_callback=statuses.append,
            )

        self.assertEqual(result, 0)
        wait_until_opening.assert_called_once()
        perform_search.assert_called_once_with(page, config)
        self.wait_for_book_now.assert_called_once_with(
            page,
            config.train_name,
            config.travel_class,
        )
        inspect_map.assert_called_once_with(
            page,
            requested_train=config.train_name,
            requested_class=config.travel_class,
            journey_date="30-Jan-2027",
            booking=booking,
            passenger_count=4,
        )
        select_seats.assert_called_once_with(page, recommended.seats)
        self.assertIn("GA-1", output.getvalue())
        self.assertTrue(any("23-Jan-2027 at 08:00 AM Asia/Dhaka" in item for item in statuses))
        self.assertTrue(any("00:10:00 remaining" in item for item in statuses))
        self.assertNotIn("GA-GA-1", output.getvalue())
        self.assertIn("Complete OTP, payment, and final confirmation manually.", output.getvalue())

    def test_name_only_config_accepts_numbered_exact_result_context(self):
        config = validate_booking_config({
            "from": "Dhaka",
            "to": "Cox's Bazar",
            "journey_date": "30-Jan-2027",
            "booking_open_date": "20-Jan-2027",
            "booking_open_time": "08:00:00",
            "timezone": "Asia/Dhaka",
            "train_name": "PARJOTAK EXPRESS",
            "travel_class": "AC_S",
            "passenger_count": 4,
        })
        page = SimpleNamespace(url=OFFICIAL_URL)
        booking = SimpleNamespace(inspected=True)
        match = SimpleNamespace(
            status=TrainMatchStatus.MATCHED,
            message="Exact train and class match found.",
        )
        seats = tuple(RecommendedSeat("GA", f"GA-{number}") for number in range(1, 5))
        recommended = recommendation(
            train="PARJOTAK EXPRESS (816)",
            seats=seats,
        )
        inspection = map_inspection(
            SeatMapInspectionStatus.INSPECTED,
            coverage_complete=True,
            recommendation=recommended,
            train_name="PARJOTAK EXPRESS (816)",
        )
        selected = SeatSelectionResult(
            status=SelectionStatus.SUCCESS,
            selected=seats,
            message="Four seats selected.",
        )

        with (
            patch("main.load_booking_config", return_value=config),
            patch("main.connected_edge_page", return_value=nullcontext(page)),
            patch("main.is_official_railway_page", return_value=True),
            patch(
                "main.inspect_page_login",
                return_value=SimpleNamespace(status=LoginStatus.LOGGED_IN),
            ),
            patch("main.wait_until_opening"),
            patch("main.perform_visible_search"),
            patch("main.inspect_booking_page", return_value=booking),
            patch("main.match_exact_train", return_value=match),
            patch("main.inspect_seat_map_page", return_value=inspection),
            patch("main.select_recommended_seats", return_value=selected) as select,
            patch("builtins.input", return_value="y"),
            redirect_stdout(io.StringIO()),
        ):
            result = main._run_scheduled_workflow("booking.json", confirm=True)

        self.assertEqual(result, 0)
        select.assert_called_once_with(page, seats)

    def test_configured_two_passengers_flow_to_recommendation_and_selection(self):
        config = workflow_config(passenger_count=2)
        page = SimpleNamespace(url=OFFICIAL_URL)
        booking = SimpleNamespace(inspected=True)
        match = SimpleNamespace(
            status=TrainMatchStatus.MATCHED,
            message="Exact train and class match found.",
        )
        seats = (
            RecommendedSeat("GA", "GA-1"),
            RecommendedSeat("GA", "GA-3"),
        )
        recommended = recommendation(
            status=RecommendationStatus.SINGLE_COACH,
            seats=seats,
        )
        inspection = map_inspection(
            SeatMapInspectionStatus.INSPECTED,
            coverage_complete=True,
            recommendation=recommended,
        )
        selected = SeatSelectionResult(
            status=SelectionStatus.SUCCESS,
            selected=seats,
            message="Two seats selected.",
        )

        with (
            patch("main.load_booking_config", return_value=config),
            patch("main.connected_edge_page", return_value=nullcontext(page)),
            patch("main.is_official_railway_page", return_value=True),
            patch(
                "main.inspect_page_login",
                return_value=SimpleNamespace(status=LoginStatus.LOGGED_IN),
            ),
            patch("main.wait_until_opening"),
            patch("main.perform_visible_search"),
            patch("main.inspect_booking_page", return_value=booking),
            patch("main.match_exact_train", return_value=match),
            patch("main.inspect_seat_map_page", return_value=inspection) as inspect_map,
            patch("main.select_recommended_seats", return_value=selected) as select,
            patch("builtins.input", return_value="y"),
            redirect_stdout(io.StringIO()),
        ):
            result = main._run_scheduled_workflow("booking.json", confirm=True)

        self.assertEqual(result, 0)
        inspect_map.assert_called_once_with(
            page,
            requested_train=config.train_name,
            requested_class=config.travel_class,
            journey_date="30-Jan-2027",
            booking=booking,
            passenger_count=2,
        )
        select.assert_called_once_with(page, seats)

    def test_non_adjacent_recommendations_are_rejected_before_selection(self):
        invalid_recommendations = (
            (
                "invalid status",
                recommendation(
                    status=RecommendationStatus.INSUFFICIENT_AVAILABILITY
                ),
            ),
            (
                "single coach status with multiple coaches",
                recommendation(
                    status=RecommendationStatus.SINGLE_COACH,
                    seats=(
                        RecommendedSeat("GA", "GA-1"),
                        RecommendedSeat("GA", "GA-2"),
                        RecommendedSeat("GHA", "GHA-3"),
                        RecommendedSeat("GHA", "GHA-4"),
                    ),
                ),
            ),
            (
                "multiple coaches status with one coach",
                recommendation(status=RecommendationStatus.MULTIPLE_COACHES),
            ),
            (
                "different coaches",
                recommendation(seats=(
                    RecommendedSeat("GA", "GA-1"),
                    RecommendedSeat("GA", "GA-2"),
                    RecommendedSeat("GHA", "GHA-3"),
                    RecommendedSeat("GHA", "GHA-4"),
                )),
            ),
            (
                "non-consecutive seats",
                recommendation(seats=(
                    RecommendedSeat("GA", "GA-1"),
                    RecommendedSeat("GA", "GA-2"),
                    RecommendedSeat("GA", "GA-4"),
                    RecommendedSeat("GA", "GA-5"),
                )),
            ),
        )
        for name, recommended in invalid_recommendations:
            with self.subTest(case=name):
                config = workflow_config()
                page = SimpleNamespace(url=OFFICIAL_URL)
                booking = SimpleNamespace(inspected=True)
                match = SimpleNamespace(
                    status=TrainMatchStatus.MATCHED,
                    message="Exact train and class match found.",
                )
                inspection = map_inspection(
                    SeatMapInspectionStatus.INSPECTED,
                    coverage_complete=True,
                    recommendation=recommended,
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
                    patch("main.wait_until_opening"),
                    patch("main.perform_visible_search"),
                    patch("main.inspect_booking_page", return_value=booking),
                    patch("main.match_exact_train", return_value=match),
                    patch("main.inspect_seat_map_page", return_value=inspection),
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
                self.assertIn("SELECTION_STOPPED", output.getvalue())

    def test_partial_selection_reports_seats_remaining_after_rollback(self):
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
        partial_selection = SeatSelectionResult(
            status=SelectionStatus.PARTIAL_SELECTION,
            selected=(RecommendedSeat("GA", "GA-2"),),
            message="Rollback failed.",
            still_selected=(RecommendedSeat("GA", "GA-2"),),
            cleared=(RecommendedSeat("GA", "GA-1"),),
            unknown=(RecommendedSeat("GA", "GA-3"),),
            observations=(
                RollbackSeatObservation(
                    RecommendedSeat("GA", "GA-2"),
                    (SeatStatus.SELECTED, SeatStatus.SELECTED),
                    True,
                ),
                RollbackSeatObservation(
                    RecommendedSeat("GA", "GA-1"),
                    (SeatStatus.AVAILABLE, SeatStatus.AVAILABLE),
                    True,
                ),
                RollbackSeatObservation(
                    RecommendedSeat("GA", "GA-3"),
                    (SeatStatus.BOOKED, SeatStatus.BOOKED),
                    True,
                ),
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
            patch("main.wait_until_opening"),
            patch("main.perform_visible_search"),
            patch("main.inspect_booking_page", return_value=booking),
            patch("main.match_exact_train", return_value=match),
            patch("main.inspect_seat_map_page", return_value=inspection),
            patch(
                "main.select_recommended_seats",
                return_value=partial_selection,
            ),
            patch("builtins.input", return_value="y"),
            redirect_stdout(output),
        ):
            result = main._run_scheduled_workflow("booking.json", confirm=True)

        self.assertEqual(result, 1)
        self.assertIn(
            "Confirmed STILL_SELECTED: GA-2 [SELECTED -> SELECTED]",
            output.getvalue(),
        )
        self.assertIn(
            "Confirmed CLEARED: GA-1 [AVAILABLE -> AVAILABLE]",
            output.getvalue(),
        )
        self.assertIn("UNKNOWN: GA-3 [BOOKED -> BOOKED]", output.getvalue())
        self.assertIn("Do not continue to confirmation or payment", output.getvalue())
        self.assertNotIn("FOUR SEATS SUCCESSFULLY SELECTED", output.getvalue())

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
