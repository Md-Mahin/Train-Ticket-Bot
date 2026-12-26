from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Any, Generator
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import (
    Browser,
    Error as PlaywrightError,
    Page,
    Playwright,
    sync_playwright,
)

from config import (
    TRAIN_SEARCH_RESULT_SELECTOR,
    TRAIN_SEARCH_RESULTS_PATH,
    TRAIN_SEARCH_RESULTS_TITLE,
)


CDP_ENDPOINT = "http://127.0.0.1:9222"
CDP_TIMEOUT_MS = 5_000
OFFICIAL_RAILWAY_HOST = "eticket.railway.gov.bd"


class LoginStatus(Enum):
    LOGGED_IN = "logged_in"
    LOGGED_OUT = "logged_out"
    UNKNOWN = "unknown"


class NavigationAuthState(Enum):
    LOGGED_IN = "logged_in"
    LOGGED_OUT = "logged_out"
    UNKNOWN = "unknown"
    NOT_PRESENT = "not_present"


@dataclass(frozen=True)
class LoginInspection:
    url: str
    title: str
    official_site: bool
    login_form_visible: bool
    guest_login_indicator_visible: bool
    train_search_results_visible: bool
    visible_train_result_count: int
    status: LoginStatus
    evidence: str


def _safe_url(url: str) -> str:
    parsed = urlsplit(url)
    hostname = parsed.hostname or ""
    if parsed.port is not None:
        hostname = f"{hostname}:{parsed.port}"
    return urlunsplit((parsed.scheme, hostname, parsed.path, "", ""))


def is_official_railway_page(url: str) -> bool:
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return False

    return (
        parsed.scheme.lower() == "https"
        and hostname is not None
        and hostname.lower() == OFFICIAL_RAILWAY_HOST
        and parsed.username is None
        and parsed.password is None
        and port in (None, 443)
    )


def classify_login_state(
    official_site: bool,
    login_form_visible: bool,
    guest_navigation_visible: bool,
    train_search_results_page: bool,
    navigation_auth_state: NavigationAuthState = NavigationAuthState.NOT_PRESENT,
) -> LoginStatus:
    if not official_site:
        return LoginStatus.UNKNOWN

    has_guest_cues = login_form_visible or guest_navigation_visible
    if navigation_auth_state is NavigationAuthState.UNKNOWN:
        return LoginStatus.UNKNOWN
    if navigation_auth_state is NavigationAuthState.LOGGED_IN:
        return (
            LoginStatus.UNKNOWN
            if has_guest_cues
            else LoginStatus.LOGGED_IN
        )
    if navigation_auth_state is NavigationAuthState.LOGGED_OUT:
        return (
            LoginStatus.UNKNOWN
            if train_search_results_page
            else LoginStatus.LOGGED_OUT
        )
    if login_form_visible and train_search_results_page:
        return LoginStatus.UNKNOWN
    if login_form_visible:
        return LoginStatus.LOGGED_OUT
    return LoginStatus.UNKNOWN


def is_train_search_results_page(
    url: str,
    title: str,
    visible_result_count: int,
) -> bool:
    if not is_official_railway_page(url) or visible_result_count < 1:
        return False

    try:
        parsed = urlsplit(url)
    except ValueError:
        return False

    normalized_title = " ".join(title.split()).casefold()
    expected_title = " ".join(TRAIN_SEARCH_RESULTS_TITLE.split()).casefold()
    return (
        parsed.path.rstrip("/") == TRAIN_SEARCH_RESULTS_PATH
        and normalized_title == expected_title
    )


def _connect_to_edge(playwright: Playwright) -> Browser:
    try:
        browser = playwright.chromium.connect_over_cdp(
            CDP_ENDPOINT,
            timeout=CDP_TIMEOUT_MS,
        )
    except PlaywrightError as error:
        raise RuntimeError(
            "Microsoft Edge is not available on 127.0.0.1:9222. "
            "Start it with .\\start_edge.ps1 and try again."
        ) from error

    if not browser.is_connected():
        raise RuntimeError("The Edge CDP connection was not established.")
    if not browser.contexts:
        raise RuntimeError("Edge is connected, but has no browser context.")
    if not browser.contexts[0].pages:
        raise RuntimeError("Edge is connected, but has no open tab.")

    return browser


def _has_visible_login_form(page: Page) -> bool:
    forms = page.locator("form:visible")
    for index in range(forms.count()):
        form = forms.nth(index)
        if form.locator("input[type='password']:visible").count() == 0:
            continue

        has_login_action = form.locator(
            "button:visible, [role='button']:visible"
        ).evaluate_all(
            """elements => elements.some(element => {
                const label = (
                    element.getAttribute('aria-label') ||
                    element.getAttribute('title') ||
                    element.innerText ||
                    ''
                ).trim().replace(/\\s+/g, ' ').toLowerCase();
                return ['login', 'log in', 'sign in'].includes(label);
            })"""
        )
        if has_login_action:
            return True

    return False


def _has_guest_login_indicator(page: Page) -> bool:
    return page.locator(
        "a:visible, button:visible, [role='button']:visible, "
        "[role='menuitem']:visible"
    ).evaluate_all(
        """elements => {
            return elements.some(element => {
                const label = (
                    element.getAttribute('aria-label') ||
                    element.getAttribute('title') ||
                    element.innerText ||
                    ''
                ).trim().replace(/\\s+/g, ' ').toLowerCase();
                return [
                    'login',
                    'log in',
                    'sign in',
                    'register',
                    'sign up',
                ].includes(label);
            });
        }"""
    )


_VISIBLE_AUTH_NAV_SCRIPT = r"""() => {
  const isVisible = element => {
    const style = getComputedStyle(element);
    return !!element.getClientRects().length &&
      style.visibility !== 'hidden' && style.display !== 'none';
  };
  const cleanText = element =>
    (element && (element.innerText || element.textContent) || '')
      .trim().replace(/\s+/g, ' ');
  const navigations = Array.from(
    document.querySelectorAll('nav.main-navigation')
  ).map(nav => {
    const lists = Array.from(nav.children)
      .filter(element => element.tagName === 'UL')
      .map(list => {
        const visibleItems = Array.from(list.children)
          .filter(item => item.tagName === 'LI' && isVisible(item));
        return {
          visible: isVisible(list),
          items: Array.from(list.children)
            .filter(item => item.tagName === 'LI')
            .map(item => ({ visible: isVisible(item) })),
          lastVisibleItem: visibleItems.length
            ? visibleItems[visibleItems.length - 1]
            : null,
        };
      });
    const lastVisibleItem = lists.length === 1
      ? lists[0].lastVisibleItem
      : null;
    return {
      visible: isVisible(nav),
      lists: lists.map(({ visible, items }) => ({ visible, items })),
      links: Array.from(nav.querySelectorAll('a')).map(anchor => {
        const target = new URL(anchor.href, window.location.href);
        return {
          visible: isVisible(anchor),
          label: cleanText(anchor),
          path: target.pathname,
          sameOrigin: target.origin === window.location.origin,
        };
      }),
      userNameIndicators: Array.from(
        nav.querySelectorAll('.user-name-text')
      ).map(element => ({
        visible: isVisible(element),
        text: cleanText(element),
        atEnd: !!lastVisibleItem && lastVisibleItem.contains(element),
      })),
    };
  });
  return { navigations };
}"""


def _navigation_auth_state(snapshot: Any) -> NavigationAuthState:
    if not isinstance(snapshot, dict) or not isinstance(
        snapshot.get("navigations"),
        list,
    ):
        return NavigationAuthState.UNKNOWN

    navigations = snapshot["navigations"]
    if any(
        not isinstance(navigation, dict)
        or not isinstance(navigation.get("visible"), bool)
        for navigation in navigations
    ):
        return NavigationAuthState.UNKNOWN
    visible_navigations = [
        navigation for navigation in navigations if navigation["visible"]
    ]
    if not visible_navigations:
        return NavigationAuthState.NOT_PRESENT
    if len(visible_navigations) != 1:
        return NavigationAuthState.UNKNOWN

    navigation = visible_navigations[0]
    lists = navigation.get("lists")
    links = navigation.get("links")
    user_name_indicators = navigation.get("userNameIndicators")
    if not all(
        isinstance(value, list)
        for value in (lists, links, user_name_indicators)
    ):
        return NavigationAuthState.UNKNOWN
    if any(
        not isinstance(item, dict)
        or not isinstance(item.get("visible"), bool)
        or not isinstance(item.get("items"), list)
        or any(
            not isinstance(child, dict)
            or not isinstance(child.get("visible"), bool)
            for child in item["items"]
        )
        for item in lists
    ):
        return NavigationAuthState.UNKNOWN
    visible_lists = [item for item in lists if item["visible"]]
    if len(visible_lists) != 1:
        return NavigationAuthState.UNKNOWN
    visible_items = [
        item for item in visible_lists[0]["items"] if item["visible"]
    ]
    if not visible_items:
        return NavigationAuthState.UNKNOWN
    if any(
        not isinstance(link, dict)
        or not isinstance(link.get("visible"), bool)
        or not isinstance(link.get("label"), str)
        or not isinstance(link.get("path"), str)
        or not isinstance(link.get("sameOrigin"), bool)
        for link in links
    ):
        return NavigationAuthState.UNKNOWN
    if any(
        not isinstance(indicator, dict)
        or not isinstance(indicator.get("visible"), bool)
        or not isinstance(indicator.get("text"), str)
        or not isinstance(indicator.get("atEnd"), bool)
        for indicator in user_name_indicators
    ):
        return NavigationAuthState.UNKNOWN

    visible_links = [link for link in links if link["visible"]]
    login_links = [
        link
        for link in visible_links
        if link["label"].strip().casefold() == "login"
        or link["path"] == "/login"
    ]
    register_links = [
        link
        for link in visible_links
        if link["label"].strip().casefold() == "register"
        or link["path"] == "/register"
    ]
    verify_ticket_links = [
        link
        for link in visible_links
        if link["label"].strip().casefold() == "verify ticket"
        or link["path"] == "/verify-ticket"
    ]
    visible_user_names = [
        indicator
        for indicator in user_name_indicators
        if indicator["visible"]
    ]
    non_empty_user_names = [
        indicator
        for indicator in visible_user_names
        if indicator["text"].strip()
    ]

    if (
        len(login_links) == 1
        and login_links[0]["label"].strip().casefold() == "login"
        and login_links[0]["path"] == "/login"
        and login_links[0]["sameOrigin"]
        and len(register_links) == 1
        and register_links[0]["label"].strip().casefold() == "register"
        and register_links[0]["path"] == "/register"
        and register_links[0]["sameOrigin"]
        and not verify_ticket_links
        and not visible_user_names
    ):
        return NavigationAuthState.LOGGED_OUT

    if (
        len(verify_ticket_links) == 1
        and verify_ticket_links[0]["label"].strip().casefold()
        == "verify ticket"
        and verify_ticket_links[0]["path"] == "/verify-ticket"
        and verify_ticket_links[0]["sameOrigin"]
        and not login_links
        and not register_links
        and len(non_empty_user_names) == 1
        and len(visible_user_names) == 1
        and non_empty_user_names[0]["atEnd"]
    ):
        return NavigationAuthState.LOGGED_IN

    return NavigationAuthState.UNKNOWN


def inspect_page_login(page: Page) -> LoginInspection:
    url = page.url
    title = page.title()
    official_site = is_official_railway_page(url)
    login_form_visible = False
    guest_login_indicator_visible = False
    visible_train_result_count = 0
    train_search_results_visible = False
    navigation_auth_state = NavigationAuthState.NOT_PRESENT

    if official_site:
        login_form_visible = _has_visible_login_form(page)
        guest_login_indicator_visible = _has_guest_login_indicator(page)
        navigation_auth_state = _navigation_auth_state(
            page.evaluate(_VISIBLE_AUTH_NAV_SCRIPT)
        )
        if urlsplit(url).path.rstrip("/") == TRAIN_SEARCH_RESULTS_PATH:
            visible_train_result_count = page.locator(
                f"{TRAIN_SEARCH_RESULT_SELECTOR}:visible"
            ).count()
            train_search_results_visible = is_train_search_results_page(
                url=url,
                title=title,
                visible_result_count=visible_train_result_count,
            )

    status = classify_login_state(
        official_site=official_site,
        login_form_visible=login_form_visible,
        guest_navigation_visible=guest_login_indicator_visible,
        train_search_results_page=train_search_results_visible,
        navigation_auth_state=navigation_auth_state,
    )

    if not official_site:
        evidence = "The current page is not the exact official HTTPS Railway host."
    elif navigation_auth_state is NavigationAuthState.UNKNOWN:
        evidence = "Visible navigation authentication evidence was incomplete or contradictory."
    elif (
        navigation_auth_state is NavigationAuthState.LOGGED_IN
        and status is LoginStatus.LOGGED_IN
    ):
        evidence = (
            "Visible navigation verified: Verify Ticket is present, Login and "
            "Register are absent, and a non-empty user name appears at the end."
        )
    elif (
        navigation_auth_state is NavigationAuthState.LOGGED_OUT
        and status is LoginStatus.LOGGED_OUT
    ):
        evidence = (
            "Visible navigation contains both Login and Register links."
        )
    elif navigation_auth_state in {
        NavigationAuthState.LOGGED_IN,
        NavigationAuthState.LOGGED_OUT,
    }:
        evidence = "Navigation evidence conflicts with another visible login cue."
    elif login_form_visible and train_search_results_visible:
        evidence = (
            "The train-results interface and a visible login form conflict."
        )
    elif login_form_visible:
        evidence = "A visible login form was detected."
    elif guest_login_indicator_visible and train_search_results_visible:
        evidence = (
            "The train-results interface and a visible guest login control conflict."
        )
    elif guest_login_indicator_visible:
        evidence = "A visible Login, Sign in, or Register control was detected."
    elif train_search_results_visible:
        evidence = (
            "Visible train results alone do not verify authentication."
        )
    else:
        evidence = "No reliable visible login indicator was found."

    return LoginInspection(
        url=_safe_url(url),
        title=title,
        official_site=official_site,
        login_form_visible=login_form_visible,
        guest_login_indicator_visible=guest_login_indicator_visible,
        train_search_results_visible=train_search_results_visible,
        visible_train_result_count=visible_train_result_count,
        status=status,
        evidence=evidence,
    )


def inspect_edge_login() -> LoginInspection:
    """Inspect the current Edge tab without interacting with the page."""
    with connected_edge_page() as page:
        return inspect_page_login(page)


@contextmanager
def connected_edge_page() -> Generator[Page, None, None]:
    """Yield the current Edge tab over CDP without closing the browser."""
    with sync_playwright() as playwright:
        browser = _connect_to_edge(playwright)
        yield browser.contexts[0].pages[0]


def get_edge_page_info() -> tuple[str, str]:
    """Connect to the existing Edge session, read one tab, then disconnect."""
    with connected_edge_page() as page:
        return _safe_url(page.url), page.title()
