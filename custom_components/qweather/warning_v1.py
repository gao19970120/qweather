"""QWeather warning v1 lifecycle, independent of Home Assistant.

The successful response is authoritative. Missing/failed responses are not
equivalent to a successful empty response, and expiry is not cancellation.
"""
from datetime import datetime, timezone

LEVELS = dict(zip(
    ("white", "gray", "green", "blue", "yellow", "amber", "orange", "red", "purple", "black"),
    ("白色", "灰色", "绿色", "蓝色", "黄色", "琥珀色", "橙色", "红色", "紫色", "黑色"),
))
SEVERITIES = {"unknown": 0, "minor": 1, "moderate": 2, "severe": 3, "extreme": 4}


def timestamp(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.timestamp() if dt.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def strings(value):
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


def text(value):
    return value if isinstance(value, str) else None


def normalize(body):
    """Reject structurally invalid messages; preserve all documented fields."""
    if not isinstance(body, dict):
        raise ValueError("Invalid warning response")
    metadata = body.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise ValueError("Invalid warning metadata")
    rows = body.get("alerts", [] if metadata.get("zeroResult") is True else None)
    if not isinstance(rows, list) or (metadata.get("zeroResult") is True and rows):
        raise ValueError("Invalid warning list")
    messages = {}
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError("Invalid warning")
        mid, kind = item.get("id"), item.get("messageType")
        if not isinstance(mid, str) or not mid or not isinstance(kind, dict):
            raise ValueError("Missing warning identity")
        action = kind.get("code")
        if action not in ("alert", "update", "cancel"):
            raise ValueError("Unknown warning message type")
        for key in ("issuedTime", "effectiveTime", "expireTime"):
            if timestamp(item.get(key)) is None:
                raise ValueError("Invalid required warning time")
        targets = kind.get("supersedes", [])
        if not isinstance(targets, list) or any(not isinstance(v, str) or not v or v == mid for v in targets):
            raise ValueError("Invalid warning supersedes")
        event = item.get("eventType") or {}
        color = item.get("color") or {}
        if not isinstance(event, dict) or not isinstance(color, dict):
            raise ValueError("Invalid warning event/color")
        code = text(color.get("code"))
        row = {
            "id": mid, "sender": text(item.get("senderName")), "pubTime": item["issuedTime"],
            "title": text(item.get("headline")), "startTime": item["effectiveTime"],
            "endTime": item["expireTime"], "status": "cancelled" if action == "cancel" else "active",
            "level": LEVELS.get(code, ""), "severity": text(item.get("severity")),
            "severityColor": code, "type": text(event.get("code")), "typeName": text(event.get("name")),
            "urgency": text(item.get("urgency")), "certainty": text(item.get("certainty")),
            "text": text(item.get("description")), "messageType": action, "supersedes": targets,
            "onsetTime": text(item.get("onsetTime")), "criteria": text(item.get("criteria")),
            "instruction": text(item.get("instruction")), "responseTypes": strings(item.get("responseTypes")),
            "icon": text(item.get("icon")),
            "color": {k: color[k] for k in ("red", "green", "blue", "alpha")
                      if isinstance(color.get(k), (int, float)) and not isinstance(color.get(k), bool)
                      and 0 <= color[k] <= (1 if k == "alpha" else 255)},
        }
        if mid in messages and messages[mid] != row:
            raise ValueError("Conflicting warning IDs")
        messages[mid] = row
    superseded = {target for row in messages.values() for target in row["supersedes"]}
    # A cycle would otherwise suppress every affected warning and falsely clear.
    complete = set()
    pending = set()
    def visit(mid):
        if mid in pending:
            raise ValueError("Cyclic warning supersedes")
        if mid in complete or mid not in messages:
            return
        pending.add(mid)
        for target in messages[mid]["supersedes"]:
            visit(target)
        pending.remove(mid)
        complete.add(mid)
    for mid in messages:
        visit(mid)
    # Even when an API response includes both old and new IDs, only the latest remains.
    current = [row for mid, row in messages.items() if mid not in superseded]
    return current, strings(metadata.get("attributions")), text(metadata.get("tag"))


class WarningSnapshot:
    def __init__(self):
        self.location = None
        self.last_success = None
        self.messages = []
        self.attributions = []
        self.tag = None
        self.seen = {}

    def set_location(self, location):
        if location == self.location:
            return False
        self.__init__()
        self.location = location
        return True

    def accept(self, body, now):
        messages, attributions, tag = normalize(body)
        first = self.last_success is None
        # Only publish once per ID in this session, never replay initial snapshot.
        # Keep IDs at least seven days (including already expired cancellation messages).
        self.seen = {key: until for key, until in self.seen.items() if until > now}
        changes = []
        for row in messages:
            mid = row["id"]
            if mid not in self.seen and not first and timestamp(row["endTime"]) > now:
                changes.append(row)
            self.seen[mid] = max(now + 7 * 86400, timestamp(row["endTime"]))
        self.messages, self.attributions, self.tag = messages, attributions, tag
        self.last_success = now
        return changes

    def attributes(self, now, interval, enabled, failed=False):
        active = [row for row in self.messages
                  if row["messageType"] != "cancel" and timestamp(row["endTime"]) > now]
        active.sort(key=lambda row: (SEVERITIES.get(row["severity"], 0), timestamp(row["pubTime"])), reverse=True)
        cancelled = [row for row in self.messages
                     if row["messageType"] == "cancel" and timestamp(row["endTime"]) > now]
        expired = any(row["messageType"] != "cancel" and timestamp(row["endTime"]) <= now
                      for row in self.messages)
        if not enabled:
            status = "disabled"
            active, cancelled = [], []
        elif self.last_success is None:
            status = "unknown"
        elif failed or expired or now - self.last_success > interval * 60 + 90:
            status = "stale"
        else:
            status = "active" if active else "clear"
        return {
            "warning": active, "warning_cancellations": cancelled,
            "warning_status": status,
            "warning_count": len(active) if status in ("active", "clear") else None,
            "warning_last_success": datetime.fromtimestamp(self.last_success, timezone.utc).isoformat()
                                    if self.last_success is not None else None,
            "warning_attributions": self.attributions,
            "warning_data_tag": self.tag,
            "warning_refresh_interval_minutes": interval,
        }
