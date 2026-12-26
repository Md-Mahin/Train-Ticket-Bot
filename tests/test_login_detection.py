import unittest

from browser_manager import (
    LoginStatus,
    NavigationAuthState,
    _navigation_auth_state,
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
        self.assertFalse(
            is_official_railway_page(
                "https://user@eticket.railway.gov.bd/login"
            )
        )
        self.assertFalse(
            is_official_railway_page(
                "https://eticket.railway.gov.bd:444/login"
            )
        )
        self.assertFalse(is_official_railway_page("https://[invalid"))


def navigation_snapshot(
    links,
    *,
    user_names=(),
    nav_visible=True,
    list_visible=True,
    item_count=5,
):
    return {
        "navigations": [
            {
                "visible": nav_visible,
                "lists": [
                    {
                        "visible": list_visible,
                        "items": [
                            {"visible": True} for _ in range(item_count)
                        ],
                    }
                ],
                "links": links,
                "userNameIndicators": list(user_names),
            }
        ]
    }


def navigation_link(label, path, *, visible=True, same_origin=True):
    return {
        "visible": visible,
        "label": label,
        "path": path,
        "sameOrigin": same_origin,
    }


def user_name(text="Railway user", *, visible=True, at_end=True):
    return {
        "visible": visible,
        "text": text,
        "atEnd": at_end,
    }


class LoginStateTests(unittest.TestCase):
    def test_detects_visible_login_form_as_logged_out(self):
        status = classify_login_state(
            official_site=True,
            login_form_visible=True,
            guest_navigation_visible=False,
            train_search_results_page=False,
        )
        self.assertIs(status, LoginStatus.LOGGED_OUT)

    def test_guest_login_indicator_without_verified_navigation_is_unknown(self):
        status = classify_login_state(
            official_site=True,
            login_form_visible=False,
            guest_navigation_visible=True,
            train_search_results_page=False,
        )
        self.assertIs(status, LoginStatus.UNKNOWN)

    def test_verified_logged_in_navigation_is_required(self):
        snapshot = navigation_snapshot(
            [
                navigation_link("Home", "/"),
                navigation_link("Verify Ticket", "/verify-ticket"),
                navigation_link("Train Information", "/train-information"),
                navigation_link("Contact Us", "/contact-us"),
            ],
            user_names=[user_name()],
        )
        navigation_state = _navigation_auth_state(snapshot)
        self.assertIs(navigation_state, NavigationAuthState.LOGGED_IN)
        self.assertIs(
            classify_login_state(
                official_site=True,
                login_form_visible=False,
                guest_navigation_visible=False,
                train_search_results_page=False,
                navigation_auth_state=navigation_state,
            ),
            LoginStatus.LOGGED_IN,
        )

    def test_logged_out_requires_both_visible_navigation_links(self):
        snapshot = navigation_snapshot(
            [
                navigation_link("Home", "/"),
                navigation_link("Login", "/login"),
                navigation_link("Register", "/register"),
                navigation_link("Train Information", "/train-information"),
                navigation_link("Contact Us", "/contact-us"),
            ],
        )
        navigation_state = _navigation_auth_state(snapshot)
        self.assertIs(navigation_state, NavigationAuthState.LOGGED_OUT)
        self.assertIs(
            classify_login_state(
                True,
                False,
                True,
                False,
                navigation_auth_state=navigation_state,
            ),
            LoginStatus.LOGGED_OUT,
        )

    def test_single_login_navigation_link_is_incomplete(self):
        snapshot = navigation_snapshot(
            [navigation_link("Login", "/login")],
        )
        navigation_state = _navigation_auth_state(snapshot)
        self.assertIs(navigation_state, NavigationAuthState.UNKNOWN)
        self.assertIs(
            classify_login_state(
                True,
                False,
                True,
                False,
                navigation_auth_state=navigation_state,
            ),
            LoginStatus.UNKNOWN,
        )

    def test_missing_username_keeps_navigation_unknown(self):
        snapshot = navigation_snapshot(
            [navigation_link("Verify Ticket", "/verify-ticket")],
        )
        self.assertIs(
            _navigation_auth_state(snapshot),
            NavigationAuthState.UNKNOWN,
        )

    def test_missing_verify_ticket_link_keeps_navigation_unknown(self):
        snapshot = navigation_snapshot(
            [navigation_link("Home", "/")],
            user_names=[user_name()],
        )
        self.assertIs(
            _navigation_auth_state(snapshot),
            NavigationAuthState.UNKNOWN,
        )

    def test_contradictory_navigation_keeps_login_unknown(self):
        snapshot = navigation_snapshot(
            [
                navigation_link("Login", "/login"),
                navigation_link("Register", "/register"),
                navigation_link("Verify Ticket", "/verify-ticket"),
            ],
            user_names=[user_name()],
        )
        self.assertIs(
            _navigation_auth_state(snapshot),
            NavigationAuthState.UNKNOWN,
        )

    def test_hidden_navigation_items_do_not_verify_login_or_logout(self):
        hidden_guest_links = navigation_snapshot(
            [
                navigation_link("Login", "/login", visible=False),
                navigation_link("Register", "/register", visible=False),
            ],
        )
        self.assertIs(
            _navigation_auth_state(hidden_guest_links),
            NavigationAuthState.UNKNOWN,
        )

        hidden_logged_in_evidence = navigation_snapshot(
            [
                navigation_link("Verify Ticket", "/verify-ticket", visible=False),
            ],
            user_names=[user_name(visible=False)],
        )
        self.assertIs(
            _navigation_auth_state(hidden_logged_in_evidence),
            NavigationAuthState.UNKNOWN,
        )

    def test_username_must_be_nonempty_and_at_navigation_end(self):
        for indicator in (
            user_name("  "),
            user_name(at_end=False),
        ):
            with self.subTest(indicator=indicator):
                snapshot = navigation_snapshot(
                    [navigation_link("Verify Ticket", "/verify-ticket")],
                    user_names=[indicator],
                )
                self.assertIs(
                    _navigation_auth_state(snapshot),
                    NavigationAuthState.UNKNOWN,
                )

    def test_nonofficial_domain_cannot_use_logged_in_navigation_evidence(self):
        self.assertIs(
            classify_login_state(
                official_site=False,
                login_form_visible=False,
                guest_navigation_visible=False,
                train_search_results_page=False,
                navigation_auth_state=NavigationAuthState.LOGGED_IN,
            ),
            LoginStatus.UNKNOWN,
        )

    def test_external_verify_link_does_not_authenticate_official_page(self):
        snapshot = navigation_snapshot(
            [navigation_link(
                "Verify Ticket",
                "/verify-ticket",
                same_origin=False,
            )],
            user_names=[user_name()],
        )
        self.assertIs(
            _navigation_auth_state(snapshot),
            NavigationAuthState.UNKNOWN,
        )

    def test_successful_train_search_page_alone_is_not_logged_in(self):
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
        self.assertIs(status, LoginStatus.UNKNOWN)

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

    def test_visible_results_without_navigation_evidence_remain_unknown(self):
        status = classify_login_state(
            official_site=True,
            login_form_visible=False,
            guest_navigation_visible=False,
            train_search_results_page=True,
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
