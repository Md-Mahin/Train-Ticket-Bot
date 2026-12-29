"""Read-only inspection of the visible Railway booking and result interface."""

from dataclasses import dataclass
import re
import unicodedata
from typing import Any

from playwright.sync_api import Page

from browser_manager import (
    LoginInspection,
    LoginStatus,
    connected_edge_page,
    inspect_page_login,
    is_official_railway_page,
)
from config import TRAIN_SEARCH_RESULT_SELECTOR


@dataclass(frozen=True)
class BookingField:
    kind: str
    control_type: str
    name: str
    element_id: str


@dataclass(frozen=True)
class BookNowControl:
    tag: str
    role: str
    disabled: bool


@dataclass(frozen=True)
class SeatClassAvailability:
    name: str
    fare: str | None
    availability: str | None
    book_now_controls: tuple[BookNowControl, ...]


@dataclass(frozen=True)
class TrainResult:
    name: str
    departure_station: str | None
    departure_datetime: str | None
    arrival_station: str | None
    arrival_datetime: str | None
    duration: str | None
    classes: tuple[SeatClassAvailability, ...]


@dataclass(frozen=True)
class BookingInspection:
    url: str
    title: str
    official_site: bool
    login_status: LoginStatus
    inspected: bool
    fields: tuple[BookingField, ...]
    search_button_label: str | None
    train_results: tuple[TrainResult, ...]
    message: str


def normalize_railway_text(value: str) -> str:
    """Canonicalize visible Railway labels without fuzzy/substring matching."""
    decomposed = unicodedata.normalize("NFKD", value).casefold()
    without_formatting = "".join(
        character
        for character in decomposed
        if not unicodedata.category(character).startswith(("P", "S", "M"))
    )
    return " ".join(without_formatting.split())


def normalize_train_name(value: str) -> str:
    """Normalize a train heading and ignore its trailing service number."""
    normalized = unicodedata.normalize("NFKC", value)
    without_service_number = re.sub(
        r"\s*\(\s*\d+\s*\)\s*$", "", normalized
    )
    return normalize_railway_text(without_service_number)


_VISIBLE_BOOKING_DOM_SCRIPT = r"""resultSelector => {
  const isVisible = element => {
    const style = getComputedStyle(element);
    return !!element.getClientRects().length &&
      style.visibility !== 'hidden' && style.display !== 'none';
  };
  const cleanText = element =>
    (element && (element.innerText || element.textContent) || '')
      .trim().replace(/\s+/g, ' ');
  const fieldKind = label => {
    const normalized = label.toLowerCase().replace(/[_-]+/g, ' ')
      .replace(/\s+/g, ' ').trim();
    if (/^(from|origin|from station|departure station)$/.test(normalized)) {
      return 'origin';
    }
    if (/^(to|destination|to station|arrival station)$/.test(normalized)) {
      return 'destination';
    }
    if (/journey.*date|date.*journey|travel date/.test(normalized)) {
      return 'journey_date';
    }
    if (/passenger|traveller|traveler|adult count/.test(normalized)) {
      return 'passenger_count';
    }
    if (/\bclass\b/.test(normalized)) {
      return 'train_class';
    }
    return null;
  };
  const fields = [];
  for (const element of document.querySelectorAll('input, select, textarea')) {
    if (!isVisible(element)) continue;
    if (element.tagName === 'INPUT' &&
        ['hidden', 'password'].includes(element.type.toLowerCase())) {
      continue;
    }
    const associatedLabels = element.labels
      ? Array.from(element.labels).map(cleanText).filter(Boolean)
      : [];
    const wrappingLabel = element.closest('label');
    const label = element.getAttribute('aria-label') ||
      associatedLabels[0] || cleanText(wrappingLabel) ||
      element.getAttribute('placeholder') ||
      element.getAttribute('name') || element.id || '';
    const kind = fieldKind(label);
    if (kind) {
      fields.push({
        kind,
        controlType: element.tagName.toLowerCase() === 'input'
          ? `input:${element.type || 'text'}`
          : element.tagName.toLowerCase(),
        name: element.getAttribute('name') || '',
        id: element.id || '',
      });
    }
  }

  const searchLabels = [];
  for (const element of document.querySelectorAll(
    'button, [role="button"], input[type="submit"]'
  )) {
    if (!isVisible(element)) continue;
    const label = (
      element.getAttribute('aria-label') ||
      element.innerText ||
      element.getAttribute('title') ||
      ''
    ).trim().replace(/\s+/g, ' ');
    if (!/\bsearch\b/i.test(label)) continue;
    const normalized = label.toLowerCase();
    searchLabels.push(
      ['search', 'search trains', 'search again', 'modify search']
        .includes(normalized) ? label : 'Search button'
    );
  }

  const getText = (root, selector) => {
    const element = Array.from(root.querySelectorAll(selector)).find(isVisible);
    return element && isVisible(element) ? cleanText(element) || null : null;
  };
  const combine = (first, second) =>
    [first, second].filter(Boolean).join(' | ') || null;
  const trains = Array.from(document.querySelectorAll(resultSelector))
    .filter(isVisible)
    .map(card => {
      const classes = Array.from(card.querySelectorAll('.single-seat-class'))
        .filter(isVisible)
        .map(seatClass => {
          const availability = getText(seatClass, '.all-seats');
          const bookNowControls = Array.from(seatClass.querySelectorAll(
            'button, a, [role="button"]'
          ))
            .filter(isVisible)
            .filter(control => {
              const label = (
                control.getAttribute('aria-label') ||
                control.innerText ||
                ''
              ).trim().replace(/\s+/g, ' ');
              return /^book\s*now$/i.test(label);
            })
            .map(control => ({
              tag: control.tagName.toLowerCase(),
              role: control.getAttribute('role') || '',
              disabled: control.disabled === true ||
                control.getAttribute('aria-disabled') === 'true',
            }));
          return {
            name: getText(seatClass, '.seat-class-name'),
            fare: getText(seatClass, '.seat-class-fare'),
            availability,
            bookNowControls,
          };
        })
        .filter(item => item.name);
      return {
        name: getText(card, 'h1, h2, h3, h4, h5, h6, [role="heading"]'),
        departureDatetime: getText(card, '.journey-start .journey-date'),
        departureStation: getText(card, '.journey-start .journey-location'),
        arrivalDatetime: getText(card, '.journey-end .journey-date'),
        arrivalStation: getText(card, '.journey-end .journey-location'),
        duration: getText(card, '.journey-duration'),
        classes,
      };
    });

  return {
    fields,
    searchButtonLabel: searchLabels[0] || null,
    trains,
  };
}"""


def _stopped_inspection(
    url: str,
    title: str,
    official_site: bool,
    login_status: LoginStatus,
    message: str,
) -> BookingInspection:
    return BookingInspection(
        url=url,
        title=title,
        official_site=official_site,
        login_status=login_status,
        inspected=False,
        fields=(),
        search_button_label=None,
        train_results=(),
        message=message,
    )


def _is_valid_snapshot(snapshot: Any) -> bool:
    if not isinstance(snapshot, dict):
        return False

    fields = snapshot.get("fields")
    trains = snapshot.get("trains")
    search_button_label = snapshot.get("searchButtonLabel")
    if (
        not isinstance(fields, list)
        or not isinstance(trains, list)
        or (
            search_button_label is not None
            and not isinstance(search_button_label, str)
        )
    ):
        return False

    for field in fields:
        if not isinstance(field, dict) or any(
            not isinstance(field.get(key), str)
            for key in ("kind", "controlType", "name", "id")
        ):
            return False

    for train in trains:
        if not isinstance(train, dict):
            return False
        if not isinstance(train.get("name"), (str, type(None))):
            return False
        if any(
            value is not None and not isinstance(value, str)
            for value in (
                train.get("departureDatetime"),
                train.get("departureStation"),
                train.get("arrivalDatetime"),
                train.get("arrivalStation"),
                train.get("duration"),
            )
        ):
            return False

        classes = train.get("classes")
        if not isinstance(classes, list):
            return False
        for seat_class in classes:
            if (
                not isinstance(seat_class, dict)
                or not isinstance(seat_class.get("name"), str)
                or (
                    seat_class.get("fare") is not None
                    and not isinstance(seat_class.get("fare"), str)
                )
                or (
                    seat_class.get("availability") is not None
                    and not isinstance(seat_class.get("availability"), str)
                )
                or not isinstance(seat_class.get("bookNowControls"), list)
            ):
                return False
            for control in seat_class["bookNowControls"]:
                if (
                    not isinstance(control, dict)
                    or not isinstance(control.get("tag"), str)
                    or not isinstance(control.get("role"), str)
                    or not isinstance(control.get("disabled"), bool)
                ):
                    return False

    return True


def _booking_inspection_from_snapshot(
    login: LoginInspection,
    snapshot: Any,
) -> BookingInspection:
    if not _is_valid_snapshot(snapshot):
        return _stopped_inspection(
            url=login.url,
            title=login.title,
            official_site=True,
            login_status=login.status,
            message=(
                "Stopped safely: the visible booking page returned an "
                "unexpected DOM structure."
            ),
        )

    fields = tuple(
        BookingField(
            kind=item["kind"],
            control_type=item["controlType"],
            name=item["name"],
            element_id=item["id"],
        )
        for item in snapshot.get("fields", [])
    )
    train_results = tuple(
        TrainResult(
            name=item["name"] or "Train name unavailable",
            departure_station=item["departureStation"],
            departure_datetime=item["departureDatetime"],
            arrival_station=item["arrivalStation"],
            arrival_datetime=item["arrivalDatetime"],
            duration=item["duration"],
            classes=tuple(
                SeatClassAvailability(
                    name=seat_class["name"],
                    fare=seat_class["fare"],
                    availability=seat_class["availability"],
                    book_now_controls=tuple(
                        BookNowControl(
                            tag=control["tag"],
                            role=control["role"],
                            disabled=control["disabled"],
                        )
                        for control in seat_class["bookNowControls"]
                    ),
                )
                for seat_class in item.get("classes", [])
            ),
        )
        for item in snapshot.get("trains", [])
    )
    message = (
        "Read-only interface inspection completed."
        if train_results
        else "No visible train result cards were found."
    )
    return BookingInspection(
        url=login.url,
        title=login.title,
        official_site=True,
        login_status=login.status,
        inspected=True,
        fields=fields,
        search_button_label=snapshot.get("searchButtonLabel"),
        train_results=train_results,
        message=message,
    )


def inspect_booking_page(page: Page) -> BookingInspection:
    """Inspect booking controls only after official-site and login checks pass."""
    url = page.url
    if not is_official_railway_page(url):
        return _stopped_inspection(
            url="",
            title="",
            official_site=False,
            login_status=LoginStatus.UNKNOWN,
            message="Stopped safely: page is not the official HTTPS Railway site.",
        )

    login = inspect_page_login(page)
    if login.status is not LoginStatus.LOGGED_IN:
        return _stopped_inspection(
            url=login.url,
            title=login.title,
            official_site=True,
            login_status=login.status,
            message=(
                "Stopped safely: booking DOM was not inspected because login "
                f"status is {login.status.name}."
            ),
        )

    snapshot = page.evaluate(
        _VISIBLE_BOOKING_DOM_SCRIPT,
        TRAIN_SEARCH_RESULT_SELECTOR,
    )
    return _booking_inspection_from_snapshot(login, snapshot)


def inspect_current_booking_page() -> BookingInspection:
    """Inspect the current Edge tab through the existing localhost CDP session."""
    with connected_edge_page() as page:
        return inspect_booking_page(page)
