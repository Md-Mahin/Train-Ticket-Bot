import unittest
from unittest.mock import Mock, patch

from booking_inspector import inspect_booking_page
from browser_manager import LoginInspection, LoginStatus


OFFICIAL_HOME = "https://eticket.railway.gov.bd/"
SEARCH_URL = "https://eticket.railway.gov.bd/booking/train/search"
SEARCH_TITLE = "Train Search Result | Bangladesh Railway E-ticketing Service"


def login_inspection(
    url: str,
    status: LoginStatus,
    official_site: bool = True,
) -> LoginInspection:
    return LoginInspection(
        url=url,
        title=SEARCH_TITLE if url == SEARCH_URL else "Railway",
        official_site=official_site,
        login_form_visible=status is LoginStatus.LOGGED_OUT,
        guest_login_indicator_visible=False,
        train_search_results_visible=status is LoginStatus.LOGGED_IN,
        visible_train_result_count=1 if status is LoginStatus.LOGGED_IN else 0,
        status=status,
        evidence="test fixture",
    )


class BookingInspectorTests(unittest.TestCase):
    def test_official_homepage_with_unknown_login_stops_safely(self):
        page = Mock()
        page.url = OFFICIAL_HOME
        login = login_inspection(OFFICIAL_HOME, LoginStatus.UNKNOWN)

        with patch("booking_inspector.inspect_page_login", return_value=login):
            result = inspect_booking_page(page)

        self.assertTrue(result.official_site)
        self.assertIs(result.login_status, LoginStatus.UNKNOWN)
        self.assertFalse(result.inspected)
        self.assertEqual(result.fields, ())
        page.evaluate.assert_not_called()

    def test_logged_in_search_page_inspects_booking_and_result_fixture(self):
        page = Mock()
        page.url = SEARCH_URL
        page.evaluate.return_value = {
            "fields": [
                {
                    "kind": "origin",
                    "controlType": "input:text",
                    "name": "dest_from",
                    "id": "",
                },
                {
                    "kind": "destination",
                    "controlType": "input:text",
                    "name": "dest_to",
                    "id": "",
                },
                {
                    "kind": "journey_date",
                    "controlType": "input:text",
                    "name": "",
                    "id": "journey-date",
                },
                {
                    "kind": "passenger_count",
                    "controlType": "select",
                    "name": "passengers",
                    "id": "",
                },
                {
                    "kind": "train_class",
                    "controlType": "select",
                    "name": "class",
                    "id": "",
                },
            ],
            "searchButtonLabel": "MODIFY SEARCH",
            "trains": [
                {
                    "name": "PARJOTAK EXPRESS (816)",
                    "departureStation": "Dhaka",
                    "departureDatetime": "04 JAN, 06:15 AM",
                    "arrivalStation": "Coxs Bazar",
                    "arrivalDatetime": "04 JAN, 02:40 PM",
                    "duration": "08h 25m",
                    "classes": [
                        {
                            "name": "AC_S",
                            "fare": "\u09f31728",
                            "availability": "22",
                            "bookNowControls": [
                                {
                                    "tag": "button",
                                    "role": "",
                                    "disabled": False,
                                }
                            ],
                        },
                        {
                            "name": "SNIGDHA",
                            "fare": None,
                            "availability": "2",
                            "bookNowControls": [],
                        },
                    ],
                },
                {
                    "name": "MOHANAGAR EXPRESS (722)",
                    "departureStation": "Dhaka",
                    "departureDatetime": "04 JAN, 08:30 PM",
                    "arrivalStation": "Coxs Bazar",
                    "arrivalDatetime": "05 JAN, 06:00 AM",
                    "duration": "09h 30m",
                    "classes": [
                        {
                            "name": "S_CHAIR",
                            "fare": "\u09f3685",
                            "availability": None,
                            "bookNowControls": [],
                        }
                    ],
                },
            ],
        }
        login = login_inspection(SEARCH_URL, LoginStatus.LOGGED_IN)

        with patch("booking_inspector.inspect_page_login", return_value=login):
            result = inspect_booking_page(page)

        self.assertTrue(result.inspected)
        self.assertIs(result.login_status, LoginStatus.LOGGED_IN)
        self.assertEqual(
            [field.kind for field in result.fields],
            [
                "origin",
                "destination",
                "journey_date",
                "passenger_count",
                "train_class",
            ],
        )
        self.assertEqual(result.fields[0].name, "dest_from")
        self.assertEqual(result.search_button_label, "MODIFY SEARCH")
        self.assertEqual(result.train_results[0].name, "PARJOTAK EXPRESS (816)")
        self.assertEqual(result.train_results[0].departure_station, "Dhaka")
        self.assertEqual(result.train_results[0].arrival_station, "Coxs Bazar")
        self.assertEqual(result.train_results[0].classes[0].fare, "\u09f31728")
        self.assertEqual(result.train_results[0].classes[0].availability, "22")
        self.assertEqual(len(result.train_results), 2)
        self.assertEqual(len(result.train_results[0].classes), 2)
        self.assertEqual(
            result.train_results[0].classes[0].book_now_controls[0].tag,
            "button",
        )
        self.assertIsNone(result.train_results[0].classes[1].fare)
        self.assertEqual(result.train_results[0].classes[1].availability, "2")
        self.assertEqual(result.train_results[0].classes[1].book_now_controls, ())
        self.assertIsNone(result.train_results[1].classes[0].availability)
        page.evaluate.assert_called_once()

    def test_logged_out_page_stops_before_dom_inspection(self):
        page = Mock()
        page.url = SEARCH_URL
        login = login_inspection(SEARCH_URL, LoginStatus.LOGGED_OUT)

        with patch("booking_inspector.inspect_page_login", return_value=login):
            result = inspect_booking_page(page)

        self.assertFalse(result.inspected)
        self.assertIs(result.login_status, LoginStatus.LOGGED_OUT)
        page.evaluate.assert_not_called()

    def test_external_domain_stops_before_login_or_dom_inspection(self):
        page = Mock()
        page.url = "https://railway.example.com/booking/train/search"

        with patch("booking_inspector.inspect_page_login") as login_check:
            result = inspect_booking_page(page)

        self.assertFalse(result.official_site)
        self.assertIs(result.login_status, LoginStatus.UNKNOWN)
        self.assertFalse(result.inspected)
        login_check.assert_not_called()
        page.evaluate.assert_not_called()

    def test_missing_booking_controls_returns_empty_field_list(self):
        page = Mock()
        page.url = SEARCH_URL
        page.evaluate.return_value = {
            "fields": [],
            "searchButtonLabel": None,
            "trains": [],
        }
        login = login_inspection(SEARCH_URL, LoginStatus.LOGGED_IN)

        with patch("booking_inspector.inspect_page_login", return_value=login):
            result = inspect_booking_page(page)

        self.assertTrue(result.inspected)
        self.assertEqual(result.fields, ())
        self.assertIsNone(result.search_button_label)

    def test_logged_in_empty_train_results_are_reported_as_empty(self):
        page = Mock()
        page.url = SEARCH_URL
        page.evaluate.return_value = {
            "fields": [],
            "searchButtonLabel": "MODIFY SEARCH",
            "trains": [],
        }
        login = login_inspection(SEARCH_URL, LoginStatus.LOGGED_IN)

        with patch("booking_inspector.inspect_page_login", return_value=login):
            result = inspect_booking_page(page)

        self.assertTrue(result.inspected)
        self.assertEqual(result.train_results, ())
        self.assertEqual(result.message, "No visible train result cards were found.")

    def test_empty_train_results_stop_when_login_rule_cannot_match(self):
        page = Mock()
        page.url = SEARCH_URL
        login = login_inspection(SEARCH_URL, LoginStatus.UNKNOWN)

        with patch("booking_inspector.inspect_page_login", return_value=login):
            result = inspect_booking_page(page)

        self.assertFalse(result.inspected)
        self.assertIs(result.login_status, LoginStatus.UNKNOWN)
        self.assertEqual(result.train_results, ())
        page.evaluate.assert_not_called()

    def test_unexpected_dom_structure_stops_without_reporting_success(self):
        page = Mock()
        page.url = SEARCH_URL
        page.evaluate.return_value = {
            "fields": [{"kind": "origin"}],
            "trains": [],
        }
        login = login_inspection(SEARCH_URL, LoginStatus.LOGGED_IN)

        with patch("booking_inspector.inspect_page_login", return_value=login):
            result = inspect_booking_page(page)

        self.assertFalse(result.inspected)
        self.assertIn("unexpected DOM structure", result.message)
        self.assertEqual(result.fields, ())
        self.assertEqual(result.train_results, ())


if __name__ == "__main__":
    unittest.main()
