import re
import unittest

from playwright.sync_api import (
    Error as PlaywrightError,
    TimeoutError as PlaywrightTimeoutError,
)

from seat_selector import (
    SelectionStatus,
    _SEAT_RELEASE_DIALOG_TEXT,
    select_recommended_seats,
)
from seat_selection import RecommendedSeat, SeatStatus


def candidate(coach, number):
    return RecommendedSeat(coach, f"{coach}-{number}")


class FakeSelectOptions:
    def __init__(self, page):
        self.page = page

    def all_text_contents(self):
        return [f"{coach} - 20 Seat(s)" for coach in self.page.coaches]


class FakeCoachControl:
    def __init__(self, page):
        self.page = page
        self.first = self

    def evaluate(self, script):
        if "tagName" in script:
            return "SELECT"
        return "Select Coach"

    def is_visible(self):
        return True

    def locator(self, selector):
        return FakeSelectOptions(self.page)

    def select_option(self, *, label=None):
        match = re.match(r"\s*([A-Z][A-Z0-9_-]*)", label or "", re.I)
        if not match or match.group(1).upper() not in self.page.coaches:
            raise ValueError("unknown coach option")
        self.page.current_coach = match.group(1).upper()


class FakeControls:
    def __init__(self, page):
        self.page = page

    def count(self):
        return 1

    def nth(self, index):
        return FakeCoachControl(self.page)


class FakeButton:
    def __init__(self, page, seat_id):
        self.page = page
        self.seat_id = seat_id

    def is_visible(self):
        return self.seat_id not in self.page.hidden

    def is_disabled(self):
        return self.page.state_for(self.seat_id)["enabled"] is False

    def click(self):
        self.page.click(self.seat_id)


class FakeButtonLocator:
    def __init__(self, page, seat_id):
        self.page = page
        self.seat_id = seat_id
        self.first = FakeButton(page, seat_id)

    def count(self):
        coach = self.seat_id.split("-", 1)[0]
        return int(
            coach == self.page.current_coach
            and self.seat_id not in self.page.hidden
        )


class FakeOkayButton:
    def __init__(self, dialog):
        self.dialog = dialog
        self.first = self

    def count(self):
        return int(self.dialog.text_is_exact_release and self.dialog.visible)

    def is_visible(self):
        return self.dialog.visible

    def click(self):
        self.dialog.okay_clicks += 1
        self.dialog.visible = False
        self.dialog.page.release_okay_clicks += 1
        self.dialog.page.release_dialog_repeats -= 1
        if self.dialog.page.release_dialog_repeats > 0:
            self.dialog.page.release_dialog = FakeReleaseDialog(
                self.dialog.page,
                self.dialog.page.release_dialog_text,
            )


class FakeReleaseDialog:
    def __init__(self, page, text):
        self.page = page
        self.text = text
        self.visible = True
        self.okay_clicks = 0
        self.text_is_exact_release = _SEAT_RELEASE_DIALOG_TEXT in text
        self.first = self

    def count(self):
        return int(self.visible)

    def nth(self, index):
        if index != 0 or not self.visible:
            raise IndexError(index)
        return self

    def is_visible(self):
        return self.visible

    def inner_text(self):
        return self.text

    def get_by_role(self, role, *, name, exact):
        if role != "button" or name != "OKAY" or exact is not True:
            raise AssertionError((role, name, exact))
        return FakeOkayButton(self)

    def wait_for(self, *, state, timeout):
        if state != "hidden" or timeout != 5_000 or self.visible:
            raise AssertionError((state, timeout, self.visible))


class FakeDialogCollection:
    def __init__(self, page):
        self.page = page

    def count(self):
        return int(self.page.release_dialog is not None and
                   self.page.release_dialog.visible)

    def nth(self, index):
        if index != 0 or self.count() == 0:
            raise IndexError(index)
        return self.page.release_dialog


class FakePage:
    def __init__(
        self,
        coaches=("GA", "GHA"),
        *,
        disable_selected=True,
        fail_click_at=None,
        fail_after_toggle=False,
        hide_after_failed_click=None,
    ):
        self.coaches = tuple(coach.upper() for coach in coaches)
        self.current_coach = self.coaches[0]
        self.selected = set()
        self.disable_selected = disable_selected
        self.fail_click_at = fail_click_at
        self.fail_after_toggle = fail_after_toggle
        self.hide_after_failed_click = hide_after_failed_click
        self.click_count = 0
        self.clicks = []
        self.hidden = set()
        self.duplicate_ids = set()
        self.state_overrides = {}
        self.state_reads = {}
        self.changes_on_read = {}
        self.changes_on_click = {}
        self.no_effect_clicks = set()
        self.fresh_frame_waits = 0
        self.fail_fresh_frame_wait = False
        self.release_dialog = None
        self.release_dialog_text = None
        self.release_dialog_repeats = 1
        self.release_okay_clicks = 0
        self.load_state_waits = 0
        self.stabilization_waits = []

    def locator(self, selector):
        if selector in (
            '[role="dialog"]:visible, [aria-modal="true"]:visible',
            '.modal:visible, .swal2-popup:visible',
        ):
            return FakeDialogCollection(self)
        return FakeControls(self)

    def wait_for_load_state(self, state, *, timeout):
        if state != "domcontentloaded" or timeout != 10_000:
            raise AssertionError((state, timeout))
        self.load_state_waits += 1

    def wait_for_timeout(self, timeout):
        self.stabilization_waits.append(timeout)

    def wait_for_function(self, script, *, arg, timeout):
        if "requestAnimationFrame" in script:
            self.fresh_frame_waits += 1
            if self.fail_fresh_frame_wait:
                raise PlaywrightError("fresh render frame was not observed")
        return None

    def evaluate(self, script, seat_ids):
        results = []
        for seat_id in seat_ids:
            coach = seat_id.split("-", 1)[0]
            if coach != self.current_coach or seat_id in self.hidden:
                continue
            read_key = (seat_id, self.state_reads.get(seat_id, 0) + 1)
            self.state_reads[seat_id] = read_key[1]
            if read_key in self.changes_on_read:
                self.state_overrides[seat_id] = self.changes_on_read[read_key]
            observation = {"seatId": seat_id, **self.state_for(seat_id)}
            results.append(observation)
            if seat_id in self.duplicate_ids:
                results.append(observation.copy())
        return results

    def state_for(self, seat_id):
        if seat_id in self.state_overrides:
            return self.state_overrides[seat_id]
        selected = seat_id in self.selected
        return {
            "enabled": not selected or not self.disable_selected,
            "explicitStatus": "Selected" if selected else "Available",
            "conflict": False,
        }

    def click(self, seat_id):
        self.click_count += 1
        self.clicks.append(seat_id)
        change = self.changes_on_click.get(self.click_count)
        if change is not None:
            self.state_overrides[seat_id] = change
            raise PlaywrightError("seat changed concurrently")
        if self.click_count == self.fail_click_at and not self.fail_after_toggle:
            if self.hide_after_failed_click is not None:
                self.hidden.add(self.hide_after_failed_click)
            raise PlaywrightError("click failed")
        if self.click_count not in self.no_effect_clicks:
            if seat_id in self.selected:
                self.selected.remove(seat_id)
            else:
                self.selected.add(seat_id)
            self.state_overrides.pop(seat_id, None)
        if self.release_dialog_text is not None and self.release_dialog is None:
            self.release_dialog = FakeReleaseDialog(
                self,
                self.release_dialog_text,
            )
        if self.click_count == self.fail_click_at and self.fail_after_toggle:
            raise PlaywrightError("click timed out after dispatch")

    def get_by_role(self, role, *, name, exact):
        return FakeButtonLocator(self, name)


class SeatSelectorTests(unittest.TestCase):
    def test_exact_seat_release_dialog_clicks_only_okay_and_waits(self):
        page = FakePage()
        page.release_dialog_text = (
            "Selected seat(s) would be released. Are you sure you want to "
            "proceed?\nOKAY\nCANCEL"
        )

        result = select_recommended_seats(page, (candidate("GA", 10),))

        self.assertIs(result.status, SelectionStatus.SUCCESS)
        self.assertEqual(page.release_dialog.okay_clicks, 1)
        self.assertEqual(page.load_state_waits, 1)
        self.assertEqual(page.stabilization_waits, [250])

    def test_handles_three_consecutive_exact_release_dialogs(self):
        page = FakePage()
        page.release_dialog_text = (
            "Selected seat(s) would be released. Are you sure you want to "
            "proceed?\nOKAY\nCANCEL"
        )
        page.release_dialog_repeats = 3

        result = select_recommended_seats(page, (candidate("GA", 10),))

        self.assertIs(result.status, SelectionStatus.SUCCESS)
        self.assertEqual(page.release_okay_clicks, 3)
        self.assertEqual(page.load_state_waits, 3)
        self.assertEqual(page.stabilization_waits, [250, 250, 250])

    def test_more_than_three_release_dialogs_stops_safely(self):
        page = FakePage()
        page.release_dialog_text = (
            "Selected seat(s) would be released. Are you sure you want to "
            "proceed?\nOKAY\nCANCEL"
        )
        page.release_dialog_repeats = 4

        result = select_recommended_seats(page, (candidate("GA", 10),))

        self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
        self.assertEqual(page.release_okay_clicks, 3)
        self.assertIn("more than three times", result.message)

    def test_unrelated_confirmation_dialog_is_never_accepted(self):
        page = FakePage()
        page.release_dialog_text = "Are you sure you want to continue?\nOKAY\nCANCEL"

        result = select_recommended_seats(page, (candidate("GA", 10),))

        self.assertIs(result.status, SelectionStatus.SUCCESS)
        self.assertEqual(page.release_dialog.okay_clicks, 0)
        self.assertEqual(page.load_state_waits, 0)
        self.assertEqual(page.stabilization_waits, [])

    def test_selects_exactly_the_supplied_candidate_count_from_one_to_four(self):
        for passenger_count in range(1, 5):
            with self.subTest(passenger_count=passenger_count):
                page = FakePage()
                candidates = tuple(
                    candidate("GA", number)
                    for number in range(10, 10 + passenger_count)
                )

                result = select_recommended_seats(page, candidates)

                self.assertIs(result.status, SelectionStatus.SUCCESS)
                self.assertEqual(len(result.selected), passenger_count)
                self.assertEqual(
                    set(page.selected),
                    {seat.seat_id for seat in candidates},
                )
                self.assertEqual(page.click_count, passenger_count)

    def test_successful_four_seat_selection(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage()

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.SUCCESS)
        self.assertEqual(len(result.selected), 4)
        self.assertEqual(page.selected, {seat.seat_id for seat in candidates})
        self.assertEqual(page.click_count, 4)
        self.assertEqual(len(page.clicks), len(set(page.clicks)))

    def test_delayed_css_selection_confirmation_does_not_repeat_click(self):
        class DelayedPage(FakePage):
            def __init__(self):
                super().__init__()
                self.confirmation_polls = {}

            def click(self, seat_id):
                self.click_count += 1
                self.clicks.append(seat_id)

            def wait_for_function(self, script, *, arg, timeout):
                if "expectedSeatId" not in script:
                    return super().wait_for_function(
                        script,
                        arg=arg,
                        timeout=timeout,
                    )
                polls = 3 if arg == "GA-10" else 1
                self.confirmation_polls[arg] = polls
                self.selected.add(arg)

            def state_for(self, seat_id):
                if seat_id in self.selected:
                    return {
                        "enabled": True,
                        "explicitStatus": None,
                        "classNames": [
                            "btn-seat",
                            "seat-selected",
                            "seat-available",
                        ],
                        "conflict": False,
                    }
                return super().state_for(seat_id)

        page = DelayedPage()
        candidates = tuple(candidate("GA", index) for index in range(10, 14))

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.SUCCESS)
        self.assertEqual(page.confirmation_polls["GA-10"], 3)
        self.assertEqual(page.clicks.count("GA-10"), 1)
        self.assertEqual(page.click_count, 4)

    def test_unknown_post_click_state_stops_without_retrying_same_seat(self):
        class UnknownAfterClickPage(FakePage):
            def click(self, seat_id):
                self.click_count += 1
                self.clicks.append(seat_id)
                self.state_overrides[seat_id] = {
                    "enabled": True,
                    "explicitStatus": None,
                    "classNames": ["btn-seat"],
                    "conflict": False,
                }

            def wait_for_function(self, script, *, arg, timeout):
                if "expectedSeatId" in script:
                    raise PlaywrightTimeoutError("selected state not rendered")
                return super().wait_for_function(
                    script,
                    arg=arg,
                    timeout=timeout,
                )

        page = UnknownAfterClickPage()
        candidates = tuple(candidate("GA", index) for index in range(10, 14))

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
        self.assertEqual(page.click_count, 1)
        self.assertEqual(page.clicks, ["GA-10"])
        self.assertIn("observed UNKNOWN", result.message)

    def test_cross_coach_selection_changes_visible_coach_safely(self):
        candidates = (
            candidate("GA", 10),
            candidate("GA", 11),
            candidate("GHA", 12),
            candidate("GHA", 13),
        )
        page = FakePage()

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.SUCCESS)
        self.assertEqual(len(page.selected), 4)
        self.assertEqual(page.current_coach, "GHA")

    def test_seat_changed_before_click_is_withheld(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage()
        page.selected.add("GA-10")

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.SEAT_CHANGED)
        self.assertEqual(page.selected, {"GA-10"})

    def test_only_visible_enabled_explicitly_available_seats_are_clicked(self):
        unavailable_states = (
            {"enabled": True, "explicitStatus": "Unknown", "conflict": False},
            {"enabled": True, "explicitStatus": None, "conflict": False},
            {"enabled": True, "explicitStatus": "Unavailable", "conflict": False},
            {"enabled": False, "explicitStatus": "Available", "conflict": False},
            {"enabled": True, "explicitStatus": "Available", "conflict": True},
        )
        for state in unavailable_states:
            with self.subTest(state=state):
                page = FakePage()
                page.state_overrides["GA-10"] = state

                result = select_recommended_seats(
                    page,
                    tuple(candidate("GA", index) for index in range(10, 14)),
                )

                self.assertIs(result.status, SelectionStatus.SEAT_CHANGED)
                self.assertEqual(page.click_count, 0)

        page = FakePage()
        page.hidden.add("GA-10")
        result = select_recommended_seats(
            page,
            tuple(candidate("GA", index) for index in range(10, 14)),
        )
        self.assertIs(result.status, SelectionStatus.SEAT_CHANGED)
        self.assertEqual(page.click_count, 0)

    def test_railway_seat_available_css_class_is_accepted(self):
        page = FakePage()
        page.state_overrides["GA-10"] = {
            "enabled": True,
            "explicitStatus": None,
            "classNames": ["btn-seat", "seat-available"],
            "conflict": False,
        }

        result = select_recommended_seats(
            page,
            tuple(candidate("GA", index) for index in range(10, 14)),
        )

        self.assertIs(result.status, SelectionStatus.SUCCESS)
        self.assertEqual(page.click_count, 4)

    def test_conflicting_css_status_classes_stop_before_any_click(self):
        page = FakePage()
        page.state_overrides["GA-10"] = {
            "enabled": True,
            "explicitStatus": None,
            "classNames": ["btn-seat", "seat-available", "seat-booked"],
            "conflict": False,
        }

        result = select_recommended_seats(
            page,
            tuple(candidate("GA", index) for index in range(10, 14)),
        )

        self.assertIs(result.status, SelectionStatus.SEAT_CHANGED)
        self.assertEqual(page.click_count, 0)

    def test_non_available_railway_css_classes_are_never_selected(self):
        for class_name in (
            "seat-unavailable",
            "seat-selected",
            "seat-progress",
            "seat-booked",
        ):
            with self.subTest(class_name=class_name):
                page = FakePage()
                page.state_overrides["GA-10"] = {
                    "enabled": False,
                    "explicitStatus": None,
                    "classNames": ["btn-seat", class_name],
                    "conflict": False,
                }

                result = select_recommended_seats(
                    page,
                    tuple(candidate("GA", index) for index in range(10, 14)),
                )

                self.assertIs(result.status, SelectionStatus.SEAT_CHANGED)
                self.assertEqual(page.click_count, 0)

    def test_enabled_button_without_explicit_available_state_is_not_clicked(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage()
        page.state_overrides["GA-10"] = {
            "enabled": True,
            "explicitStatus": None,
            "conflict": False,
        }

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.SEAT_CHANGED)
        self.assertEqual(page.click_count, 0)
        self.assertEqual(page.selected, set())

    def test_concurrent_state_change_after_preflight_stops_before_click(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage()
        page.changes_on_read[("GA-10", 2)] = {
            "enabled": False,
            "explicitStatus": "In Progress",
            "conflict": False,
        }

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.SEAT_CHANGED)
        self.assertEqual(page.click_count, 0)
        self.assertEqual(page.selected, set())

    def test_duplicate_visible_seat_ids_are_rejected(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage()
        page.duplicate_ids.add("GA-10")

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.SEAT_CHANGED)
        self.assertEqual(page.click_count, 0)

    def test_click_must_be_confirmed_as_selected(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage()
        page.no_effect_clicks.add(1)

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.VERIFICATION_FAILED)
        self.assertEqual(page.click_count, 1)
        self.assertEqual(page.selected, set())

    def test_click_failure_rolls_back_only_confirmed_bot_seat(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage(disable_selected=False, fail_click_at=2)
        page.selected.add("GA-99")

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.CLICK_FAILED)
        self.assertEqual(result.selected, ())
        self.assertEqual(page.selected, {"GA-99"})
        self.assertEqual(page.click_count, 3)
        self.assertIn(
            "Confirmed CLEARED after rollback: GA-10, GA-11",
            result.message,
        )
        self.assertEqual(result.still_selected, ())
        self.assertEqual(result.cleared, candidates[:2])
        self.assertEqual(result.unknown, ())

    def test_disabled_owned_seat_is_not_clicked_during_rollback(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage(fail_click_at=2)
        page.selected.add("GA-99")

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
        self.assertEqual(result.selected, (candidates[0],))
        self.assertEqual(result.still_selected, (candidates[0],))
        self.assertEqual(result.cleared, (candidates[1],))
        self.assertEqual(result.unknown, ())
        self.assertEqual(page.selected, {"GA-10", "GA-99"})
        self.assertEqual(page.click_count, 2)
        self.assertIn("stop and inspect", result.message.casefold())

    def test_seats_not_visible_after_rollback_are_reported_unknown(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage(
            fail_click_at=2,
            hide_after_failed_click="GA-10",
        )

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
        self.assertEqual(result.still_selected, ())
        self.assertEqual(result.cleared, (candidates[1],))
        self.assertEqual(result.unknown, (candidates[0],))
        self.assertEqual(result.selected, ())
        self.assertIn("UNKNOWN after rollback: GA-10", result.message)

    def test_stale_post_rollback_observations_are_unknown(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage(disable_selected=False, fail_click_at=2)
        page.changes_on_read[("GA-10", 7)] = {
            "enabled": True,
            "explicitStatus": "Selected",
            "conflict": False,
        }

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
        self.assertEqual(result.unknown, (candidates[0],))
        observation = result.observations[0]
        self.assertEqual(
            observation.observed_states,
            (SeatStatus.AVAILABLE, SeatStatus.SELECTED),
        )
        self.assertFalse(observation.stable)
        self.assertIn(
            "UNKNOWN after rollback: GA-10 [AVAILABLE -> SELECTED]",
            result.message,
        )

    def test_unconfirmed_fresh_dom_observation_is_unknown(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage(disable_selected=False, fail_click_at=2)
        page.fail_fresh_frame_wait = True

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
        self.assertEqual(result.unknown, (candidates[0], candidates[1]))
        self.assertGreater(page.fresh_frame_waits, 0)
        self.assertTrue(
            all(
                observation.observed_states == (SeatStatus.UNKNOWN,)
                and not observation.stable
                for observation in result.observations
            )
        )
        self.assertIn("UNKNOWN after rollback: GA-10 [UNKNOWN]", result.message)

    def test_explicit_booked_in_progress_and_unavailable_states_are_preserved(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        explicit_states = (
            ("Booked", False, SeatStatus.BOOKED),
            ("In Progress", True, SeatStatus.IN_PROGRESS),
            ("Unavailable", False, SeatStatus.UNAVAILABLE),
            ("Unknown", False, SeatStatus.UNKNOWN),
        )
        for label, enabled, expected_state in explicit_states:
            with self.subTest(state=label):
                page = FakePage(disable_selected=False, fail_click_at=2)
                page.changes_on_read[("GA-10", 6)] = {
                    "enabled": enabled,
                    "explicitStatus": label,
                    "conflict": False,
                }

                result = select_recommended_seats(page, candidates)

                self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
                self.assertEqual(result.unknown, (candidates[0],))
                self.assertEqual(
                    result.observations[0].observed_states,
                    (expected_state, expected_state),
                )
                self.assertTrue(result.observations[0].stable)
                if expected_state in {
                    SeatStatus.BOOKED,
                    SeatStatus.IN_PROGRESS,
                    SeatStatus.UNAVAILABLE,
                    SeatStatus.UNKNOWN,
                }:
                    self.assertIn(
                        "UNKNOWN after rollback: GA-10 "
                        f"[{expected_state.name} -> {expected_state.name}]",
                        result.message,
                    )
                    self.assertNotIn(
                        "Confirmed CLEARED after rollback: GA-10",
                        result.message,
                    )

    def test_click_timeout_after_dispatch_is_not_assumed_owned_or_rolled_back(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage(
            disable_selected=False,
            fail_click_at=1,
            fail_after_toggle=True,
        )

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
        self.assertEqual(result.selected, (candidates[0],))
        self.assertEqual(result.still_selected, (candidates[0],))
        self.assertEqual(result.cleared, ())
        self.assertEqual(result.unknown, ())
        self.assertEqual(page.selected, {"GA-10"})
        self.assertEqual(page.click_count, 1)
        self.assertIn("Confirmed STILL_SELECTED after rollback: GA-10", result.message)

    def test_duplicate_candidates_are_rejected(self):
        candidates = (candidate("GA", 10),) * 4
        page = FakePage()

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.CONTEXT_INVALID)
        self.assertEqual(page.selected, set())

    def test_seat_id_must_match_candidate_coach(self):
        result = select_recommended_seats(
            FakePage(),
            (
                RecommendedSeat("GHA", "GA-10"),
                candidate("GA", 11),
                candidate("GA", 12),
                candidate("GA", 13),
            ),
        )

        self.assertIs(result.status, SelectionStatus.CONTEXT_INVALID)


if __name__ == "__main__":
    unittest.main()
