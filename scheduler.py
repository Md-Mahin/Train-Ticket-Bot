import time
from collections.abc import Callable
from datetime import datetime
from booking_config import BookingConfig, dhaka_timezone


def seconds_until_opening(
    config: BookingConfig,
    now: datetime | None = None,
) -> float:
    if config.timezone != "Asia/Dhaka":
        raise ValueError("Scheduler timezone must be Asia/Dhaka.")
    local_now = now or datetime.now(dhaka_timezone())
    if local_now.tzinfo is None:
        raise ValueError("Scheduler now value must include timezone information.")
    return (config.booking_opening - local_now).total_seconds()


def wait_until_opening(
    config: BookingConfig,
    *,
    now: Callable[[], datetime] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    update: Callable[[float], None] | None = None,
) -> bool:
    clock = now or (
        lambda: datetime.now(dhaka_timezone())
    )
    while True:
        remaining = seconds_until_opening(config, clock())
        if remaining <= 0:
            return True
        if update:
            update(remaining)
        sleep(min(1.0, remaining))
