"""Bounded retries for transient public-source transport errors."""
import time
import httpx

def retry_transient(operation):
    try:
        return operation()
    except (httpx.TimeoutException, httpx.NetworkError):
        pass
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in (502, 503, 504) or exc.response.headers.get("Retry-After"):
            raise
    time.sleep(0.6)
    return operation()
