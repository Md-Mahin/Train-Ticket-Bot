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


def opening_status(config: BookingConfig, remaining: float) -> str:
    release = config.booking_opening
    seconds = max(0, int(remaining + 0.999999))
    days, remainder = divmod(seconds, 86_400)
    hours, remainder = divmod(remainder, 3_600)
    minutes, seconds = divmod(remainder, 60)
    countdown = (
        f"{days}d {hours:02d}:{minutes:02d}:{seconds:02d}"
        if days
        else f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    )
    return (
        f"Waiting for ticket release: {release:%d-%b-%Y %I:%M %p} "
        f"Asia/Dhaka ({countdown} remaining)."
    )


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
        interval = 60.0 if remaining > 60 else 1.0
        sleep(min(interval, remaining))
