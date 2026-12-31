import json
from pathlib import Path
import tempfile
import unittest
from datetime import date, timedelta

from booking_config import BookingConfigError
from ui import (
    COACH_INFO_HELP,
    IMPORTANT_NOTES,
    STATION_NAMES,
    TRAIN_NAMES,
    USAGE_GUIDE_STEPS,
    create_runtime_booking_config,
    filter_station_names,
    filter_train_names,
    format_calendar_date,
)


class RuntimeGuiConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[1]
        )
        self.addCleanup(self.temp_dir.cleanup)
        self.config_path = Path(self.temp_dir.name) / "saved-config.json"
        self.config_path.write_text(
            json.dumps({
                "from": "Dhaka",
                "to": "Chattogram",
                "journey_date": "2027-01-10",
                "booking_open_date": "2027-01-01",
                "booking_open_time": "20:15:00",
                "timezone": "Asia/Dhaka",
                "train_name": "SUBORNO EXPRESS",
                "travel_class": "S_CHAIR",
                "passenger_count": 1,
            }),
            encoding="utf-8",
        )

    def test_station_dropdown_filters_verified_station_names(self):
        self.assertEqual(
            filter_station_names("dhaka canton"),
            ("Dhaka_Cantonment",),
        )
        self.assertIn("Chattogram", filter_station_names("chatt"))
        self.assertEqual(filter_station_names("not a station"), ())
        self.assertEqual(
            filter_station_names(""),
            tuple(sorted(STATION_NAMES, key=str.casefold)),
        )
        self.assertEqual(
            filter_station_names("a"),
            tuple(sorted(filter_station_names("a"), key=str.casefold)),
        )

    def test_train_catalog_contains_unique_names_without_service_numbers(self):
        self.assertIn("SUBORNO EXPRESS", TRAIN_NAMES)
        self.assertIn("PABNA GODHULI EXPRESS", TRAIN_NAMES)
        self.assertIn("PABNA PROBHATI EXPRESS", TRAIN_NAMES)
        self.assertTrue(all("(" not in train for train in TRAIN_NAMES))
        self.assertEqual(len(TRAIN_NAMES), len(set(TRAIN_NAMES)))

    def test_train_filter_matches_names_independent_of_origin(self):
        self.assertEqual(
            filter_train_names("suborno", origin="Dhaka"),
            ("SUBORNO EXPRESS",),
        )
        self.assertEqual(filter_train_names("suborno", origin="Chattogram"),
                         ("SUBORNO EXPRESS",))
        self.assertEqual(filter_train_names("808", origin="Pabna"), ())
        self.assertEqual(filter_train_names("not a train", origin="Pabna"), ())

    def test_train_filter_ignores_numbers_as_search_terms(self):
        self.assertEqual(filter_train_names("701"), ())
        self.assertEqual(filter_train_names("suborno"), ("SUBORNO EXPRESS",))

    def test_train_catalog_omits_suspended_services_and_uses_live_coach_info(self):
        self.assertFalse(any("MOITREE" in train for train in TRAIN_NAMES))
        self.assertFalse(any("JAHANABAD EXPRESS" in train for train in TRAIN_NAMES))
        self.assertIn("Railway seat map after search", COACH_INFO_HELP)

    def test_usage_guide_has_ten_ordered_steps_and_booking_safety_notes(self):
        self.assertEqual(len(USAGE_GUIDE_STEPS), 10)
        self.assertIn("From and To", USAGE_GUIDE_STEPS[0])
        self.assertIn("journey date", USAGE_GUIDE_STEPS[1])
        self.assertIn("exact train name", USAGE_GUIDE_STEPS[2])
        self.assertIn("passenger count (1–4)", USAGE_GUIDE_STEPS[3])
        self.assertIn("START BROWSER", USAGE_GUIDE_STEPS[4])
        self.assertIn("CAPTCHA", USAGE_GUIDE_STEPS[5])
        self.assertIn("Start Automation", USAGE_GUIDE_STEPS[6])
        self.assertIn("available seats", USAGE_GUIDE_STEPS[7])
        self.assertIn("seat selection", USAGE_GUIDE_STEPS[8])
        self.assertIn("OTP and payment manually", USAGE_GUIDE_STEPS[9])

    def test_important_notes_cover_manual_booking_and_account_safety(self):
        self.assertEqual(len(IMPORTANT_NOTES), 6)
        all_notes = " ".join(IMPORTANT_NOTES).casefold()
        for required_text in (
            "keep the browser open",
            "train, date, route and class",
            "availability can change",
            "does not guarantee",
            "never share your password, otp or payment information",
            "complete the final booking confirmation and payment manually",
        ):
            with self.subTest(required_text=required_text):
                self.assertIn(required_text, all_notes)

    def test_calendar_date_uses_booking_config_iso_format(self):
        self.assertEqual(
            format_calendar_date(date(2027, 1, 5)),
            "2027-01-05",
        )

    def make_config(self, **overrides):
        values = {
            "origin": "Rajshahi",
            "destination": "Dhaka",
            "journey_date": "2027-01-05",
            "train_name": "PADMA EXPRESS",
            "travel_class": "S_CHAIR",
            "passenger_count": "2",
        }
        values.update(overrides)
        return create_runtime_booking_config(
            **values,
            config_path=self.config_path,
        )

    def test_builds_runtime_config_from_gui_values_and_saved_timing(self):
        config = self.make_config()

        self.assertEqual(config.origin, "Rajshahi")
        self.assertEqual(config.destination, "Dhaka")
        self.assertEqual(config.journey_date, date(2027, 1, 5))
        self.assertEqual(config.train_name, "PADMA EXPRESS")
        self.assertEqual(config.travel_class, "S_CHAIR")
        self.assertEqual(config.passenger_count, 2)
        self.assertEqual(
            config.booking_open_date,
            config.journey_date - timedelta(days=7),
        )
        self.assertEqual(config.booking_open_time.isoformat(), "08:00:00")
        self.assertEqual(config.timezone, "Asia/Dhaka")

    def test_accepts_all_passenger_counts(self):
        for count in range(1, 5):
            with self.subTest(count=count):
                self.assertEqual(
                    self.make_config(passenger_count=str(count)).passenger_count,
                    count,
                )

    def test_accepts_existing_journey_date_formats(self):
        for journey_date in ("2027-01-05", "05-Jan-2027", "05 Jan 2027"):
            with self.subTest(journey_date=journey_date):
                self.assertEqual(
                    self.make_config(journey_date=journey_date).journey_date,
                    date(2027, 1, 5),
                )

    def test_rejects_invalid_passenger_counts(self):
        for count in ("0", "5", "-1", "2.5", "", True, 2.5):
            with self.subTest(count=count):
                with self.assertRaises(BookingConfigError):
                    self.make_config(passenger_count=count)

    def test_rejects_missing_or_identical_stations(self):
        for overrides in (
            {"origin": " "},
            {"destination": ""},
            {"destination": "rajshahi"},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(BookingConfigError):
                    self.make_config(**overrides)

    def test_rejects_invalid_journey_date_and_missing_train_or_class(self):
        for overrides in (
            {"journey_date": "2027/01/05"},
            {"train_name": " "},
            {"travel_class": ""},
            {"travel_class": "Select class"},
            {"travel_class": "UNKNOWN_CLASS"},
        ):
            with self.subTest(overrides=overrides):
                with self.assertRaises(BookingConfigError):
                    self.make_config(**overrides)

    def test_gui_ignores_legacy_placeholder_release_values_without_overwriting(self):
        saved_config = json.loads(self.config_path.read_text(encoding="utf-8"))
        saved_config["journey_date"] = "2099-01-02"
        saved_config["booking_open_date"] = "2099-01-01"
        saved_config["booking_open_time"] = "00:00:00"
        self.config_path.write_text(json.dumps(saved_config), encoding="utf-8")
        previous_contents = self.config_path.read_bytes()

        config = self.make_config(journey_date="2027-01-05")

        self.assertEqual(config.booking_open_date, date(2026, 12, 29))
        self.assertEqual(config.booking_open_time.isoformat(), "08:00:00")
        self.assertEqual(self.config_path.read_bytes(), previous_contents)


if __name__ == "__main__":
    unittest.main()
