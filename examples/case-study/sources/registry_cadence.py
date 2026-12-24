# From https://github.com/zhouyi-xiaoxiao/macos-schedule-registry
# at commit 49fd414948213617ebca02bada0c5616050bdeef,
# src/macos_schedule_registry/parsers.py. MIT License.
from typing import Any, Iterable, Optional

def format_cadence(interval: Optional[int] = None, calendar: Any = None, keep_alive: bool = False, watch_paths: Optional[Iterable[str]] = None) -> str:
    """Return a compact human-readable cadence description."""
    if interval is not None:
        try: seconds = int(interval)
        except (TypeError, ValueError): seconds = 0
        if seconds > 0:
            for size, name in ((86400, "day"), (3600, "hour"), (60, "minute")):
                if seconds % size == 0:
                    count = seconds // size
                    return f"every {count} {name}{'' if count == 1 else 's'}"
            return f"every {seconds} seconds"
    if calendar is not None: return _calendar_text(calendar)
    if keep_alive: return "resident (KeepAlive)"
    if watch_paths: return "when watched paths change"
    return "unspecified"
