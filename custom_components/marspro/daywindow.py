"""Day window helpers: when do the controller's day and night targets begin?

The controller stores its day window (`configFile.target.dayTime`) as seconds
since *its own* local midnight; outside the window the `*Night` targets apply.
These helpers turn that into the next moment each edge happens, as an aware
datetime, so Home Assistant can expose it as a timestamp sensor an automation
can trigger on.

No Home Assistant import on purpose: exercised by tests/test_daywindow.py.
"""
import json
from datetime import datetime, time, timedelta

SECONDS_PER_DAY = 86400

# After an edge has passed, keep reporting it for this long before rolling over
# to tomorrow. A time trigger set on the sensor fires at the edge; rolling over
# the instant the edge is reached could race the trigger and skip a day.
ROLLOVER_GRACE = timedelta(minutes=1)


def next_occurrence(seconds, now: datetime,
                    grace: timedelta = ROLLOVER_GRACE) -> datetime | None:
    """Next time (in `now`'s timezone) the clock reads `seconds` after midnight.

    Returns today's occurrence until `grace` after it has passed, then
    tomorrow's. None for a missing or out-of-range value.
    """
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return None
    if not 0 <= seconds < SECONDS_PER_DAY:
        return None
    clock = time(seconds // 3600, (seconds % 3600) // 60, seconds % 60)
    candidate = datetime.combine(now.date(), clock, tzinfo=now.tzinfo)
    if candidate + grace <= now:
        candidate = datetime.combine(now.date() + timedelta(days=1), clock,
                                     tzinfo=now.tzinfo)
    return candidate


def device_timezone(device: dict) -> str | None:
    """IANA timezone the controller reports (`deviceInfo.sys.timezone`), if any.

    The device list carries `deviceInfo` as a JSON *string*; on a CB43 it reads
    e.g. `{"sys": {"timezone": "Europe/Berlin", ...}}`.
    """
    info = device.get("deviceInfo") if isinstance(device, dict) else None
    if isinstance(info, str):
        try:
            info = json.loads(info)
        except ValueError:
            return None
    if not isinstance(info, dict):
        return None
    system = info.get("sys")
    name = system.get("timezone") if isinstance(system, dict) else None
    return name if isinstance(name, str) and name else None
