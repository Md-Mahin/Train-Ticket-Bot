from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Generator
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import (
    Browser,
    Error as PlaywrightError,
    Page,
    Playwright,
    sync_playwright,
)

from config import (
    TRAIN_SEARCH_LOGIN_RULE_ENABLED,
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
    except ValueError:
        return False

    return (
        parsed.scheme.lower() == "https"
        and hostname is not None
        and hostname.lower() == OFFICIAL_RAILWAY_HOST
    )


def classify_login_state(
    official_site: bool,
    login_form_visible: bool,
    guest_navigation_visible: bool,
    train_search_results_page: bool,
    search_rule_enabled: bool = TRAIN_SEARCH_LOGIN_RULE_ENABLED,
) -> LoginStatus:
    if not official_site:
        return LoginStatus.UNKNOWN

    has_guest_cues = login_form_visible or guest_navigation_visible
    if has_guest_cues and train_search_results_page:
        return LoginStatus.UNKNOWN
    if has_guest_cues:
        return LoginStatus.LOGGED_OUT
    if train_search_results_page and search_rule_enabled:
        return LoginStatus.LOGGED_IN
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


def inspect_page_login(page: Page) -> LoginInspection:
    url = page.url
    title = page.title()
    official_site = is_official_railway_page(url)
    login_form_visible = False
    guest_login_indicator_visible = False
    visible_train_result_count = 0
    train_search_results_visible = False

    if official_site:
        login_form_visible = _has_visible_login_form(page)
        guest_login_indicator_visible = _has_guest_login_indicator(page)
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
    )

    if not official_site:
        evidence = "The current page is not the exact official HTTPS Railway host."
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
    elif train_search_results_visible and TRAIN_SEARCH_LOGIN_RULE_ENABLED:
        evidence = (
            "The configured train-search rule matched: exact official HTTPS host, "
            f"{TRAIN_SEARCH_RESULTS_PATH} path, expected page title, and "
            f"{visible_train_result_count} visible "
            f"{TRAIN_SEARCH_RESULT_SELECTOR} result(s)."
        )
    elif train_search_results_visible:
        evidence = "The train-search rule matched but is disabled in config.py."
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
