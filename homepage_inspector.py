"""Read-only inspection of public Railway homepage metadata, not authentication."""

from dataclasses import dataclass
import re
from urllib.parse import urlsplit, urlunsplit
from typing import Any

from playwright.sync_api import Page

from browser_manager import (
    LoginStatus,
    connected_edge_page,
    is_official_railway_page,
)


PUBLIC_HOMEPAGE_URL = "https://eticket.railway.gov.bd/"
_REQUIRED_CONTROLS = (
    "origin",
    "destination",
    "journey_date",
    "train_class",
)


@dataclass(frozen=True)
class HomepageControl:
    kind: str
    label: str
    control_type: str
    name: str
    element_id: str
    options: tuple[str, ...]
    minimum: str | None
    maximum: str | None


@dataclass(frozen=True)
class HomepageInspection:
    url: str
    title: str
    official_origin_verified: bool
    authentication_status: LoginStatus
    authentication_claimed: bool
    inspected: bool
    complete: bool
    controls: tuple[HomepageControl, ...]
    search_button_label: str | None
    passenger_count_available: bool
    passenger_count_supports_four: bool | None
    missing_controls: tuple[str, ...]
    message: str


_VISIBLE_HOMEPAGE_DOM_SCRIPT = r"""() => {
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
  const labels = {
    origin: 'From',
    destination: 'To',
    journey_date: 'Date of Journey',
    passenger_count: 'Passenger count',
    train_class: 'Choose Class',
  };
  const fields = [];

  for (const element of document.querySelectorAll('input, select, textarea')) {
    if (!isVisible(element)) continue;
    if (element.tagName === 'INPUT' &&
        ['hidden', 'password'].includes(element.type.toLowerCase())) {
      continue;
    }

    const associated = element.labels
      ? Array.from(element.labels).map(cleanText).filter(Boolean)
      : [];
    const wrapping = element.closest('label');
    const rawLabel = element.getAttribute('aria-label') ||
      associated[0] || cleanText(wrapping) ||
      element.getAttribute('placeholder') ||
      element.getAttribute('name') || element.id || '';
    const kind = fieldKind(rawLabel);
    if (!kind) continue;

    let options = [];
    if (element.tagName === 'SELECT') {
      options = Array.from(element.options)
        .filter(option => !option.hidden)
        .map(cleanText)
        .filter(Boolean);
    } else {
      const controlledList = element.getAttribute('aria-controls');
      const listbox = controlledList
        ? document.getElementById(controlledList)
        : element.closest('[role="combobox"]')?.querySelector('[role="listbox"]');
      if (listbox && isVisible(listbox)) {
        options = Array.from(listbox.querySelectorAll('[role="option"]'))
          .filter(isVisible)
          .map(cleanText)
          .filter(Boolean);
      }
    }

    fields.push({
      kind,
      label: labels[kind],
      controlType: element.tagName.toLowerCase() === 'input'
        ? `input:${element.type || 'text'}`
        : element.tagName.toLowerCase(),
      name: element.getAttribute('name') || '',
      id: element.id || '',
      options,
      minimum: element.getAttribute('min'),
      maximum: element.getAttribute('max'),
      visible: true,
    });
  }

  const searchButton = Array.from(document.querySelectorAll(
    'button, [role="button"], input[type="submit"]'
  ))
    .filter(isVisible)
    .map(element => (
      element.getAttribute('aria-label') ||
      element.innerText ||
      element.getAttribute('title') ||
      ''
    ).trim().replace(/\s+/g, ' '))
    .find(label => /\bsearch\b/i.test(label));
  const normalizedSearch = (searchButton || '').toLowerCase();
  const safeSearchLabels = [
    'search',
    'search trains',
    'search again',
    'modify search',
  ];

  return {
    fields,
    searchButtonLabel: searchButton
      ? (safeSearchLabels.includes(normalizedSearch)
        ? searchButton
        : 'Search button')
      : null,
  };
}"""


def _exact_official_homepage(url: str) -> bool:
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
        and parsed.path in ("", "/")
    )


def _safe_homepage_url(url: str) -> str:
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.hostname or "", "/", "", ""))


def _valid_homepage_snapshot(snapshot: Any) -> bool:
    if not isinstance(snapshot, dict):
        return False
    fields = snapshot.get("fields")
    button_label = snapshot.get("searchButtonLabel")
    if (
        not isinstance(fields, list)
        or (button_label is not None and not isinstance(button_label, str))
    ):
        return False

    for field in fields:
        if (
            not isinstance(field, dict)
            or field.get("kind") not in {
                "origin",
                "destination",
                "journey_date",
                "passenger_count",
                "train_class",
            }
            or any(
                not isinstance(field.get(key), str)
                for key in ("label", "controlType", "name", "id")
            )
            or not isinstance(field.get("visible"), bool)
            or not isinstance(field.get("options"), list)
            or any(not isinstance(option, str) for option in field["options"])
            or any(
                field.get(key) is not None
                and not isinstance(field.get(key), str)
                for key in ("minimum", "maximum")
            )
        ):
            return False
    return True


def _supports_four(control: HomepageControl) -> bool | None:
    if control.options:
        return any(
            re.fullmatch(r"(?:4|four)(?:\s+(?:passengers?|adults?))?", option.strip(), re.I)
            for option in control.options
        )

    if control.control_type == "input:number":
        try:
            minimum = int(control.minimum) if control.minimum is not None else None
            maximum = int(control.maximum) if control.maximum is not None else None
        except ValueError:
            return None
        if minimum is not None and minimum > 4:
            return False
        if maximum is not None and maximum < 4:
            return False
        if minimum is not None or maximum is not None:
            return True
    return None


def _stopped_homepage_inspection(
    url: str,
    title: str,
    message: str,
    official_origin_verified: bool = False,
) -> HomepageInspection:
    return HomepageInspection(
        url=url,
        title=title,
        official_origin_verified=official_origin_verified,
        authentication_status=LoginStatus.UNKNOWN,
        authentication_claimed=False,
        inspected=False,
        complete=False,
        controls=(),
        search_button_label=None,
        passenger_count_available=False,
        passenger_count_supports_four=None,
        missing_controls=_REQUIRED_CONTROLS,
        message=message,
    )


def inspect_public_homepage_read_only(
    page: Page,
    http_status: int | None,
) -> HomepageInspection:
    """Read visible homepage metadata only; this mode never infers login."""
    url = page.url
    if not _exact_official_homepage(url):
        return _stopped_homepage_inspection(
            url="",
            title="",
            message="Stopped safely: exact official HTTPS homepage was not reached.",
        )
    if http_status is None or not 200 <= http_status < 300:
        return _stopped_homepage_inspection(
            url=_safe_homepage_url(url),
            title="",
            official_origin_verified=True,
            message="Stopped safely: homepage did not load successfully.",
        )

    title = page.title()
    snapshot = page.evaluate(_VISIBLE_HOMEPAGE_DOM_SCRIPT)
    if not _valid_homepage_snapshot(snapshot):
        return _stopped_homepage_inspection(
            url=_safe_homepage_url(url),
            title=title,
            official_origin_verified=True,
            message="Stopped safely: homepage returned an unexpected DOM structure.",
        )

    controls = tuple(
        HomepageControl(
            kind=field["kind"],
            label=field["label"],
            control_type=field["controlType"],
            name=field["name"],
            element_id=field["id"],
            options=tuple(field["options"]),
            minimum=field["minimum"],
            maximum=field["maximum"],
        )
        for field in snapshot["fields"]
        if field["visible"]
    )
    present = {control.kind for control in controls}
    missing_controls = tuple(
        kind for kind in _REQUIRED_CONTROLS if kind not in present
    )
    search_button_label = snapshot["searchButtonLabel"]
    if not search_button_label:
        missing_controls += ("search_button",)

    passenger_control = next(
        (
            control
            for control in controls
            if control.kind == "passenger_count"
        ),
        None,
    )
    complete = not missing_controls
    message = (
        "Read-only public homepage metadata inspected; authentication was not inferred."
        if complete
        else "Homepage controls are incomplete: "
        + ", ".join(missing_controls)
        + "."
    )
    return HomepageInspection(
        url=_safe_homepage_url(url),
        title=title,
        official_origin_verified=True,
        authentication_status=LoginStatus.UNKNOWN,
        authentication_claimed=False,
        inspected=True,
        complete=complete,
        controls=controls,
        search_button_label=search_button_label,
        passenger_count_available=passenger_control is not None,
        passenger_count_supports_four=(
            _supports_four(passenger_control)
            if passenger_control is not None
            else None
        ),
        missing_controls=missing_controls,
        message=message,
    )


def inspect_public_homepage() -> HomepageInspection:
    """Inspect the currently visible homepage tab without navigation or login claims."""
    with connected_edge_page() as page:
        return inspect_public_homepage_read_only(page, 200)
