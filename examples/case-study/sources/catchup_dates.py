# From https://github.com/zhouyi-xiaoxiao/catchup-ledger
# at commit 6de904d5185bd25eb5a6733aacf2e4ccf377d23b,
# src/catchup_ledger/engine.py. MIT License.
import re
from datetime import datetime, timedelta, timezone

class EngineError(Exception): pass


UTC = timezone.utc


def parse_when(value, now=None):
    if value is None or str(value).strip() == "": return None
    text = str(value).strip(); now = now or datetime.now(UTC)
    match = re.fullmatch(r"(\d+)\s*([hdw])", text.lower())
    if match:
        return (now + timedelta(seconds=int(match.group(1)) * {"h": 3600, "d": 86400, "w": 604800}[match.group(2)])).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    named = {"today": (0, 23, 59), "tomorrow": (1, 23, 59), "明天": (1, 23, 59)}
    if text.lower() in named:
        days, hour, minute = named[text.lower()]; target = now + timedelta(days=days)
        return target.replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat().replace("+00:00", "Z")
    normalized = text.replace("/", "-").replace("T", " ")
    if normalized.endswith("Z"): normalized = normalized[:-1] + "+00:00"
    try: parsed = datetime.fromisoformat(normalized)
    except ValueError as exc: raise EngineError("invalid date or duration: %s" % value) from exc
    if parsed.tzinfo is None: parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
