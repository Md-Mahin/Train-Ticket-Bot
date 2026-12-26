import unittest
from datetime import date

from booking_config import BookingConfigError, validate_booking_config


def valid_config():
    return {
        "from": "Dhaka",
        "to": "Cox's Bazar",
        "journey_date": "30-Jan-2027",
        "booking_open_date": "20-Jan-2027",
        "booking_open_time": "08:00:00",
        "timezone": "Asia/Dhaka",
        "train_name": "COX'S BAZAR EXPRESS",
        "travel_class": "AC_S",
        "passenger_count": 4,
    }


class BookingConfigTests(unittest.TestCase):
    def test_valid_configuration(self):
        config = validate_booking_config(valid_config())
        self.assertEqual(config.origin, "Dhaka")
        self.assertEqual(config.journey_date, date(2027, 1, 30))
        self.assertEqual(config.passenger_count, 4)
        self.assertEqual(config.display_dict()["journey_date"], "30-Jan-2027")

    def test_invalid_dates_and_times_are_rejected(self):
        for key, value in (
            ("journey_date", "not-a-date"),
            ("booking_open_date", "2027/01/20"),
            ("booking_open_time", "25:00:00"),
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
            ("passenger_count", 3),
            ("timezone", "UTC"),
        )
        for key, value in cases:
            with self.subTest(key=key):
                data = valid_config()
                data[key] = value
                with self.assertRaises(BookingConfigError):
                    validate_booking_config(data)

    def test_journey_must_follow_booking_open_date(self):
        data = valid_config()
        data["journey_date"] = "19-Jan-2027"
        with self.assertRaises(BookingConfigError):
            validate_booking_config(data)


if __name__ == "__main__":
    unittest.main()
