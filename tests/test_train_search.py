import unittest

from booking_config import validate_booking_config
from booking_inspector import (
    BookingInspection,
    SeatClassAvailability,
    TrainResult,
)
from browser_manager import LoginStatus
from train_search import (
    TrainMatchStatus,
    match_exact_train,
    perform_visible_search,
)


def booking(
    train_name="COX'S BAZAR EXPRESS",
    route=True,
    departure_datetime="30 Jan, 08:00 AM",
    travel_class="AC_S",
):
    train = TrainResult(
        name=train_name,
        departure_station="Dhaka" if route else "Chattogram",
        departure_datetime=departure_datetime,
        arrival_station="Cox's Bazar" if route else "Dhaka",
        arrival_datetime="30 Jan, 04:00 PM",
        duration="8h",
        classes=(SeatClassAvailability(travel_class, None, "12", ()),),
    )
    return BookingInspection(
        url="https://eticket.railway.gov.bd/booking/train/search",
        title="Train Search Result | Bangladesh Railway E-ticketing Service",
        official_site=True,
        login_status=LoginStatus.LOGGED_IN,
        inspected=True,
        fields=(),
        search_button_label="MODIFY SEARCH",
        train_results=(train,),
        message="mock",
    )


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


class TrainSearchMatchingTests(unittest.TestCase):
    def test_exact_train_match(self):
        result = match_exact_train(booking(), config())
        self.assertIs(result.status, TrainMatchStatus.MATCHED)
        self.assertIsNotNone(result.train)

    def test_exact_train_not_found(self):
        result = match_exact_train(booking("OTHER EXPRESS"), config())
        self.assertIs(result.status, TrainMatchStatus.NOT_FOUND)

    def test_wrong_route_not_found(self):
        result = match_exact_train(booking(route=False), config())
        self.assertIs(result.status, TrainMatchStatus.NOT_FOUND)

    def test_wrong_journey_date_not_found(self):
        result = match_exact_train(
            booking(departure_datetime="31 Jan, 08:00 AM"),
            config(),
        )
        self.assertIs(result.status, TrainMatchStatus.NOT_FOUND)

    def test_explicit_journey_year_is_respected(self):
        for departure_datetime, expected in (
            ("30-Jan-2027", TrainMatchStatus.MATCHED),
            ("30 January 2027", TrainMatchStatus.MATCHED),
            ("30-Jan-2026", TrainMatchStatus.NOT_FOUND),
            ("30 January 2026", TrainMatchStatus.NOT_FOUND),
        ):
            with self.subTest(departure_datetime=departure_datetime):
                result = match_exact_train(
                    booking(departure_datetime=departure_datetime),
                    config(),
                )
                self.assertIs(result.status, expected)

    def test_wrong_class_not_found(self):
        result = match_exact_train(booking(travel_class="SNIGDHA"), config())
        self.assertIs(result.status, TrainMatchStatus.NOT_FOUND)

    def test_ambiguous_match_not_guessed(self):
        inspection = booking()
        second = TrainResult(
            name="COX'S BAZAR EXPRESS",
            departure_station="Dhaka",
            departure_datetime="30 Jan, 08:00 AM",
            arrival_station="Cox's Bazar",
            arrival_datetime="30 Jan, 04:00 PM",
            duration="8h",
            classes=(SeatClassAvailability("AC_S", None, "12", ()),),
        )
        ambiguous = BookingInspection(
            **{**inspection.__dict__, "train_results": (inspection.train_results[0], second)}
        )
        result = match_exact_train(ambiguous, config())
        self.assertIs(result.status, TrainMatchStatus.AMBIGUOUS)


class SearchControl:
    def __init__(self, tag, input_type=None, *, visible=True):
        self.tag = tag
        self.input_type = input_type
        self.visible = visible
        self.values = []

    def is_visible(self):
        return self.visible

    def evaluate(self, script):
        _ = script
        return self.tag

    def get_attribute(self, name):
        return self.input_type if name == "type" else None

    def fill(self, value):
        self.values.append(value)

    def select_option(self, *, value=None, label=None):
        self.values.append(value if value is not None else label)


class SearchLocator:
    def __init__(self, control=None, count=None, *, visible=True):
        self.first = control
        self._count = count if count is not None else int(control is not None)
        self.visible = visible
        self.clicked = False

    def count(self):
        return self._count

    def is_visible(self):
        return self.visible

    def is_disabled(self):
        return False

    def click(self):
        self.clicked = True


class SearchPage:
    url = "https://eticket.railway.gov.bd/booking/train/search"

    def __init__(self, controls, *, search_visible=True):
        self.controls = controls
        self.search = SearchLocator(
            control=SearchControl("button"),
            visible=search_visible,
        )

    def get_by_label(self, label, exact=False):
        _ = exact
        return SearchLocator(control=self.controls.get(label))

    def get_by_role(self, role, *, name, exact):
        _ = (role, name, exact)
        return self.search

    def wait_for_load_state(self, state, *, timeout):
        _ = (state, timeout)
        return None


class VisibleSearchTests(unittest.TestCase):
    def test_fills_origin_destination_date_class_and_passenger_count(self):
        controls = {
            "From": SearchControl("input"),
            "To": SearchControl("input"),
            "Date of Journey": SearchControl("input", "date"),
            "Choose Class": SearchControl("select"),
            "Passenger Count": SearchControl("select"),
        }
        page = SearchPage(controls)

        perform_visible_search(page, config())

        self.assertEqual(controls["From"].values, ["Dhaka"])
        self.assertEqual(controls["To"].values, ["Cox's Bazar"])
        self.assertEqual(controls["Date of Journey"].values, ["2027-01-30"])
        self.assertEqual(controls["Choose Class"].values, ["AC_S"])
        self.assertEqual(controls["Passenger Count"].values, ["4"])
        self.assertTrue(page.search.clicked)

    def test_missing_required_class_control_stops_before_search(self):
        controls = {
            "From": SearchControl("input"),
            "To": SearchControl("input"),
            "Date of Journey": SearchControl("input", "date"),
            "Passenger Count": SearchControl("select"),
        }
        page = SearchPage(controls)

        with self.assertRaisesRegex(RuntimeError, "Choose Class"):
            perform_visible_search(page, config())

        self.assertFalse(page.search.clicked)

    def test_hidden_search_field_stops_before_interaction(self):
        controls = {
            "From": SearchControl("input", visible=False),
            "To": SearchControl("input"),
            "Date of Journey": SearchControl("input", "date"),
            "Choose Class": SearchControl("select"),
            "Passenger Count": SearchControl("select"),
        }
        page = SearchPage(controls)

        with self.assertRaisesRegex(RuntimeError, "From"):
            perform_visible_search(page, config())

        self.assertEqual(controls["From"].values, [])
        self.assertFalse(page.search.clicked)

    def test_hidden_search_button_stops_before_click(self):
        controls = {
            "From": SearchControl("input"),
            "To": SearchControl("input"),
            "Date of Journey": SearchControl("input", "date"),
            "Choose Class": SearchControl("select"),
            "Passenger Count": SearchControl("select"),
        }
        page = SearchPage(controls, search_visible=False)

        with self.assertRaisesRegex(RuntimeError, "not visible"):
            perform_visible_search(page, config())

        self.assertFalse(page.search.clicked)

    def test_nonofficial_origin_stops_before_form_interaction(self):
        page = SearchPage({})
        page.url = "https://railway.example/booking/train/search"

        with self.assertRaisesRegex(RuntimeError, "official HTTPS origin"):
            perform_visible_search(page, config())


if __name__ == "__main__":
    unittest.main()
