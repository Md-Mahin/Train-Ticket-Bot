"""Per-user writable paths used by source and packaged runs."""

import os
from pathlib import Path
from typing import Mapping


APP_DIRECTORY_NAME = "TrainTicketBot"


def roaming_app_directory(
    environment: Mapping[str, str] | None = None,
) -> Path:
    values = os.environ if environment is None else environment
    root = values.get("APPDATA")
    if root:
        return Path(root) / APP_DIRECTORY_NAME
    return Path.home() / "AppData" / "Roaming" / APP_DIRECTORY_NAME


def local_app_directory(
    environment: Mapping[str, str] | None = None,
) -> Path:
    values = os.environ if environment is None else environment
    root = values.get("LOCALAPPDATA")
    if root:
        return Path(root) / APP_DIRECTORY_NAME
    return Path.home() / "AppData" / "Local" / APP_DIRECTORY_NAME


def booking_config_path(
    environment: Mapping[str, str] | None = None,
) -> Path:
    return roaming_app_directory(environment) / "booking_config.json"


def edge_profile_path(
    environment: Mapping[str, str] | None = None,
) -> Path:
    return local_app_directory(environment) / "edge_profile"


def chrome_profile_path(
    environment: Mapping[str, str] | None = None,
) -> Path:
    """Return the persistent, app-owned Chrome user-data directory."""
    return local_app_directory(environment) / "chrome_profile"
