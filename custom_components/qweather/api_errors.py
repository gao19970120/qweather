"""Classify QWeather errors without storing/logging response bodies or secrets.

Error categories follow the official problem JSON error type; an unknown body
falls back to its HTTP status. Both v1 and legacy numeric business codes work.
"""
from __future__ import annotations

from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit


# Trusted, bounded category identifiers; never expose server-supplied free text.
_PROBLEMS = {
    "invalid-parameters": (400, "invalid_request"),
    "invalid-parameter": (400, "invalid_request"),
    "missing-parameters": (400, "invalid_request"),
    "missing-parameter": (400, "invalid_request"),
    "no-such-location": (400, "invalid_location"),
    "data-not-available": (400, "data_not_available"),
    "unauthorized": (401, "invalid_auth"),
    "no-credit": (403, "no_credit"),
    "overdue": (403, "overdue"),
    "security-restriction": (403, "security_restriction"),
    "invalid-host": (403, "invalid_host"),
    "account-suspension": (403, "account_suspension"),
    "deprecated": (403, "deprecated"),
    "forbidden": (403, "forbidden"),
    "not-found": (404, "not_found"),
    "method-not-allowed": (405, "invalid_request"),
    "too-many-requests": (429, "rate_limit"),
    "over-monthly-limit": (429, "monthly_limit"),
    "unknown-error": (500, "server_error"),
}
_STATUS = {
    204: "data_not_available", 400: "invalid_request", 401: "invalid_auth",
    402: "no_credit", 403: "forbidden", 404: "not_found",
    405: "invalid_request", 429: "rate_limit",
}
# Account/credential-wide failures must stop all enabled routes, including force updates.
_GLOBAL = {"invalid_auth", "invalid_host", "no_credit", "overdue",
           "account_suspension", "rate_limit", "monthly_limit"}
# Initial interval, maximum backoff seconds. Successful data clears route failure.
_BACKOFF = {
    "invalid_auth": (7200, 86400), "invalid_host": (7200, 86400),
    "no_credit": (7200, 86400), "overdue": (7200, 86400),
    "account_suspension": (7200, 86400), "monthly_limit": (86400, 86400),
    "rate_limit": (60, 7200), "security_restriction": (3600, 86400),
    "forbidden": (3600, 86400), "deprecated": (7200, 86400),
    "invalid_location": (900, 3600), "invalid_request": (900, 3600),
    "data_not_available": (900, 3600), "not_found": (3600, 86400),
    "server_error": (60, 1800), "timeout": (60, 1800),
    "communication": (60, 1800), "invalid_response": (60, 1800),
}


@dataclass(frozen=True)
class Failure:
    category: str
    status: int | None = None


def _number(value):
    # Do not accept arbitrary server strings or unbounded integers.
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and 100 <= value <= 599:
        return value
    if isinstance(value, str) and len(value) == 3 and value.isascii() and value.isdigit():
        number = int(value)
        return number if 100 <= number <= 599 else None
    return None


def classify_response(status, body=None):
    """Return None for success and a safe Failure for HTTP/business errors."""
    status = _number(status)
    problem = body.get("error") if isinstance(body, dict) else None
    if isinstance(problem, dict):
        # HTTP 200 with a problem object is unexpected, but preserve a valid status
        # inside the structured problem if the server uses it.
        code = status if status != 200 else _number(problem.get("status"))
        if code is not None and code != 200:
            status = code
            kind = problem.get("type")
            slug = ""
            if isinstance(kind, str) and len(kind) <= 256:
                try:
                    parsed = urlsplit(kind)
                    if parsed.scheme == "https" and parsed.netloc == "dev.qweather.com" and parsed.path.rstrip("/") == "/docs/resource/error-code":
                        slug = parsed.fragment.lower()
                except ValueError:
                    pass
            if not slug:
                title = problem.get("title")
                if isinstance(title, str) and len(title) <= 80:
                    slug = "-".join(title.lower().split())
            expected, category = _PROBLEMS.get(slug, (None, None))
            if expected == status:
                return Failure(category, status)
        else:
            return Failure("invalid_response", status)
    if status == 200:
        if isinstance(body, dict) and "code" in body:
            business = _number(body["code"])
            if business is None:
                return Failure("invalid_response", 200)
            if business != 200:
                status = business
            else:
                return None
        else:
            return None
    category = _STATUS.get(status)
    if category is None:
        category = "server_error" if status is not None and status >= 500 else "invalid_response"
    return Failure(category, status)


def validate_payload(route, body):
    """Reject malformed successful optional responses without clearing good data.

    Current/daily/hourly have their own v1 adapters. Old history validation
    remains in the existing historical path.
    """
    if not isinstance(body, dict):
        return False

    def rows(name):
        value = body.get(name)
        return isinstance(value, list) and all(isinstance(item, dict) for item in value)

    if route == "_geo_data":
        return rows("location") and bool(body["location"])
    if route == "_minutely_data":
        return rows("minutely")
    if route == "_air_data":
        return (rows("indexes") and rows("pollutants")) or isinstance(body.get("now"), dict)
    if route == "_warning_data":
        meta = body.get("metadata")
        return (isinstance(meta, dict) and meta.get("zeroResult") is True) or rows("alerts") or rows("warning")
    if route == "_air_indices":
        return rows("daily")
    return True


def retry_after_seconds(value, now):
    """Support both delay-seconds and HTTP-date without echoing headers."""
    if value is None:
        return 0
    try:
        seconds = int(value)
        return max(0, seconds)
    except (ValueError, TypeError, OverflowError):
        try:
            return max(0, int(parsedate_to_datetime(value).timestamp() - now))
        except (ValueError, TypeError, OverflowError, AttributeError):
            return 0


class RetryState:
    """Bounded per-route backoff and a shared gate for credential-wide errors."""

    def __init__(self):
        self._routes = {}
        self._global = None

    def allowed(self, route, now):
        if self._global and now < self._global["retry_at"]:
            return False
        return now >= self._routes.get(route, {}).get("retry_at", 0)

    def fail(self, route, failure, now, retry_after=None):
        old = self._routes.get(route)
        count = min(12, old["count"] + 1) if old and old["category"] == failure.category else 1
        base, cap = _BACKOFF.get(failure.category, (60, 1800))
        # Retry-After is a minimum, not a substitute for local backoff.
        server_wait = retry_after_seconds(retry_after, now)
        delay = max(min(cap, base * 2 ** (count - 1)), server_wait)
        record = {"category": failure.category, "status": failure.status,
                  "count": count, "retry_at": now + delay}
        self._routes[route] = record
        if failure.category in _GLOBAL:
            prev = self._global
            if prev and prev["category"] == failure.category:
                # A simultaneous batch counts as one global failure, not N.
                global_count = prev["count"] if now < prev["retry_at"] else min(12, prev["count"] + 1)
            else:
                global_count = 1
            global_delay = max(min(cap, base * 2 ** (global_count - 1)), server_wait)
            self._global = {
                "category": failure.category, "status": failure.status, "count": global_count,
                "retry_at": max(now + global_delay, prev["retry_at"] if prev else 0),
            }
        return record

    def success(self, route, now):
        self._routes.pop(route, None)
        # An in-flight successful response must not clear an active global limit.
        if self._global and now >= self._global["retry_at"]:
            self._global = None

    def snapshot(self):
        return {**{route: dict(value) for route, value in self._routes.items()},
                **({"global": dict(self._global)} if self._global else {})}
