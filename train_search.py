from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
import json
import re
from urllib.parse import urlsplit

from playwright.sync_api import (
    Error as PlaywrightError,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

from booking_config import BookingConfig
from booking_inspector import (
    BookingInspection,
    TrainResult,
    normalize_railway_text,
    normalize_train_name,
)
from browser_manager import is_official_railway_page
from config import TRAIN_SEARCH_RESULT_SELECTOR
from seat_selection import SeatMapEligibility, assess_seat_map_eligibility


class TrainMatchStatus(Enum):
    MATCHED = "matched"
    NOT_FOUND = "not_found"
    AMBIGUOUS = "ambiguous"
    CLASS_NOT_FOUND = "class_not_found"
    ALL_SEATS_BOOKED = "all_seats_booked"


@dataclass(frozen=True)
class TrainMatch:
    status: TrainMatchStatus
    train: TrainResult | None
    message: str


_STATION_AUTOCOMPLETE_DIAGNOSTIC_SCRIPT = r"""() => {
  const isVisible = element => {
    const style = getComputedStyle(element);
    return !!element.getClientRects().length &&
      style.visibility !== 'hidden' && style.display !== 'none';
  };
  const inputs = Array.from(document.querySelectorAll('input'))
    .filter(isVisible)
    .map(element => ({
      type: element.getAttribute('type') || '',
      placeholder: element.getAttribute('placeholder') || '',
      ariaLabel: element.getAttribute('aria-label') || '',
      role: element.getAttribute('role') || '',
      className: typeof element.className === 'string'
        ? element.className
        : '',
    }));
  const stationInputs = Array.from(document.querySelectorAll('input'))
    .filter(isVisible)
    .filter(element => typeof element.className === 'string' &&
      element.className.toLowerCase().includes('ui-autocomplete-input'))
    .map(element => {
      const labels = element.labels
        ? Array.from(element.labels).map(label =>
            (label.innerText || label.textContent || '').trim()
          ).filter(Boolean)
        : [];
      return {
        label: element.getAttribute('aria-label') || labels[0] ||
          element.getAttribute('name') || element.id || '',
        value: element.value || '',
        readonly: element.readOnly === true,
        disabled: element.disabled === true,
        ariaExpanded: element.getAttribute('aria-expanded'),
        ariaControls: element.getAttribute('aria-controls'),
        controlsTargetFound: !!(
          element.getAttribute('aria-controls') &&
          document.getElementById(element.getAttribute('aria-controls'))
        ),
        active: document.activeElement === element,
        className: element.className,
      };
    });
  const menuRoots = Array.from(document.querySelectorAll(
    '[role="listbox"], [role="menu"], [class]'
  )).filter(element => {
    const role = element.getAttribute('role') || '';
    const className = typeof element.className === 'string'
      ? element.className.toLowerCase()
      : '';
    return role === 'listbox' || role === 'menu' ||
      className.includes('autocomplete') || className.includes('ui-menu');
  });
  const menuElements = menuRoots.map(element => ({
    tag: element.tagName.toLowerCase(),
    className: typeof element.className === 'string' ? element.className : '',
    text: element.innerText || '',
    role: element.getAttribute('role') || '',
    visible: isVisible(element),
    connected: element.isConnected,
    display: getComputedStyle(element).display,
    visibility: getComputedStyle(element).visibility,
    opacity: getComputedStyle(element).opacity,
    rectCount: element.getClientRects().length,
    ariaLabel: element.getAttribute('aria-label'),
    ariaExpanded: element.getAttribute('aria-expanded'),
    ariaHidden: element.getAttribute('aria-hidden'),
    ariaControls: element.getAttribute('aria-controls'),
    ariaActiveDescendant: element.getAttribute('aria-activedescendant'),
    id: element.id || '',
  }));
  const optionElements = Array.from(document.querySelectorAll(
    '[role="option"], li.ui-menu-item, .ui-menu-item-wrapper'
  )).map(element => ({
    tag: element.tagName.toLowerCase(),
    className: typeof element.className === 'string' ? element.className : '',
    text: element.innerText || '',
    role: element.getAttribute('role') || '',
    visible: isVisible(element),
    connected: element.isConnected,
    ariaLabel: element.getAttribute('aria-label'),
    ariaSelected: element.getAttribute('aria-selected'),
    ariaDisabled: element.getAttribute('aria-disabled'),
    id: element.id || '',
  }));
  const relatedElements = Array.from(document.querySelectorAll('body *'))
    .filter(element => {
      if (!isVisible(element)) return false;
      const text = (element.innerText || element.textContent || '')
        .trim().replace(/\s+/g, ' ');
      return text.length > 0 && text.length <= 180 &&
        /station|autocomplete|search|from|to/i.test(text);
    })
    .slice(0, 60)
    .map(element => ({
      tag: element.tagName.toLowerCase(),
      role: element.getAttribute('role') || '',
      className: typeof element.className === 'string'
        ? element.className
        : '',
      text: (element.innerText || element.textContent || '')
        .trim().replace(/\s+/g, ' '),
    }));
  return { inputs, stationInputs, menuElements, optionElements, relatedElements };
}"""


def _station_autocomplete_dom_snapshot(page: Page):
    try:
        snapshot = page.evaluate(_STATION_AUTOCOMPLETE_DIAGNOSTIC_SCRIPT)
    except PlaywrightError:
        return None
    return snapshot if isinstance(snapshot, dict) else None


def _autocomplete_failure_diagnostic(before, after, after_typing=None) -> str:
    changed = (
        "unknown"
        if before is None or after is None
        else str(before != after).lower()
    )
    visible_inputs = after.get("inputs", []) if after else []
    station_inputs = after.get("stationInputs", []) if after else []
    menu_elements = after.get("menuElements", []) if after else []
    option_elements = after.get("optionElements", []) if after else []
    related_elements = after.get("relatedElements", []) if after else []
    typed_menu_elements = (
        after_typing.get("menuElements", []) if after_typing else []
    )
    typed_option_elements = (
        after_typing.get("optionElements", []) if after_typing else []
    )
    return (
        f"Readonly-field click changed the captured DOM: {changed}. "
        "Visible inputs after click (type, placeholder, aria-label, role, class): "
        f"{json.dumps(visible_inputs, ensure_ascii=False)}. "
        "Visible ui-autocomplete-input state (label, value, readonly, disabled, "
        "aria-expanded, active): "
        f"{json.dumps(station_inputs, ensure_ascii=False)}. "
        "Visible autocomplete menu elements (tag, class, text, role, ARIA): "
        f"{json.dumps(menu_elements, ensure_ascii=False)}. "
        "Visible autocomplete option elements with exact text: "
        f"{json.dumps(option_elements, ensure_ascii=False)}. "
        "Menu elements after typing (including hidden candidates): "
        f"{json.dumps(typed_menu_elements, ensure_ascii=False)}. "
        "Option elements after typing (including hidden candidates): "
        f"{json.dumps(typed_option_elements, ensure_ascii=False)}. "
        "Visible station/autocomplete-related elements after click: "
        f"{json.dumps(related_elements, ensure_ascii=False)}."
    )


def _calendar_month_year(calendar) -> tuple[int, int] | None:
    title = calendar.locator(".ui-datepicker-title")
    if title.count() != 1 or not title.first.is_visible():
        return None
    text = " ".join(title.first.inner_text().split())
    try:
        month_date = datetime.strptime(text, "%B %Y")
    except ValueError:
        return None
    return month_date.year, month_date.month


def _select_journey_date_in_datepicker(page: Page, control, target: date) -> None:
    """Select a date through the visible jQuery UI datepicker controls."""
    if control.get_attribute("readonly") is None:
        raise RuntimeError(
            "Expected the journey-date input to be readonly before using its calendar."
        )
    control.click()
    calendar = page.locator(".ui-datepicker:visible")
    try:
        calendar.first.wait_for(state="visible", timeout=5_000)
    except PlaywrightTimeoutError as error:
        raise RuntimeError(
            "The journey-date calendar did not open after clicking the readonly field."
        ) from error
    if calendar.count() != 1:
        raise RuntimeError("The visible journey-date calendar was missing or ambiguous.")
    calendar = calendar.first

    target_month = (target.year, target.month)
    for _ in range(240):
        current_month = _calendar_month_year(calendar)
        if current_month is None:
            raise RuntimeError(
                "The journey-date calendar month and year could not be read."
            )
        if current_month == target_month:
            break
        direction = "next" if current_month < target_month else "prev"
        navigation = calendar.locator(f"a.ui-datepicker-{direction}")
        if (
            navigation.count() != 1
            or not navigation.first.is_visible()
            or "ui-state-disabled"
            in (navigation.first.get_attribute("class") or "")
        ):
            raise RuntimeError(
                f"The journey-date calendar could not navigate to "
                f"{target.strftime('%B %Y')}."
            )
        navigation.first.click()
    else:
        raise RuntimeError("The journey-date calendar exceeded its navigation limit.")

    day_cells = calendar.locator(
        "tbody td"
        f"[data-year='{target.year}'][data-month='{target.month - 1}']"
        ":not(.ui-datepicker-other-month)"
    )
    matches = []
    for index in range(day_cells.count()):
        cell = day_cells.nth(index)
        day_link = cell.locator("a.ui-state-default")
        if (
            day_link.count() == 1
            and day_link.first.is_visible()
            and day_link.first.inner_text().strip() == str(target.day)
        ):
            matches.append(day_link.first)
    if len(matches) != 1:
        raise RuntimeError(
            f"The calendar did not expose exactly one selectable "
            f"{target.strftime('%d %B %Y')} day."
        )
    matches[0].click()

    selected_value = control.input_value().strip()
    selected_date = None
    for date_format in ("%d/%m/%Y", "%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d"):
        try:
            selected_date = datetime.strptime(selected_value, date_format).date()
            break
        except ValueError:
            continue
    if selected_date != target:
        raise RuntimeError(
            f"The journey-date field did not retain the configured date "
            f"{target.strftime('%d/%m/%Y')!r}; "
            f"observed {selected_value!r}."
        )


_STATION_RESULTS_ANNOUNCED_SCRIPT = r"""() => {
  const announcements = Array.from(document.querySelectorAll(
    '[role="status"], .ui-helper-hidden-accessible'
  )).map(element => (element.innerText || element.textContent || '')
    .trim().replace(/\s+/g, ' '));
  return announcements.some(text =>
    /\b\d+\s+results?\s+(?:are|is)\s+available\b/i.test(text)
  );
}"""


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


def _available_ticket_count(availability: str | None) -> int | None:
    if not isinstance(availability, str):
        return None
    match = re.search(r"\d[\d,]*", availability)
    if match is None:
        return None
    try:
        return int(match.group(0).replace(",", ""))
    except ValueError:
        return None


def match_exact_train(
    inspection: BookingInspection,
    config: BookingConfig,
) -> TrainMatch:
    matches = [
        train
        for train in inspection.train_results
        if normalize_train_name(train.name)
        == normalize_train_name(config.train_name)
        and train.departure_station is not None
        and normalize_railway_text(train.departure_station)
        == normalize_railway_text(config.origin)
        and train.arrival_station is not None
        and normalize_railway_text(train.arrival_station)
        == normalize_railway_text(config.destination)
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
                TrainMatchStatus.CLASS_NOT_FOUND,
                None,
                f"The requested class {config.travel_class} was not found "
                "exactly once for the matched train.",
            )
        if _available_ticket_count(matching_classes[0].availability) == 0:
            return TrainMatch(
                TrainMatchStatus.ALL_SEATS_BOOKED,
                train,
                "No seats remaining for this train and class.",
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
    """Use and submit only the normal visible Railway search form."""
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
        is_station_field = labels[0] in {"From", "To"}
        if is_station_field:
            if tag_name not in {"input", "textarea"}:
                raise RuntimeError(
                    f"Unsupported station search control for {matched_label}."
                )
            before_click = _station_autocomplete_dom_snapshot(page)
            control.click()
            after_click = _station_autocomplete_dom_snapshot(page)
            station = str(value).strip()
            if control.get_attribute("readonly") is not None:
                raise RuntimeError(
                    f"The {matched_label} station input is readonly; normal "
                    "keyboard entry is blocked, so station autocomplete "
                    "selection cannot continue. "
                    f"{_autocomplete_failure_diagnostic(before_click, after_click)}"
                )
            control.press("Control+A")
            if labels[0] == "To":
                control.press_sequentially(station, delay=100)
            else:
                control.press_sequentially(station)
            try:
                page.wait_for_function(
                    _STATION_RESULTS_ANNOUNCED_SCRIPT,
                    timeout=5_000,
                )
            except PlaywrightTimeoutError as error:
                raise RuntimeError(
                    f"The {matched_label} autocomplete did not announce "
                    f"available results for {station!r}. "
                    f"{_autocomplete_failure_diagnostic(before_click, after_click)}"
                ) from error
            control.press("ArrowDown")
            control.press("Enter")
            try:
                selected_station = control.input_value()
            except PlaywrightError as error:
                raise RuntimeError(
                    f"Could not verify the selected {matched_label} station."
                ) from error
            if selected_station.strip() != station:
                raise RuntimeError(
                    f"The {matched_label} field did not retain the exact "
                    f"configured station {station!r}."
                )
        elif tag_name == "select":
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
                if (
                    matched_label in {"Date of Journey", "Journey Date", "Travel Date"}
                    and control.get_attribute("readonly") is not None
                ):
                    _select_journey_date_in_datepicker(page, control, value)
                    continue
                text_value = value.isoformat() if input_type == "date" else value.strftime("%d-%b-%Y")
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


def open_exact_train_class_seat_map(
    page: Page,
    booking: BookingInspection,
    config: BookingConfig,
) -> None:
    """Open only the exact matched result class's visible BOOK NOW panel."""
    if not is_official_railway_page(page.url) or not booking.inspected:
        raise RuntimeError(
            "Cannot open a seat panel without the verified official result page."
        )
    match = match_exact_train(booking, config)
    if match.status is not TrainMatchStatus.MATCHED or match.train is None:
        raise RuntimeError(
            f"Exact train/class context was not verified: {match.message}"
        )
    seat_classes = [
        item
        for item in match.train.classes
        if item.name.strip().casefold() == config.travel_class.strip().casefold()
    ]
    if len(seat_classes) != 1:
        raise RuntimeError("The exact configured travel class was ambiguous.")
    seat_class = seat_classes[0]

    exact_cards = []
    cards = page.locator(TRAIN_SEARCH_RESULT_SELECTOR)
    for index in range(cards.count()):
        card = cards.nth(index)
        if not card.is_visible():
            continue
        headings = card.locator("h1, h2, h3, h4, h5, h6, [role='heading']")
        matching_headings = []
        for heading_index in range(headings.count()):
            heading = headings.nth(heading_index)
            if (
                heading.is_visible()
                and normalize_train_name(heading.inner_text())
                == normalize_train_name(config.train_name)
            ):
                matching_headings.append(heading)
        if len(matching_headings) == 1:
            exact_cards.append(card)
    if len(exact_cards) != 1:
        raise RuntimeError(
            "The exact configured train card was missing or ambiguous before "
            "opening its seat panel."
        )

    exact_class_rows = []
    class_rows = exact_cards[0].locator(".single-seat-class")
    for index in range(class_rows.count()):
        class_row = class_rows.nth(index)
        names = class_row.locator(".seat-class-name")
        if (
            names.count() == 1
            and names.first.inner_text().strip().casefold()
            == config.travel_class.strip().casefold()
        ):
            exact_class_rows.append(class_row)
    if len(exact_class_rows) != 1:
        raise RuntimeError(
            "The exact configured class row was missing or ambiguous."
        )

    buttons = exact_class_rows[0].locator("button, a, [role='button']")
    exact_book_now = []
    for index in range(buttons.count()):
        button = buttons.nth(index)
        if not button.is_visible():
            continue
        label = next(
            (
                candidate.strip()
                for candidate in (
                    button.get_attribute("aria-label"),
                    button.get_attribute("title"),
                    button.inner_text(),
                )
                if candidate and candidate.strip()
            ),
            "",
        )
        if re.fullmatch(r"book\s*now", label, re.IGNORECASE):
            enabled = button.evaluate(
                "element => element.disabled !== true && "
                "element.getAttribute('aria-disabled') !== 'true'"
            )
            if enabled is True:
                exact_book_now.append(button)
    if len(exact_book_now) > 1:
        raise RuntimeError(
            "The exact configured class had ambiguous visible, enabled "
            "BOOK NOW controls."
        )

    eligibility = assess_seat_map_eligibility(
        seat_class.availability,
        bool(exact_book_now),
        config.passenger_count,
    )
    if eligibility is not SeatMapEligibility.READY_FOR_MANUAL_INSPECTION:
        raise RuntimeError(
            "The exact configured result class is not eligible to open its "
            f"seat panel ({eligibility.value})."
        )

    exact_book_now[0].click()
    seat_panel = page.locator(".seat-layout-view:visible")
    try:
        seat_panel.first.wait_for(state="visible", timeout=10_000)
    except PlaywrightTimeoutError as error:
        raise RuntimeError(
            "BOOK NOW was clicked, but the visible seat panel did not open."
        ) from error


def wait_for_visible_train_results(page: Page, timeout: int = 15_000) -> bool:
    """Wait for the result cards that can render after the search document loads."""
    cards = page.locator(f"{TRAIN_SEARCH_RESULT_SELECTOR}:visible")
    try:
        cards.first.wait_for(state="visible", timeout=timeout)
    except PlaywrightTimeoutError:
        return False
    return cards.count() > 0 and cards.first.is_visible()


_EXACT_CLASS_BOOK_NOW_VISIBLE_SCRIPT = r"""({selector, trainName, className}) => {
  const normalize = value => (value || '').normalize('NFKD')
    .toLocaleLowerCase().replace(/[\p{P}\p{S}\p{M}]/gu, '')
    .trim().replace(/\s+/g, ' ');
  const normalizeTrain = value => normalize((value || '')
    .normalize('NFKC').replace(/\s*\(\s*\d+\s*\)\s*$/, ''));
  const isVisible = element => {
    const style = getComputedStyle(element);
    return !!element.getClientRects().length &&
      style.visibility !== 'hidden' && style.display !== 'none';
  };
  const wantedTrain = normalizeTrain(trainName);
  const wantedClass = normalize(className);
  return Array.from(document.querySelectorAll(selector)).some(card => {
    const trainHeading = Array.from(card.querySelectorAll(
      'h1, h2, h3, h4, h5, h6, [role="heading"]'
    )).find(isVisible);
    if (!isVisible(card) || !trainHeading ||
        normalizeTrain(trainHeading.innerText) !== wantedTrain) {
      return false;
    }
    return Array.from(card.querySelectorAll('.single-seat-class')).some(row => {
      if (!isVisible(row) ||
          normalize(row.querySelector('.seat-class-name')?.innerText) !==
            wantedClass) {
        return false;
      }
      return Array.from(row.querySelectorAll(
        'button, a, [role="button"]'
      )).some(control => {
        if (!isVisible(control)) return false;
        const label = control.getAttribute('aria-label') ||
          control.getAttribute('title') || control.innerText || '';
        return /^book\s*now$/i.test(normalize(label));
      });
    });
  });
}"""


def wait_for_exact_class_book_now(
    page: Page,
    train_name: str,
    class_name: str,
    timeout: int = 5_000,
) -> bool:
    """Wait for the exact visible result row's BOOK NOW control to render."""
    try:
        page.wait_for_function(
            _EXACT_CLASS_BOOK_NOW_VISIBLE_SCRIPT,
            arg={
                "selector": TRAIN_SEARCH_RESULT_SELECTOR,
                "trainName": train_name,
                "className": class_name,
            },
            timeout=timeout,
        )
    except PlaywrightTimeoutError:
        return False
    return True
