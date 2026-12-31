import unittest
from pathlib import Path

from app_paths import booking_config_path, chrome_profile_path, edge_profile_path


class UserDataPathTests(unittest.TestCase):
    def test_booking_config_uses_roaming_appdata(self):
        path = booking_config_path({"APPDATA": r"C:\Users\Tester\AppData\Roaming"})

        self.assertEqual(
            path,
            Path(r"C:\Users\Tester\AppData\Roaming\TrainTicketBot\booking_config.json"),
        )

    def test_edge_profile_uses_local_appdata(self):
        path = edge_profile_path({"LOCALAPPDATA": r"C:\Users\Tester\AppData\Local"})

        self.assertEqual(
            path,
            Path(r"C:\Users\Tester\AppData\Local\TrainTicketBot\edge_profile"),
        )

    def test_chrome_profile_uses_separate_local_appdata_directory(self):
        path = chrome_profile_path({"LOCALAPPDATA": r"C:\Users\Tester\AppData\Local"})

        self.assertEqual(
            path,
            Path(r"C:\Users\Tester\AppData\Local\TrainTicketBot\chrome_profile"),
        )


if __name__ == "__main__":
    unittest.main()
