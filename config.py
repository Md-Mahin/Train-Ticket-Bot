"""Configuration for Railway login-state detection."""

# This workflow treats a completed Railway search as authenticated only when
# the official host, exact results path, expected title, and visible result
# card all match. The URL by itself is never sufficient. Disable this rule if
# Railway changes its public booking flow.
TRAIN_SEARCH_LOGIN_RULE_ENABLED = True
TRAIN_SEARCH_RESULTS_PATH = "/booking/train/search"
TRAIN_SEARCH_RESULTS_TITLE = (
    "Train Search Result | Bangladesh Railway E-ticketing Service"
)
TRAIN_SEARCH_RESULT_SELECTOR = ".single-trip-wrapper"
