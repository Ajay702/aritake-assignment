"""Small provider boundary with an idempotency key on every delivery."""

from __future__ import annotations

import json
import logging
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings

logger = logging.getLogger(__name__)


class TemporaryProviderError(RuntimeError):
    """Retryable provider/network error."""


class PermanentProviderError(RuntimeError):
    """Non-retryable request error such as an invalid recipient/template."""


class EmailProvider(Protocol):
    def send(
        self, *, recipient: str, template: str, payload: dict, idempotency_key: str
    ) -> None: ...


class ConsoleEmailProvider:
    """Safe local provider; it records intent without contacting a third party."""

    def send(self, *, recipient: str, template: str, payload: dict, idempotency_key: str) -> None:
        logger.info(
            "email sent provider=console recipient=%s template=%s "
            "idempotency_key=%s payload_keys=%s",
            recipient,
            template,
            idempotency_key,
            sorted(payload),
        )


class HttpEmailProvider:
    def __init__(self, url: str, api_key: str, *, timeout_seconds: float = 10.0) -> None:
        if not url:
            raise ValueError("EMAIL_PROVIDER_URL is required for the HTTP provider.")
        self.url = url
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

    def send(self, *, recipient: str, template: str, payload: dict, idempotency_key: str) -> None:
        body = json.dumps(
            {"recipient": recipient, "template": template, "payload": payload}
        ).encode()
        headers = {
            "Content-Type": "application/json",
            "Idempotency-Key": idempotency_key,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(self.url, data=body, headers=headers, method="POST")
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:  # noqa: S310
                if response.status >= 500:
                    raise TemporaryProviderError(f"Provider returned HTTP {response.status}.")
                if response.status >= 400:
                    raise PermanentProviderError(f"Provider returned HTTP {response.status}.")
        except HTTPError as exc:
            if exc.code == 429 or exc.code >= 500:
                raise TemporaryProviderError(f"Provider returned HTTP {exc.code}.") from exc
            raise PermanentProviderError(f"Provider returned HTTP {exc.code}.") from exc
        except (TimeoutError, URLError) as exc:
            raise TemporaryProviderError("Provider request failed or timed out.") from exc


def get_email_provider() -> EmailProvider:
    if settings.EMAIL_PROVIDER == "console":
        return ConsoleEmailProvider()
    if settings.EMAIL_PROVIDER == "http":
        return HttpEmailProvider(settings.EMAIL_PROVIDER_URL, settings.EMAIL_PROVIDER_API_KEY)
    raise ValueError(f"Unknown EMAIL_PROVIDER: {settings.EMAIL_PROVIDER!r}")
