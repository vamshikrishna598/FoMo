"""Record only allowlisted metadata from the actual yfinance options requests."""

from contextlib import contextmanager


def auth_reason(response):
    """Return a fixed label only. Yahoo may echo private values in errors."""
    try:
        body = response.json()
    except (ValueError, TypeError):
        return "non_json"
    if isinstance(body, dict):
        for key in ("finance", "optionChain", "quoteResponse"):
            section = body.get(key)
            error = section.get("error") if isinstance(section, dict) else None
            if not isinstance(error, dict):
                continue
            message = str(error.get("description", "")).casefold()
            for pattern, label in (
                ("invalid crumb", "invalid_crumb"),
                ("missing crumb", "missing_crumb"),
                ("invalid cookie", "invalid_cookie"),
                ("missing cookie", "missing_cookie"),
                ("unable to access this feature", "feature_access_denied"),
                ("not authorized to access", "feature_access_denied"),
                ("user is not logged in", "login_required"),
                ("too many requests", "rate_limit"),
            ):
                if pattern in message:
                    return label
    return "unspecified"


def classify(response):
    status = response.status_code
    if status >= 400:
        return {401: "unauthorized", 403: "forbidden", 429: "rate_limit"}.get(status, "http_error")
    try:
        data = response.json()
    except ValueError:
        return "invalid_json"
    if not isinstance(data, dict):
        return "invalid_schema"
    chain = data.get("optionChain") or {}
    error = chain.get("error") or (data.get("finance") or {}).get("error")
    if error:
        code = str(error.get("code", "")).lower() if isinstance(error, dict) else ""
        return {
            "unauthorized": "unauthorized",
            "forbidden": "forbidden",
            "too many requests": "rate_limit",
        }.get(code, "provider_error")
    if "result" not in chain:
        return "invalid_schema"
    if not chain["result"]:
        return "empty_result"
    return "ok"


class Trace:
    """Wrap a single ticker's transport without changing yfinance's shared client."""

    def __init__(self, client, events):
        self.client = client
        self.events = events

    def __getattr__(self, key):
        return getattr(self.client, key)

    def get(self, *args, **kwargs):
        event = {}
        self.events.append(event)
        try:
            kwargs.setdefault("timeout", 8)
            response = self.client.get(*args, **kwargs)
        except Exception as exc:
            name = type(exc).__name__.lower()
            event["result"] = (
                "rate_limit"
                if "ratelimit" in name
                else "timeout"
                if "timeout" in name
                else "transport_error"
            )
            raise
        event["http"] = response.status_code
        try:
            event["result"] = classify(response)
        except Exception:
            event["result"] = "invalid_schema"
        if event["result"] in ("unauthorized", "forbidden"):
            try:
                event["reason"] = auth_reason(response)
            except Exception:
                event["reason"] = "unspecified"
        return response


@contextmanager
def watch(stock, events):
    # _data is a private interface. Preserve normal retrieval if it changes.
    client = getattr(stock, "_data", None)
    if client is None:
        yield
        return
    stock._data = Trace(client, events)
    try:
        yield
    finally:
        stock._data = client
