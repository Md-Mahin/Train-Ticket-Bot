import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app_paths import booking_config_path

DEFAULT_CONFIG_PATH = booking_config_path()
LEGACY_CONFIG_PATH = Path(__file__).with_name("booking_config.json")
CONFIG_TEMPLATE_PATH = Path(__file__).with_name("booking_config.example.json")


def dhaka_timezone() -> timezone:
    try:
        return ZoneInfo("Asia/Dhaka")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=6), name="Asia/Dhaka")


class BookingConfigError(ValueError):
    pass


@dataclass(frozen=True)
class BookingConfig:
    origin: str
    destination: str
    journey_date: date
    booking_open_date: date
    booking_open_time: time
    timezone: str
    train_name: str
    travel_class: str
    passenger_count: int = 4

    @property
    def booking_opening(self) -> datetime:
        try:
            timezone = dhaka_timezone() if self.timezone == "Asia/Dhaka" else ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as error:
            raise BookingConfigError(
                f"Unknown timezone: {self.timezone}"
            ) from error
        return datetime.combine(
            self.booking_open_date,
            self.booking_open_time,
            timezone,
        )

    def display_dict(self) -> dict[str, str | int]:
        return {
            "from": self.origin,
            "to": self.destination,
            "journey_date": self.journey_date.strftime("%d-%b-%Y"),
            "booking_open_date": self.booking_open_date.strftime("%d-%b-%Y"),
            "booking_open_time": self.booking_open_time.strftime("%H:%M:%S"),
            "timezone": self.timezone,
            "train_name": self.train_name,
            "travel_class": self.travel_class,
            "passenger_count": self.passenger_count,
        }


def _required_text(data: Mapping[str, object], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise BookingConfigError(
        f"Missing required text field: {' / '.join(keys)}"
    )


def _parse_date(value: str, field_name: str) -> date:
    for date_format in ("%Y-%m-%d", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime(value.strip(), date_format).date()
        except ValueError:
            continue
    raise BookingConfigError(
        f"{field_name} must use YYYY-MM-DD or DD-Mon-YYYY."
    )


def validate_booking_config(data: Mapping[str, object]) -> BookingConfig:
    if not isinstance(data, Mapping):
        raise BookingConfigError("Configuration must be a JSON object.")

    origin = _required_text(data, "from", "origin")
    destination = _required_text(data, "to", "destination")
    train_name = _required_text(data, "train_name", "train")
    travel_class = _required_text(data, "travel_class", "class")
    timezone_name = _required_text(data, "timezone")
    if timezone_name != "Asia/Dhaka":
        raise BookingConfigError("timezone must be Asia/Dhaka.")

    journey_date = _parse_date(
        _required_text(data, "journey_date"),
        "journey_date",
    )
    booking_open_date = _parse_date(
        _required_text(data, "booking_open_date"),
        "booking_open_date",
    )

    opening_time_text = _required_text(data, "booking_open_time")
    try:
        booking_open_time = time.fromisoformat(opening_time_text)
    except ValueError as error:
        raise BookingConfigError(
            "booking_open_time must use HH:MM:SS or HH:MM."
        ) from error

    passenger_count = data.get("passenger_count", 4)
    if type(passenger_count) is not int or not 1 <= passenger_count <= 4:
        raise BookingConfigError(
            "passenger_count must be an integer from 1 to 4."
        )

    if journey_date <= booking_open_date:
        raise BookingConfigError(
            "journey_date must be after booking_open_date."
        )

    if timezone_name == "Asia/Dhaka":
        dhaka_timezone()
    else:
        try:
            ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError as error:
            raise BookingConfigError(
                f"Unknown timezone: {timezone_name}"
            ) from error

    return BookingConfig(
        origin=origin,
        destination=destination,
        journey_date=journey_date,
        booking_open_date=booking_open_date,
        booking_open_time=booking_open_time,
        timezone=timezone_name,
        train_name=train_name,
        travel_class=travel_class,
        passenger_count=passenger_count,
    )


def initialize_default_booking_config(
    path: str | Path = DEFAULT_CONFIG_PATH,
    *,
    legacy_path: str | Path = LEGACY_CONFIG_PATH,
    template_path: str | Path = CONFIG_TEMPLATE_PATH,
) -> Path:
    """Create the per-user config once, preserving every existing file."""
    config_path = Path(path)
    if config_path.exists():
        return config_path

    legacy = Path(legacy_path)
    template = Path(template_path)
    source = (
        legacy
        if legacy.exists() and legacy.resolve() != config_path.resolve()
        else template
    )
    if not source.is_file():
        raise BookingConfigError(
            f"No first-run configuration template was found: {source}"
        )

    try:
        contents = source.read_bytes()
        config_path.parent.mkdir(parents=True, exist_ok=True)
        with config_path.open("xb") as destination:
            destination.write(contents)
    except FileExistsError:
        # Another process initialized it first; its data always wins.
        pass
    except OSError as error:
        raise BookingConfigError(
            f"Could not initialize the per-user configuration at {config_path}: "
            f"{error}"
        ) from error
    return config_path


def load_booking_config(
    path: str | Path = DEFAULT_CONFIG_PATH,
) -> BookingConfig:
    config_path = Path(path)
    if config_path == DEFAULT_CONFIG_PATH:
        initialize_default_booking_config(config_path)
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError as error:
        raise BookingConfigError(
            f"Configuration file not found: {config_path}"
        ) from error
    except json.JSONDecodeError as error:
        raise BookingConfigError(
            f"Configuration is not valid JSON: {config_path}"
        ) from error
    if not isinstance(data, dict):
        raise BookingConfigError(
            "Configuration must contain a JSON object."
        )
    return validate_booking_config(data)
