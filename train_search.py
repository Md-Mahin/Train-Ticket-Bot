from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
import re
from urllib.parse import urlsplit

from playwright.sync_api import (
    Error as PlaywrightError,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

from booking_config import BookingConfig
from booking_inspector import BookingInspection, TrainResult
from browser_manager import is_official_railway_page


class TrainMatchStatus(Enum):
    MATCHED = "matched"
    NOT_FOUND = "not_found"
    AMBIGUOUS = "ambiguous"


@dataclass(frozen=True)
class TrainMatch:
    status: TrainMatchStatus
    train: TrainResult | None
    message: str


def _same_date(first: str | None, journey_date: date) -> bool:
    if not first:
        return False

    explicit_year_formats = (
        "%d-%b-%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%d-%m-%Y",
    )
    for text_format in explicit_year_formats:
        try:
            if datetime.strptime(first.strip(), text_format).date() == journey_date:
                return True
        except ValueError:
            continue

    date_only = re.fullmatch(
        r"\s*(\d{1,2})\s+([A-Za-z]+)(.*)",
        first.strip(),
    )
    if date_only is None:
        return False

    value_with_requested_year = (
        f"{date_only.group(1)} {date_only.group(2)} "
        f"{journey_date.year}{date_only.group(3)}"
    )
    for text_format in (
        "%d %b %Y",
        "%d %b %Y, %I:%M %p",
        "%d %b %Y, %H:%M",
        "%d %B %Y",
        "%d %B %Y, %I:%M %p",
        "%d %B %Y, %H:%M",
    ):
        try:
            if (
                datetime.strptime(value_with_requested_year, text_format).date()
                == journey_date
            ):
                return True
        except ValueError:
            continue
    return False


def match_exact_train(
    inspection: BookingInspection,
    config: BookingConfig,
) -> TrainMatch:
    matches = [
        train
        for train in inspection.train_results
        if train.name.strip().casefold() == config.train_name.strip().casefold()
        and train.departure_station is not None
        and train.departure_station.strip().casefold()
        == config.origin.strip().casefold()
        and train.arrival_station is not None
        and train.arrival_station.strip().casefold()
        == config.destination.strip().casefold()
        and _same_date(train.departure_datetime, config.journey_date)
    ]
    if len(matches) == 1:
        train = matches[0]
        matching_classes = [
            seat_class
            for seat_class in train.classes
            if seat_class.name.strip().casefold()
            == config.travel_class.strip().casefold()
        ]
        if len(matching_classes) != 1:
            return TrainMatch(
                TrainMatchStatus.NOT_FOUND,
                None,
                f"The requested class {config.travel_class} was not found "
                "exactly once for the matched train.",
            )
        return TrainMatch(
            TrainMatchStatus.MATCHED,
            train,
            f"Exact train and class match found: {train.name}.",
        )
    if not matches:
        return TrainMatch(
            TrainMatchStatus.NOT_FOUND,
            None,
            f"Exact requested train was not found: {config.train_name}.",
        )
    return TrainMatch(
        TrainMatchStatus.AMBIGUOUS,
        None,
        "Multiple train cards ambiguously match the exact requested train.",
    )


def perform_visible_search(page: Page, config: BookingConfig) -> None:
    """Fill and submit only the normal visible Railway search form."""
    try:
        parsed_url = urlsplit(page.url)
        if (
            not is_official_railway_page(page.url)
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.port not in (None, 443)
        ):
            raise RuntimeError(
                "Refusing to interact because this is not the exact official HTTPS origin."
            )
    except ValueError as error:
        raise RuntimeError("Refusing to interact with a malformed page URL.") from error

    fields = (
        (("From", "Origin", "From Station", "Departure Station"), config.origin),
        (("To", "Destination", "To Station", "Arrival Station"), config.destination),
        (
            ("Date of Journey", "Journey Date", "Travel Date"),
            config.journey_date,
        ),
        (("Choose Class", "Travel Class", "Class"), config.travel_class),
        (
            ("Passenger Count", "Passengers", "Number of Passengers", "Passenger"),
            config.passenger_count,
        ),
    )
    for labels, value in fields:
        control = None
        matched_label = None
        for label in labels:
            locator = page.get_by_label(label, exact=False)
            count = locator.count()
            if count > 1:
                raise RuntimeError(f"Ambiguous visible search field: {label}")
            if count == 1:
                control = locator.first
                matched_label = label
                break
        if control is None or matched_label is None:
            raise RuntimeError(
                f"Required visible search field was not found: {labels[0]}"
            )
        if not control.is_visible():
            raise RuntimeError(
                f"Required visible search field is not visible: {matched_label}"
            )

        tag_name = control.evaluate("element => element.tagName.toLowerCase()")
        if tag_name == "select":
            option_value = str(value)
            try:
                control.select_option(value=option_value)
            except PlaywrightError:
                try:
                    control.select_option(label=option_value)
                except PlaywrightError as error:
                    raise RuntimeError(
                        f"Configured option {option_value!r} is unavailable "
                        f"for search field {matched_label}."
                    ) from error
        elif tag_name in {"input", "textarea"}:
            input_type = control.get_attribute("type") if tag_name == "input" else None
            if isinstance(value, date):
                text_value = (
                    value.isoformat()
                    if input_type == "date"
                    else value.strftime("%d-%b-%Y")
                )
            else:
                text_value = str(value)
            control.fill(text_value)
        else:
            raise RuntimeError(
                f"Unsupported visible search control for {matched_label}."
            )

    search = page.get_by_role(
        "button",
        name="Search Trains",
        exact=False,
    )
    if search.count() == 0:
        search = page.get_by_role(
            "button",
            name="Search",
            exact=False,
        )
    if search.count() != 1:
        raise RuntimeError(
            "The normal visible SEARCH TRAINS control was missing or ambiguous."
        )
    if not search.is_visible():
        raise RuntimeError(
            "The normal visible SEARCH TRAINS control is not visible."
        )
    if search.is_disabled():
        raise RuntimeError(
            "The visible SEARCH TRAINS control is disabled; session or form state "
            "may be invalid."
        )
    search.click()
    try:
        page.wait_for_load_state("domcontentloaded", timeout=15_000)
    except PlaywrightTimeoutError as error:
        raise RuntimeError(
            "Search submission did not reach a stable visible page."
        ) from error
