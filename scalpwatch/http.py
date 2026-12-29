"""Fixed-host clients use TLS, no redirects and no raw URL/error logging."""
import json
import http.client
from decimal import Decimal
import math
import urllib.error
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime


class TransportError(Exception):
    def __init__(self, status=None, retry_after=0):
        super().__init__(f"HTTP/transport failure ({status if type(status) is int else 'network'})")
        self.status = status if type(status) is int else None
        self.retry_after = retry_after


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def retry_seconds(value):
    try:
        delay = float(value)
        return max(0, delay) if math.isfinite(delay) else 0
    except (ValueError, TypeError):
        try:
            dt = parsedate_to_datetime(value)
            return max(0, (dt - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return 0


def request_json(url, timeout, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "Accept": "application/json", "Content-Type": "application/json",
        "User-Agent": "ScalpWatch/1.0", "Cache-Control": "no-cache"
    }, method="GET" if data is None else "POST")
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as response:
            raw = response.read(8_000_001)
            if len(raw) > 8_000_000:
                raise TransportError()
            return json.loads(raw, parse_float=Decimal)
    except urllib.error.HTTPError as exc:
        delay = retry_seconds(exc.headers.get("Retry-After"))
        # Telegram can send retry_after as a JSON field even without header.
        try:
            body = json.loads(exc.read(65536))
            delay = max(delay, retry_seconds(body.get("parameters", {}).get("retry_after")))
        except (ValueError, TypeError, AttributeError, OSError):
            pass
        finally:
            exc.close()
        raise TransportError(exc.code, delay) from None
    except (OSError, ValueError, UnicodeError, urllib.error.URLError, http.client.HTTPException):
        raise TransportError() from None
