import unittest
from datetime import datetime, timedelta, timezone

from booking_config import validate_booking_config
from scheduler import opening_status, seconds_until_opening, wait_until_opening


def config(journey_date="30-Jan-2027"):
    return validate_booking_config({
        "from": "Dhaka",
        "to": "Cox's Bazar",
        "journey_date": journey_date,
        "booking_open_date": "2099-01-01",  # Ignored legacy setting.
        "booking_open_time": "00:00:00",  # Ignored legacy setting.
        "timezone": "Asia/Dhaka",
        "train_name": "COX'S BAZAR EXPRESS",
        "travel_class": "AC_S",
        "passenger_count": 4,
    })


class SchedulerTests(unittest.TestCase):
    dhaka = timezone(timedelta(hours=6), name="Asia/Dhaka")

    def run_fake_wait(self, journey_date, start, expected_seconds):
        booking = config(journey_date)
        now = [start]
        sleeps = []

        def sleep(seconds):
            sleeps.append(seconds)
            now[0] += timedelta(seconds=seconds)

        result = wait_until_opening(
            booking,
            now=lambda: now[0],
            sleep=sleep,
        )

        self.assertTrue(result)
        self.assertEqual(sum(sleeps), expected_seconds)
        self.assertEqual(now[0], booking.booking_opening)

    def test_one_hour_before_release_waits_until_exact_release(self):
        self.run_fake_wait(
            "30-Jan-2027",
            datetime(2027, 1, 23, 7, 0, tzinfo=self.dhaka),
            3600,
        )

    def test_ten_minutes_before_release_waits_until_exact_release(self):
        self.run_fake_wait(
            "30-Jan-2027",
            datetime(2027, 1, 23, 7, 50, tzinfo=self.dhaka),
            600,
        )

    def test_exactly_0800_starts_immediately(self):
        now = datetime(2027, 1, 23, 8, 0, tzinfo=self.dhaka)
        self.assertEqual(seconds_until_opening(config(), now), 0)
        wait_until_opening(
            config(),
            now=lambda: now,
            sleep=lambda _: self.fail("sleep must not run at release time"),
        )

    def test_after_0800_starts_immediately(self):
        now = datetime(2027, 1, 23, 8, 0, 1, tzinfo=self.dhaka)
        self.assertLess(seconds_until_opening(config(), now), 0)
        wait_until_opening(
            config(),
            now=lambda: now,
            sleep=lambda _: self.fail("sleep must not run after release time"),
        )

    def test_journey_more_than_seven_days_ahead_waits_for_its_release(self):
        booking = config("30-Jan-2027")
        now = datetime(2027, 1, 20, 8, 0, tzinfo=self.dhaka)
        self.assertEqual(booking.booking_open_date.isoformat(), "2027-01-23")
        self.assertEqual(seconds_until_opening(booking, now), 3 * 24 * 60 * 60)
        self.assertIn("23-Jan-2027 08:00 AM Asia/Dhaka", opening_status(booking, 600))
        self.assertIn("00:10:00 remaining", opening_status(booking, 600))

    def test_release_calculation_crosses_month_and_year_boundaries(self):
        booking = config("05-Jan-2027")
        self.assertEqual(booking.booking_open_date.isoformat(), "2026-12-29")
        self.assertEqual(booking.booking_opening.hour, 8)
        self.assertEqual(booking.booking_opening.utcoffset(), timedelta(hours=6))

    def test_timezone_aware_now_in_utc_matches_dhaka_release(self):
        utc = timezone.utc
        now = datetime(2027, 1, 23, 2, 0, tzinfo=utc)
        self.assertEqual(seconds_until_opening(config(), now), 0)

    def test_naive_now_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "timezone information"):
            seconds_until_opening(config(), datetime(2027, 1, 23, 8, 0))


if __name__ == "__main__":
    unittest.main()
