"""
Exchange-rate lookup that behaves like an unreliable upstream dependency.

The real data comes from Frankfurter (ECB reference rates, free, no API key),
but every attempt first rolls the dice against configurable chaos rates:

  FLAKY_FAILURE_RATE  chance an attempt fails fast with a simulated 503
  FLAKY_TIMEOUT_RATE  chance an attempt hangs until ATTEMPT_TIMEOUT_S, then times out
  FLAKY_SLOW_RATE     chance an attempt succeeds, but only after a slow response
  FLAKY_SEED          optional, makes the dice rolls reproducible

Transient failures are retried with exponential backoff and jitter; bad
currency codes are permanent failures and are not retried. Each attempt is
its own span, so a trace shows exactly how many tries a call took and where
the time went.
"""

import os
import random
import time

import requests
from traceloop.sdk.decorators import task

FAILURE_RATE = float(os.environ.get("FLAKY_FAILURE_RATE", "0.25"))
TIMEOUT_RATE = float(os.environ.get("FLAKY_TIMEOUT_RATE", "0.10"))
SLOW_RATE = float(os.environ.get("FLAKY_SLOW_RATE", "0.20"))
MAX_ATTEMPTS = int(os.environ.get("FLAKY_MAX_ATTEMPTS", "3"))
ATTEMPT_TIMEOUT_S = 2.5
BACKOFF_BASE_S = 0.5

_rng = random.Random(os.environ.get("FLAKY_SEED"))


class TransientServiceError(Exception):
    """Retryable: the upstream was unavailable or too slow this time."""


class PermanentServiceError(Exception):
    """Not retryable: the request itself is bad."""


@task(name="exchange_rate_attempt")
def _attempt(base: str, quote: str, attempt: int) -> float:
    roll = _rng.random()
    if roll < FAILURE_RATE:
        time.sleep(_rng.uniform(0.05, 0.2))
        raise TransientServiceError(f"attempt {attempt}: upstream returned 503 Service Unavailable")
    if roll < FAILURE_RATE + TIMEOUT_RATE:
        time.sleep(ATTEMPT_TIMEOUT_S)
        raise TransientServiceError(f"attempt {attempt}: timed out after {ATTEMPT_TIMEOUT_S}s")
    if roll < FAILURE_RATE + TIMEOUT_RATE + SLOW_RATE:
        time.sleep(_rng.uniform(1.0, 2.0))

    try:
        resp = requests.get(
            "https://api.frankfurter.dev/v1/latest",
            params={"base": base, "symbols": quote},
            timeout=ATTEMPT_TIMEOUT_S,
        )
    except (requests.Timeout, requests.ConnectionError) as exc:
        raise TransientServiceError(f"attempt {attempt}: {type(exc).__name__}") from exc

    if resp.status_code >= 500:
        raise TransientServiceError(f"attempt {attempt}: upstream returned {resp.status_code}")
    if resp.status_code >= 400:
        raise PermanentServiceError(f"unsupported currency pair {base}->{quote}")
    rates = resp.json().get("rates", {})
    if quote not in rates:
        raise PermanentServiceError(f"unsupported currency pair {base}->{quote}")
    return rates[quote]


def get_rate_with_retries(base: str, quote: str) -> dict:
    base, quote = base.upper().strip(), quote.upper().strip()
    if base == quote:
        return {"rate": 1.0, "attempts": 0, "retry_errors": []}

    errors = []
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            rate = _attempt(base, quote, attempt)
            return {"rate": rate, "attempts": attempt, "retry_errors": errors}
        except TransientServiceError as exc:
            errors.append(str(exc))
            if attempt < MAX_ATTEMPTS:
                time.sleep(BACKOFF_BASE_S * 2 ** (attempt - 1) + _rng.uniform(0, 0.25))
    raise TransientServiceError(
        f"exchange rate service unavailable after {MAX_ATTEMPTS} attempts: {'; '.join(errors)}"
    )
