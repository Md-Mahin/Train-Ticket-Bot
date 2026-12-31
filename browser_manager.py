from contextlib import contextmanager
import csv
from collections import deque
from dataclasses import dataclass
from enum import Enum
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from threading import Lock, Thread
from typing import Any, Generator
from urllib.request import urlopen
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
from app_paths import edge_profile_path


CDP_ENDPOINT = "http://127.0.0.1:9222"
CDP_TIMEOUT_MS = 5_000
CDP_START_TIMEOUT_SECONDS = 20
OFFICIAL_RAILWAY_HOST = "eticket.railway.gov.bd"
DEFAULT_BROWSER_PROFILE = edge_profile_path()
LEGACY_BROWSER_PROFILE = Path(__file__).with_name("edge_profile")
DEFAULT_BROWSER_USER_CHOICE_KEY = (
    r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
)
_DEFAULT_BROWSER_CONNECTION_LOCK = Lock()
_LOGGER = logging.getLogger(__name__)

SUPPORTED_CHROMIUM_BROWSERS = {
    "chrome.exe": "Google Chrome",
    "msedge.exe": "Microsoft Edge",
}


@dataclass(frozen=True)
class DefaultBrowser:
    name: str
    executable: Path


@dataclass
class BrowserLaunch:
    process: subprocess.Popen[str]
    startup_errors: deque[str]
    command_line: str


def default_browser_from_command(command: str, prog_id: str) -> DefaultBrowser:
    expanded_command = os.path.expandvars(command.strip())
    match = re.match(r'^\s*"([^\"]+)"|^\s*([^\s]+)', expanded_command)
    if not match:
        raise RuntimeError(
            f"Could not read the Windows default browser command for {prog_id}."
        )

    executable = Path(match.group(1) or match.group(2))
    browser_name = SUPPORTED_CHROMIUM_BROWSERS.get(executable.name.casefold())
    if browser_name is None:
        detected = executable.name or prog_id
        raise RuntimeError(
            f"The Windows default browser ({detected}) is unsupported. "
            "This workflow requires a Chromium browser with the Chrome "
            "DevTools Protocol; no fallback browser will be launched."
        )
    return DefaultBrowser(browser_name, executable)


def detect_default_browser() -> DefaultBrowser:
    """Read the Windows HTTPS default app and require Chromium CDP support."""
    try:
        import winreg
    except ImportError as error:
        raise RuntimeError(
            "Automatic default-browser detection is supported on Windows only."
        ) from error

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            DEFAULT_BROWSER_USER_CHOICE_KEY,
        ) as key:
            prog_id = winreg.QueryValueEx(key, "ProgId")[0]
        with winreg.OpenKey(
            winreg.HKEY_CLASSES_ROOT,
            rf"{prog_id}\shell\open\command",
        ) as key:
            command = winreg.QueryValueEx(key, "")[0]
    except OSError as error:
        raise RuntimeError(
            "Could not detect the Windows default browser from its HTTPS "
            "file association."
        ) from error

    return default_browser_from_command(command, prog_id)


def launch_default_browser(
    browser: DefaultBrowser,
    *,
    profile_path: Path | None = None,
) -> BrowserLaunch:
    """Launch the detected browser with localhost-only Chromium CDP."""
    is_chrome = browser.name == "Google Chrome"
    if not is_chrome:
        if profile_path is None:
            profile_path = DEFAULT_BROWSER_PROFILE
        profile_path = prepare_browser_profile(profile_path)
    arguments = [
        str(browser.executable),
        "--remote-debugging-address=127.0.0.1",
        f"--remote-debugging-port={urlsplit(CDP_ENDPOINT).port}",
    ]
    startup_errors: deque[str] = deque(maxlen=40)
    if not is_chrome:
        arguments.append(f"--user-data-dir={profile_path}")
    else:
        arguments.append("--enable-logging=stderr")
    arguments.append(f"https://{OFFICIAL_RAILWAY_HOST}/")

    _LOGGER.warning(
        "Launching %s: executable=%r arguments=%r profile_exists=%s "
        "profile_directory=%s profile_readable=%s profile_writable=%s",
        browser.name,
        str(browser.executable),
        arguments[1:],
        profile_path.exists() if profile_path is not None else "default",
        profile_path.is_dir() if profile_path is not None else "default",
        os.access(profile_path, os.R_OK) if profile_path is not None else "default",
        os.access(profile_path, os.W_OK) if profile_path is not None else "default",
    )
    process = subprocess.Popen(
        arguments,
        close_fds=True,
        stderr=subprocess.PIPE if is_chrome else None,
        text=is_chrome,
        encoding="utf-8" if is_chrome else None,
        errors="replace" if is_chrome else None,
    )
    command_line = subprocess.list2cmdline(arguments)
    _LOGGER.warning(
        "Started %s launch process PID %s with command line: %r",
        browser.name,
        process.pid,
        command_line,
    )

    if is_chrome and process.stderr is not None:
        def collect_startup_errors() -> None:
            for line in process.stderr:
                message = line.strip()
                if "ERROR:" in message or "FATAL:" in message:
                    startup_errors.append(message)
                    _LOGGER.error("Chrome startup PID %s: %s", process.pid, message)

        Thread(target=collect_startup_errors, daemon=True).start()

    return BrowserLaunch(
        process=process,
        startup_errors=startup_errors,
        command_line=command_line,
    )


def _process_using_cdp_port() -> str | None:
    """Describe the process listening on the configured port, if any."""
    try:
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    port = urlsplit(CDP_ENDPOINT).port
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) < 5 or fields[0].upper() != "TCP":
            continue
        local_address, state, pid = fields[1], fields[3].upper(), fields[4]
        if local_address.rsplit(":", 1)[-1] != str(port) or state != "LISTENING":
            continue
        try:
            process = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            process_line = next(
                (line for line in process.stdout.splitlines() if line.strip()),
                "unknown process",
            )
            process_name = next(iter(csv.reader([process_line])))[0]
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            process_name = "unknown process"
        return f"{process_name} (PID {pid})"
    return None


def _cdp_listener_command_line() -> str | None:
    """Return the 9222 process command line for profile validation."""
    try:
        result = subprocess.run(
            ["netstat", "-ano", "-p", "tcp"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        port = urlsplit(CDP_ENDPOINT).port
        pid = next(
            fields[4]
            for line in result.stdout.splitlines()
            if len(fields := line.split()) >= 5
            and fields[0].upper() == "TCP"
            and fields[1].rsplit(":", 1)[-1] == str(port)
            and fields[3].upper() == "LISTENING"
        )
        command = subprocess.run(
            [
                "powershell", "-NoProfile", "-Command",
                f"(Get-CimInstance Win32_Process -Filter 'ProcessId = {pid}').CommandLine",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError, StopIteration):
        return False
    return command


def _cdp_listener_uses_profile(
    profile_path: Path,
    *,
    browser: DefaultBrowser | None = None,
) -> bool:
    """Validate profile selection from process arguments only."""
    command = _cdp_listener_command_line()
    if command is None:
        return False
    normalized = command.casefold()
    if browser is not None and browser.name == "Google Chrome":
        # Chrome selects its normal profile when --user-data-dir is absent.
        return not re.search(r"(?:^|\s)--user-data-dir(?:=|\s)", normalized)
    expected = f"--user-data-dir={profile_path}".casefold()
    return expected in normalized


def prepare_browser_profile(
    profile_path: Path = DEFAULT_BROWSER_PROFILE,
    *,
    legacy_path: Path = LEGACY_BROWSER_PROFILE,
) -> Path:
    """Preserve an existing profile and copy the source profile only once."""
    target = Path(profile_path)
    legacy = Path(legacy_path)
    if target.exists():
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    if legacy.exists() and legacy.resolve() != target.resolve():
        try:
            shutil.copytree(legacy, target)
        except FileExistsError:
            # Another process created the target. Never merge over it.
            pass
    else:
        target.mkdir(parents=True, exist_ok=True)
    return target


def _cdp_browser_matches_default(browser: DefaultBrowser) -> bool:
    try:
        product_name = _read_cdp_version().get("Browser", "")
    except (OSError, ValueError, AttributeError, json.JSONDecodeError):
        return False

    return _browser_name_from_cdp_product(product_name) == browser.name


def _browser_name_from_cdp_product(product_name: Any) -> str | None:
    """Map Chromium's /json/version product string to a supported browser."""
    if not isinstance(product_name, str):
        return None
    normalized = product_name.strip().casefold()
    if normalized.startswith(("chrome/", "google chrome/")):
        return "Google Chrome"
    if normalized.startswith(("edg/", "microsoft edge/", "edge/")):
        return "Microsoft Edge"
    return None


def _process_browser_name(process_description: str | None) -> str | None:
    if not process_description:
        return None
    executable = process_description.split(" (PID", 1)[0].strip().casefold()
    return SUPPORTED_CHROMIUM_BROWSERS.get(executable)


def _cdp_listener_identity() -> tuple[str | None, str | None]:
    """Identify the browser at port 9222 before Playwright attaches."""
    process = _process_using_cdp_port()
    process_browser = _process_browser_name(process)
    try:
        product_name = _read_cdp_version().get("Browser", "")
    except (OSError, ValueError, AttributeError, json.JSONDecodeError):
        product_name = ""
    cdp_browser = _browser_name_from_cdp_product(product_name)

    if process_browser and cdp_browser and process_browser != cdp_browser:
        raise RuntimeError(
            f"CDP identity at {CDP_ENDPOINT} is inconsistent: the listening "
            f"process is {process_browser}, but the endpoint identifies as "
            f"{cdp_browser}. Refusing to connect. Check port 9222 manually."
        )
    return cdp_browser or process_browser, process


def _read_cdp_version() -> dict[str, Any]:
    """Read Chrome's actual /json/version response for startup diagnostics."""
    with urlopen(f"{CDP_ENDPOINT}/json/version", timeout=2) as response:
        return json.loads(response.read().decode("utf-8"))


def _profile_startup_state(profile_path: Path) -> str:
    markers = ("SingletonLock", "SingletonCookie", "SingletonSocket", "DevToolsActivePort")
    present = [name for name in markers if (profile_path / name).exists()]
    return (
        f"exists={profile_path.exists()}, directory={profile_path.is_dir()}, "
        f"readable={os.access(profile_path, os.R_OK)}, "
        f"writable={os.access(profile_path, os.W_OK)}, "
        f"lock_or_devtools_markers={present}"
    )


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


def _connect_to_default_browser(
    playwright: Playwright,
    *,
    launch_if_missing: bool = True,
) -> Browser:
    with _DEFAULT_BROWSER_CONNECTION_LOCK:
        return _connect_to_default_browser_locked(
            playwright,
            launch_if_missing=launch_if_missing,
        )


def _connect_to_default_browser_locked(
    playwright: Playwright,
    *,
    launch_if_missing: bool = True,
) -> Browser:
    default_browser = detect_default_browser()
    listener_browser, listener_process = _cdp_listener_identity()
    if listener_browser and listener_browser != default_browser.name:
        owner = listener_process or listener_browser
        raise RuntimeError(
            f"CDP port 9222 at {CDP_ENDPOINT} is currently being used by "
            f"{listener_browser} ({owner}), but the detected Windows default "
            f"browser is {default_browser.name}. Refusing to connect across "
            "browsers. Close the CDP-enabled browser that owns port 9222 "
            "manually, or change the Windows default browser to match."
        )
    try:
        browser = playwright.chromium.connect_over_cdp(
            CDP_ENDPOINT,
            timeout=CDP_TIMEOUT_MS,
        )
    except PlaywrightError as initial_error:
        if not launch_if_missing:
            raise RuntimeError(
                "The default browser is not running with CDP on port 9222. "
                "Click START BROWSER first, then retry automation."
            ) from initial_error
        occupied_by = _process_using_cdp_port()
        if occupied_by:
            _LOGGER.error(
                "CDP startup check failed: %s is listening at %s, but "
                "Playwright could not connect: %s",
                occupied_by,
                CDP_ENDPOINT,
                initial_error,
            )
            raise RuntimeError(
                f"CDP port 9222 is already occupied by {occupied_by}, but "
                f"Playwright could not connect to it at {CDP_ENDPOINT}. "
                "Close that process or start it with remote debugging enabled."
            ) from initial_error
        try:
            launch = launch_default_browser(default_browser)
        except OSError as launch_error:
            raise RuntimeError(
                f"Could not launch the detected default browser "
                f"{default_browser.name}: {launch_error}"
            ) from launch_error

        deadline = time.monotonic() + CDP_START_TIMEOUT_SECONDS
        last_error: PlaywrightError = initial_error
        while time.monotonic() < deadline:
            process_exit_code = launch.process.poll()
            if process_exit_code is not None and launch.startup_errors:
                diagnostics = "\n".join(launch.startup_errors)
                raise RuntimeError(
                    f"{default_browser.name} launch process PID "
                    f"{launch.process.pid} exited with code {process_exit_code} "
                    f"before CDP became ready at {CDP_ENDPOINT}. "
                    f"Command line: {launch.command_line}. "
                    f"Chrome startup diagnostics:\n{diagnostics}\n"
                    "Profile state: "
                    + (
                        "Chrome default profile (not inspected)"
                        if default_browser.name == "Google Chrome"
                        else _profile_startup_state(DEFAULT_BROWSER_PROFILE)
                    )
                ) from last_error
            try:
                browser = playwright.chromium.connect_over_cdp(
                    CDP_ENDPOINT,
                    timeout=1_000,
                )
                break
            except PlaywrightError as error:
                last_error = error
                time.sleep(0.25)
        else:
            profile_path = DEFAULT_BROWSER_PROFILE
            try:
                version = _read_cdp_version()
                endpoint_state = (
                    "/json/version responded for browser "
                    f"{version.get('Browser', 'unknown')}"
                )
            except (OSError, ValueError) as error:
                endpoint_state = f"/json/version unavailable: {error}"
            process_exit_code = launch.process.poll()
            process_state = (
                f"exited with code {process_exit_code}"
                if process_exit_code is not None
                else "still running"
            )
            port_process = _process_using_cdp_port() or "no listener found"
            startup_diagnostics = (
                "\n".join(launch.startup_errors)
                if launch.startup_errors
                else "no Chrome ERROR/FATAL lines were captured"
            )
            _LOGGER.error(
                "CDP startup failed: endpoint=%s, endpoint_state=%s, "
                "listener=%s, launched_pid=%s (%s), profile_mode=%s, "
                "startup_errors=%s",
                CDP_ENDPOINT,
                endpoint_state,
                port_process,
                launch.process.pid,
                process_state,
                "Chrome default profile" if default_browser.name == "Google Chrome" else str(profile_path),
                startup_diagnostics,
            )
            raise RuntimeError(
                f"The detected default browser {default_browser.name} was "
                "launched, but its DevTools connection did not become ready "
                f"at {CDP_ENDPOINT} within {CDP_START_TIMEOUT_SECONDS} "
                f"seconds. Launch PID {launch.process.pid} is {process_state}; "
                f"command line: {launch.command_line}; "
                f"port owner: {port_process}; {endpoint_state}. Profile mode: "
                f"{'Chrome default profile' if default_browser.name == 'Google Chrome' else str(profile_path)}. "
                f"Startup diagnostics: {startup_diagnostics}"
            ) from last_error

    if not _cdp_browser_matches_default(default_browser):
        listener_browser, listener_process = _cdp_listener_identity()
        actual = listener_browser or "an unidentified Chromium browser"
        owner = f" ({listener_process})" if listener_process else ""
        _LOGGER.error(
            "CDP identity check failed at %s; endpoint browser is %s%s, "
            "detected default browser is %s",
            CDP_ENDPOINT,
            actual,
            owner,
            default_browser.name,
        )
        raise RuntimeError(
            f"CDP port 9222 is being used by {actual}{owner}, but the detected "
            f"Windows default browser is {default_browser.name}. Refusing to "
            "connect to the wrong browser. Close the CDP-enabled browser "
            "using port 9222 manually, or change the Windows default browser "
            "to match, then retry."
        )

    expected_profile = DEFAULT_BROWSER_PROFILE
    if not _cdp_listener_uses_profile(expected_profile, browser=default_browser):
        process = _process_using_cdp_port() or "an unidentified process"
        _LOGGER.error(
            "CDP profile check failed: listener=%s expected_profile=%s",
            process,
            expected_profile,
        )
        raise RuntimeError(
            f"The CDP endpoint at {CDP_ENDPOINT} belongs to {process}, but "
            + (
                "it was not launched with Chrome's default profile (no explicit "
                "--user-data-dir). Refusing to connect to another browser session."
                if default_browser.name == "Google Chrome"
                else f"it was not launched with Train Ticket Bot's persistent profile "
                f"{expected_profile}. Refusing to connect to another browser session."
            )
        )

    if not browser.is_connected():
        _LOGGER.error("Playwright reports the CDP browser disconnected after attach")
        raise RuntimeError(
            f"The {default_browser.name} DevTools connection was not established."
        )
    if not browser.contexts:
        _LOGGER.error("Connected CDP browser has no contexts")
        raise RuntimeError(
            f"{default_browser.name} is connected, but has no browser context."
        )
    if (
        not browser.contexts[0].pages
        and default_browser.name != "Google Chrome"
    ):
        _LOGGER.error("Connected CDP browser has no tabs")
        raise RuntimeError(
            f"{default_browser.name} is connected, but has no open tab."
        )

    try:
        version = _read_cdp_version()
    except (OSError, ValueError) as error:
        version = {"error": str(error)}
    _LOGGER.warning(
        "CDP connection verified: browser=%s version=%s listener=%s "
        "profile_mode=%s, tabs=%s",
        default_browser.name,
        version.get("Browser", "unknown"),
        _process_using_cdp_port() or "unknown listener",
        "Chrome default profile" if default_browser.name == "Google Chrome" else expected_profile,
        len(browser.contexts[0].pages),
    )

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
    """Inspect the current default-browser tab without interacting with it."""
    with connected_edge_page() as page:
        return inspect_page_login(page)


@contextmanager
def connected_edge_page(
    *,
    launch_if_missing: bool = True,
) -> Generator[Page, None, None]:
    """Yield the default browser tab over CDP without closing the browser."""
    with sync_playwright() as playwright:
        browser = _connect_to_default_browser(
            playwright,
            launch_if_missing=launch_if_missing,
        )
        pages = browser.contexts[0].pages
        if detect_default_browser().name == "Google Chrome":
            railway_page = next(
                (page for page in pages if is_official_railway_page(page.url)),
                None,
            )
            if railway_page is None:
                raise RuntimeError(
                    "No official Bangladesh Railway tab is open in Chrome. "
                    "Click START BROWSER first."
                )
            yield railway_page
        else:
            yield pages[0]


def start_default_browser() -> tuple[str, bool]:
    """Open the official Railway site, reusing the default browser if ready."""
    with _DEFAULT_BROWSER_CONNECTION_LOCK:
        default_browser = detect_default_browser()
        reused = _cdp_browser_matches_default(default_browser)
        with sync_playwright() as playwright:
            browser = _connect_to_default_browser_locked(
                playwright,
                launch_if_missing=True,
            )
            official_url = f"https://{OFFICIAL_RAILWAY_HOST}/"
            context = browser.contexts[0]
            pages = list(context.pages)
            if not pages and default_browser.name != "Google Chrome":
                raise RuntimeError(
                    f"{default_browser.name} started without an open browser tab."
                )

            if default_browser.name == "Google Chrome":
                # Inspect every existing tab before creating or navigating one.
                # Any page on the exact official origin is already the correct
                # session and must remain at its current Railway route.
                page = next(
                    (candidate for candidate in pages if is_official_railway_page(candidate.url)),
                    None,
                )
                if page is None:
                    page = context.new_page()
                    page.goto(official_url)
            else:
                page = next(
                    (candidate for candidate in pages if candidate.url == official_url),
                    None,
                )
                if page is None:
                    page = next(
                        (
                            candidate
                            for candidate in pages
                            if is_official_railway_page(candidate.url)
                        ),
                        pages[0],
                    )
                if page.url != official_url:
                    page.goto(official_url)

                # Preserve Edge's existing persistent-profile tab behavior.
                for restored_page in pages:
                    if restored_page is not page:
                        restored_page.close()
                if any(restored_page is not page for restored_page in context.pages):
                    raise RuntimeError(
                        "Edge restored extra tabs that could not be closed. "
                        "Close them manually and retry START BROWSER."
                    )
    return default_browser.name, reused


def get_edge_page_info() -> tuple[str, str]:
    """Connect to the default browser, read one tab, then disconnect."""
    with connected_edge_page() as page:
        return _safe_url(page.url), page.title()
