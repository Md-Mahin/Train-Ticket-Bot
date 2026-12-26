import unittest

from browser_manager import (
    LoginStatus,
    classify_login_state,
    is_official_railway_page,
    is_train_search_results_page,
)
from config import TRAIN_SEARCH_RESULTS_TITLE


class OfficialRailwayPageTests(unittest.TestCase):
    def test_accepts_exact_https_railway_host(self):
        self.assertTrue(
            is_official_railway_page("https://eticket.railway.gov.bd/login")
        )

    def test_rejects_http_and_lookalike_hosts(self):
        self.assertFalse(
            is_official_railway_page("http://eticket.railway.gov.bd/login")
        )
        self.assertFalse(
            is_official_railway_page(
                "https://eticket.railway.gov.bd.example.com/login"
            )
        )
        self.assertFalse(is_official_railway_page("https://[invalid"))


class LoginStateTests(unittest.TestCase):
    def test_detects_visible_login_form_as_logged_out(self):
        status = classify_login_state(
            official_site=True,
            login_form_visible=True,
            guest_navigation_visible=False,
            train_search_results_page=False,
        )
        self.assertIs(status, LoginStatus.LOGGED_OUT)

    def test_detects_visible_guest_login_indicator_as_logged_out(self):
        status = classify_login_state(
            official_site=True,
            login_form_visible=False,
            guest_navigation_visible=True,
            train_search_results_page=False,
        )
        self.assertIs(status, LoginStatus.LOGGED_OUT)

    def test_successful_train_search_page_is_logged_in(self):
        url = "https://eticket.railway.gov.bd/booking/train/search?from=A&to=B"
        self.assertTrue(
            is_train_search_results_page(
                url=url,
                title=TRAIN_SEARCH_RESULTS_TITLE,
                visible_result_count=2,
            )
        )
        status = classify_login_state(
            official_site=True,
            login_form_visible=False,
            guest_navigation_visible=False,
            train_search_results_page=True,
        )
        self.assertIs(status, LoginStatus.LOGGED_IN)

    def test_login_redirect_is_logged_out(self):
        redirected_url = "https://eticket.railway.gov.bd/login"
        self.assertFalse(
            is_train_search_results_page(
                redirected_url,
                "Bangladesh Railway E-ticketing Service",
                0,
            )
        )
        status = classify_login_state(
            official_site=True,
            login_form_visible=True,
            guest_navigation_visible=False,
            train_search_results_page=False,
        )
        self.assertIs(status, LoginStatus.LOGGED_OUT)

    def test_error_page_is_unknown_even_on_search_path(self):
        self.assertFalse(
            is_train_search_results_page(
                url="https://eticket.railway.gov.bd/booking/train/search",
                title="Service unavailable",
                visible_result_count=0,
            )
        )
        status = classify_login_state(True, False, False, False)
        self.assertIs(status, LoginStatus.UNKNOWN)

    def test_homepage_without_guest_cues_is_unknown(self):
        self.assertFalse(
            is_train_search_results_page(
                url="https://eticket.railway.gov.bd/",
                title="Home | Bangladesh Railway E-ticketing Service",
                visible_result_count=0,
            )
        )
        status = classify_login_state(True, False, False, False)
        self.assertIs(status, LoginStatus.UNKNOWN)

    def test_external_domain_is_unknown_even_with_search_like_content(self):
        self.assertFalse(
            is_train_search_results_page(
                url="https://eticket.railway.gov.bd.example.com/booking/train/search",
                title=TRAIN_SEARCH_RESULTS_TITLE,
                visible_result_count=2,
            )
        )
        status = classify_login_state(False, False, False, True)
        self.assertIs(status, LoginStatus.UNKNOWN)

    def test_search_page_with_login_form_is_conflicting_and_unknown(self):
        status = classify_login_state(True, True, False, True)
        self.assertIs(status, LoginStatus.UNKNOWN)

    def test_search_rule_can_be_disabled(self):
        status = classify_login_state(
            official_site=True,
            login_form_visible=False,
            guest_navigation_visible=False,
            train_search_results_page=True,
            search_rule_enabled=False,
        )
        self.assertIs(status, LoginStatus.UNKNOWN)

    def test_results_require_exact_path_title_and_visible_card(self):
        self.assertFalse(
            is_train_search_results_page(
                "https://eticket.railway.gov.bd/booking/train/search",
                "Train Search Result | Bangladesh Railway E-ticketing Service - Error",
                2,
            )
        )
        self.assertFalse(
            is_train_search_results_page(
                "https://eticket.railway.gov.bd/booking/train/search",
                TRAIN_SEARCH_RESULTS_TITLE,
                0,
            )
        )
        self.assertFalse(
            is_train_search_results_page(
                "https://eticket.railway.gov.bd/booking/train/search/extra",
                TRAIN_SEARCH_RESULTS_TITLE,
                2,
            )
        )


if __name__ == "__main__":
    unittest.main()
