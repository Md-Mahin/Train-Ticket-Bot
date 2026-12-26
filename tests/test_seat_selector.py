import re
import unittest

from playwright.sync_api import Error as PlaywrightError

from seat_selector import SelectionStatus, select_recommended_seats
from seat_selection import RecommendedSeat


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


class FakePage:
    def __init__(
        self,
        coaches=("GA", "GHA"),
        *,
        disable_selected=True,
        fail_click_at=None,
        fail_after_toggle=False,
    ):
        self.coaches = tuple(coach.upper() for coach in coaches)
        self.current_coach = self.coaches[0]
        self.selected = set()
        self.disable_selected = disable_selected
        self.fail_click_at = fail_click_at
        self.fail_after_toggle = fail_after_toggle
        self.click_count = 0
        self.hidden = set()
        self.duplicate_ids = set()
        self.state_overrides = {}
        self.state_reads = {}
        self.changes_on_read = {}
        self.changes_on_click = {}
        self.no_effect_clicks = set()

    def locator(self, selector):
        return FakeControls(self)

    def wait_for_function(self, script, *, arg, timeout):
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
        change = self.changes_on_click.get(self.click_count)
        if change is not None:
            self.state_overrides[seat_id] = change
            raise PlaywrightError("seat changed concurrently")
        if self.click_count == self.fail_click_at and not self.fail_after_toggle:
            raise PlaywrightError("click failed")
        if self.click_count not in self.no_effect_clicks:
            if seat_id in self.selected:
                self.selected.remove(seat_id)
            else:
                self.selected.add(seat_id)
            self.state_overrides.pop(seat_id, None)
        if self.click_count == self.fail_click_at and self.fail_after_toggle:
            raise PlaywrightError("click timed out after dispatch")

    def get_by_role(self, role, *, name, exact):
        return FakeButtonLocator(self, name)


class SeatSelectorTests(unittest.TestCase):
    def test_successful_four_seat_selection(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage()

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.SUCCESS)
        self.assertEqual(len(result.selected), 4)
        self.assertEqual(page.selected, {seat.seat_id for seat in candidates})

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
        self.assertIn("verified AVAILABLE after rollback", result.message)

    def test_disabled_owned_seat_is_not_clicked_during_rollback(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage(fail_click_at=2)
        page.selected.add("GA-99")

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
        self.assertEqual(result.selected, (candidates[0],))
        self.assertEqual(page.selected, {"GA-10", "GA-99"})
        self.assertEqual(page.click_count, 2)
        self.assertIn("stop and inspect", result.message.casefold())

    def test_click_timeout_after_dispatch_is_not_assumed_owned_or_rolled_back(self):
        candidates = tuple(candidate("GA", index) for index in range(10, 14))
        page = FakePage(
            disable_selected=False,
            fail_click_at=1,
            fail_after_toggle=True,
        )

        result = select_recommended_seats(page, candidates)

        self.assertIs(result.status, SelectionStatus.PARTIAL_SELECTION)
        self.assertEqual(result.selected, ())
        self.assertEqual(page.selected, {"GA-10"})
        self.assertEqual(page.click_count, 1)
        self.assertIn("ownership could not be confirmed", result.message)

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
