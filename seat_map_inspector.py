"""Read-only inspection of the visible Railway coach and seat map."""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import Enum
import re
from urllib.parse import parse_qs, urlsplit, urlunsplit
from typing import Any

from playwright.sync_api import (
    Error as PlaywrightError,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

from booking_inspector import (
    BookingInspection,
    inspect_booking_page,
    normalize_train_name,
)
from browser_manager import (
    LoginStatus,
    connected_edge_page,
    is_official_railway_page,
)
from config import TRAIN_SEARCH_RESULT_SELECTOR
from seat_selection import (
    RecommendationStatus,
    SeatMapEligibility,
    SeatRecommendation,
    SeatRecord,
    SeatStatus,
    assess_seat_map_eligibility,
    classify_seat_button_state,
    merge_seat_status_evidence,
    parse_displayed_availability_count,
    recommend_four_seats,
)


_SEAT_ID_PATTERN = re.compile(r"^([A-Z][A-Z0-9_-]*)-(\d+)$", re.IGNORECASE)
_COACH_OPTION_PATTERN = re.compile(
    r"^([A-Z][A-Z0-9_-]*)(?:\s*-\s*(\d+)\s*Seat(?:\(s\)|s)?)?$",
    re.IGNORECASE,
)
_COACH_LABEL_PATTERN = re.compile(r"^COACH\s*:\s*([A-Z][A-Z0-9_-]*)$", re.I)


class SeatMapInspectionStatus(Enum):
    NOT_OFFICIAL = "not_official"
    LOGIN_NOT_VERIFIED = "login_not_verified"
    CONTEXT_REQUIRED = "context_required"
    AMBIGUOUS_CONTEXT = "ambiguous_context"
    CLASS_NOT_ELIGIBLE = "class_not_eligible"
    NOT_VISIBLE = "not_visible"
    INCOMPLETE = "incomplete"
    UNEXPECTED_DOM = "unexpected_dom"
    INSPECTED = "inspected"


class CoachInspectionState(Enum):
    FULLY_INSPECTED = "fully_inspected"
    GENUINELY_EMPTY = "genuinely_empty"
    UNINSPECTED = "uninspected"
    UNREADABLE = "unreadable"
    CONFLICTING = "conflicting"


@dataclass(frozen=True)
class CoachOption:
    coach: str
    displayed_seat_count: int | None
    selected: bool


@dataclass(frozen=True)
class SeatMapSeat:
    coach: str | None
    seat_id: str | None
    enabled: bool | None
    status: SeatStatus


@dataclass(frozen=True)
class CoachSeatSummary:
    coach: str
    displayed_seat_count: int | None
    seats: tuple[SeatMapSeat, ...]
    available_count: int
    unavailable_count: int
    booked_count: int
    selected_count: int
    in_progress_count: int
    unknown_count: int
    count_mismatch: bool


@dataclass(frozen=True)
class SeatMapInspection:
    url: str
    status: SeatMapInspectionStatus
    official_site: bool
    login_status: LoginStatus
    inspected: bool
    seat_map_visible: bool
    complete: bool
    train_name: str | None
    journey_date: str | None
    travel_class: str | None
    travel_class_source: str | None
    coach_control_visible: bool
    visible_legend: tuple[str, ...]
    coach_options: tuple[CoachOption, ...]
    selected_coach: str | None
    coaches: tuple[CoachSeatSummary, ...]
    seats: tuple[SeatMapSeat, ...]
    coach_coverage_complete: bool
    class_eligibility: SeatMapEligibility | None
    displayed_class_availability: int | None
    observed_available_seat_count: int
    availability_mismatch: bool | None
    consistency_verified: bool
    consistency_warning: str | None
    recommendation: SeatRecommendation | None
    message: str
    observed_at: datetime | None = None
    coach_coverage: tuple["CoachCoverage", ...] = ()
    empty_coaches: tuple[str, ...] = ()


@dataclass(frozen=True)
class CoachCoverage:
    coach: str
    state: CoachInspectionState
    reason: str


@dataclass(frozen=True)
class CoachMapObservation:
    coach: str
    state: CoachInspectionState
    snapshot: dict[str, Any] | None
    reason: str = ""


_VISIBLE_SEAT_MAP_DOM_SCRIPT = r"""resultSelector => {
  const isVisible = element => {
    const style = getComputedStyle(element);
    return !!element.getClientRects().length &&
      style.visibility !== 'hidden' && style.display !== 'none';
  };
  const cleanText = element =>
    (element && (element.innerText || element.textContent) || '')
      .trim().replace(/\s+/g, ' ');
  const seatIdPattern = /^([A-Z][A-Z0-9_]*)-(\d+)$/i;
  const visibleSeatMapRoots = Array.from(
    document.querySelectorAll('.seat-layout-view')
  ).filter(isVisible);
  const seatMapRoot = visibleSeatMapRoots.length === 1
    ? visibleSeatMapRoots[0]
    : null;
  const headings = visibleSeatMapRoots.flatMap(root =>
    Array.from(root.querySelectorAll(
      'h1, h2, h3, h4, h5, h6, [role="heading"]'
    )).filter(isVisible)
  );
  const heading = headings.find(element =>
    /^(?:choose|select)\s+(?:your\s+)?seats?(?:\s*\(s\))?/i.test(
      cleanText(element)
    )
  );
  const coachControls = visibleSeatMapRoots.flatMap(root =>
    Array.from(root.querySelectorAll('select, [role="combobox"]'))
      .filter(isVisible)
      .filter(element => {
        const associatedLabels = element.labels
          ? Array.from(element.labels).map(cleanText).filter(Boolean)
          : [];
        const name = element.getAttribute('aria-label') ||
          associatedLabels[0] ||
          element.getAttribute('name') ||
          element.id ||
          cleanText(element);
        return /^select coach$/i.test(name.trim());
      })
  );
  const coachControl = coachControls.length === 1 ? coachControls[0] : null;

  const coachOptions = [];
  let selectedCoachLabel = null;
  if (coachControl && coachControl.tagName === 'SELECT') {
    for (const option of Array.from(coachControl.options)) {
      const label = cleanText(option);
      if (!label) continue;
      const selected = option.selected;
      coachOptions.push({ label, selected });
      if (selected) selectedCoachLabel = label;
    }
  } else if (coachControl) {
    selectedCoachLabel = cleanText(coachControl) || null;
    const controlledList = coachControl.getAttribute('aria-controls');
    const listbox = controlledList
      ? document.getElementById(controlledList)
      : null;
    if (listbox && isVisible(listbox)) {
      for (const option of Array.from(
        listbox.querySelectorAll('[role="option"]')
      ).filter(isVisible)) {
        coachOptions.push({
          label: cleanText(option),
          selected: option.getAttribute('aria-selected') === 'true',
        });
      }
    }
  }

  const selectedSeatClasses = Array.from(document.querySelectorAll(
    '.single-seat-class.selected-seat-type.selected'
  )).filter(isVisible);
  const seatClass = selectedSeatClasses.length === 1
    ? selectedSeatClasses[0]
    : null;
  const resultCard = seatClass
    ? seatClass.closest(resultSelector)
    : null;
  const trainHeading = resultCard
    ? resultCard.querySelector('h2')
    : null;
  const className = seatClass
    ? seatClass.querySelector('.seat-class-name')
    : null;
  const journeyDate = resultCard
    ? resultCard.querySelector('.journey-start .journey-date')
    : null;
  const trainName = trainHeading && isVisible(resultCard) && isVisible(trainHeading)
    ? cleanText(trainHeading) || null
    : null;
  const journeyDateLabel = journeyDate && isVisible(journeyDate)
    ? cleanText(journeyDate) || null
    : null;
  const travelClass = className && isVisible(className)
    ? cleanText(className) || null
    : null;

  let coachLabel = null;
  if (seatMapRoot) {
    for (const element of seatMapRoot.querySelectorAll(
      'span, div, p, small'
    )) {
      if (!isVisible(element)) continue;
      const match = cleanText(element).match(
        /^COACH\s*:\s*([A-Z][A-Z0-9_-]*)$/i
      );
      if (match) {
        coachLabel = match[1];
        break;
      }
    }
  }

  const statusFromAccessibleText = element => {
    const labels = [
      element.getAttribute('aria-label') || '',
      element.getAttribute('title') || '',
    ].join(' ');
    const found = [];
    if (/\bavailable\b/i.test(labels)) found.push('Available');
    if (/\bselected\b/i.test(labels)) found.push('Selected');
    if (/\bin\s+progress\b/i.test(labels)) found.push('In Progress');
    if (/\bbooked\b/i.test(labels)) found.push('Booked');
    if (/\bunavailable\b/i.test(labels)) found.push('Unavailable');

    if (element.getAttribute('aria-pressed') === 'true' ||
        element.getAttribute('aria-selected') === 'true') {
      found.push('Selected');
    }
    if (element.getAttribute('aria-busy') === 'true') {
      found.push('In Progress');
    }
    return [...new Set(found)];
  };

  const floors = seatMapRoot
    ? Array.from(seatMapRoot.querySelectorAll('[id^="floor-"]'))
        .filter(isVisible)
    : [];
  const seatButtons = [];
  for (const floor of floors) {
    for (const element of Array.from(floor.querySelectorAll(
      'button, [role="button"]'
    )).filter(isVisible)) {
      const label = (
        element.getAttribute('aria-label') ||
        cleanText(element) ||
        element.getAttribute('title') ||
        ''
      ).trim().replace(/\s+/g, ' ');
      const seatMatch = label.match(
        /(?:^|\s)([A-Z][A-Z0-9_-]*-\d+)(?:\s|$)/i
      );
      const seatId = seatMatch ? seatMatch[1] : null;
      const idMatch = seatId ? seatId.match(seatIdPattern) : null;
      const nativeButton = element.tagName === 'BUTTON';
      const ariaDisabled = element.getAttribute('aria-disabled');
      let enabled = nativeButton ? element.disabled !== true : null;
      let conflictingState = false;
      if (ariaDisabled === 'true' || ariaDisabled === 'false') {
        const ariaEnabled = ariaDisabled === 'false';
        if (enabled !== null && enabled !== ariaEnabled) {
          conflictingState = true;
          enabled = null;
        } else {
          enabled = ariaEnabled;
        }
      }

      const statuses = statusFromAccessibleText(element);
      seatButtons.push({
        seatId,
        coach: idMatch ? idMatch[1] : null,
        enabled,
        classNames: Array.from(element.classList),
        explicitStatus: statuses.length === 1 ? statuses[0] : null,
        conflictingState: conflictingState || statuses.length > 1,
      });
    }
  }

  const emptyStateVisible = !!(seatMapRoot && Array.from(
    seatMapRoot.querySelectorAll('[role="status"], p, span, div')
  )
    .filter(isVisible)
    .some(element => [
      'no seats in this coach',
      'this coach has no seats',
      'no seat map available for this coach',
    ].includes(cleanText(element).toLowerCase())));
  const seatMapContentVisible = (
    (floors.length > 0 && seatButtons.length > 0) ||
    (emptyStateVisible && seatButtons.length === 0)
  );
  const seatMapContextVisible = !!(
    coachControl &&
    seatMapRoot &&
    seatMapRoot.contains(coachControl) &&
    selectedSeatClasses.length === 1 &&
    seatClass &&
    resultCard &&
    isVisible(seatClass) &&
    isVisible(resultCard) &&
    trainName &&
    travelClass &&
    seatMapContentVisible
  );

  const legend = [];
  for (const element of document.querySelectorAll(
    'td, th, li, [role="row"], [role="listitem"]'
  )) {
    if (!isVisible(element)) continue;
    const text = cleanText(element);
    if (['Available', 'Selected', 'In Progress', 'Booked'].includes(text)) {
      legend.push(text);
    }
  }
  return {
    headingVisible: !!heading,
    seatMapContextVisible,
    coachControlVisible: coachControls.length > 0,
    coachOptions,
    selectedCoachLabel,
    coachLabel,
    seatButtons,
    floorCount: floors.length,
    trainName,
    journeyDateLabel,
    travelClass,
    legend: [...new Set(legend)],
    emptyStateVisible,
  };
}"""


def _safe_url(url: str) -> str:
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.hostname or "", parsed.path, "", ""))


def _is_exact_official_origin(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return False
    return (
        is_official_railway_page(url)
        and parsed.username is None
        and parsed.password is None
        and port in (None, 443)
    )


def _parse_coach_option(label: str) -> tuple[str, int | None] | None:
    match = _COACH_OPTION_PATTERN.fullmatch(label.strip())
    if not match:
        return None
    displayed_count = int(match.group(2)) if match.group(2) is not None else None
    return match.group(1).upper(), displayed_count


def _coach_from_label(label: str | None) -> str | None:
    if label is None:
        return None
    option = _parse_coach_option(label)
    if option:
        return option[0]
    match = _COACH_LABEL_PATTERN.fullmatch(label.strip())
    return match.group(1).upper() if match else None


def _valid_snapshot(snapshot: Any) -> bool:
    if not isinstance(snapshot, dict):
        return False
    if any(
        not isinstance(snapshot.get(key), bool)
        for key in (
            "headingVisible",
            "seatMapContextVisible",
            "coachControlVisible",
            "emptyStateVisible",
        )
    ):
        return False
    if type(snapshot.get("floorCount")) is not int:
        return False
    if not isinstance(snapshot.get("coachOptions"), list):
        return False
    if not isinstance(snapshot.get("seatButtons"), list):
        return False
    if not isinstance(snapshot.get("legend"), list) or any(
        not isinstance(item, str) for item in snapshot["legend"]
    ):
        return False
    for key in (
        "selectedCoachLabel",
        "coachLabel",
        "trainName",
        "journeyDateLabel",
        "travelClass",
    ):
        if snapshot.get(key) is not None and not isinstance(snapshot.get(key), str):
            return False
    for option in snapshot["coachOptions"]:
        if (
            not isinstance(option, dict)
            or not isinstance(option.get("label"), str)
            or not isinstance(option.get("selected"), bool)
        ):
            return False
    for seat in snapshot["seatButtons"]:
        if (
            not isinstance(seat, dict)
            or (
                seat.get("seatId") is not None
                and not isinstance(seat.get("seatId"), str)
            )
            or (seat.get("coach") is not None and not isinstance(seat.get("coach"), str))
            or (
                seat.get("enabled") is not None
                and not isinstance(seat.get("enabled"), bool)
            )
            or (
                seat.get("explicitStatus") is not None
                and not isinstance(seat.get("explicitStatus"), str)
            )
            or (
                "classNames" in seat
                and (
                    not isinstance(seat.get("classNames"), list)
                    or any(
                        not isinstance(class_name, str)
                        for class_name in seat["classNames"]
                    )
                )
            )
            or not isinstance(seat.get("conflictingState"), bool)
        ):
            return False
    return True


def _journey_date_from_page(url: str, override: str | None) -> str | None:
    values = parse_qs(urlsplit(url).query).get("doj", [])
    query_date = values[0].strip() if values and values[0].strip() else None
    if override and override.strip():
        requested = override.strip()
        if query_date and not _dates_match(requested, query_date):
            return None
        return requested
    return query_date


def _date_parts(value: str) -> tuple[int | None, int, int] | None:
    formats_with_year = (
        "%d-%b-%Y",
        "%Y-%m-%d",
        "%d %b %Y",
        "%d %B %Y",
        "%d %b %Y, %I:%M %p",
        "%d %b %Y, %H:%M",
        "%b %d, %Y",
        "%B %d, %Y",
    )
    for date_format in formats_with_year:
        try:
            parsed = datetime.strptime(value.strip(), date_format).date()
            return parsed.year, parsed.month, parsed.day
        except ValueError:
            continue

    displayed_date = re.fullmatch(
        r"(\d{1,2})\s+([A-Za-z]{3,9})(?:,\s*\d{1,2}:\d{2}\s*(?:AM|PM)?)?",
        value.strip(),
        re.IGNORECASE,
    )
    if not displayed_date:
        return None
    day = int(displayed_date.group(1))
    month_name = displayed_date.group(2)
    for month_format in ("%b", "%B"):
        try:
            month = datetime.strptime(month_name, month_format).month
            date(2000, month, day)
            return None, month, day
        except ValueError:
            continue
    return None


def _dates_match(first: str, second: str) -> bool:
    first_parts = _date_parts(first)
    second_parts = _date_parts(second)
    if first_parts is None or second_parts is None:
        return False

    first_year, first_month, first_day = first_parts
    second_year, second_month, second_day = second_parts
    if first_year is None:
        first_year = second_year
    if second_year is None:
        second_year = first_year
    return (
        first_year is not None
        and first_year == second_year
        and first_month == second_month
        and first_day == second_day
    )


def _stopped_inspection(
    url: str,
    status: SeatMapInspectionStatus,
    message: str,
    *,
    official_site: bool = False,
    login_status: LoginStatus = LoginStatus.UNKNOWN,
    eligibility: SeatMapEligibility | None = None,
    displayed_class_availability: int | None = None,
) -> SeatMapInspection:
    return SeatMapInspection(
        url=url,
        status=status,
        official_site=official_site,
        login_status=login_status,
        inspected=False,
        seat_map_visible=False,
        complete=False,
        train_name=None,
        journey_date=None,
        travel_class=None,
        travel_class_source=None,
        coach_control_visible=False,
        visible_legend=(),
        coach_options=(),
        selected_coach=None,
        coaches=(),
        seats=(),
        coach_coverage_complete=False,
        class_eligibility=eligibility,
        displayed_class_availability=displayed_class_availability,
        observed_available_seat_count=0,
        availability_mismatch=None,
        consistency_verified=False,
        consistency_warning=None,
        recommendation=None,
        message=message,
    )


def _eligible_result_class(
    booking: BookingInspection,
    requested_train: str | None,
    requested_class: str,
    *,
    book_now_clicked: bool = False,
    passenger_count: int = 4,
) -> tuple[str, str, SeatMapEligibility, int | None] | None:
    matches = [
        (train, seat_class)
        for train in booking.train_results
        if requested_train is None
        or normalize_train_name(train.name)
        == normalize_train_name(requested_train)
        for seat_class in train.classes
        if seat_class.name.strip().casefold() == requested_class.strip().casefold()
    ]
    if len(matches) != 1:
        return None

    train, seat_class = matches[0]
    enabled_book_now = book_now_clicked or any(
        not control.disabled for control in seat_class.book_now_controls
    )
    eligibility = assess_seat_map_eligibility(
        seat_class.availability,
        enabled_book_now,
        passenger_count,
    )
    return (
        train.name,
        seat_class.name,
        eligibility,
        parse_displayed_availability_count(seat_class.availability),
    )


def _coach_options(snapshot: dict[str, Any]) -> tuple[CoachOption, ...]:
    options: list[CoachOption] = []
    seen: set[str] = set()
    for option in snapshot["coachOptions"]:
        parsed = _parse_coach_option(option["label"])
        if parsed is None or parsed[0] in seen:
            continue
        coach, count = parsed
        seen.add(coach)
        options.append(
            CoachOption(
                coach=coach,
                displayed_seat_count=count,
                selected=option["selected"],
            )
        )
    return tuple(options)


def _coach_options_are_reliable(snapshot: dict[str, Any]) -> bool:
    seen: set[str] = set()
    for item in snapshot["coachOptions"]:
        label = item["label"].strip()
        if not label or label.casefold() in {
            "select coach",
            "choose coach",
            "select a coach",
        }:
            continue
        parsed = _parse_coach_option(label)
        if parsed is None or parsed[0] in seen:
            return False
        seen.add(parsed[0])
    return bool(seen)


def _seat_observations(
    snapshot: dict[str, Any],
    selected_coach: str | None,
) -> tuple[SeatMapSeat, ...]:
    seats: list[SeatMapSeat] = []
    for raw_seat in snapshot["seatButtons"]:
        seat_id = raw_seat["seatId"]
        id_match = _SEAT_ID_PATTERN.fullmatch(seat_id or "")
        stated_coach = raw_seat["coach"]
        derived_coach = id_match.group(1).upper() if id_match else None
        coach_conflict = (
            stated_coach is not None
            and derived_coach is not None
            and stated_coach.strip().casefold() != derived_coach.casefold()
        )
        coach = None if coach_conflict else stated_coach or derived_coach
        if coach is None and not coach_conflict:
            coach = selected_coach

        if (
            raw_seat["conflictingState"]
            or coach_conflict
            or seat_id is None
            or coach is None
        ):
            status = SeatStatus.UNKNOWN
            enabled = None
        else:
            enabled = raw_seat["enabled"]
            class_names = raw_seat.get("classNames", [])
            explicit_status, status_conflict = merge_seat_status_evidence(
                raw_seat["explicitStatus"],
                class_names,
            )
            if status_conflict:
                status = SeatStatus.UNKNOWN
            elif (
                explicit_status == "Selected"
                and any(
                    class_name.casefold() in {
                        "seat-selected",
                        "sleeper-selected",
                    }
                    for class_name in class_names
                )
            ):
                status = SeatStatus.SELECTED
            else:
                status = classify_seat_button_state(
                    enabled,
                    explicit_status,
                )
        seats.append(
            SeatMapSeat(
                coach=coach.upper() if coach else None,
                seat_id=seat_id.strip() if seat_id and id_match else None,
                enabled=enabled,
                status=status,
            )
        )
    return tuple(seats)


def _unknown_seat(seat: SeatMapSeat) -> SeatMapSeat:
    return SeatMapSeat(
        coach=seat.coach,
        seat_id=seat.seat_id,
        enabled=None,
        status=SeatStatus.UNKNOWN,
    )


def _seat_map_context_matches(
    first: dict[str, Any],
    second: dict[str, Any],
) -> bool:
    context_keys = (
        "seatMapContextVisible",
        "coachControlVisible",
        "coachOptions",
        "selectedCoachLabel",
        "coachLabel",
        "floorCount",
        "trainName",
        "journeyDateLabel",
        "travelClass",
        "emptyStateVisible",
    )
    return all(first[key] == second[key] for key in context_keys)


def _snapshot_structure_issues(
    snapshot: dict[str, Any],
    label: str,
) -> tuple[str, ...]:
    issues: list[str] = []
    if not snapshot["seatMapContextVisible"]:
        issues.append(
            f"{label} could not link the visible coach selector and seat map "
            "to the exact train/class result."
        )
    if not snapshot["coachControlVisible"]:
        issues.append(f"{label} has no visible coach selector.")
    if snapshot["emptyStateVisible"]:
        if snapshot["seatButtons"]:
            issues.append(
                f"{label} reports an empty coach while seat buttons are visible."
            )
    else:
        if snapshot["floorCount"] <= 0:
            issues.append(f"{label} has no visible seat-map floor.")
        if not snapshot["seatButtons"]:
            issues.append(f"{label} has no visible seat buttons.")
    return tuple(issues)


def _reconcile_seat_observations(
    first: tuple[SeatMapSeat, ...],
    second: tuple[SeatMapSeat, ...],
) -> tuple[tuple[SeatMapSeat, ...], bool]:
    """Keep only seats whose identity and state agree in both snapshots."""
    first_by_id: dict[str, list[SeatMapSeat]] = {}
    second_by_id: dict[str, list[SeatMapSeat]] = {}
    first_unidentified: dict[str | None, int] = {}
    second_unidentified: dict[str | None, int] = {}
    consistent = True

    for seats, indexed, unidentified in (
        (first, first_by_id, first_unidentified),
        (second, second_by_id, second_unidentified),
    ):
        for seat in seats:
            if seat.seat_id is None:
                unidentified[seat.coach] = unidentified.get(seat.coach, 0) + 1
            else:
                indexed.setdefault(seat.seat_id.casefold(), []).append(seat)

    reconciled: list[SeatMapSeat] = []
    all_ids = sorted(set(first_by_id) | set(second_by_id))
    for seat_id in all_ids:
        first_records = first_by_id.get(seat_id, [])
        second_records = second_by_id.get(seat_id, [])
        if len(first_records) != 1 or len(second_records) != 1:
            consistent = False
            exemplar = (first_records or second_records)[0]
            reconciled.append(_unknown_seat(exemplar))
            continue

        before = first_records[0]
        after = second_records[0]
        if (
            before.coach != after.coach
            or before.enabled != after.enabled
            or before.status is not after.status
        ):
            consistent = False
            reconciled.append(_unknown_seat(after))
        else:
            reconciled.append(after)

    if first_unidentified or second_unidentified:
        consistent = False
    for coach in sorted(
        set(first_unidentified) | set(second_unidentified),
        key=lambda value: value or "",
    ):
        count = max(
            first_unidentified.get(coach, 0),
            second_unidentified.get(coach, 0),
        )
        reconciled.extend(
            SeatMapSeat(
                coach=coach,
                seat_id=None,
                enabled=None,
                status=SeatStatus.UNKNOWN,
            )
            for _ in range(count)
        )
    return tuple(reconciled), consistent


def assess_coach_coverage(
    options: tuple[CoachOption, ...],
    summaries: tuple[CoachSeatSummary, ...],
    fully_observed_coaches: set[str] | None = None,
    explicitly_empty_coaches: set[str] | None = None,
    unreadable_coaches: set[str] | None = None,
    inspection_reasons: dict[str, str] | None = None,
) -> tuple[CoachCoverage, ...]:
    observed = {
        coach.upper()
        for coach in (fully_observed_coaches or set())
    }
    empty = {
        coach.upper()
        for coach in (explicitly_empty_coaches or set())
    }
    unreadable = {
        coach.upper()
        for coach in (unreadable_coaches or set())
    }
    reasons = {
        coach.upper(): reason
        for coach, reason in (inspection_reasons or {}).items()
    }
    summary_by_coach = {
        summary.coach.upper(): summary
        for summary in summaries
    }
    coverage: list[CoachCoverage] = []
    for option in options:
        coach = option.coach.upper()
        summary = summary_by_coach.get(coach)
        if coach in unreadable:
            coverage.append(
                CoachCoverage(
                    coach,
                    CoachInspectionState.UNREADABLE,
                    reasons.get(
                        coach,
                        "The coach was selected, but its seat map could not be read reliably.",
                    ),
                )
            )
            continue
        if coach not in observed:
            coverage.append(
                CoachCoverage(
                    coach,
                    CoachInspectionState.UNINSPECTED,
                    reasons.get(
                        coach,
                        "The coach was listed but its seat DOM was not explicitly inspected.",
                    ),
                )
            )
            continue
        if summary is None:
            coverage.append(
                CoachCoverage(
                    coach,
                    CoachInspectionState.UNREADABLE,
                    "The coach was inspected, but no readable seat summary was produced.",
                )
            )
            continue
        if summary.unknown_count:
            coverage.append(
                CoachCoverage(
                    coach,
                    CoachInspectionState.CONFLICTING,
                    "The coach contains unknown or conflicting seat observations.",
                )
            )
            continue
        if coach in empty and not summary.seats:
            coverage.append(
                CoachCoverage(
                    coach,
                    CoachInspectionState.GENUINELY_EMPTY,
                    "The coach was fully inspected and has no visible seats.",
                )
            )
            continue
        coverage.append(
            CoachCoverage(
                coach,
                CoachInspectionState.FULLY_INSPECTED,
                "The coach seat list was explicitly inspected.",
            )
        )
    return tuple(coverage)


def _coach_summaries(
    seats: tuple[SeatMapSeat, ...],
    options: tuple[CoachOption, ...],
) -> tuple[CoachSeatSummary, ...]:
    option_by_coach = {option.coach: option for option in options}
    coaches = set(option_by_coach)
    coaches.update(seat.coach for seat in seats if seat.coach is not None)
    summaries: list[CoachSeatSummary] = []
    for coach in sorted(coaches):
        coach_seats = [
            seat for seat in seats
            if seat.coach == coach
        ]
        unique_by_id: dict[str, SeatMapSeat] = {}
        unidentified_seats: list[SeatMapSeat] = []
        for seat in coach_seats:
            if seat.seat_id is not None:
                unique_by_id.setdefault(seat.seat_id.casefold(), seat)
            else:
                unidentified_seats.append(seat)
        unique_seats = tuple(unique_by_id.values()) + tuple(unidentified_seats)
        option = option_by_coach.get(coach)
        counts = {
            status: sum(seat.status is status for seat in unique_seats)
            for status in SeatStatus
        }
        available_count = counts[SeatStatus.AVAILABLE]
        displayed_count = option.displayed_seat_count if option else None
        summaries.append(
            CoachSeatSummary(
                coach=coach,
                displayed_seat_count=displayed_count,
                seats=unique_seats,
                available_count=available_count,
                unavailable_count=counts[SeatStatus.UNAVAILABLE],
                booked_count=counts[SeatStatus.BOOKED],
                selected_count=counts[SeatStatus.SELECTED],
                in_progress_count=counts[SeatStatus.IN_PROGRESS],
                unknown_count=counts[SeatStatus.UNKNOWN],
                count_mismatch=(
                    displayed_count is not None
                    and displayed_count != available_count
                ),
            )
        )
    return tuple(summaries)


def _recommendation_for_inspection(
    train_name: str,
    journey_date: str | None,
    travel_class: str,
    seats: tuple[SeatMapSeat, ...],
    coverage: tuple[CoachCoverage, ...],
    passenger_count: int = 4,
) -> tuple[bool, SeatRecommendation | None, str]:
    records = [
        SeatRecord(
            train=train_name,
            journey_date=journey_date or "",
            travel_class=travel_class,
            coach=seat.coach,
            seat_id=seat.seat_id,
            available=seat.status is SeatStatus.AVAILABLE,
            status=seat.status,
        )
        for seat in seats
        if seat.coach is not None and seat.seat_id is not None
    ]
    coach_coverage_complete = bool(coverage) and all(
        item.state in {
            CoachInspectionState.FULLY_INSPECTED,
            CoachInspectionState.GENUINELY_EMPTY,
        }
        for item in coverage
    )
    if not journey_date:
        return (
            coach_coverage_complete,
            None,
            "Journey date was not verified; no seat recommendation was made.",
        )
    if not coach_coverage_complete:
        failed_coaches = tuple(
            f"{item.coach} ({item.state.value}): {item.reason}"
            for item in coverage
            if item.state not in {
                CoachInspectionState.FULLY_INSPECTED,
                CoachInspectionState.GENUINELY_EMPTY,
            }
        )
        details = (
            " Failed coach coverage: " + "; ".join(failed_coaches) + "."
            if failed_coaches
            else ""
        )
        return (
            False,
            None,
            "Some coaches were not inspected reliably. No seat "
            f"recommendation was made.{details}",
        )

    recommendation = recommend_four_seats(
        records,
        train_name,
        journey_date,
        travel_class,
        passenger_count,
    )
    if recommendation.status is RecommendationStatus.INVALID_SEAT_MAP:
        return (
            coach_coverage_complete,
            None,
            "Seat records conflict or are malformed; no recommendation was made.",
        )
    return coach_coverage_complete, recommendation, recommendation.explanation


def inspect_visible_coach_maps(
    page: Page,
    coach_options: tuple[CoachOption, ...],
) -> tuple[CoachMapObservation, ...]:
    """Inspect listed native coach options and restore the original selection."""
    if not hasattr(page, "locator"):
        return ()

    controls = page.locator("select, [role='combobox']")
    control = None
    for index in range(controls.count()):
        candidate = controls.nth(index)
        label = candidate.evaluate(
            """element => {
              const labels = element.labels
                ? Array.from(element.labels).map(label => label.innerText || '')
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
        if "select coach" in str(label).casefold():
            control = candidate
            break
    if control is None:
        return ()

    if control.evaluate("element => element.tagName") != "SELECT":
        return ()
    original = control.input_value()
    observations: list[CoachMapObservation] = []
    try:
        for option in coach_options:
            option_label = (
                f"{option.coach} - {option.displayed_seat_count} Seat(s)"
                if option.displayed_seat_count is not None
                else option.coach
            )
            try:
                control.select_option(label=option_label)
                page.wait_for_function(
                    """expectedCoach => {
                      const control = Array.from(document.querySelectorAll('select'))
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
                    arg=option.coach,
                    timeout=3_000,
                )
            except (PlaywrightError, PlaywrightTimeoutError):
                observations.append(
                    CoachMapObservation(
                        option.coach,
                        CoachInspectionState.UNINSPECTED,
                        None,
                        "The selector did not confirm this coach before the timeout.",
                    )
                )
                continue
            try:
                page.wait_for_function(
                    r"""expectedCoach => {
                      const visible = element => {
                        const style = getComputedStyle(element);
                        return !!element.getClientRects().length &&
                          style.visibility !== 'hidden' &&
                          style.display !== 'none';
                      };
                      const clean = element =>
                        (element.innerText || element.textContent || '')
                          .trim().replace(/\s+/g, ' ');
                      const control = Array.from(
                        document.querySelectorAll('select')
                      ).find(element => {
                        const labels = element.labels
                          ? Array.from(element.labels).map(item =>
                              item.innerText || '')
                          : [];
                        return (element.getAttribute('aria-label') ||
                          labels[0] || element.getAttribute('name') ||
                          element.id || '').toLowerCase()
                            .includes('select coach');
                      });
                      if (!control || !control.selectedOptions.length ||
                          !visible(control)) return false;
                      const selected = clean(control.selectedOptions[0]);
                      const selectedMatch = selected.match(
                        /^([A-Z][A-Z0-9_-]*)/i);
                      if (!selectedMatch ||
                          selectedMatch[1].toUpperCase() !== expectedCoach) {
                        return false;
                      }
                      const roots = Array.from(document.querySelectorAll(
                        '.seat-layout-view')).filter(visible);
                      if (roots.length !== 1) return false;
                      const root = roots[0];
                      const coachLabel = Array.from(root.querySelectorAll(
                        'span, div, p, small')).filter(visible)
                        .map(clean).map(text => text.match(
                          /^COACH\s*:\s*([A-Z][A-Z0-9_-]*)$/i))
                        .find(Boolean);
                      if (coachLabel &&
                          coachLabel[1].toUpperCase() !== expectedCoach) {
                        return false;
                      }
                      const buttons = Array.from(root.querySelectorAll(
                        '[id^="floor-"] button, [id^="floor-"] [role="button"]'
                      )).filter(visible);
                      const empty = Array.from(root.querySelectorAll(
                        '[role="status"], p, span, div')).filter(visible)
                        .some(element => [
                          'no seats in this coach',
                          'this coach has no seats',
                          'no seat map available for this coach',
                        ].includes(clean(element).toLowerCase()));
                      if (empty) return buttons.length === 0;
                      if (buttons.length === 0) return false;
                      return buttons.every(button => {
                        const label = button.getAttribute('aria-label') ||
                          clean(button) || button.getAttribute('title') || '';
                        const match = label.match(
                          /(?:^|\s)([A-Z][A-Z0-9_-]*)-\d+(?:\s|$)/i);
                        return !!match &&
                          match[1].toUpperCase() === expectedCoach;
                      });
                    }""",
                    arg=option.coach,
                    timeout=5_000,
                )
            except (PlaywrightError, PlaywrightTimeoutError):
                observations.append(
                    CoachMapObservation(
                        option.coach,
                        CoachInspectionState.UNREADABLE,
                        None,
                        "The visible seat map did not finish updating to this "
                        "coach or expose uniquely labeled seats.",
                    )
                )
                continue
            first = page.evaluate(
                _VISIBLE_SEAT_MAP_DOM_SCRIPT,
                TRAIN_SEARCH_RESULT_SELECTOR,
            )
            second = page.evaluate(
                _VISIBLE_SEAT_MAP_DOM_SCRIPT,
                TRAIN_SEARCH_RESULT_SELECTOR,
            )
            if not _valid_snapshot(first) or not _valid_snapshot(second):
                observations.append(
                    CoachMapObservation(
                        option.coach,
                        CoachInspectionState.UNREADABLE,
                        None,
                        "The seat-map DOM snapshot did not have the expected structure.",
                    )
                )
                continue
            expected_coach = option.coach.upper()
            first_selected = (
                _coach_from_label(first["selectedCoachLabel"])
                or _coach_from_label(first["coachLabel"])
            )
            second_selected = (
                _coach_from_label(second["selectedCoachLabel"])
                or _coach_from_label(second["coachLabel"])
            )
            if (
                first_selected != expected_coach
                or second_selected != expected_coach
                or not _seat_map_context_matches(first, second)
                or first["seatButtons"] != second["seatButtons"]
            ):
                observations.append(
                    CoachMapObservation(
                        option.coach,
                        CoachInspectionState.UNREADABLE,
                        None,
                        "The selected coach, seat-map context, or seat list "
                        "changed between the two snapshots.",
                    )
                )
                continue
            seat_records = _seat_observations(second, expected_coach)
            if second["emptyStateVisible"]:
                if not seat_records:
                    observations.append(
                        CoachMapObservation(
                            option.coach,
                            CoachInspectionState.GENUINELY_EMPTY,
                            second,
                        )
                    )
                else:
                    observations.append(
                        CoachMapObservation(
                            option.coach,
                            CoachInspectionState.UNREADABLE,
                            None,
                            "The coach reported no seats while seat buttons "
                            "were visible.",
                        )
                    )
                continue
            if (
                second["floorCount"] > 0
                and second["seatButtons"]
                and all(
                    seat.coach == expected_coach and seat.seat_id is not None
                    for seat in seat_records
                )
            ):
                observations.append(
                    CoachMapObservation(
                        option.coach,
                        CoachInspectionState.FULLY_INSPECTED,
                        second,
                    )
                )
            else:
                observations.append(
                    CoachMapObservation(
                        option.coach,
                        CoachInspectionState.UNREADABLE,
                        None,
                        "The coach did not expose a complete readable seat list.",
                    )
                )
    finally:
        try:
            control.select_option(value=original)
            page.wait_for_function(
                """originalValue => {
                  const control = Array.from(document.querySelectorAll('select'))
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
                  return !!control && control.value === originalValue;
                }""",
                arg=original,
                timeout=3_000,
            )
        except (PlaywrightError, PlaywrightTimeoutError) as error:
            raise RuntimeError(
                "Could not restore the original visible coach selection."
            ) from error
    return tuple(observations)


def inspect_seat_map_page(
    page: Page,
    *,
    requested_train: str | None = None,
    requested_class: str | None = None,
    journey_date: str | None = None,
    booking: BookingInspection | None = None,
    book_now_clicked: bool = False,
    passenger_count: int = 4,
) -> SeatMapInspection:
    """Inspect visible maps, changing only the coach selector when needed."""
    url = page.url
    if not _is_exact_official_origin(url):
        return _stopped_inspection(
            "",
            SeatMapInspectionStatus.NOT_OFFICIAL,
            "Stopped safely: page is not the exact official HTTPS origin.",
        )
    if not requested_class or not requested_class.strip():
        return _stopped_inspection(
            _safe_url(url),
            SeatMapInspectionStatus.CONTEXT_REQUIRED,
            "Specify the class opened manually so its result-card eligibility "
            "can be verified before inspecting seats.",
            official_site=True,
        )

    if booking is None:
        booking = inspect_booking_page(page)
    if not booking.inspected:
        status = (
            SeatMapInspectionStatus.NOT_OFFICIAL
            if not booking.official_site
            else SeatMapInspectionStatus.LOGIN_NOT_VERIFIED
        )
        return _stopped_inspection(
            booking.url,
            status,
            "Stopped safely: the existing official-site and login gate did not pass.",
            official_site=booking.official_site,
            login_status=booking.login_status,
        )

    target = _eligible_result_class(
        booking,
        requested_train,
        requested_class,
        book_now_clicked=book_now_clicked,
        passenger_count=passenger_count,
    )
    if target is None:
        return _stopped_inspection(
            booking.url,
            SeatMapInspectionStatus.AMBIGUOUS_CONTEXT,
            "The requested train/class did not identify exactly one visible result.",
            official_site=True,
            login_status=booking.login_status,
        )

    (
        selected_train,
        selected_class,
        eligibility,
        displayed_class_availability,
    ) = target
    if eligibility is not SeatMapEligibility.READY_FOR_MANUAL_INSPECTION:
        return _stopped_inspection(
            booking.url,
            SeatMapInspectionStatus.CLASS_NOT_ELIGIBLE,
            f"Seat-map inspection skipped: class eligibility is "
            f"{eligibility.value}.",
            official_site=True,
            login_status=booking.login_status,
            eligibility=eligibility,
            displayed_class_availability=displayed_class_availability,
        )

    snapshot = page.evaluate(
        _VISIBLE_SEAT_MAP_DOM_SCRIPT,
        TRAIN_SEARCH_RESULT_SELECTOR,
    )
    if not _valid_snapshot(snapshot):
        return _stopped_inspection(
            booking.url,
            SeatMapInspectionStatus.UNEXPECTED_DOM,
            "Stopped safely: visible seat-map DOM had an unexpected structure.",
            official_site=True,
            login_status=booking.login_status,
            eligibility=eligibility,
            displayed_class_availability=displayed_class_availability,
        )

    seat_map_visible = (
        snapshot["headingVisible"]
        or snapshot["coachControlVisible"]
        or snapshot["floorCount"] > 0
    )
    if not seat_map_visible:
        return _stopped_inspection(
            booking.url,
            SeatMapInspectionStatus.NOT_VISIBLE,
            "No visible seat-map interface was found; results-only page left unchanged.",
            official_site=True,
            login_status=booking.login_status,
            eligibility=eligibility,
            displayed_class_availability=displayed_class_availability,
        )

    confirmation_snapshot = page.evaluate(
        _VISIBLE_SEAT_MAP_DOM_SCRIPT,
        TRAIN_SEARCH_RESULT_SELECTOR,
    )
    if (
        not _valid_snapshot(confirmation_snapshot)
        or not (
            confirmation_snapshot["headingVisible"]
            or confirmation_snapshot["coachControlVisible"]
            or confirmation_snapshot["floorCount"] > 0
        )
    ):
        return _stopped_inspection(
            booking.url,
            SeatMapInspectionStatus.INCOMPLETE,
            "The seat map changed or disappeared between read-only snapshots; "
            "no recommendation was made.",
            official_site=True,
            login_status=booking.login_status,
            eligibility=eligibility,
            displayed_class_availability=displayed_class_availability,
        )

    options = _coach_options(confirmation_snapshot)
    if not _coach_options_are_reliable(confirmation_snapshot):
        return _stopped_inspection(
            booking.url,
            SeatMapInspectionStatus.INCOMPLETE,
            "Coach options were missing, duplicated, or unreadable; coach "
            "coverage cannot be established.",
            official_site=True,
            login_status=booking.login_status,
            eligibility=eligibility,
            displayed_class_availability=displayed_class_availability,
        )
    navigation_observations: tuple[CoachMapObservation, ...] = ()
    if hasattr(page, "locator"):
        navigation_observations = inspect_visible_coach_maps(page, options)
    selected_coach = _coach_from_label(
        confirmation_snapshot["selectedCoachLabel"]
    )
    if selected_coach is None:
        selected_coach = _coach_from_label(confirmation_snapshot["coachLabel"])
    first_selected_coach = _coach_from_label(snapshot["selectedCoachLabel"])
    if first_selected_coach is None:
        first_selected_coach = _coach_from_label(snapshot["coachLabel"])
    first_seats = _seat_observations(snapshot, first_selected_coach)
    second_seats = _seat_observations(confirmation_snapshot, selected_coach)
    seats, seat_states_consistent = _reconcile_seat_observations(
        first_seats,
        second_seats,
    )
    navigation_coaches: set[str] = set()
    empty_coaches: set[str] = set()
    unreadable_coaches = {
        item.coach
        for item in navigation_observations
        if item.state is CoachInspectionState.UNREADABLE
    }
    inspection_reasons = {
        item.coach: item.reason
        for item in navigation_observations
        if item.reason
    }
    navigation_snapshots = tuple(
        item.snapshot
        for item in navigation_observations
        if item.snapshot is not None
    )
    if navigation_snapshots:
        merged_by_id: dict[str, SeatMapSeat] = {
            seat.seat_id.casefold(): seat
            for seat in seats
            if seat.seat_id is not None
        }
        unidentified: list[SeatMapSeat] = []
        navigation_consistent = True
        for coach_snapshot in navigation_snapshots:
            snapshot_coach = _coach_from_label(
                coach_snapshot["selectedCoachLabel"]
            ) or _coach_from_label(coach_snapshot["coachLabel"])
            if snapshot_coach:
                navigation_coaches.add(snapshot_coach)
                if coach_snapshot["emptyStateVisible"]:
                    empty_coaches.add(snapshot_coach)
            snapshot_seats = _seat_observations(coach_snapshot, snapshot_coach)
            snapshot_seat_ids: set[str] = set()
            duplicate_seat_ids: set[str] = set()
            for seat in snapshot_seats:
                if seat.seat_id is None:
                    continue
                seat_key = seat.seat_id.casefold()
                if seat_key in snapshot_seat_ids:
                    duplicate_seat_ids.add(seat_key)
                snapshot_seat_ids.add(seat_key)
            if duplicate_seat_ids:
                navigation_consistent = False
            for seat in snapshot_seats:
                if seat.seat_id is None:
                    unidentified.append(seat)
                    navigation_consistent = False
                    continue
                existing = merged_by_id.get(seat.seat_id.casefold())
                if seat.seat_id.casefold() in duplicate_seat_ids:
                    merged_by_id[seat.seat_id.casefold()] = _unknown_seat(seat)
                    continue
                if existing is not None and (
                    existing.coach != seat.coach
                    or existing.status is not seat.status
                ):
                    merged_by_id[seat.seat_id.casefold()] = _unknown_seat(seat)
                    navigation_consistent = False
                elif existing is None:
                    merged_by_id[seat.seat_id.casefold()] = seat
        seats = tuple(merged_by_id.values()) + tuple(unidentified)
        seat_states_consistent = seat_states_consistent and navigation_consistent
    structure_consistent = _seat_map_context_matches(
        snapshot,
        confirmation_snapshot,
    )
    consistency_verified = seat_states_consistent and structure_consistent
    summaries = _coach_summaries(seats, options)
    initial_coach = selected_coach or first_selected_coach
    initial_seats = _seat_observations(confirmation_snapshot, initial_coach)
    if (
        initial_coach
        and confirmation_snapshot["seatButtons"]
        and all(
            seat.coach == initial_coach and seat.seat_id is not None
            for seat in initial_seats
        )
    ):
        navigation_coaches.add(initial_coach)
    coach_coverage = assess_coach_coverage(
        options,
        summaries,
        navigation_coaches,
        empty_coaches,
        unreadable_coaches,
        inspection_reasons,
    )
    structural_issues = (
        *_snapshot_structure_issues(snapshot, "Initial snapshot"),
        *_snapshot_structure_issues(
            confirmation_snapshot,
            "Confirmation snapshot",
        ),
    )
    complete = not structural_issues

    map_train = snapshot["trainName"]
    confirmed_train = confirmation_snapshot["trainName"]
    if normalize_train_name(map_train or "") != normalize_train_name(
        confirmed_train or ""
    ):
        consistency_verified = False
    if not map_train:
        map_train = confirmed_train
    if map_train and normalize_train_name(map_train) != normalize_train_name(
        selected_train
    ):
        return _stopped_inspection(
            booking.url,
            SeatMapInspectionStatus.AMBIGUOUS_CONTEXT,
            f"The visible seat-map train {map_train!r} does not match the "
            f"requested result train {selected_train!r}.",
            official_site=True,
            login_status=booking.login_status,
            eligibility=eligibility,
            displayed_class_availability=displayed_class_availability,
        )
    map_class = snapshot["travelClass"]
    confirmed_class = confirmation_snapshot["travelClass"]
    if map_class != confirmed_class:
        consistency_verified = False
    if not map_class:
        map_class = confirmed_class
    if map_class and (
        map_class.strip().casefold()
        != selected_class.strip().casefold()
    ):
        return _stopped_inspection(
            booking.url,
            SeatMapInspectionStatus.AMBIGUOUS_CONTEXT,
            "The visible seat map class conflicts with the requested class.",
            official_site=True,
            login_status=booking.login_status,
            eligibility=eligibility,
            displayed_class_availability=displayed_class_availability,
        )

    selected_date = _journey_date_from_page(url, journey_date)
    map_dates = (
        snapshot["journeyDateLabel"],
        confirmation_snapshot["journeyDateLabel"],
    )
    observable_dates = [
        value.strip()
        for value in map_dates
        if isinstance(value, str) and value.strip()
    ]
    page_date = _journey_date_from_page(url, None)
    page_date_parts = _date_parts(page_date) if page_date else None
    page_date_has_year = (
        page_date_parts is not None and page_date_parts[0] is not None
    )
    observable_date_parts = [
        _date_parts(observable_date) for observable_date in observable_dates
    ]
    date_context_unverified = (
        not page_date_has_year
        and (
            not observable_date_parts
            or any(
                parts is None or parts[0] is None
                for parts in observable_date_parts
            )
        )
    )
    if (
        not selected_date
        or date_context_unverified
        or any(
            not _dates_match(selected_date, observable_date)
            for observable_date in observable_dates
        )
    ):
        return _stopped_inspection(
            booking.url,
            SeatMapInspectionStatus.AMBIGUOUS_CONTEXT,
            "The visible seat map journey date conflicts with or cannot be "
            "cross-checked against the requested date.",
            official_site=True,
            login_status=booking.login_status,
            eligibility=eligibility,
            displayed_class_availability=displayed_class_availability,
        )
    train_name = map_train or selected_train
    consistency_warning = None
    if not consistency_verified:
        consistency_warning = (
            "Seat state or map context changed between the two local read-only "
            "snapshots. Conflicting or unpaired seats are UNKNOWN; no "
            "recommendation was made."
        )
    if complete and consistency_verified:
        coach_coverage_complete, recommendation, recommendation_message = (
            _recommendation_for_inspection(
                train_name,
                selected_date,
                selected_class,
                seats,
                coach_coverage,
                passenger_count,
            )
        )
    else:
        coach_coverage_complete = bool(coach_coverage) and all(
            item.state in {
                CoachInspectionState.FULLY_INSPECTED,
                CoachInspectionState.GENUINELY_EMPTY,
            }
            for item in coach_coverage
        )
        recommendation = None
        recommendation_message = "No recommendation was made."
    observed_available_seat_count = sum(
        summary.available_count for summary in summaries
    )
    availability_mismatch = (
        displayed_class_availability != observed_available_seat_count
        if displayed_class_availability is not None
        else None
    )
    availability_warning = None
    if availability_mismatch:
        availability_warning = (
            f"Displayed class-level maximum (coarse indicator, "
            f"{displayed_class_availability}) "
            f"differs from {observed_available_seat_count} AVAILABLE seats in "
            "the inspected map. This is informational and does not override "
            "individual seat states; concurrent updates may change either count."
        )
    if not complete:
        status = SeatMapInspectionStatus.INCOMPLETE
        message = (
            "Seat-map structure was incomplete; no recommendation was made. "
            + " ".join(structural_issues)
        )
    else:
        status = SeatMapInspectionStatus.INSPECTED
        message = "Read-only seat-map inspection completed. " + recommendation_message
    warnings = [
        warning
        for warning in (consistency_warning, availability_warning)
        if warning is not None
    ]
    if warnings:
        message += " " + " ".join(warnings)

    return SeatMapInspection(
        url=booking.url,
        status=status,
        official_site=True,
        login_status=booking.login_status,
        inspected=True,
        seat_map_visible=True,
        complete=complete,
        train_name=train_name,
        journey_date=selected_date,
        travel_class=selected_class,
        travel_class_source=(
            "seat-map DOM"
            if map_class
            else "user-specified; matched to an eligible visible result class"
        ),
        coach_control_visible=confirmation_snapshot["coachControlVisible"],
        visible_legend=tuple(confirmation_snapshot["legend"]),
        coach_options=options,
        selected_coach=selected_coach,
        coaches=summaries,
        seats=seats,
        coach_coverage_complete=coach_coverage_complete,
        class_eligibility=eligibility,
        displayed_class_availability=displayed_class_availability,
        observed_available_seat_count=observed_available_seat_count,
        availability_mismatch=availability_mismatch,
        consistency_verified=consistency_verified,
        consistency_warning=consistency_warning,
        recommendation=recommendation,
        message=message,
        observed_at=datetime.now(timezone.utc),
        coach_coverage=coach_coverage,
    )


def inspect_current_seat_map(
    *,
    requested_train: str | None = None,
    requested_class: str | None = None,
    journey_date: str | None = None,
    passenger_count: int = 4,
) -> SeatMapInspection:
    """Inspect the current CDP page without navigating or interacting."""
    with connected_edge_page() as page:
        return inspect_seat_map_page(
            page,
            requested_train=requested_train,
            requested_class=requested_class,
            journey_date=journey_date,
            passenger_count=passenger_count,
        )
