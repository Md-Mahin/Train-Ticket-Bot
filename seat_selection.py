"""Pure configurable seat recommendations for a separately verified map."""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum


REQUIRED_SEAT_COUNT = 4
_DISPLAYED_COUNT_PATTERN = re.compile(
    r"(?:available tickets(?:\s*\(counter\s*\+\s*online\))?\s*:?\s*)?(\d+)",
    re.IGNORECASE,
)
_SEAT_ID_PATTERN = re.compile(
    r"^[A-Z0-9][A-Z0-9_-]*$",
    re.IGNORECASE,
)


class SeatMapEligibility(Enum):
    UNKNOWN_AVAILABILITY = "unknown_availability"
    ZERO_AVAILABILITY = "zero_availability"
    FEWER_THAN_REQUIRED = "fewer_than_four"
    FEWER_THAN_FOUR = "fewer_than_four"
    NO_ENABLED_BOOK_NOW = "no_enabled_book_now"
    READY_FOR_MANUAL_INSPECTION = "ready_for_manual_inspection"


class SeatStatus(Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    SELECTED = "selected"
    IN_PROGRESS = "in_progress"
    BOOKED = "booked"
    UNKNOWN = "unknown"


_SEAT_STATUS_CLASS_LABELS = {
    "seat-available": "Available",
    "sleeper-available": "Available",
    "seat-unavailable": "Unavailable",
    "sleeper-unavailable": "Unavailable",
    "seat-selected": "Selected",
    "sleeper-selected": "Selected",
    "seat-progress": "In Progress",
    "seat-in-progress": "In Progress",
    "sleeper-progress": "In Progress",
    "seat-booked": "Booked",
    "sleeper-booked": "Booked",
}


def merge_seat_status_evidence(
    explicit_status: str | None,
    class_names: Iterable[str] = (),
) -> tuple[str | None, bool]:
    """Merge readable status and exact Railway CSS status classes fail-closed."""
    status_by_label = {
        "available": "Available",
        "unavailable": "Unavailable",
        "selected": "Selected",
        "in progress": "In Progress",
        "booked": "Booked",
    }
    observed: set[str] = set()
    if isinstance(explicit_status, str):
        normalized = " ".join(
            explicit_status.replace("_", " ")
            .replace("-", " ")
            .casefold()
            .split()
        )
        label = status_by_label.get(normalized)
        if label is not None:
            observed.add(label)

    for class_name in class_names:
        if isinstance(class_name, str):
            label = _SEAT_STATUS_CLASS_LABELS.get(class_name.strip().casefold())
            if label is not None:
                observed.add(label)

    if observed == {"Available", "Selected"}:
        return "Selected", False
    if len(observed) > 1:
        return None, True
    if observed:
        return next(iter(observed)), False
    return explicit_status, False


class RecommendationStatus(Enum):
    SINGLE_COACH = "single_coach"
    ADJACENT_SEATS = "adjacent_seats"
    MULTIPLE_COACHES = "multiple_coaches"
    INSUFFICIENT_AVAILABILITY = "insufficient_availability"
    INVALID_SEAT_MAP = "invalid_seat_map"


@dataclass(frozen=True)
class SeatRecord:
    train: str
    journey_date: str
    travel_class: str
    coach: str
    seat_id: str
    available: bool
    status: SeatStatus | None = None


@dataclass(frozen=True)
class RecommendedSeat:
    coach: str
    seat_id: str


@dataclass(frozen=True)
class SeatRecommendation:
    status: RecommendationStatus
    train: str
    journey_date: str
    travel_class: str
    seats: tuple[RecommendedSeat, ...]
    available_count: int
    explanation: str


def parse_displayed_availability_count(
    displayed_availability: str | None,
) -> int | None:
    """Parse a visible ticket count without treating unreadable text as zero."""
    if displayed_availability is None:
        return None

    match = _DISPLAYED_COUNT_PATTERN.fullmatch(displayed_availability.strip())
    if match is None:
        return None
    return int(match.group(1))


def assess_seat_map_eligibility(
    displayed_availability: str | None,
    book_now_enabled: bool,
    passenger_count: int = REQUIRED_SEAT_COUNT,
) -> SeatMapEligibility:
    """Gate manual seat-map review against the requested passenger count.

    Displayed ticket counts do not establish how many seats are selectable in
    the coach map.
    """
    if type(passenger_count) is not int or not 1 <= passenger_count <= 4:
        return SeatMapEligibility.UNKNOWN_AVAILABILITY

    count = parse_displayed_availability_count(displayed_availability)
    if count is None:
        return SeatMapEligibility.UNKNOWN_AVAILABILITY

    if count == 0:
        return SeatMapEligibility.ZERO_AVAILABILITY
    if count < passenger_count:
        return SeatMapEligibility.FEWER_THAN_REQUIRED
    if not book_now_enabled:
        return SeatMapEligibility.NO_ENABLED_BOOK_NOW
    return SeatMapEligibility.READY_FOR_MANUAL_INSPECTION


def _normalized(value: str) -> str:
    return value.strip().casefold()


def classify_seat_button_state(
    enabled: bool | None,
    explicit_status: str | SeatStatus | None = None,
) -> SeatStatus:
    """Classify a seat without interacting with its button."""
    if isinstance(explicit_status, SeatStatus):
        status = explicit_status
    elif isinstance(explicit_status, str):
        normalized_status = " ".join(
            explicit_status.replace("_", " ").replace("-", " ").casefold().split()
        )
        status_by_label = {
            "available": SeatStatus.AVAILABLE,
            "unavailable": SeatStatus.UNAVAILABLE,
            "selected": SeatStatus.SELECTED,
            "in progress": SeatStatus.IN_PROGRESS,
            "booked": SeatStatus.BOOKED,
        }
        status = status_by_label.get(normalized_status, SeatStatus.UNKNOWN)
    else:
        status = SeatStatus.UNKNOWN

    if not isinstance(enabled, bool):
        return SeatStatus.UNKNOWN

    if status is SeatStatus.AVAILABLE:
        return SeatStatus.AVAILABLE if enabled else SeatStatus.UNKNOWN
    if status is SeatStatus.UNAVAILABLE:
        return SeatStatus.UNAVAILABLE if not enabled else SeatStatus.UNKNOWN
    if status in {
        SeatStatus.SELECTED,
        SeatStatus.IN_PROGRESS,
        SeatStatus.BOOKED,
    }:
        return status if not enabled else SeatStatus.UNKNOWN
    if status is SeatStatus.UNKNOWN:
        return SeatStatus.AVAILABLE if enabled else SeatStatus.UNAVAILABLE
    return SeatStatus.UNKNOWN


def _as_record(record: object) -> SeatRecord | None:
    if isinstance(record, SeatRecord):
        values = {
            "train": record.train,
            "journey_date": record.journey_date,
            "travel_class": record.travel_class,
            "coach": record.coach,
            "seat_id": record.seat_id,
            "available": record.available,
            "status": record.status,
        }
        record_status = record.status
    elif isinstance(record, Mapping):
        values = record
        record_status = None
    else:
        return None

    text_fields = ("train", "journey_date", "travel_class", "coach", "seat_id")
    if any(
        not isinstance(values.get(field), str)
        or not values[field].strip()
        for field in text_fields
    ):
        return None

    if isinstance(record_status, SeatStatus):
        status = record_status
        available = values.get("available")
        if isinstance(available, bool) and (available != (status is SeatStatus.AVAILABLE)):
            status = SeatStatus.UNKNOWN
    else:
        enabled = values.get("enabled")
        disabled = values.get("disabled")
        available = values.get("available")
        if isinstance(enabled, bool):
            if isinstance(disabled, bool) and disabled == enabled:
                enabled = None
        elif isinstance(disabled, bool):
            enabled = not disabled
        elif isinstance(available, bool):
            enabled = available
        else:
            enabled = None

        status = classify_seat_button_state(
            enabled,
            values.get("status"),
        )

    return SeatRecord(
        train=values["train"].strip(),
        journey_date=values["journey_date"].strip(),
        travel_class=values["travel_class"].strip(),
        coach=values["coach"].strip(),
        seat_id=values["seat_id"].strip(),
        available=status is SeatStatus.AVAILABLE,
        status=status,
    )


def _recommendation(
    status: RecommendationStatus,
    train: str,
    journey_date: str,
    travel_class: str,
    seats: tuple[RecommendedSeat, ...],
    available_count: int,
    explanation: str,
) -> SeatRecommendation:
    return SeatRecommendation(
        status=status,
        train=train,
        journey_date=journey_date,
        travel_class=travel_class,
        seats=seats,
        available_count=available_count,
        explanation=explanation,
    )


def recommend_four_seats(
    seat_records: Iterable[SeatRecord | Mapping[str, object]],
    train: str,
    journey_date: str,
    travel_class: str,
    passenger_count: int = REQUIRED_SEAT_COUNT,
) -> SeatRecommendation:
    """Recommend the requested seat count from one train/date/class context.

    This function consumes only supplied seat-map records. It does not connect
    to a browser, infer seats from ticket counts, or select seats on a website.
    """
    if any(
        not isinstance(value, str) or not value.strip()
        for value in (train, journey_date, travel_class)
    ):
        return _recommendation(
            RecommendationStatus.INVALID_SEAT_MAP,
            train if isinstance(train, str) else "",
            journey_date if isinstance(journey_date, str) else "",
            travel_class if isinstance(travel_class, str) else "",
            (),
            0,
            "Invalid request context; no seats were recommended.",
        )

    if type(passenger_count) is not int or not 1 <= passenger_count <= 4:
        return _recommendation(
            RecommendationStatus.INVALID_SEAT_MAP,
            train.strip(),
            journey_date.strip(),
            travel_class.strip(),
            (),
            0,
            "Requested passenger count must be an integer from 1 to 4; "
            "no seats were recommended.",
        )

    if isinstance(seat_records, (str, bytes)) or not isinstance(
        seat_records, Iterable
    ):
        return _recommendation(
            RecommendationStatus.INVALID_SEAT_MAP,
            train,
            journey_date,
            travel_class,
            (),
            0,
            "Seat-map input is not a record collection; no seats were recommended.",
        )

    target = tuple(_normalized(value) for value in (train, journey_date, travel_class))
    unique_records: dict[tuple[str, str, str, str, str], SeatRecord] = {}
    seat_id_locations: dict[str, str] = {}
    for index, raw_record in enumerate(seat_records, start=1):
        record = _as_record(raw_record)
        if record is None:
            return _recommendation(
                RecommendationStatus.INVALID_SEAT_MAP,
                train,
                journey_date,
                travel_class,
                (),
                0,
                f"Malformed seat record at index {index}; no seats were recommended.",
            )

        record_context = tuple(
            _normalized(value)
            for value in (record.train, record.journey_date, record.travel_class)
        )
        if record_context != target:
            continue

        if (
            not _SEAT_ID_PATTERN.fullmatch(record.seat_id)
            or not record.coach.strip()
        ):
            return _recommendation(
                RecommendationStatus.INVALID_SEAT_MAP,
                train,
                journey_date,
                travel_class,
                (),
                0,
                f"Malformed seat or coach identifier at index {index}; "
                "no seats were recommended.",
            )

        seat_id_key = _normalized(record.seat_id)
        coach_key = _normalized(record.coach)
        previous_coach = seat_id_locations.get(seat_id_key)
        if previous_coach is not None and previous_coach != coach_key:
            return _recommendation(
                RecommendationStatus.INVALID_SEAT_MAP,
                train,
                journey_date,
                travel_class,
                (),
                0,
                "The same seat identifier appears in different coaches; "
                "no seats were recommended.",
            )
        seat_id_locations.setdefault(seat_id_key, coach_key)

        seat_key = (
            *record_context,
            _normalized(record.coach),
            _normalized(record.seat_id),
        )
        previous = unique_records.get(seat_key)
        if previous is not None and previous.status is not record.status:
            return _recommendation(
                RecommendationStatus.INVALID_SEAT_MAP,
                train,
                journey_date,
                travel_class,
                (),
                0,
                "Duplicate seat records disagree about availability; "
                "no seats were recommended.",
            )
        if previous is None:
            unique_records[seat_key] = record

    available_by_coach: dict[str, list[SeatRecord]] = {}
    coach_names: dict[str, str] = {}
    for record in unique_records.values():
        if not record.available:
            continue
        coach_key = _normalized(record.coach)
        coach_names.setdefault(coach_key, record.coach)
        available_by_coach.setdefault(coach_key, []).append(record)

    available_count = sum(
        len(seats) for seats in available_by_coach.values()
    )
    coach_order = sorted(
        available_by_coach,
        key=lambda key: (key, coach_names[key]),
    )
    for coach_key in coach_order:
        coach_seats = sorted(
            available_by_coach[coach_key],
            key=lambda seat: (_normalized(seat.seat_id), seat.seat_id),
        )
        if len(coach_seats) >= passenger_count:
            by_prefix: dict[str, list[tuple[int, SeatRecord]]] = {}
            for seat in coach_seats:
                match = re.fullmatch(r"^(.+?)[-_]?(\d+)$", seat.seat_id, re.I)
                if match:
                    prefix = _normalized(match.group(1))
                    by_prefix.setdefault(prefix, []).append(
                        (int(match.group(2)), seat)
                    )
            for prefix in sorted(by_prefix):
                numbered = sorted(by_prefix[prefix], key=lambda item: item[0])
                for index in range(len(numbered) - passenger_count + 1):
                    group = numbered[index:index + passenger_count]
                    numbers = [number for number, _ in group]
                    if numbers == list(range(numbers[0], numbers[0] + passenger_count)):
                        recommended = tuple(
                            RecommendedSeat(
                                coach=coach_names[coach_key],
                                seat_id=seat.seat_id,
                            )
                            for _, seat in group
                        )
                        return _recommendation(
                            RecommendationStatus.ADJACENT_SEATS,
                            train.strip(),
                            journey_date.strip(),
                            travel_class.strip(),
                            recommended,
                            available_count,
                            f"{passenger_count} consecutive available seat(s) "
                            "are available in one coach.",
                        )

            recommended = tuple(
                RecommendedSeat(coach=coach_names[coach_key], seat_id=seat.seat_id)
                for seat in coach_seats[:passenger_count]
            )
            return _recommendation(
                RecommendationStatus.SINGLE_COACH,
                train.strip(),
                journey_date.strip(),
                travel_class.strip(),
                recommended,
                available_count,
                f"One coach has at least {passenger_count} available seats; "
                f"{passenger_count} seat(s) from that coach are preferred.",
            )

    if available_count >= passenger_count:
        recommended_seats: list[RecommendedSeat] = []
        for coach_key in coach_order:
            coach_seats = sorted(
                available_by_coach[coach_key],
                key=lambda seat: (_normalized(seat.seat_id), seat.seat_id),
            )
            for seat in coach_seats:
                recommended_seats.append(
                    RecommendedSeat(
                        coach=coach_names[coach_key],
                        seat_id=seat.seat_id,
                    )
                )
                if len(recommended_seats) == passenger_count:
                    return _recommendation(
                        RecommendationStatus.MULTIPLE_COACHES,
                        train.strip(),
                        journey_date.strip(),
                        travel_class.strip(),
                        tuple(recommended_seats),
                        available_count,
                        f"No single coach has {passenger_count} available "
                        f"seats; {passenger_count} seats across multiple "
                        "coaches are recommended.",
                    )

    return _recommendation(
        RecommendationStatus.INSUFFICIENT_AVAILABILITY,
        train.strip(),
        journey_date.strip(),
        travel_class.strip(),
        (),
        available_count,
        f"Only {available_count} unique seats are available for this exact "
        f"train, journey date, and class; {passenger_count} are required.",
    )
