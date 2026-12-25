"""Talking to hosted services, and saying plainly what went wrong when one fails."""

from typing import Any
from urllib.parse import urlsplit

import httpx

from thera.errors import ProviderError

_NAMES = {"api.groq.com": "Groq", "api.deepgram.com": "Deepgram"}
_GONE = ("model_not_found", "model_decommissioned", "decommissioned", "does not exist")


def provider_name(url: str) -> str:
    """What to call the service at `url`: "Groq", or its host when we have no name for it."""
    host = urlsplit(url).hostname or url
    return _NAMES.get(host, host)


async def request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    key: str,
    scheme: str = "Bearer",
    **options: Any,
) -> Any:
    """Send one request and return the decoded JSON. Raises ProviderError otherwise."""
    name = provider_name(url)
    headers = {**options.pop("headers", {})}
    if key:
        headers["Authorization"] = f"{scheme} {key}"
    try:
        response = await client.request(method, url, headers=headers, **options)
    except httpx.TimeoutException:
        raise ProviderError("unreachable", f"{name} took too long to answer.") from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise ProviderError(
            "unreachable", f"Could not reach {name}. Check your internet connection."
        ) from None
    if response.is_success:
        try:
            return response.json()
        except ValueError:
            raise ProviderError(
                "bad_answer", f"{name} sent an answer that makes no sense."
            ) from None
    raise _explain(response, name, key)


def _explain(response: httpx.Response, name: str, key: str) -> ProviderError:
    status, detail = response.status_code, _detail(response, key)
    if status in {401, 403}:
        return ProviderError("rejected", f"{name} did not accept the key. Check it in Settings.")
    if status == 402:
        return ProviderError("limited", f"The credit on your {name} account is used up.")
    if status == 429:
        wait = _retry_after(response)
        return ProviderError("limited", f"{name}'s limit is reached. {_try_again(wait)}", wait)
    if status == 404 or any(sign in detail for sign in _GONE):
        return ProviderError(
            "model_gone", f"{name} no longer offers this model. Choose another in Settings."
        )
    if status >= 500:
        return ProviderError("unreachable", f"{name} is having problems (HTTP {status}).")
    return ProviderError("bad_answer", f"{name} refused the request: {detail or status}")


def _retry_after(response: httpx.Response) -> float:
    """How many seconds a 429 asks us to wait; a minute when it does not say."""
    try:
        return max(1.0, float(response.headers.get("retry-after", "60")))
    except ValueError:
        return 60.0


def _try_again(seconds: float) -> str:
    if seconds < 90:
        return f"Try again in {seconds:.0f} seconds."
    if seconds < 5400:
        return f"Try again in about {seconds / 60:.0f} minutes."
    return f"Try again in about {seconds / 3600:.0f} hours."


def _detail(response: httpx.Response, key: str) -> str:
    """The service's own words, clipped, and never with the key in them."""
    try:
        body = response.json()
        error = body.get("error", body) if isinstance(body, dict) else body
        if isinstance(error, dict):
            text = f"{error.get('message') or error.get('err_msg') or ''} {error.get('code') or ''}"
        else:
            text = str(error)
    except ValueError:
        text = response.text
    text = " ".join(text.split())[:200]
    return text.replace(key, "…") if key else text
