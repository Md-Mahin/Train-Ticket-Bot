import json
from pathlib import Path
import tempfile
import unittest
from datetime import date

from booking_config import (
    BookingConfigError,
    CONFIG_TEMPLATE_PATH,
    initialize_default_booking_config,
    load_booking_config,
    validate_booking_config,
)


def valid_config():
    return {
        "from": "Dhaka",
        "to": "Cox's Bazar",
        "journey_date": "30-Jan-2027",
        # Legacy timing fields are retained in old configs and now ignored.
        "booking_open_date": "20-Jan-2027",
        "booking_open_time": "08:00:00",
        "timezone": "Asia/Dhaka",
        "train_name": "COX'S BAZAR EXPRESS",
        "travel_class": "AC_S",
        "passenger_count": 4,
    }


class BookingConfigTests(unittest.TestCase):
    def test_neutral_first_run_template_is_valid(self):
        with CONFIG_TEMPLATE_PATH.open("r", encoding="utf-8") as handle:
            template = json.load(handle)

        self.assertEqual(template["journey_date"], "")
        self.assertEqual(template["train_name"], "")
        self.assertNotIn("booking_open_date", template)
        self.assertNotIn("booking_open_time", template)
        self.assertNotIn("2099", json.dumps(template))

    def test_valid_configuration(self):
        config = validate_booking_config(valid_config())
        self.assertEqual(config.origin, "Dhaka")
        self.assertEqual(config.journey_date, date(2027, 1, 30))
        self.assertEqual(config.booking_open_date, date(2027, 1, 23))
        self.assertEqual(config.booking_open_time.isoformat(), "08:00:00")
        self.assertEqual(config.passenger_count, 4)
        self.assertEqual(config.display_dict()["journey_date"], "30-Jan-2027")

    def test_invalid_dates_and_times_are_rejected(self):
        for key, value in (
            ("journey_date", "not-a-date"),
        ):
            with self.subTest(key=key):
                data = valid_config()
                data[key] = value
                with self.assertRaises(BookingConfigError):
                    validate_booking_config(data)

    def test_missing_and_invalid_fields_are_rejected(self):
        cases = (
            ("train_name", ""),
            ("travel_class", ""),
            ("timezone", "UTC"),
        )
        for key, value in cases:
            with self.subTest(key=key):
                data = valid_config()
                data[key] = value
                with self.assertRaises(BookingConfigError):
                    validate_booking_config(data)

    def test_passenger_count_accepts_one_through_four(self):
        for passenger_count in range(1, 5):
            with self.subTest(passenger_count=passenger_count):
                data = valid_config()
                data["passenger_count"] = passenger_count
                config = validate_booking_config(data)
                self.assertEqual(config.passenger_count, passenger_count)

    def test_missing_passenger_count_defaults_to_four(self):
        data = valid_config()
        del data["passenger_count"]

        config = validate_booking_config(data)

        self.assertEqual(config.passenger_count, 4)

    def test_invalid_passenger_counts_are_rejected(self):
        for passenger_count in (0, 5, -1, True, False, 2.0, "2", None):
            with self.subTest(passenger_count=passenger_count):
                data = valid_config()
                data["passenger_count"] = passenger_count
                with self.assertRaises(BookingConfigError):
                    validate_booking_config(data)

    def test_old_manual_booking_open_values_are_ignored(self):
        data = valid_config()
        data["booking_open_date"] = "2099-01-01"
        data["booking_open_time"] = "not a time"

        config = validate_booking_config(data)

        self.assertEqual(config.booking_open_date, date(2027, 1, 23))
        self.assertEqual(config.booking_open_time.isoformat(), "08:00:00")

    def test_past_and_old_placeholder_journey_dates_are_rejected(self):
        data = valid_config()
        data["journey_date"] = "01-Jan-2020"
        with self.assertRaisesRegex(BookingConfigError, "cannot be in the past"):
            validate_booking_config(data)

        data["journey_date"] = "2099-01-02"
        with self.assertRaisesRegex(BookingConfigError, "first-run placeholder"):
            validate_booking_config(data)

    def test_first_run_copies_legacy_config_without_removing_source(self):
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[1]
        ) as directory:
            root = Path(directory)
            legacy = root / "source" / "booking_config.json"
            target = root / "appdata" / "TrainTicketBot" / "booking_config.json"
            template = root / "booking_config.example.json"
            legacy.parent.mkdir()
            legacy.write_text(json.dumps(valid_config()), encoding="utf-8")
            template.write_text("{}", encoding="utf-8")
            legacy_contents = legacy.read_bytes()

            initialized = initialize_default_booking_config(
                target,
                legacy_path=legacy,
                template_path=template,
            )

            self.assertEqual(initialized, target)
            self.assertEqual(target.read_bytes(), legacy_contents)
            self.assertEqual(legacy.read_bytes(), legacy_contents)
            self.assertEqual(load_booking_config(target).origin, "Dhaka")

    def test_existing_appdata_config_is_never_overwritten(self):
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[1]
        ) as directory:
            root = Path(directory)
            legacy = root / "legacy.json"
            template = root / "template.json"
            target = root / "appdata" / "booking_config.json"
            target.parent.mkdir()
            existing = json.dumps(valid_config()).encode("utf-8")
            target.write_bytes(existing)
            legacy.write_text("legacy data", encoding="utf-8")
            template.write_text("template data", encoding="utf-8")

            initialize_default_booking_config(
                target,
                legacy_path=legacy,
                template_path=template,
            )

            self.assertEqual(target.read_bytes(), existing)
            self.assertEqual(legacy.read_text(encoding="utf-8"), "legacy data")

    def test_first_run_uses_neutral_template_when_no_legacy_config_exists(self):
        with tempfile.TemporaryDirectory(
            dir=Path(__file__).resolve().parents[1]
        ) as directory:
            root = Path(directory)
            legacy = root / "missing-legacy.json"
            template = root / "booking_config.example.json"
            target = root / "appdata" / "booking_config.json"
            template.write_text(json.dumps(valid_config()), encoding="utf-8")

            initialize_default_booking_config(
                target,
                legacy_path=legacy,
                template_path=template,
            )

            self.assertEqual(target.read_bytes(), template.read_bytes())


if __name__ == "__main__":
    unittest.main()
