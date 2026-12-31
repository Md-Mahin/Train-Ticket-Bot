import sys
import shutil
import types
import unittest
from contextlib import contextmanager, nullcontext
from pathlib import Path
from uuid import uuid4
from unittest.mock import Mock, patch

import browser_manager


@contextmanager
def temporary_workspace_directory():
    path = Path(__file__).resolve().parents[1] / f"test_profile_{uuid4().hex}"
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path)


class BrowserDetectionTests(unittest.TestCase):
    def test_existing_user_profile_is_preserved_and_legacy_profile_is_copied(self):
        with temporary_workspace_directory() as root:
            legacy = root / "source-profile"
            target = root / "localappdata" / "TrainTicketBot" / "edge_profile"
            legacy.mkdir()
            old_preferences = legacy / "Preferences"
            old_preferences.write_text("legacy", encoding="utf-8")

            returned = browser_manager.prepare_browser_profile(
                target,
                legacy_path=legacy,
            )

            self.assertEqual(returned, target)
            self.assertEqual((target / "Preferences").read_text(encoding="utf-8"), "legacy")
            self.assertEqual(old_preferences.read_text(encoding="utf-8"), "legacy")

    def test_existing_appdata_profile_wins_without_merging_or_overwriting(self):
        with temporary_workspace_directory() as root:
            legacy = root / "source-profile"
            target = root / "localappdata" / "TrainTicketBot" / "edge_profile"
            legacy.mkdir()
            target.mkdir(parents=True)
            (legacy / "Preferences").write_text("legacy", encoding="utf-8")
            (target / "Preferences").write_text("existing", encoding="utf-8")

            browser_manager.prepare_browser_profile(
                target,
                legacy_path=legacy,
            )

            self.assertEqual(
                (target / "Preferences").read_text(encoding="utf-8"),
                "existing",
            )
            self.assertEqual(
                (legacy / "Preferences").read_text(encoding="utf-8"),
                "legacy",
            )

    def test_parses_supported_default_browser_command(self):
        browser = browser_manager.default_browser_from_command(
            '"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --single-argument %1',
            "ChromeHTML",
        )

        self.assertEqual(browser.name, "Google Chrome")
        self.assertEqual(browser.executable.name, "chrome.exe")

    def test_unsupported_default_browser_reports_clear_error(self):
        with self.assertRaisesRegex(RuntimeError, "default browser.*unsupported"):
            browser_manager.default_browser_from_command(
                '"C:\\Program Files\\Mozilla Firefox\\firefox.exe" -osint -url %1',
                "FirefoxURL",
            )

    def test_reads_windows_https_user_choice_and_open_command(self):
        values = {
            (
                browser_manager.DEFAULT_BROWSER_USER_CHOICE_KEY,
                "ProgId",
            ): "ChromeHTML",
            (r"ChromeHTML\shell\open\command", ""): (
                '"C:\\Chrome\\chrome.exe" --single-argument %1'
            ),
        }

        class Key:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

        fake_registry = types.SimpleNamespace(
            HKEY_CURRENT_USER="HKCU",
            HKEY_CLASSES_ROOT="HKCR",
            OpenKey=lambda _root, key_path: Key(),
            QueryValueEx=lambda key, value_name: (
                values[(
                    browser_manager.DEFAULT_BROWSER_USER_CHOICE_KEY
                    if value_name == "ProgId"
                    else r"ChromeHTML\shell\open\command",
                    value_name,
                )],
                1,
            ),
        )

        with patch.dict(sys.modules, {"winreg": fake_registry}):
            browser = browser_manager.detect_default_browser()

        self.assertEqual(browser.name, "Google Chrome")
        self.assertEqual(browser.executable, Path(r"C:\Chrome\chrome.exe"))

    def test_edge_launcher_uses_detected_executable_and_local_cdp(self):
        browser = browser_manager.DefaultBrowser(
            "Microsoft Edge",
            Path(r"C:\Edge\msedge.exe"),
        )
        profile_path = Path("test-user-data") / "edge_profile"
        with (
            patch(
                "browser_manager.prepare_browser_profile",
                return_value=profile_path,
            ),
            patch("browser_manager.subprocess.Popen") as popen,
        ):
            browser_manager.launch_default_browser(
                browser,
                profile_path=profile_path,
            )

        args, kwargs = popen.call_args
        self.assertEqual(args[0][0], str(browser.executable))
        self.assertIn("--remote-debugging-address=127.0.0.1", args[0])
        self.assertIn("--remote-debugging-port=9222", args[0])
        self.assertIn(
            f"--user-data-dir={profile_path}",
            args[0],
        )
        self.assertEqual(
            [
                argument
                for argument in args[0]
                if argument.startswith(("http://", "https://"))
            ],
            ["https://eticket.railway.gov.bd/"],
        )
        self.assertEqual(profile_path.name, "edge_profile")
        self.assertEqual(args[0][-1], "https://eticket.railway.gov.bd/")
        self.assertFalse(any("extensions" in arg.casefold() for arg in args[0]))
        self.assertTrue(kwargs["close_fds"])

    def test_chrome_launcher_uses_default_profile_without_user_data_dir(self):
        chrome = browser_manager.DefaultBrowser(
            "Google Chrome", Path(r"C:\Chrome\chrome.exe")
        )
        with (
            patch("browser_manager.prepare_browser_profile") as prepare,
            patch(
                "browser_manager.subprocess.Popen",
                return_value=Mock(pid=321, stderr=None),
            ) as popen,
        ):
            launch = browser_manager.launch_default_browser(chrome)

        command = popen.call_args.args[0]
        self.assertFalse(any(arg.startswith("--user-data-dir") for arg in command))
        self.assertIn("--remote-debugging-port=9222", command)
        self.assertIn("--remote-debugging-address=127.0.0.1", command)
        self.assertIn("https://eticket.railway.gov.bd/", command)
        prepare.assert_not_called()
        self.assertEqual(launch.process.pid, 321)

    def test_cdp_validation_requires_chrome_default_profile_without_switch(self):
        chrome = browser_manager.DefaultBrowser("Google Chrome", Path(r"C:\Chrome\chrome.exe"))
        with patch("browser_manager._cdp_listener_command_line", return_value='"C:\\Chrome\\chrome.exe" --remote-debugging-port=9222'):
            self.assertTrue(browser_manager._cdp_listener_uses_profile(Path("ignored"), browser=chrome))
        with patch("browser_manager._cdp_listener_command_line", return_value='chrome.exe --user-data-dir=C:\\profile --remote-debugging-port=9222'):
            self.assertFalse(browser_manager._cdp_listener_uses_profile(Path("ignored"), browser=chrome))

    def test_edge_launcher_keeps_existing_persistent_profile_behavior(self):
        edge = browser_manager.DefaultBrowser("Microsoft Edge", Path(r"C:\Edge\msedge.exe"))
        with (
            patch("browser_manager.prepare_browser_profile", side_effect=lambda path: path) as prepare,
            patch("browser_manager.subprocess.Popen", return_value=Mock(pid=123, stderr=None)) as popen,
        ):
            browser_manager.launch_default_browser(edge)
        prepare.assert_called_once_with(browser_manager.DEFAULT_BROWSER_PROFILE)
        self.assertIn(f"--user-data-dir={browser_manager.DEFAULT_BROWSER_PROFILE}", popen.call_args.args[0])

    def test_chrome_startup_crash_reports_pid_and_chrome_fatal_error(self):
        chrome = browser_manager.DefaultBrowser(
            "Google Chrome", Path(r"C:\Chrome\chrome.exe")
        )
        launch_result = browser_manager.BrowserLaunch(
            process=Mock(pid=4242, poll=Mock(return_value=21)),
            startup_errors=browser_manager.deque([
                "[4242:9:FATAL:platform_channel.cc(89)] Check failed: Access is denied. (0x5)"
            ], maxlen=40),
            command_line='"C:\\Chrome\\chrome.exe" --remote-debugging-port=9222 --user-data-dir=C:\\profile',
        )
        chromium = types.SimpleNamespace(
            connect_over_cdp=Mock(side_effect=browser_manager.PlaywrightError("refused"))
        )
        with (
            patch("browser_manager.detect_default_browser", return_value=chrome),
            patch("browser_manager._process_using_cdp_port", return_value=None),
            patch("browser_manager.launch_default_browser", return_value=launch_result),
            patch("browser_manager._profile_startup_state", return_value="exists=True"),
            self.assertRaisesRegex(RuntimeError, r"(?s)PID 4242.*FATAL:platform_channel"),
        ):
            browser_manager._connect_to_default_browser(types.SimpleNamespace(chromium=chromium))

    def test_reports_process_when_cdp_port_is_occupied_but_unavailable(self):
        chrome = browser_manager.DefaultBrowser(
            "Google Chrome", Path(r"C:\Chrome\chrome.exe")
        )
        chromium = types.SimpleNamespace(
            connect_over_cdp=Mock(side_effect=browser_manager.PlaywrightError("refused"))
        )
        with (
            patch("browser_manager.detect_default_browser", return_value=chrome),
            patch("browser_manager._process_using_cdp_port", return_value="chrome.exe (PID 4321)"),
            patch("browser_manager.launch_default_browser") as launch,
            self.assertRaisesRegex(RuntimeError, r"chrome.exe \(PID 4321\)"),
        ):
            browser_manager._connect_to_default_browser(types.SimpleNamespace(chromium=chromium))

        launch.assert_not_called()

    def test_cdp_browser_identity_must_match_default(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b'{"Browser":"Chrome/135.0"}'

        edge = browser_manager.DefaultBrowser(
            "Microsoft Edge",
            Path(r"C:\Edge\msedge.exe"),
        )
        with patch("browser_manager.urlopen", return_value=Response()):
            self.assertFalse(browser_manager._cdp_browser_matches_default(edge))

    def test_cdp_browser_identity_detects_chrome_and_edge(self):
        chrome = browser_manager.DefaultBrowser("Google Chrome", Path(r"C:\Chrome\chrome.exe"))
        edge = browser_manager.DefaultBrowser("Microsoft Edge", Path(r"C:\Edge\msedge.exe"))

        class Response:
            def __init__(self, product):
                self.product = product

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return ('{"Browser":"' + self.product + '"}').encode()

        with patch("browser_manager.urlopen", return_value=Response("Chrome/135.0")):
            self.assertTrue(browser_manager._cdp_browser_matches_default(chrome))
        with patch("browser_manager.urlopen", return_value=Response("Edg/135.0")):
            self.assertTrue(browser_manager._cdp_browser_matches_default(edge))

    def test_wrong_browser_on_cdp_port_is_named_and_never_connected(self):
        edge = browser_manager.DefaultBrowser("Microsoft Edge", Path(r"C:\Edge\msedge.exe"))
        chromium = Mock()
        with (
            patch("browser_manager.detect_default_browser", return_value=edge),
            patch(
                "browser_manager._cdp_listener_identity",
                return_value=("Google Chrome", "chrome.exe (PID 1234)"),
            ),
            patch("browser_manager.launch_default_browser") as launch,
            self.assertRaisesRegex(
                RuntimeError,
                r"Google Chrome.*Windows default browser is Microsoft Edge",
            ),
        ):
            browser_manager._connect_to_default_browser(
                types.SimpleNamespace(chromium=chromium)
            )

        chromium.connect_over_cdp.assert_not_called()
        launch.assert_not_called()

    def test_listener_identity_uses_process_and_cdp_product(self):
        with (
            patch("browser_manager._process_using_cdp_port", return_value="msedge.exe (PID 2468)"),
            patch("browser_manager._read_cdp_version", return_value={"Browser": "Edg/135.0"}),
        ):
            self.assertEqual(
                browser_manager._cdp_listener_identity(),
                ("Microsoft Edge", "msedge.exe (PID 2468)"),
            )

    def test_does_not_connect_when_default_browser_is_unsupported(self):
        chromium = Mock()
        playwright = types.SimpleNamespace(chromium=chromium)
        with (
            patch(
                "browser_manager.detect_default_browser",
                side_effect=RuntimeError("unsupported default browser"),
            ),
            self.assertRaisesRegex(RuntimeError, "unsupported default browser"),
        ):
            browser_manager._connect_to_default_browser(playwright)

        chromium.connect_over_cdp.assert_not_called()

    def test_existing_browser_only_mode_does_not_launch_a_browser(self):
        chromium = Mock()
        chromium.connect_over_cdp.side_effect = browser_manager.PlaywrightError(
            "CDP is unavailable"
        )
        playwright = types.SimpleNamespace(chromium=chromium)
        default = browser_manager.DefaultBrowser(
            "Microsoft Edge",
            Path(r"C:\Edge\msedge.exe"),
        )
        with (
            patch("browser_manager.detect_default_browser", return_value=default),
            patch("browser_manager._cdp_listener_identity", return_value=(None, None)),
            patch("browser_manager.launch_default_browser") as launch,
            self.assertRaisesRegex(RuntimeError, "Click START BROWSER first"),
        ):
            browser_manager._connect_to_default_browser(
                playwright,
                launch_if_missing=False,
            )

        launch.assert_not_called()

    def test_refuses_an_existing_cdp_endpoint_for_another_browser(self):
        browser = Mock()
        browser.is_connected.return_value = True
        browser.contexts = [types.SimpleNamespace(pages=[object()])]
        playwright = types.SimpleNamespace(
            chromium=types.SimpleNamespace(
                connect_over_cdp=Mock(return_value=browser)
            )
        )
        default = browser_manager.DefaultBrowser(
            "Microsoft Edge",
            Path(r"C:\Edge\msedge.exe"),
        )
        with (
            patch("browser_manager.detect_default_browser", return_value=default),
            patch("browser_manager._cdp_listener_identity", return_value=("Google Chrome", "chrome.exe (PID 1234)")),
            patch("browser_manager._cdp_browser_matches_default", return_value=False),
            self.assertRaisesRegex(RuntimeError, "Google Chrome.*Microsoft Edge"),
        ):
            browser_manager._connect_to_default_browser(playwright)

    def test_chrome_connection_reuses_existing_cdp_process(self):
        chrome = browser_manager.DefaultBrowser("Google Chrome", Path(r"C:\Chrome\chrome.exe"))
        page = Mock(url="https://eticket.railway.gov.bd/")
        browser = Mock()
        browser.is_connected.return_value = True
        browser.contexts = [types.SimpleNamespace(pages=[page])]
        chromium = types.SimpleNamespace(connect_over_cdp=Mock(return_value=browser))
        with (
            patch("browser_manager.detect_default_browser", return_value=chrome),
            patch("browser_manager._cdp_listener_identity", return_value=("Google Chrome", "chrome.exe (PID 2222)")),
            patch("browser_manager._cdp_browser_matches_default", return_value=True),
            patch("browser_manager._read_cdp_version", return_value={"Browser": "Chrome/135.0"}),
            patch("browser_manager._cdp_listener_uses_profile", return_value=True),
            patch("browser_manager.launch_default_browser") as launch,
        ):
            connected = browser_manager._connect_to_default_browser(
                types.SimpleNamespace(chromium=chromium)
            )

        self.assertIs(connected, browser)
        chromium.connect_over_cdp.assert_called_once_with(
            browser_manager.CDP_ENDPOINT,
            timeout=browser_manager.CDP_TIMEOUT_MS,
        )
        launch.assert_not_called()

    def test_edge_connection_reuses_existing_cdp_process(self):
        edge = browser_manager.DefaultBrowser("Microsoft Edge", Path(r"C:\Edge\msedge.exe"))
        page = Mock(url="https://eticket.railway.gov.bd/")
        browser = Mock()
        browser.is_connected.return_value = True
        browser.contexts = [types.SimpleNamespace(pages=[page])]
        chromium = types.SimpleNamespace(connect_over_cdp=Mock(return_value=browser))
        with (
            patch("browser_manager.detect_default_browser", return_value=edge),
            patch("browser_manager._cdp_listener_identity", return_value=("Microsoft Edge", "msedge.exe (PID 1234)")),
            patch("browser_manager._cdp_browser_matches_default", return_value=True),
            patch("browser_manager._cdp_listener_uses_profile", return_value=True),
            patch("browser_manager._read_cdp_version", return_value={"Browser": "Edg/135.0"}),
            patch("browser_manager.launch_default_browser") as launch,
        ):
            connected = browser_manager._connect_to_default_browser(
                types.SimpleNamespace(chromium=chromium)
            )

        self.assertIs(connected, browser)
        chromium.connect_over_cdp.assert_called_once_with(
            browser_manager.CDP_ENDPOINT,
            timeout=browser_manager.CDP_TIMEOUT_MS,
        )
        launch.assert_not_called()

    def test_start_browser_reuses_existing_cdp_session(self):
        page = Mock(url="https://eticket.railway.gov.bd/login")
        browser = browser_manager.DefaultBrowser(
            "Microsoft Edge",
            Path(r"C:\Edge\msedge.exe"),
        )
        connected_browser = types.SimpleNamespace(
            contexts=[types.SimpleNamespace(pages=[page])]
        )
        with (
            patch("browser_manager.detect_default_browser", return_value=browser),
            patch("browser_manager._cdp_browser_matches_default", return_value=True),
            patch("browser_manager.sync_playwright", return_value=nullcontext(object())),
            patch(
                "browser_manager._connect_to_default_browser_locked",
                return_value=connected_browser,
            ),
            patch("browser_manager.launch_default_browser") as launch,
        ):
            result = browser_manager.start_default_browser()

        self.assertEqual(result, ("Microsoft Edge", True))
        page.goto.assert_called_once_with("https://eticket.railway.gov.bd/")
        launch.assert_not_called()

    def test_start_browser_navigates_existing_tab_to_railway(self):
        page = Mock(url="edge://extensions/")
        browser = browser_manager.DefaultBrowser(
            "Microsoft Edge",
            Path(r"C:\Edge\msedge.exe"),
        )
        connected_browser = types.SimpleNamespace(
            contexts=[types.SimpleNamespace(pages=[page])]
        )
        with (
            patch("browser_manager.detect_default_browser", return_value=browser),
            patch("browser_manager._cdp_browser_matches_default", return_value=True),
            patch("browser_manager.sync_playwright", return_value=nullcontext(object())),
            patch(
                "browser_manager._connect_to_default_browser_locked",
                return_value=connected_browser,
            ),
        ):
            result = browser_manager.start_default_browser()

        self.assertEqual(result, ("Microsoft Edge", True))
        page.goto.assert_called_once_with("https://eticket.railway.gov.bd/")

    def test_chrome_start_browser_preserves_existing_tabs_and_opens_railway(self):
        personal_page = Mock(url="https://example.com/")
        chrome = browser_manager.DefaultBrowser(
            "Google Chrome", Path(r"C:\Chrome\chrome.exe")
        )
        context = types.SimpleNamespace(pages=[personal_page])
        context.new_page = Mock()
        railway_page = Mock(url="about:blank")
        context.new_page.return_value = railway_page
        connected_browser = types.SimpleNamespace(contexts=[context])
        with (
            patch("browser_manager.detect_default_browser", return_value=chrome),
            patch("browser_manager._cdp_browser_matches_default", return_value=True),
            patch("browser_manager.sync_playwright", return_value=nullcontext(object())),
            patch("browser_manager._connect_to_default_browser_locked", return_value=connected_browser),
        ):
            result = browser_manager.start_default_browser()

        self.assertEqual(result, ("Google Chrome", True))
        context.new_page.assert_called_once_with()
        railway_page.goto.assert_called_once_with("https://eticket.railway.gov.bd/")
        personal_page.goto.assert_not_called()
        personal_page.close.assert_not_called()

    def test_chrome_start_browser_reuses_official_origin_tab_without_navigation(self):
        unrelated = [Mock(url="https://example.com/"), Mock(url="chrome://extensions/")]
        railway_page = Mock(url="https://eticket.railway.gov.bd/login?next=trains")
        pages = [*unrelated, railway_page]
        context = types.SimpleNamespace(pages=pages, new_page=Mock())
        browser = browser_manager.DefaultBrowser("Google Chrome", Path(r"C:\Chrome\chrome.exe"))
        connected_browser = types.SimpleNamespace(contexts=[context])
        with (
            patch("browser_manager.detect_default_browser", return_value=browser),
            patch("browser_manager._cdp_browser_matches_default", return_value=True),
            patch("browser_manager.sync_playwright", return_value=nullcontext(object())),
            patch("browser_manager._connect_to_default_browser_locked", return_value=connected_browser),
            patch("browser_manager.launch_default_browser") as launch,
        ):
            result = browser_manager.start_default_browser()

        self.assertEqual(result, ("Google Chrome", True))
        context.new_page.assert_not_called()
        railway_page.goto.assert_not_called()
        for tab in unrelated:
            tab.goto.assert_not_called()
            tab.close.assert_not_called()
        launch.assert_not_called()

    def test_repeated_chrome_start_clicks_create_only_one_railway_tab(self):
        chrome = browser_manager.DefaultBrowser("Google Chrome", Path(r"C:\Chrome\chrome.exe"))
        personal_tabs = [Mock(url="https://example.com/"), Mock(url="chrome://extensions/")]

        class Tab:
            def __init__(self):
                self.url = "about:blank"
                self.goto_calls = []

            def goto(self, url):
                self.goto_calls.append(url)
                self.url = url

        context = types.SimpleNamespace(pages=list(personal_tabs))

        def create_tab():
            page = Tab()
            context.pages.append(page)
            return page

        context.new_page = Mock(side_effect=create_tab)
        connected_browser = types.SimpleNamespace(contexts=[context])
        with (
            patch("browser_manager.detect_default_browser", return_value=chrome),
            patch("browser_manager._cdp_browser_matches_default", return_value=True),
            patch("browser_manager.sync_playwright", return_value=nullcontext(object())),
            patch("browser_manager._connect_to_default_browser_locked", return_value=connected_browser) as connect,
            patch("browser_manager.launch_default_browser") as launch,
        ):
            self.assertEqual(browser_manager.start_default_browser(), ("Google Chrome", True))
            self.assertEqual(browser_manager.start_default_browser(), ("Google Chrome", True))

        self.assertEqual(connect.call_count, 2)
        self.assertEqual(context.new_page.call_count, 1)
        railway_tabs = [page for page in context.pages if browser_manager.is_official_railway_page(page.url)]
        self.assertEqual(len(railway_tabs), 1)
        self.assertEqual(railway_tabs[0].goto_calls, ["https://eticket.railway.gov.bd/"])
        for tab in personal_tabs:
            self.assertEqual(tab.mock_calls, [])
        launch.assert_not_called()

    def test_chrome_automation_selects_existing_railway_tab(self):
        chrome = browser_manager.DefaultBrowser("Google Chrome", Path(r"C:\Chrome\chrome.exe"))
        personal = Mock(url="https://example.com/")
        railway = Mock(url="https://eticket.railway.gov.bd/booking/search")
        connected_browser = types.SimpleNamespace(
            contexts=[types.SimpleNamespace(pages=[personal, railway])]
        )
        with (
            patch("browser_manager.detect_default_browser", return_value=chrome),
            patch("browser_manager.sync_playwright", return_value=nullcontext(object())),
            patch("browser_manager._connect_to_default_browser", return_value=connected_browser),
        ):
            with browser_manager.connected_edge_page() as selected:
                self.assertIs(selected, railway)

    def test_edge_start_browser_closes_restored_extensions_tab_and_keeps_railway(self):
        railway_page = Mock(url="https://eticket.railway.gov.bd/")
        extensions_page = Mock(url="edge://extensions/")
        browser = browser_manager.DefaultBrowser(
            "Microsoft Edge",
            Path(r"C:\Edge\msedge.exe"),
        )
        context = types.SimpleNamespace(pages=[extensions_page, railway_page])
        connected_browser = types.SimpleNamespace(contexts=[context])
        with (
            patch("browser_manager.detect_default_browser", return_value=browser),
            patch("browser_manager._cdp_browser_matches_default", return_value=True),
            patch("browser_manager.sync_playwright", return_value=nullcontext(object())),
            patch(
                "browser_manager._connect_to_default_browser_locked",
                return_value=connected_browser,
            ),
        ):
            extensions_page.close.side_effect = lambda: context.pages.remove(
                extensions_page
            )
            result = browser_manager.start_default_browser()

        self.assertEqual(result, ("Microsoft Edge", True))
        extensions_page.close.assert_called_once_with()
        railway_page.close.assert_not_called()
        railway_page.goto.assert_not_called()
        self.assertEqual(context.pages, [railway_page])


if __name__ == "__main__":
    unittest.main()
