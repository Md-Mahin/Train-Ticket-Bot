from datetime import date
import re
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
    _select_journey_date_in_datepicker,
    match_exact_train,
    open_exact_train_class_seat_map,
    perform_visible_search,
    wait_for_exact_class_book_now,
    wait_for_visible_train_results,
)


def booking(
    train_name="COX'S BAZAR EXPRESS",
    route=True,
    arrival_station=None,
    departure_datetime="30 Jan, 08:00 AM",
    travel_class="AC_S",
    availability="12",
):
    train = TrainResult(
        name=train_name,
        departure_station="Dhaka" if route else "Chattogram",
        departure_datetime=departure_datetime,
        arrival_station=(
            arrival_station
            if arrival_station is not None
            else "Cox's Bazar" if route else "Dhaka"
        ),
        arrival_datetime="30 Jan, 04:00 PM",
        duration="8h",
        classes=(SeatClassAvailability(travel_class, None, availability, ()),),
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


def config(train_name="COX'S BAZAR EXPRESS", destination="Cox's Bazar"):
    return validate_booking_config({
        "from": "Dhaka",
        "to": destination,
        "journey_date": "30-Jan-2027",
        "booking_open_date": "20-Jan-2027",
        "booking_open_time": "08:00:00",
        "timezone": "Asia/Dhaka",
        "train_name": train_name,
        "travel_class": "AC_S",
        "passenger_count": 4,
    })


def parjotak_config():
    return validate_booking_config({
        "from": "Dhaka",
        "to": "Cox's Bazar",
        "journey_date": "04-Jan-2027",
        "booking_open_date": "26-Dec-2026",
        "booking_open_time": "20:00:00",
        "timezone": "Asia/Dhaka",
        "train_name": "PARJOTAK EXPRESS",
        "travel_class": "S_CHAIR",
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

    def test_coxs_bazar_name_and_route_match_apostrophe_free_result_text(self):
        result = match_exact_train(
            booking(
                "COX’S   BAZAR EXPRESS (814)",
                arrival_station="Coxs Bazar",
            ),
            config("COXS BAZAR EXPRESS", "Cox's Bazar"),
        )
        self.assertIs(result.status, TrainMatchStatus.MATCHED)

    def test_parjotak_name_matches_numbered_card_and_punctuated_route(self):
        result = match_exact_train(
            booking(
                "PARJOTAK   EXPRESS (816)",
                arrival_station="Coxs Bazar",
                departure_datetime="04 JAN, 06:15 AM",
                travel_class="S_CHAIR",
                availability="19",
            ),
            parjotak_config(),
        )
        self.assertIs(result.status, TrainMatchStatus.MATCHED)

    def test_existing_train_name_matching_still_works(self):
        result = match_exact_train(
            booking("SUBORNO EXPRESS (702)"),
            config("SUBORNO EXPRESS"),
        )
        self.assertIs(result.status, TrainMatchStatus.MATCHED)

    def test_exact_train_with_zero_available_tickets_is_all_seats_booked(self):
        result = match_exact_train(booking(availability="0"), config())
        self.assertIs(result.status, TrainMatchStatus.ALL_SEATS_BOOKED)
        self.assertEqual(
            result.message,
            "No seats remaining for this train and class.",
        )

    def test_parjotak_name_match_ignores_result_service_number(self):
        inspection = booking(
            train_name=" PARJOTAK  EXPRESS( 816 ) ",
            departure_datetime="04 JAN, 06:15 AM",
            travel_class=" S_CHAIR ",
            availability="19",
        )

        result = match_exact_train(inspection, parjotak_config())

        self.assertIs(result.status, TrainMatchStatus.MATCHED)
        self.assertIsNotNone(result.train)
        self.assertEqual(result.train.classes[0].availability, "19")

    def test_similar_but_different_parjotak_name_remains_not_found(self):
        result = match_exact_train(
            booking(
                train_name="PARJOTAK EXPRESS LIMITED (815)",
                departure_datetime="04 JAN, 06:15 AM",
                travel_class="S_CHAIR",
                availability="19",
            ),
            parjotak_config(),
        )
        self.assertIs(result.status, TrainMatchStatus.NOT_FOUND)

    def test_zero_availability_text_is_not_treated_as_missing_train(self):
        result = match_exact_train(
            booking(availability="Available Tickets = 0"),
            config(),
        )
        self.assertIs(result.status, TrainMatchStatus.ALL_SEATS_BOOKED)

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
        self.assertIs(result.status, TrainMatchStatus.CLASS_NOT_FOUND)

    def test_waits_for_a_visible_train_result_card(self):
        class FakeCards:
            def __init__(self):
                self.waited_for = None

            @property
            def first(self):
                return self

            def wait_for(self, *, state, timeout):
                self.waited_for = (state, timeout)

            def count(self):
                return 1

            def is_visible(self):
                return True

        class FakePage:
            def __init__(self):
                self.selector = None
                self.cards = FakeCards()

            def locator(self, selector):
                self.selector = selector
                return self.cards

        page = FakePage()
        self.assertTrue(wait_for_visible_train_results(page, timeout=3210))
        self.assertEqual(page.selector, ".single-trip-wrapper:visible")
        self.assertEqual(page.cards.waited_for, ("visible", 3210))

    def test_waits_for_exact_class_book_now_control(self):
        class FakePage:
            def __init__(self):
                self.wait_args = None

            def wait_for_function(self, script, *, arg, timeout):
                self.wait_args = (script, arg, timeout)

        page = FakePage()
        self.assertTrue(
            wait_for_exact_class_book_now(
                page,
                "SUBORNO EXPRESS (702)",
                "S_CHAIR",
                timeout=4321,
            )
        )
        script, args, timeout = page.wait_args
        self.assertIn(".single-seat-class", script)
        self.assertIn('button, a, [role="button"]', script)
        self.assertEqual(
            args,
            {
                "selector": ".single-trip-wrapper",
                "trainName": "SUBORNO EXPRESS (702)",
                "className": "S_CHAIR",
            },
        )
        self.assertEqual(timeout, 4321)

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
    def __init__(
        self,
        tag,
        input_type=None,
        *,
        visible=True,
        readonly=False,
        options=(),
        value="",
        placeholder=None,
        role=None,
        class_name="",
    ):
        self.tag = tag
        self.input_type = input_type
        self.visible = visible
        self.values = []
        self.readonly = readonly
        self.options = tuple(options)
        self.value = value
        self.click_count = 0
        self.key_delays = []
        self.page = None
        self.ignore_station_selection = False
        self.placeholder = placeholder
        self.role = role
        self.class_name = class_name
        self.date_output_format = None

    def is_visible(self):
        return self.visible

    def evaluate(self, script):
        if "aria-activedescendant" in script:
            return self.page.active_suggestion if self.page else None
        _ = script
        return self.tag

    def get_attribute(self, name):
        if name == "type":
            return self.input_type
        if name == "readonly":
            return "" if self.readonly else None
        if name == "placeholder":
            return self.placeholder
        if name == "role":
            return self.role
        if name == "class":
            return self.class_name
        return None

    def fill(self, value):
        if self.readonly:
            raise AssertionError("fill() must not be used on readonly fields")
        self.values.append(value)
        self.value = value
        if self.page is not None and self.placeholder:
            self.page.open_station_control = self.page.active_station_control

    def click(self):
        self.click_count += 1
        if self.page is not None:
            self.page.open_station_control = self
            calendar = getattr(self.page, "date_calendar", None)
            if calendar is not None and self.page.controls.get("Date of Journey") is self:
                calendar.visible = True

    def press(self, key):
        if self.readonly:
            raise AssertionError("keyboard input must not be used on readonly fields")
        self.values.append(("press", key))
        if key == "Control+A":
            self.value = ""
        elif key == "ArrowDown" and self.page and self.options:
            self.page.active_suggestion = self.options[0]
        elif key == "Enter" and self.page and self.page.active_suggestion:
            self.value = self.page.active_suggestion

    def press_sequentially(self, value, *, delay=None):
        if self.readonly:
            raise AssertionError("keyboard input must not be used on readonly fields")
        self.key_delays.append(delay)
        self.values.append(value)
        self.value += value
        if self.page is not None:
            self.page.status_announced = True

    def input_value(self):
        return self.value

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


class StationOptionLocator:
    def __init__(self, control, station):
        self.control = control
        self.station = station
        self.first = self

    def count(self):
        if self.control is None:
            return 0
        return self.control.options.count(self.station)

    def is_visible(self):
        return self.count() == 1

    def click(self):
        if not self.control.ignore_station_selection:
            self.control.value = self.station

    def nth(self, index):
        if index != 0 or self.count() != 1:
            raise IndexError(index)
        return self

    def inner_text(self):
        return self.station

    def wait_for(self, *, state, timeout):
        _ = (state, timeout)


class StationOptionCollection:
    def __init__(self, control):
        self.control = control

    def count(self):
        return len(self.control.options) if self.control is not None else 0

    def nth(self, index):
        if self.control is None:
            raise IndexError(index)
        return StationOptionLocator(self.control, self.control.options[index])


class SearchInputCollection:
    def __init__(self, controls):
        self.controls = controls

    def count(self):
        return len(self.controls)

    def nth(self, index):
        return self.controls[index]


class SearchPage:
    url = "https://eticket.railway.gov.bd/booking/train/search"

    def __init__(self, controls, *, search_visible=True):
        self.controls = controls
        self.open_station_control = None
        self.active_suggestion = None
        self.status_announced = False
        for control in controls.values():
            control.page = self
        self.search = SearchLocator(
            control=SearchControl("button"),
            visible=search_visible,
        )

    def get_by_label(self, label, exact=False):
        _ = exact
        return SearchLocator(control=self.controls.get(label))

    def locator(self, selector):
        raise AssertionError(f"Unexpected selector: {selector}")

    def wait_for_function(self, script, *, timeout):
        _ = (script, timeout)
        if not self.status_announced:
            raise TimeoutError("autocomplete status was not announced")

    def evaluate(self, script):
        _ = script
        visible_inputs = [
            control
            for control in self.controls.values()
            if control.tag == "input" and control.is_visible()
        ]
        return {
            "inputs": [
                {
                    "type": control.input_type or "",
                    "placeholder": control.placeholder or "",
                    "ariaLabel": "",
                    "role": control.role or "",
                    "className": control.class_name,
                }
                for control in visible_inputs
            ],
            "stationInputs": [
                {
                    "label": "From" if control is self.controls.get("From") else "To",
                    "value": control.value,
                    "readonly": control.readonly,
                    "disabled": False,
                    "ariaExpanded": "true" if control is self.open_station_control else "false",
                    "ariaControls": None,
                    "controlsTargetFound": False,
                    "active": control is self.open_station_control,
                    "className": control.class_name,
                }
                for control in visible_inputs
                if "ui-autocomplete-input" in control.class_name
            ],
            "menuElements": getattr(self, "diagnostic_menu_elements", []),
            "optionElements": getattr(self, "diagnostic_option_elements", []),
            "relatedElements": [],
        }

    def get_by_role(self, role, *, name=None, exact=False):
        if role == "option":
            if exact:
                return StationOptionLocator(self.open_station_control, name)
            return StationOptionCollection(self.open_station_control)
        return self.search

    def wait_for_load_state(self, state, *, timeout):
        _ = (state, timeout)
        return None


class CalendarTitle:
    def __init__(self, calendar):
        self.calendar = calendar
        self.first = self

    def count(self):
        return 1

    def is_visible(self):
        return self.calendar.visible

    def inner_text(self):
        return self.calendar.month.strftime("%B %Y")


class CalendarNavigation:
    def __init__(self, calendar, direction):
        self.calendar = calendar
        self.direction = direction
        self.first = self

    def count(self):
        return 1

    def is_visible(self):
        return self.calendar.visible

    def get_attribute(self, name):
        _ = name
        return ""

    def click(self):
        month = self.calendar.month.month - 1 if self.direction == "prev" else self.calendar.month.month + 1
        year = self.calendar.month.year
        if month == 0:
            month, year = 12, year - 1
        elif month == 13:
            month, year = 1, year + 1
        self.calendar.month = self.calendar.month.replace(year=year, month=month, day=1)
        self.calendar.navigation_clicks.append(self.direction)


class CalendarDayLink:
    def __init__(self, calendar, day):
        self.calendar = calendar
        self.day = day
        self.first = self

    def count(self):
        return 1

    def is_visible(self):
        return self.calendar.visible

    def inner_text(self):
        return str(self.day)

    def click(self):
        control = self.calendar.page.controls["Date of Journey"]
        selected = date(
            self.calendar.month.year,
            self.calendar.month.month,
            self.day,
        )
        control.value = selected.strftime(
            control.date_output_format or "%d/%m/%Y"
        )


class CalendarDayCell:
    def __init__(self, calendar, day):
        self.calendar = calendar
        self.day = day

    def locator(self, selector):
        if selector != "a.ui-state-default":
            raise AssertionError(selector)
        return CalendarDayLink(self.calendar, self.day)


class CalendarDayCells:
    def __init__(self, calendar, target_year, target_month):
        self.calendar = calendar
        self.target_year = target_year
        self.target_month = target_month

    def count(self):
        if (
            self.calendar.month.year != self.target_year
            or self.calendar.month.month != self.target_month + 1
        ):
            return 0
        return 31

    def nth(self, index):
        return CalendarDayCell(self.calendar, index + 1)


class FakeDatepickerCalendar:
    def __init__(self, page):
        self.page = page
        self.month = date(2026, 12, 1)
        self.visible = False
        self.navigation_clicks = []
        self.first = self

    def count(self):
        return 1 if self.visible else 0

    def wait_for(self, *, state, timeout):
        _ = (state, timeout)
        if not self.visible:
            raise TimeoutError("calendar is not visible")

    def locator(self, selector):
        if selector == ".ui-datepicker-title":
            return CalendarTitle(self)
        if selector == "a.ui-datepicker-next":
            return CalendarNavigation(self, "next")
        if selector == "a.ui-datepicker-prev":
            return CalendarNavigation(self, "prev")
        match = re.search(
            r"data-year='(\d+)'\]\[data-month='(\d+)'",
            selector,
        )
        if match:
            return CalendarDayCells(self, int(match.group(1)), int(match.group(2)))
        raise AssertionError(selector)


class FakeDatepickerPage(SearchPage):
    def __init__(self, controls):
        super().__init__(controls)
        self.date_calendar = FakeDatepickerCalendar(self)

    def locator(self, selector):
        if selector == ".ui-datepicker:visible":
            return self.date_calendar
        raise AssertionError(selector)


class JourneyDatepickerTests(unittest.TestCase):
    def test_readonly_date_is_selected_through_calendar_ui(self):
        date_control = SearchControl(
            "input",
            readonly=True,
            value="",
        )
        page = FakeDatepickerPage({"Date of Journey": date_control})

        _select_journey_date_in_datepicker(
            page,
            date_control,
            date(2027, 1, 5),
        )

        self.assertEqual(date_control.click_count, 1)
        self.assertEqual(date_control.values, [])
        self.assertEqual(page.date_calendar.navigation_clicks, ["next"])
        self.assertEqual(date_control.value, "05/01/2027")

    def test_readonly_date_accepts_equivalent_month_name_value(self):
        date_control = SearchControl(
            "input",
            readonly=True,
            value="",
        )
        date_control.date_output_format = "%d-%b-%Y"
        page = FakeDatepickerPage({"Date of Journey": date_control})

        _select_journey_date_in_datepicker(
            page,
            date_control,
            date(2027, 1, 5),
        )

        self.assertEqual(date_control.value, "05-Jan-2027")


class BookNowControl:
    def __init__(self, *, disabled=False):
        self.disabled = disabled
        self.clicked = False

    def is_visible(self):
        return True

    def get_attribute(self, name):
        _ = name
        return None

    def inner_text(self):
        return "BOOK NOW"

    def evaluate(self, script):
        _ = script
        return not self.disabled

    def click(self):
        self.clicked = True


class TextNode:
    def __init__(self, text):
        self.text = text
        self.first = self

    def count(self):
        return 1

    def is_visible(self):
        return True

    def inner_text(self):
        return self.text


class NodeCollection:
    def __init__(self, nodes):
        self.nodes = tuple(nodes)
        self.first = self.nodes[0] if self.nodes else None

    def count(self):
        return len(self.nodes)

    def nth(self, index):
        return self.nodes[index]


class FakeClassRow:
    def __init__(self, name, button):
        self.name = name
        self.button = button

    def locator(self, selector):
        if selector == ".seat-class-name":
            return NodeCollection((TextNode(self.name),))
        if selector == "button, a, [role='button']":
            return NodeCollection((self.button,))
        raise AssertionError(selector)


class FakeTrainCard:
    def __init__(self, name, rows):
        self.name = name
        self.rows = rows

    def is_visible(self):
        return True

    def locator(self, selector):
        if selector == "h1, h2, h3, h4, h5, h6, [role='heading']":
            return NodeCollection((TextNode(self.name),))
        if selector == ".single-seat-class":
            return NodeCollection(self.rows)
        raise AssertionError(selector)


class FakeSeatPanel:
    first = None

    def __init__(self):
        self.first = self

    def count(self):
        return 1

    def wait_for(self, *, state, timeout):
        _ = (state, timeout)


class FakeBookNowPage:
    url = "https://eticket.railway.gov.bd/booking/train/search"

    def __init__(self, card):
        self.card = card
        self.panel = FakeSeatPanel()

    def locator(self, selector):
        if selector == ".single-trip-wrapper":
            return NodeCollection((self.card,))
        if selector == ".seat-layout-view:visible":
            return self.panel
        raise AssertionError(selector)


class BookNowWorkflowTests(unittest.TestCase):
    def test_opens_only_exact_configured_train_and_class_panel(self):
        exact_config = validate_booking_config({
            "from": "Dhaka",
            "to": "Chattogram",
            "journey_date": "05-Jan-2027",
            "booking_open_date": "26-Dec-2026",
            "booking_open_time": "20:00:00",
            "timezone": "Asia/Dhaka",
            "train_name": "SUBORNO EXPRESS",
            "travel_class": "S_CHAIR",
            "passenger_count": 4,
        })
        control = BookNowControl()
        class_rows = (
            FakeClassRow("AC_S", BookNowControl(disabled=True)),
            FakeClassRow("S_CHAIR", control),
        )
        page = FakeBookNowPage(
            FakeTrainCard("SUBORNO EXPRESS (702)", class_rows)
        )
        train = TrainResult(
            name="SUBORNO EXPRESS (702)",
            departure_station="Dhaka",
            departure_datetime="05-Jan-2027",
            arrival_station="Chattogram",
            arrival_datetime="05-Jan-2027",
            duration="6h",
            classes=(
                SeatClassAvailability(
                    "AC_S",
                    None,
                    "8",
                    (BookNowControl(disabled=True),),
                ),
                SeatClassAvailability(
                    "S_CHAIR",
                    None,
                    "Available Tickets (Counter + Online) 164",
                    (),
                ),
            ),
        )
        inspection = BookingInspection(
            url=page.url,
            title="Train Search Result | Bangladesh Railway E-ticketing Service",
            official_site=True,
            login_status=LoginStatus.LOGGED_IN,
            inspected=True,
            fields=(),
            search_button_label="Search Trains",
            train_results=(train,),
            message="mock",
        )

        open_exact_train_class_seat_map(page, inspection, exact_config)

        self.assertTrue(control.clicked)


class VisibleSearchTests(unittest.TestCase):
    def test_types_into_original_autocomplete_inputs_and_selects_exact_stations(self):
        controls = {
            "From": SearchControl(
                "input",
                readonly=False,
                options=("Dhaka", "Chattogram"),
                class_name="ui-autocomplete-input",
            ),
            "To": SearchControl(
                "input",
                readonly=False,
                options=("Cox's Bazar", "Dhaka"),
                class_name="ui-autocomplete-input",
            ),
            "Date of Journey": SearchControl("input", "date"),
            "Choose Class": SearchControl("select"),
        }
        page = SearchPage(controls)

        perform_visible_search(page, config())

        self.assertEqual(
            controls["From"].values,
            [
                ("press", "Control+A"),
                "Dhaka",
                ("press", "ArrowDown"),
                ("press", "Enter"),
            ],
        )
        self.assertEqual(
            controls["To"].values,
            [
                ("press", "Control+A"),
                "Cox's Bazar",
                ("press", "ArrowDown"),
                ("press", "Enter"),
            ],
        )
        self.assertEqual(controls["From"].value, "Dhaka")
        self.assertEqual(controls["To"].value, "Cox's Bazar")
        self.assertEqual(controls["From"].click_count, 1)
        self.assertEqual(controls["To"].click_count, 1)
        self.assertEqual(controls["From"].key_delays, [None])
        self.assertEqual(controls["To"].key_delays, [100])
        self.assertEqual(controls["Date of Journey"].values, ["2027-01-30"])
        self.assertEqual(controls["Choose Class"].values, ["AC_S"])
        self.assertTrue(page.search.clicked)

    def test_non_exact_selected_station_value_stops_before_search(self):
        controls = {
            "From": SearchControl(
                "input",
                readonly=False,
                options=("Dhaka_Cantonment", "Dhaka"),
            ),
            "To": SearchControl(
                "input", readonly=False, options=("Cox's Bazar",)
            ),
            "Date of Journey": SearchControl("input", "date"),
            "Choose Class": SearchControl("select"),
            "Passenger Count": SearchControl("select"),
        }
        page = SearchPage(controls)

        with self.assertRaisesRegex(RuntimeError, "did not retain the exact"):
            perform_visible_search(page, config())

        self.assertEqual(controls["From"].value, "Dhaka_Cantonment")
        self.assertEqual(
            controls["From"].values,
            [
                ("press", "Control+A"),
                "Dhaka",
                ("press", "ArrowDown"),
                ("press", "Enter"),
            ],
        )
        self.assertFalse(page.search.clicked)

    def test_station_value_is_verified_after_visible_option_click(self):
        controls = {
            "From": SearchControl(
                "input", readonly=False, options=("Dhaka",), value=""
            ),
            "To": SearchControl(
                "input", readonly=False, options=("Cox's Bazar",), value=""
            ),
            "Date of Journey": SearchControl("input", "date"),
            "Choose Class": SearchControl("select"),
            "Passenger Count": SearchControl("select"),
        }
        page = SearchPage(controls)

        perform_visible_search(page, config())

        self.assertEqual(controls["From"].value, "Dhaka")
        self.assertEqual(controls["To"].value, "Cox's Bazar")

    def test_readonly_station_field_reports_blocker_without_typing(self):
        controls = {
            "From": SearchControl(
                "input",
                readonly=True,
                options=("Dhaka",),
                class_name="ui-autocomplete-input",
            ),
            "To": SearchControl(
                "input", readonly=True, options=("Cox's Bazar",)
            ),
            "Date of Journey": SearchControl("input", "date"),
            "Choose Class": SearchControl("select"),
            "Passenger Count": SearchControl("select"),
        }
        page = SearchPage(controls)
        page.diagnostic_menu_elements = [
            {
                "tag": "ul",
                "className": "ui-autocomplete ui-front",
                "text": "Dhaka\nDhaka Cantonment",
                "role": "listbox",
                "ariaExpanded": None,
            }
        ]
        page.diagnostic_option_elements = [
            {
                "tag": "li",
                "className": "ui-menu-item",
                "text": "Dhaka",
                "role": "option",
                "ariaSelected": "false",
            },
            {
                "tag": "li",
                "className": "ui-menu-item",
                "text": "Dhaka Cantonment",
                "role": "option",
                "ariaSelected": "false",
            },
        ]

        with self.assertRaisesRegex(
            RuntimeError,
            "station input is readonly",
        ) as raised:
            perform_visible_search(page, config())

        self.assertEqual(controls["From"].values, [])
        self.assertEqual(controls["From"].value, "")
        self.assertFalse(page.search.clicked)
        diagnostic = " ".join(str(arg) for arg in raised.exception.args)
        self.assertIn('"readonly": true', diagnostic)
        self.assertIn('"disabled": false', diagnostic)
        self.assertIn('"active": true', diagnostic)
        self.assertIn("ui-autocomplete ui-front", diagnostic)
        self.assertIn('"text": "Dhaka"', diagnostic)
        self.assertIn('"text": "Dhaka Cantonment"', diagnostic)

    def test_missing_required_class_control_stops_before_search(self):
        controls = {
            "From": SearchControl("input", options=("Dhaka",)),
            "To": SearchControl("input", options=("Cox's Bazar",)),
            "Date of Journey": SearchControl("input", "date"),
            "Passenger Count": SearchControl("select"),
        }
        page = SearchPage(controls)

        with self.assertRaisesRegex(RuntimeError, "Choose Class"):
            perform_visible_search(page, config())

        self.assertFalse(page.search.clicked)

    def test_hidden_search_field_stops_before_interaction(self):
        controls = {
            "From": SearchControl("input", visible=False, options=("Dhaka",)),
            "To": SearchControl("input", options=("Cox's Bazar",)),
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
            "From": SearchControl("input", options=("Dhaka",)),
            "To": SearchControl("input", options=("Cox's Bazar",)),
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
