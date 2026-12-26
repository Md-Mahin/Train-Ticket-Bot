import unittest
from datetime import datetime, timedelta, timezone

from booking_config import validate_booking_config
from scheduler import seconds_until_opening, wait_until_opening


def config():
    return validate_booking_config({
        "from": "Dhaka",
        "to": "Cox's Bazar",
        "journey_date": "30-Jan-2027",
        "booking_open_date": "20-Jan-2027",
        "booking_open_time": "08:00:00",
        "timezone": "Asia/Dhaka",
        "train_name": "COX'S BAZAR EXPRESS",
        "travel_class": "AC_S",
        "passenger_count": 4,
    })


class SchedulerTests(unittest.TestCase):
    dhaka = timezone(timedelta(hours=6), name="Asia/Dhaka")

    def test_before_opening(self):
        now = datetime(2027, 1, 20, 7, 59, 0, tzinfo=self.dhaka)
        self.assertAlmostEqual(seconds_until_opening(config(), now), 60.0)

    def test_exact_opening(self):
        now = datetime(2027, 1, 20, 8, 0, 0, tzinfo=self.dhaka)
        self.assertEqual(seconds_until_opening(config(), now), 0.0)

    def test_after_opening(self):
        now = datetime(2027, 1, 20, 8, 1, 0, tzinfo=self.dhaka)
        self.assertLess(seconds_until_opening(config(), now), 0)

    def test_wait_returns_immediately_at_or_after_opening(self):
        now = datetime(2027, 1, 20, 8, 1, 0, tzinfo=self.dhaka)
        result = wait_until_opening(
            config(),
            now=lambda: now,
            sleep=lambda _: self.fail("sleep should not be called"),
        )
        self.assertTrue(result)


if __name__ == "__main__":
    unittest.main()
