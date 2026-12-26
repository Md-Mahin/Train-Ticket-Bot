from dataclasses import dataclass
from enum import Enum
import re

from playwright.sync_api import Error as PlaywrightError, Page

from seat_selection import (
    RecommendedSeat,
    SeatStatus,
    classify_seat_button_state,
)


class SelectionStatus(Enum):
    SUCCESS = "success"
    SEAT_CHANGED = "seat_changed"
    CLICK_FAILED = "click_failed"
    VERIFICATION_FAILED = "verification_failed"
    PARTIAL_SELECTION = "partial_selection"
    CONTEXT_INVALID = "context_invalid"


@dataclass(frozen=True)
class SeatSelectionResult:
    """On failure, selected lists bot-owned seats not verified as cleared."""

    status: SelectionStatus
    selected: tuple[RecommendedSeat, ...]
    message: str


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
      explicitStatus: uniqueStatuses.length === 1
        ? uniqueStatuses[0]
        : null,
      conflict: conflictingState || uniqueStatuses.length > 1,
    });
  }
  return result;
}"""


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
    return {
        seat_id: items[0]
        if len(items) == 1
        else {
            "seatId": seat_id,
            "enabled": None,
            "explicitStatus": None,
            "conflict": True,
        }
        for seat_id, items in found.items()
    }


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


def _might_be_selected(state: dict[str, object] | None) -> bool:
    status = state.get("explicitStatus") if state is not None else None
    return (
        state is None
        or state.get("conflict") is True
        or not isinstance(status, str)
        or status not in {"Available", "Unavailable", "In Progress", "Booked"}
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


def _failed_selection_result(
    page: Page,
    status: SelectionStatus,
    selected_by_app: list[RecommendedSeat],
    message: str,
    *,
    uncertain_candidate: RecommendedSeat | None = None,
) -> SeatSelectionResult:
    remaining, rollback_issues = _rollback_owned_seats(page, selected_by_app)
    result_status = status
    if remaining or uncertain_candidate is not None:
        result_status = SelectionStatus.PARTIAL_SELECTION

    if remaining:
        labels = ", ".join(
            seat.seat_id for seat in remaining
        )
        message += (
            f" Partial selection remains or cannot be verified for: {labels}. "
            "Stop and inspect the visible seat map manually."
        )
        if rollback_issues:
            message += " " + " ".join(rollback_issues)
    elif selected_by_app:
        message += (
            " Previously confirmed seats selected by this bot were verified "
            "AVAILABLE after rollback."
        )

    if uncertain_candidate is not None:
        message += (
            f" Click outcome for {uncertain_candidate.seat_id} is uncertain; "
            "it was not toggled "
            "because bot ownership could not be confirmed."
        )

    return SeatSelectionResult(result_status, remaining, message)


def select_recommended_seats(
    page: Page,
    candidates: tuple[RecommendedSeat, ...],
) -> SeatSelectionResult:
    if len(candidates) != 4:
        return SeatSelectionResult(
            SelectionStatus.CONTEXT_INVALID,
            (),
            "Exactly four candidate seats are required before selection.",
        )

    expected = [seat.seat_id.upper() for seat in candidates]
    if len(set(expected)) != 4:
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
    for candidate in candidates:
        seat_id = candidate.seat_id.upper()
        if not _select_coach(page, candidate.coach):
            return _failed_selection_result(
                page,
                SelectionStatus.CONTEXT_INVALID,
                selected_by_app,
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
                f"Could not recheck {seat_id}: {error}",
            )
        if not _is_available_state(current_state):
            return _failed_selection_result(
                page,
                SelectionStatus.SEAT_CHANGED,
                selected_by_app,
                f"Seat {seat_id} changed before click.",
            )

        try:
            locator = page.get_by_role("button", name=seat_id, exact=True)
            if locator.count() != 1:
                return _failed_selection_result(
                    page,
                    SelectionStatus.CLICK_FAILED,
                    selected_by_app,
                    f"Seat button for {seat_id} was missing "
                    "or ambiguous.",
                )
            button = locator.first
            if not button.is_visible() or button.is_disabled():
                return _failed_selection_result(
                    page,
                    SelectionStatus.SEAT_CHANGED,
                    selected_by_app,
                    f"Seat {seat_id} became unavailable "
                    "before click.",
                )
        except PlaywrightError as error:
            return _failed_selection_result(
                page,
                SelectionStatus.CLICK_FAILED,
                selected_by_app,
                f"Could not verify the visible button for "
                f"{seat_id}: {error}",
            )

        try:
            button.click()
        except PlaywrightError as error:
            try:
                state_after_error = _read_candidate_states(
                    page,
                    (candidate,),
                ).get(seat_id)
            except (PlaywrightError, RuntimeError):
                state_after_error = None
            return _failed_selection_result(
                page,
                SelectionStatus.CLICK_FAILED,
                selected_by_app,
                f"Could not click {seat_id}: {error}",
                uncertain_candidate=(
                    candidate
                    if _might_be_selected(state_after_error)
                    else None
                ),
            )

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
                f"Could not verify {seat_id} after click: "
                f"{error}",
                uncertain_candidate=candidate,
            )
        if not _is_selected_state(confirmed):
            return _failed_selection_result(
                page,
                SelectionStatus.VERIFICATION_FAILED,
                selected_by_app,
                f"Visible UI did not confirm {seat_id} "
                "as SELECTED.",
                uncertain_candidate=(
                    candidate if _might_be_selected(confirmed) else None
                ),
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
            "Exactly four selected seats could not be confirmed.",
        )

    return SeatSelectionResult(
        SelectionStatus.SUCCESS,
        tuple(selected_by_app),
        "Exactly four intended seats are visibly SELECTED.",
    )
