import unittest
from unittest.mock import Mock, patch

from browser_manager import LoginStatus
from homepage_inspector import (
    inspect_public_homepage,
    inspect_public_homepage_read_only,
)


HOMEPAGE_URL = "https://eticket.railway.gov.bd/"


def public_field(
    kind: str,
    label: str,
    control_type: str = "input:text",
    *,
    visible: bool = True,
    options: list[str] | None = None,
    minimum: str | None = None,
    maximum: str | None = None,
) -> dict[str, object]:
    return {
        "kind": kind,
        "label": label,
        "controlType": control_type,
        "name": kind,
        "id": "",
        "options": options or [],
        "minimum": minimum,
        "maximum": maximum,
        "visible": visible,
    }


def expected_snapshot(include_passenger: bool = False) -> dict[str, object]:
    fields = [
        public_field("origin", "From"),
        public_field("destination", "To"),
        public_field("journey_date", "Date of Journey"),
        public_field(
            "train_class",
            "Choose Class",
            "select",
            options=["Choose a Class", "AC_S", "SNIGDHA"],
        ),
    ]
    if include_passenger:
        fields.append(
            public_field(
                "passenger_count",
                "Passenger count",
                "input:number",
                minimum="1",
                maximum="4",
            )
        )
    return {
        "fields": fields,
        "searchButtonLabel": "SEARCH TRAINS",
    }


def inspect_snapshot(
    url: str = HOMEPAGE_URL,
    snapshot: object | None = None,
    http_status: int | None = 200,
):
    page = Mock()
    page.url = url
    page.title.return_value = "Bangladesh Railway E-ticketing Service"
    page.evaluate.return_value = (
        expected_snapshot() if snapshot is None else snapshot
    )
    result = inspect_public_homepage_read_only(page, http_status)
    return result, page


class PublicHomepageInspectionTests(unittest.TestCase):
    def test_current_tab_homepage_inspection_does_not_navigate_or_create_tab(self):
        page = Mock()
        page.url = HOMEPAGE_URL
        page.title.return_value = "Bangladesh Railway E-ticketing Service"
        page.evaluate.return_value = expected_snapshot()

        with patch("homepage_inspector.connected_edge_page") as connected:
            connected.return_value.__enter__.return_value = page
            result = inspect_public_homepage()

        self.assertTrue(result.inspected)
        page.goto.assert_not_called()
        page.context.new_page.assert_not_called()
        page.evaluate.assert_called_once()

    def test_expected_controls_are_read_without_claiming_authentication(self):
        result, page = inspect_snapshot()

        self.assertTrue(result.inspected)
        self.assertTrue(result.complete)
        self.assertTrue(result.official_origin_verified)
        self.assertFalse(result.authentication_claimed)
        self.assertIs(result.authentication_status, LoginStatus.UNKNOWN)
        self.assertEqual(
            [control.kind for control in result.controls],
            ["origin", "destination", "journey_date", "train_class"],
        )
        self.assertEqual(result.search_button_label, "SEARCH TRAINS")
        self.assertEqual(result.controls[-1].options, ("Choose a Class", "AC_S", "SNIGDHA"))
        page.evaluate.assert_called_once()

    def test_public_numeric_passenger_control_can_represent_four(self):
        result, _ = inspect_snapshot(snapshot=expected_snapshot(include_passenger=True))

        self.assertTrue(result.passenger_count_available)
        self.assertIs(result.passenger_count_supports_four, True)

    def test_external_domain_stops_before_dom_inspection(self):
        result, page = inspect_snapshot(
            url="https://eticket.railway.gov.bd.example.com/"
        )

        self.assertFalse(result.inspected)
        self.assertFalse(result.official_origin_verified)
        self.assertFalse(result.authentication_claimed)
        self.assertIs(result.authentication_status, LoginStatus.UNKNOWN)
        page.evaluate.assert_not_called()

    def test_http_homepage_stops_before_dom_inspection(self):
        result, page = inspect_snapshot(url="http://eticket.railway.gov.bd/")

        self.assertFalse(result.inspected)
        self.assertFalse(result.official_origin_verified)
        page.evaluate.assert_not_called()

    def test_missing_controls_are_reported_without_stopping_read_only_inspection(self):
        result, _ = inspect_snapshot(
            snapshot={"fields": [], "searchButtonLabel": "SEARCH TRAINS"}
        )

        self.assertTrue(result.inspected)
        self.assertFalse(result.complete)
        self.assertEqual(
            result.missing_controls,
            ("origin", "destination", "journey_date", "train_class"),
        )

    def test_hidden_controls_are_not_reported_as_available(self):
        snapshot = {
            "fields": [public_field("origin", "From", visible=False)],
            "searchButtonLabel": "SEARCH TRAINS",
        }

        result, _ = inspect_snapshot(snapshot=snapshot)

        self.assertEqual(result.controls, ())
        self.assertIn("origin", result.missing_controls)
        self.assertFalse(result.complete)

    def test_unexpected_dom_structure_stops_safely(self):
        result, page = inspect_snapshot(
            snapshot={"fields": [{"kind": "origin"}], "searchButtonLabel": None}
        )

        self.assertFalse(result.inspected)
        self.assertFalse(result.complete)
        self.assertIn("unexpected DOM structure", result.message)
        self.assertFalse(result.authentication_claimed)
        self.assertIs(result.authentication_status, LoginStatus.UNKNOWN)
        page.evaluate.assert_called_once()

    def test_non_homepage_official_url_is_rejected(self):
        result, page = inspect_snapshot(
            url="https://eticket.railway.gov.bd/booking/train/search"
        )

        self.assertFalse(result.inspected)
        self.assertFalse(result.official_origin_verified)
        page.evaluate.assert_not_called()

    def test_failed_homepage_response_stops_safely(self):
        result, page = inspect_snapshot(http_status=503)

        self.assertFalse(result.inspected)
        self.assertTrue(result.official_origin_verified)
        self.assertIn("did not load successfully", result.message)
        page.evaluate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
