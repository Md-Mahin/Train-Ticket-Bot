from dataclasses import dataclass
from enum import Enum
import re

from playwright.sync_api import (
    Error as PlaywrightError,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

from seat_selection import (
    RecommendedSeat,
    SeatStatus,
    classify_seat_button_state,
    merge_seat_status_evidence,
)


class SelectionStatus(Enum):
    SUCCESS = "success"
    SEAT_CHANGED = "seat_changed"
    CLICK_FAILED = "click_failed"
    VERIFICATION_FAILED = "verification_failed"
    PARTIAL_SELECTION = "partial_selection"
    CONTEXT_INVALID = "context_invalid"


@dataclass(frozen=True)
class RollbackSeatObservation:
    seat: RecommendedSeat
    observed_states: tuple[SeatStatus, ...]
    stable: bool


@dataclass(frozen=True)
class SeatSelectionResult:
    """Report selected, cleared, and unverifiable seats after a failure."""

    status: SelectionStatus
    selected: tuple[RecommendedSeat, ...]
    message: str
    still_selected: tuple[RecommendedSeat, ...] = ()
    cleared: tuple[RecommendedSeat, ...] = ()
    unknown: tuple[RecommendedSeat, ...] = ()
    observations: tuple[RollbackSeatObservation, ...] = ()


_SELECTION_CONFIRMATION_TIMEOUT_MS = 3_000
_SEAT_RELEASE_DIALOG_TEXT = (
    "Selected seat(s) would be released. "
    "Are you sure you want to proceed?"
)


_SEAT_STATE_SCRIPT = r"""seatIds => {
  const isVisible = element => {
    const style = getComputedStyle(element);
    return !!element.getClientRects().length &&
      style.visibility !== 'hidden' && style.display !== 'none';
  };
  const cleanText = element =>
    (element.innerText || element.textContent || '')
      .trim().replace(/\s+/g, ' ');
  const wanted = new Set(seatIds.map(value => value.toUpperCase().replace(/\s+/g, '')));
  const result = [];
  for (const element of Array.from(document.querySelectorAll(
    'button, [role="button"]'
  ))) {
    if (!isVisible(element)) continue;
    const text = cleanText(element);
    const label = [
      element.getAttribute('aria-label') || '',
      element.getAttribute('title') || '',
      text,
    ].filter(Boolean).join(' ').trim().replace(/\s+/g, ' ');
    const match = label.match(/([A-Z][A-Z0-9_-]*-\d+)/i);
    const seatId = match ? match[1].toUpperCase() : null;
    if (!seatId || !wanted.has(seatId)) continue;
    const statuses = [];
    if (/\bavailable\b/i.test(label)) statuses.push('Available');
    if (/\bunavailable\b/i.test(label)) statuses.push('Unavailable');
    const selectedLabel = /\bselected\b/i.test(label);
    const ariaPressed = element.getAttribute('aria-pressed');
    const ariaSelected = element.getAttribute('aria-selected');
    const ariaBusy = element.getAttribute('aria-busy');
    const inProgressLabel = /\bin\s+progress\b/i.test(label);
    let conflictingState =
      (selectedLabel && (ariaPressed === 'false' || ariaSelected === 'false')) ||
      (inProgressLabel && ariaBusy === 'false');
    if (selectedLabel || ariaPressed === 'true' || ariaSelected === 'true') {
      statuses.push('Selected');
    }
    if (inProgressLabel || ariaBusy === 'true') {
      statuses.push('In Progress');
    }
    if (/booked/i.test(label)) statuses.push('Booked');
    const uniqueStatuses = [...new Set(statuses)];
    const nativeDisabled = element.tagName === 'BUTTON' ? element.disabled : null;
    const ariaDisabled = element.getAttribute('aria-disabled');
    let enabled = nativeDisabled === null ? null : !nativeDisabled;
    if (ariaDisabled === 'true' || ariaDisabled === 'false') {
      const ariaEnabled = ariaDisabled === 'false';
      if (enabled !== null && enabled !== ariaEnabled) enabled = null;
      else enabled = ariaEnabled;
    }
    result.push({
      seatId,
      enabled,
      classNames: Array.from(element.classList),
      explicitStatus: uniqueStatuses.length === 1
        ? uniqueStatuses[0]
        : null,
      conflict: conflictingState || uniqueStatuses.length > 1,
    });
  }
  return result;
}"""


_WAIT_FOR_SELECTED_SEAT_SCRIPT = r"""expectedSeatId => {
  const isVisible = element => {
    const style = getComputedStyle(element);
    return !!element.getClientRects().length &&
      style.visibility !== 'hidden' && style.display !== 'none';
  };
  const wanted = expectedSeatId.toUpperCase().replace(/\s+/g, '');
  const matches = Array.from(document.querySelectorAll(
    'button, [role="button"]'
  )).filter(element => {
    if (!isVisible(element)) return false;
    const label = [
      element.getAttribute('aria-label') || '',
      element.getAttribute('title') || '',
      element.innerText || element.textContent || '',
    ].join(' ').trim().replace(/\s+/g, ' ');
    const match = label.match(/([A-Z][A-Z0-9_-]*-\d+)/i);
    return match && match[1].toUpperCase() === wanted;
  });
  if (matches.length !== 1) return false;
  const element = matches[0];
  const classes = new Set(Array.from(element.classList).map(name =>
    name.toLowerCase()
  ));
  const label = [
    element.getAttribute('aria-label') || '',
    element.getAttribute('title') || '',
    element.innerText || element.textContent || '',
  ].join(' ').replace(/\s+/g, ' ');
  const selected = classes.has('seat-selected') ||
    classes.has('sleeper-selected') ||
    element.getAttribute('aria-pressed') === 'true' ||
    element.getAttribute('aria-selected') === 'true' ||
    /\bselected\b/i.test(label);
  const ariaContradiction =
    (element.getAttribute('aria-pressed') === 'false' ||
     element.getAttribute('aria-selected') === 'false') && selected;
  const incompatibleClass = [
    'seat-booked', 'sleeper-booked',
    'seat-progress', 'seat-in-progress', 'sleeper-progress',
    'seat-unavailable', 'sleeper-unavailable',
  ].some(name => classes.has(name));
  const incompatibleLabel =
    /\b(booked|unavailable|in\s+progress)\b/i.test(label);
  return selected && !ariaContradiction &&
    !incompatibleClass && !incompatibleLabel;
}"""


def _wait_for_selected_seat(page: Page, seat_id: str) -> bool:
    try:
        page.wait_for_function(
            _WAIT_FOR_SELECTED_SEAT_SCRIPT,
            arg=seat_id,
            timeout=_SELECTION_CONFIRMATION_TIMEOUT_MS,
        )
    except PlaywrightTimeoutError:
        return False
    return True


def _handle_seat_release_confirmation(page: Page) -> bool:
    """Accept only Railway's exact selected-seat release confirmation."""
    expected_text = " ".join(_SEAT_RELEASE_DIALOG_TEXT.split())
    selectors = (
        '[role="dialog"]:visible, [aria-modal="true"]:visible',
        '.modal:visible, .swal2-popup:visible',
    )

    def exact_dialogs():
        for selector in selectors:
            dialogs = page.locator(selector)
            matches = []
            for index in range(dialogs.count()):
                dialog = dialogs.nth(index)
                if (
                    dialog.is_visible()
                    and expected_text in " ".join(dialog.inner_text().split())
                ):
                    matches.append(dialog)
            if matches:
                return matches
        return []

    handled = False
    for attempt in range(4):
        matching_dialogs = exact_dialogs()
        if not matching_dialogs:
            return handled
        if attempt == 3:
            raise RuntimeError(
                "The exact seat-release dialog appeared more than three times."
            )
        if len(matching_dialogs) != 1:
            raise RuntimeError(
                "The exact seat-release confirmation dialog was ambiguous."
            )

        dialog = matching_dialogs[0]
        okay_buttons = dialog.get_by_role("button", name="OKAY", exact=True)
        if okay_buttons.count() != 1 or not okay_buttons.first.is_visible():
            raise RuntimeError(
                "The exact seat-release dialog did not expose one visible OKAY button."
            )
        okay_buttons.first.click()
        dialog.wait_for(state="hidden", timeout=5_000)
        page.wait_for_load_state("domcontentloaded", timeout=10_000)
        page.wait_for_timeout(250)
        handled = True
    return handled


def _describe_observed_seat_state(
    state: dict[str, object] | None,
) -> str:
    if state is None:
        return "UNKNOWN (no unique visible seat button)"
    status = _observed_seat_status(state).name
    return (
        f"{status} (enabled={state.get('enabled')!r}, "
        f"conflict={state.get('conflict')!r}, "
        f"classes={state.get('classNames', [])!r})"
    )


def _read_candidate_states(
    page: Page,
    candidates: tuple[RecommendedSeat, ...],
) -> dict[str, dict[str, object]]:
    seat_ids = [seat.seat_id.upper() for seat in candidates]
    snapshot = page.evaluate(_SEAT_STATE_SCRIPT, seat_ids)
    if not isinstance(snapshot, list):
        raise RuntimeError("Unexpected seat-state DOM structure.")
    found: dict[str, list[dict[str, object]]] = {}
    for item in snapshot:
        if not isinstance(item, dict) or not isinstance(item.get("seatId"), str):
            continue
        seat_id = item["seatId"].strip().upper()
        found.setdefault(seat_id, []).append(item)
    states: dict[str, dict[str, object]] = {}
    for seat_id, items in found.items():
        if len(items) != 1:
            states[seat_id] = {
                "seatId": seat_id,
                "enabled": None,
                "explicitStatus": None,
                "conflict": True,
            }
            continue
        state = dict(items[0])
        class_names = state.get("classNames", [])
        if not isinstance(class_names, list) or any(
            not isinstance(class_name, str) for class_name in class_names
        ):
            state["explicitStatus"] = None
            state["conflict"] = True
        else:
            status, status_conflict = merge_seat_status_evidence(
                state.get("explicitStatus")
                if isinstance(state.get("explicitStatus"), str)
                else None,
                class_names,
            )
            state["explicitStatus"] = status
            state["conflict"] = (
                state.get("conflict") is True or status_conflict
            )
        states[seat_id] = state
    return states


def _is_available_state(state: dict[str, object] | None) -> bool:
    if (
        state is None
        or not isinstance(state.get("enabled"), bool)
        or state.get("conflict") is not False
    ):
        return False
    explicit_status = state.get("explicitStatus")
    if (
        not isinstance(explicit_status, str)
        or explicit_status.casefold() != "available"
    ):
        return False
    return (
        classify_seat_button_state(
            state["enabled"],
            explicit_status,
        )
        is SeatStatus.AVAILABLE
    )


def _is_selected_state(state: dict[str, object] | None) -> bool:
    return (
        state is not None
        and isinstance(state.get("enabled"), bool)
        and state.get("explicitStatus") == "Selected"
        and state.get("conflict") is False
    )


def _observed_seat_status(
    state: dict[str, object] | None,
) -> SeatStatus:
    if state is None:
        return SeatStatus.UNKNOWN
    explicit_status = state.get("explicitStatus")
    if not isinstance(explicit_status, str):
        return SeatStatus.UNKNOWN
    return {
        "selected": SeatStatus.SELECTED,
        "available": SeatStatus.AVAILABLE,
        "booked": SeatStatus.BOOKED,
        "in progress": SeatStatus.IN_PROGRESS,
        "unavailable": SeatStatus.UNAVAILABLE,
    }.get(explicit_status.casefold(), SeatStatus.UNKNOWN)


def _wait_for_fresh_dom_observation(page: Page) -> None:
    """Wait until a fresh browser render frame can be observed."""
    page.wait_for_function(
        """() => new Promise(resolve => {
          requestAnimationFrame(() => resolve(true));
        })""",
        arg=None,
        timeout=1_000,
    )


def _coach_selector(page: Page):
    controls = page.locator("select, [role='combobox']")
    for index in range(controls.count()):
        candidate = controls.nth(index)
        if (
            candidate.is_visible()
            and candidate.evaluate("element => element.tagName") == "SELECT"
            and "select coach"
            in str(
                candidate.evaluate(
                    """element => {
                      const labels = element.labels
                        ? Array.from(element.labels).map(item => item.innerText || '')
                        : [];
                      return (
                        element.getAttribute('aria-label') ||
                        labels[0] ||
                        element.getAttribute('name') ||
                        element.id ||
                        ''
                      ).trim();
                    }"""
                )
            ).casefold()
        ):
            return candidate
    return None


def _select_coach(page: Page, coach: str) -> bool:
    try:
        control = _coach_selector(page)
        if control is None:
            return False
        options = control.locator("option").all_text_contents()
        matching_labels = [
            label
            for label in options
            if re.fullmatch(
                rf"\s*{re.escape(coach)}(?:\s*-\s*.*)?\s*",
                label,
                re.IGNORECASE,
            )
        ]
        if len(matching_labels) != 1:
            return False
        control.select_option(label=matching_labels[0])
        page.wait_for_function(
            """expectedCoach => {
              const isVisible = element => {
                const style = getComputedStyle(element);
                return !!element.getClientRects().length &&
                  style.visibility !== 'hidden' && style.display !== 'none';
              };
              const control = Array.from(document.querySelectorAll('select'))
                .filter(isVisible)
                .find(element => {
                  const labels = element.labels
                    ? Array.from(element.labels).map(item => item.innerText || '')
                    : [];
                  return (
                    element.getAttribute('aria-label') ||
                    labels[0] ||
                    element.getAttribute('name') ||
                    element.id ||
                    ''
                  ).toLowerCase().includes('select coach');
                });
              if (!control || !control.selectedOptions.length) return false;
              const selected = control.selectedOptions[0].textContent.trim();
              const match = selected.match(/^([A-Z][A-Z0-9_-]*)/i);
              return !!match && match[1].toUpperCase() === expectedCoach;
            }""",
            arg=coach.upper(),
            timeout=3_000,
        )
    except PlaywrightError:
        return False
    return True


def _rollback_owned_seats(
    page: Page,
    selected_by_app: list[RecommendedSeat],
) -> tuple[tuple[RecommendedSeat, ...], tuple[str, ...]]:
    remaining: list[RecommendedSeat] = []
    issues: list[str] = []
    for candidate in reversed(selected_by_app):
        seat_id = candidate.seat_id.upper()
        label = seat_id
        try:
            if not _select_coach(page, candidate.coach):
                remaining.append(candidate)
                issues.append(f"Could not verify coach for {label}.")
                continue
            state = _read_candidate_states(page, (candidate,)).get(seat_id)
        except (PlaywrightError, RuntimeError) as error:
            remaining.append(candidate)
            issues.append(f"Could not safely inspect {label}: {error}")
            continue

        if _is_available_state(state):
            continue
        if not _is_selected_state(state):
            remaining.append(candidate)
            issues.append(f"{label} is not reliably confirmed as SELECTED.")
            continue
        if state.get("enabled") is not True:
            remaining.append(candidate)
            issues.append(f"{label} is selected but disabled; it was not clicked.")
            continue

        try:
            locator = page.get_by_role("button", name=seat_id, exact=True)
            if locator.count() != 1:
                remaining.append(candidate)
                issues.append(f"{label} button is missing or ambiguous.")
                continue
            button = locator.first
            if not button.is_visible() or button.is_disabled():
                remaining.append(candidate)
                issues.append(f"{label} is not safely clickable for rollback.")
                continue
            button.click()
        except PlaywrightError as error:
            click_error = str(error)
        else:
            click_error = ""

        try:
            state_after = _read_candidate_states(
                page,
                (candidate,),
            ).get(seat_id)
        except (PlaywrightError, RuntimeError) as error:
            state_after = None
            click_error = click_error or str(error)
        if _is_available_state(state_after):
            continue

        remaining.append(candidate)
        detail = f"Rollback did not verify {label} as AVAILABLE."
        if click_error:
            detail += f" {click_error}"
        issues.append(detail)
    return tuple(remaining), tuple(issues)


def _inspect_attempted_seats(
    page: Page,
    attempted_seats: list[RecommendedSeat],
) -> tuple[
    tuple[RecommendedSeat, ...],
    tuple[RecommendedSeat, ...],
    tuple[RecommendedSeat, ...],
    tuple[RollbackSeatObservation, ...],
]:
    still_selected: list[RecommendedSeat] = []
    cleared: list[RecommendedSeat] = []
    unknown: list[RecommendedSeat] = []
    observations: list[RollbackSeatObservation] = []

    for candidate in attempted_seats:
        observed_states: list[SeatStatus] = []
        try:
            if not _select_coach(page, candidate.coach):
                unknown.append(candidate)
                observations.append(
                    RollbackSeatObservation(
                        candidate,
                        (SeatStatus.UNKNOWN,),
                        False,
                    )
                )
                continue
            _wait_for_fresh_dom_observation(page)
            first_state = _read_candidate_states(page, (candidate,)).get(
                candidate.seat_id.upper()
            )
            observed_states.append(_observed_seat_status(first_state))
            page.wait_for_timeout(100)
            _wait_for_fresh_dom_observation(page)
            second_state = _read_candidate_states(page, (candidate,)).get(
                candidate.seat_id.upper()
            )
            observed_states.append(_observed_seat_status(second_state))
        except (PlaywrightError, RuntimeError):
            unknown.append(candidate)
            if not observed_states:
                observed_states.append(SeatStatus.UNKNOWN)
            else:
                observed_states.append(SeatStatus.UNKNOWN)
            observations.append(
                RollbackSeatObservation(
                    candidate,
                    tuple(observed_states),
                    False,
                )
            )
            continue

        stable = first_state == second_state
        observations.append(
            RollbackSeatObservation(
                candidate,
                tuple(observed_states),
                stable,
            )
        )
        if not stable:
            unknown.append(candidate)
        elif _is_selected_state(second_state):
            still_selected.append(candidate)
        elif _is_available_state(second_state):
            cleared.append(candidate)
        else:
            unknown.append(candidate)

    return (
        tuple(still_selected),
        tuple(cleared),
        tuple(unknown),
        tuple(observations),
    )


def _failed_selection_result(
    page: Page,
    status: SelectionStatus,
    selected_by_app: list[RecommendedSeat],
    attempted_seats: list[RecommendedSeat],
    message: str,
) -> SeatSelectionResult:
    _, rollback_issues = _rollback_owned_seats(page, selected_by_app)
    still_selected, cleared, unknown, observations = (
        _inspect_attempted_seats(page, attempted_seats)
    )
    result_status = status
    if still_selected or unknown:
        result_status = SelectionStatus.PARTIAL_SELECTION

    observation_by_seat = {
        observation.seat.seat_id.upper(): observation
        for observation in observations
    }
    for label, seats in (
        ("Confirmed STILL_SELECTED", still_selected),
        ("Confirmed CLEARED", cleared),
    ):
        if seats:
            labels = ", ".join(seat.seat_id for seat in seats)
            message += f" {label} after rollback: {labels}."
    if unknown:
        labels = []
        for seat in unknown:
            observation = observation_by_seat.get(seat.seat_id.upper())
            states = (
                " -> ".join(
                    state.name for state in observation.observed_states
                )
                if observation is not None and observation.observed_states
                else SeatStatus.UNKNOWN.name
            )
            labels.append(f"{seat.seat_id} [{states}]")
        message += f" UNKNOWN after rollback: {', '.join(labels)}."
    if still_selected or unknown:
        message += " Stop and inspect the visible seat map manually."
    if rollback_issues:
        message += " " + " ".join(rollback_issues)

    return SeatSelectionResult(
        result_status,
        still_selected,
        message,
        still_selected,
        cleared,
        unknown,
        observations,
    )


def select_recommended_seats(
    page: Page,
    candidates: tuple[RecommendedSeat, ...],
) -> SeatSelectionResult:
    if not 1 <= len(candidates) <= 4:
        return SeatSelectionResult(
            SelectionStatus.CONTEXT_INVALID,
            (),
            "Candidate count must be from one to four seats.",
        )

    expected = [seat.seat_id.upper() for seat in candidates]
    if len(set(expected)) != len(expected):
        return SeatSelectionResult(
            SelectionStatus.CONTEXT_INVALID,
            (),
            "Candidate seat IDs are duplicated.",
        )
    for candidate in candidates:
        match = re.fullmatch(
            r"([A-Z][A-Z0-9_-]*)-(\d+)",
            candidate.seat_id,
            re.IGNORECASE,
        )
        if match is None or match.group(1).casefold() != candidate.coach.casefold():
            return SeatSelectionResult(
                SelectionStatus.CONTEXT_INVALID,
                (),
                "Candidate seat IDs do not match their coach identifiers.",
            )

    for candidate in candidates:
        seat_id = candidate.seat_id.upper()
        try:
            if not _select_coach(page, candidate.coach):
                return SeatSelectionResult(
                    SelectionStatus.CONTEXT_INVALID,
                    (),
                    f"Could not verify visible coach {candidate.coach}; "
                    "no seats were selected.",
                )
            state = _read_candidate_states(page, (candidate,)).get(seat_id)
        except (PlaywrightError, RuntimeError) as error:
            return SeatSelectionResult(
                SelectionStatus.VERIFICATION_FAILED,
                (),
                f"Could not re-read {seat_id}: {error}",
            )
        if not _is_available_state(state):
            return SeatSelectionResult(
                SelectionStatus.SEAT_CHANGED,
                (),
                f"Seat {seat_id} is no longer reliably AVAILABLE.",
            )

    selected_by_app: list[RecommendedSeat] = []
    attempted_seats: list[RecommendedSeat] = []
    for candidate in candidates:
        seat_id = candidate.seat_id.upper()
        if not _select_coach(page, candidate.coach):
            return _failed_selection_result(
                page,
                SelectionStatus.CONTEXT_INVALID,
                selected_by_app,
                attempted_seats,
                f"Could not verify visible coach {candidate.coach}; "
                "selection stopped.",
            )
        try:
            current_state = _read_candidate_states(
                page,
                (candidate,),
            ).get(seat_id)
        except (PlaywrightError, RuntimeError) as error:
            return _failed_selection_result(
                page,
                SelectionStatus.VERIFICATION_FAILED,
                selected_by_app,
                attempted_seats,
                f"Could not recheck {seat_id}: {error}",
            )
        if not _is_available_state(current_state):
            return _failed_selection_result(
                page,
                SelectionStatus.SEAT_CHANGED,
                selected_by_app,
                attempted_seats,
                f"Seat {seat_id} changed before click.",
            )

        try:
            locator = page.get_by_role("button", name=seat_id, exact=True)
            if locator.count() != 1:
                return _failed_selection_result(
                    page,
                    SelectionStatus.CLICK_FAILED,
                    selected_by_app,
                    attempted_seats,
                    f"Seat button for {seat_id} was missing "
                    "or ambiguous.",
                )
            button = locator.first
            if not button.is_visible() or button.is_disabled():
                return _failed_selection_result(
                    page,
                    SelectionStatus.SEAT_CHANGED,
                    selected_by_app,
                    attempted_seats,
                    f"Seat {seat_id} became unavailable "
                    "before click.",
                )
        except PlaywrightError as error:
            return _failed_selection_result(
                page,
                SelectionStatus.CLICK_FAILED,
                selected_by_app,
                attempted_seats,
                f"Could not verify the visible button for "
                f"{seat_id}: {error}",
            )

        attempted_seats.append(candidate)
        try:
            button.click()
        except PlaywrightError as error:
            return _failed_selection_result(
                page,
                SelectionStatus.CLICK_FAILED,
                selected_by_app,
                attempted_seats,
                f"Could not click {seat_id}: {error}",
            )

        try:
            _handle_seat_release_confirmation(page)
        except (PlaywrightError, RuntimeError) as error:
            return _failed_selection_result(
                page,
                SelectionStatus.VERIFICATION_FAILED,
                selected_by_app,
                attempted_seats,
                f"Could not safely handle the seat-release confirmation "
                f"after selecting {seat_id}: {error}",
            )

        wait_error = ""
        try:
            _wait_for_selected_seat(page, seat_id)
        except PlaywrightError as error:
            wait_error = str(error)

        try:
            confirmed = _read_candidate_states(
                page,
                (candidate,),
            ).get(seat_id)
        except (PlaywrightError, RuntimeError) as error:
            return _failed_selection_result(
                page,
                SelectionStatus.VERIFICATION_FAILED,
                selected_by_app,
                attempted_seats,
                f"Could not verify {seat_id} after click: "
                f"{error}",
            )
        if not _is_selected_state(confirmed):
            observed = _describe_observed_seat_state(confirmed)
            detail = (
                f"Visible UI did not confirm {seat_id} as SELECTED after "
                f"waiting {_SELECTION_CONFIRMATION_TIMEOUT_MS} ms; "
                f"observed {observed}."
            )
            if wait_error:
                detail += f" Wait diagnostic: {wait_error}"
            return _failed_selection_result(
                page,
                SelectionStatus.VERIFICATION_FAILED,
                selected_by_app,
                attempted_seats,
                detail,
            )
        selected_by_app.append(candidate)

    unconfirmed: RecommendedSeat | None = None
    for candidate in candidates:
        if not _select_coach(page, candidate.coach):
            unconfirmed = candidate
            break
        try:
            state = _read_candidate_states(page, (candidate,)).get(
                candidate.seat_id.upper()
            )
        except (PlaywrightError, RuntimeError):
            state = None
        if not _is_selected_state(state):
            unconfirmed = candidate
            break
    if unconfirmed is not None:
        return _failed_selection_result(
            page,
            SelectionStatus.VERIFICATION_FAILED,
            selected_by_app,
            attempted_seats,
            f"Exactly {len(candidates)} selected seats could not be confirmed.",
        )

    return SeatSelectionResult(
        SelectionStatus.SUCCESS,
        tuple(selected_by_app),
        f"Exactly {len(candidates)} intended seat(s) are visibly SELECTED.",
    )
