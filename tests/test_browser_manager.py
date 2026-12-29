import sys
import tempfile
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

import browser_manager


class BrowserDetectionTests(unittest.TestCase):
    def test_existing_user_profile_is_preserved_and_legacy_profile_is_copied(self):
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[1]
        ) as directory:
            root = Path(directory)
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
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[1]
        ) as directory:
            root = Path(directory)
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

    def test_launcher_uses_only_detected_executable_with_local_cdp(self):
        browser = browser_manager.DefaultBrowser(
            "Google Chrome",
            Path(r"C:\Chrome\chrome.exe"),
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
        self.assertEqual(profile_path.name, "edge_profile")
        self.assertEqual(args[0][-1], "https://eticket.railway.gov.bd/")
        self.assertFalse(any("extensions" in arg.casefold() for arg in args[0]))
        self.assertTrue(kwargs["close_fds"])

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
            patch("browser_manager._cdp_browser_matches_default", return_value=False),
            self.assertRaisesRegex(RuntimeError, "not the detected Windows default browser"),
        ):
            browser_manager._connect_to_default_browser(playwright)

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
        page.goto.assert_not_called()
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


if __name__ == "__main__":
    unittest.main()
