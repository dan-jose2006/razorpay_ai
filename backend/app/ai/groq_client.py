"""Centralized Groq client.

Every Groq request in RecoverAI goes through this module. Responsibilities:

- API initialization from centralized settings (no hardcoded model names).
- Configured model verification against the account's model list. The client
  never silently switches to another model.
- Request execution with timeout, transient-error retries and rate-limit
  backoff.
- JSON parsing and Pydantic validation of the structured output.
- Sanitized logging (never logs API keys, prompts or payment payloads).
- In-memory provider availability monitoring.

When Groq is not configured or a request fails, callers receive a typed
``GroqClientError`` and the diagnosis service uses a clearly labelled
deterministic fallback. This module never invents an AI result.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Generic, TypeVar

import groq
from pydantic import BaseModel, ValidationError

from app.config import settings

logger = logging.getLogger("recoverai.ai")

SchemaT = TypeVar("SchemaT", bound=BaseModel)


class GroqClientError(RuntimeError):
    """Base class for all Groq client failures."""

    code = "provider_unreachable"

    def __init__(self, message: str, *, retryable: bool = False, attempts: int = 1):
        super().__init__(message)
        self.retryable = retryable
        self.attempts = attempts


class GroqNotConfiguredError(GroqClientError):
    code = "not_configured"


class GroqModelUnavailableError(GroqClientError):
    code = "model_unavailable"


class GroqAuthError(GroqClientError):
    code = "authentication_error"


class GroqRateLimitError(GroqClientError):
    code = "rate_limited"


class GroqTimeoutError(GroqClientError):
    code = "timeout"


class GroqProviderError(GroqClientError):
    code = "provider_unreachable"


class GroqInvalidOutputError(GroqClientError):
    code = "invalid_output"


class GroqGuardrailError(GroqClientError):
    code = "guardrail_failed"


@dataclass(frozen=True)
class StructuredGenerationResult(Generic[SchemaT]):
    output: SchemaT
    provider: str
    model_name: str
    attempts: int
    latency_ms: int
    request_id: str | None = None


class _ProviderMonitor:
    """Tracks recent provider outcomes in memory for health reporting."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.last_success_at: datetime | None = None
        self.last_error_at: datetime | None = None
        self.last_error_type: str | None = None
        self.consecutive_failures = 0

    def record_success(self) -> None:
        with self._lock:
            self.last_success_at = datetime.now(timezone.utc)
            self.consecutive_failures = 0

    def record_failure(self, error_code: str) -> None:
        with self._lock:
            self.last_error_at = datetime.now(timezone.utc)
            self.last_error_type = error_code
            self.consecutive_failures += 1

    def snapshot(self, *, configured: bool) -> dict[str, Any]:
        with self._lock:
            if not configured:
                status = "not_configured"
            elif self.last_success_at is None and self.last_error_at is None:
                status = "unknown"
            elif self.last_error_at is None or (
                self.last_success_at is not None and self.last_success_at >= self.last_error_at
            ):
                status = "available"
            else:
                status = "unavailable"
            return {
                "availability": status,
                "last_success_at": self.last_success_at,
                "last_error_at": self.last_error_at,
                "last_error_type": self.last_error_type,
                "consecutive_failures": self.consecutive_failures,
            }


class GroqAIClient:
    """Reusable, testable Groq client."""

    def __init__(
        self,
        *,
        sdk_client: Any | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._injected_sdk_client = sdk_client
        self._sdk_client: Any | None = sdk_client
        self._sdk_client_key: tuple[str, str, float] | None = None
        self._sleep = sleep_fn
        self._lock = threading.Lock()
        self._monitor = _ProviderMonitor()
        # Successful model-list verification cached per configured model name.
        self._verified_model: str | None = None
        self._verified_at_monotonic: float | None = None

    # ------------------------------------------------------------------ config

    def is_configured(self) -> bool:
        return bool(settings.groq_configured)

    def _timeout_seconds(self) -> float:
        try:
            value = float(settings.groq_timeout_seconds)
        except (TypeError, ValueError):
            value = 15.0
        return max(1.0, min(value, 120.0))

    def _get_sdk_client(self) -> Any:
        if self._injected_sdk_client is not None:
            return self._injected_sdk_client

        api_key = settings.groq_api_key
        base_url = settings.groq_base_url or ""
        timeout = self._timeout_seconds()
        key = (api_key, base_url, timeout)
        with self._lock:
            if self._sdk_client is not None and self._sdk_client_key == key:
                return self._sdk_client
            kwargs: dict[str, Any] = {
                "api_key": api_key,
                "timeout": timeout,
                # Retries are controlled by this client, not by the SDK.
                "max_retries": 0,
            }
            if base_url:
                kwargs["base_url"] = base_url
            self._sdk_client = groq.Groq(**kwargs)
            self._sdk_client_key = key
            return self._sdk_client

    # ------------------------------------------------------- model verification

    def _verify_model(self, sdk_client: Any) -> None:
        """Confirm the configured model exists for this account.

        Success is cached for ``GROQ_MODEL_CHECK_TTL_SECONDS``. Failures are
        not cached, so the next request tries again. The configured model is
        never replaced with a different one.
        """
        model_name = (settings.groq_model or "").strip()
        if not model_name:
            raise GroqNotConfiguredError(
                "Groq is not configured. Set GROQ_API_KEY and GROQ_MODEL."
            )

        ttl = max(0.0, float(settings.groq_model_check_ttl_seconds))
        now_mono = time.monotonic()
        with self._lock:
            if (
                self._verified_model == model_name
                and self._verified_at_monotonic is not None
                and (now_mono - self._verified_at_monotonic) < ttl
            ):
                return

        try:
            page = sdk_client.models.list()
        except Exception as exc:
            raise self._classify_exception(exc) from exc

        available_ids = {
            getattr(item, "id", None) for item in getattr(page, "data", []) or []
        }
        if model_name not in available_ids:
            raise GroqModelUnavailableError(
                f"Configured Groq model '{model_name}' is not available for this account.",
                retryable=False,
            )

        with self._lock:
            self._verified_model = model_name
            self._verified_at_monotonic = time.monotonic()

    # ---------------------------------------------------------- error handling

    @staticmethod
    def _status_code(exc: Exception) -> int | None:
        value = getattr(exc, "status_code", None)
        return value if isinstance(value, int) else None

    def _classify_exception(self, exc: Exception, *, attempts: int = 1) -> GroqClientError:
        status = self._status_code(exc)

        if isinstance(exc, groq.APITimeoutError):
            return GroqTimeoutError("Groq request timed out.", retryable=True, attempts=attempts)
        if isinstance(exc, groq.APIConnectionError):
            return GroqProviderError(
                "Could not reach the Groq API.", retryable=True, attempts=attempts
            )
        if isinstance(exc, groq.RateLimitError) or status == 429:
            return GroqRateLimitError(
                "Groq rate limit reached.", retryable=True, attempts=attempts
            )
        if isinstance(exc, groq.NotFoundError) or status == 404:
            return GroqModelUnavailableError(
                "Configured Groq model is not available.", retryable=False, attempts=attempts
            )
        if isinstance(exc, (groq.AuthenticationError, groq.PermissionDeniedError)) or status in (
            401,
            403,
        ):
            return GroqAuthError(
                "Groq authentication failed. Check the server-side API key configuration.",
                retryable=False,
                attempts=attempts,
            )
        if isinstance(exc, groq.APIStatusError) or status is not None:
            if status in (408, 409, 425) or (status is not None and 500 <= status < 600):
                return GroqProviderError(
                    "Groq returned a temporary server error.",
                    retryable=True,
                    attempts=attempts,
                )
            return GroqProviderError(
                "Groq rejected the request.", retryable=False, attempts=attempts
            )
        return GroqProviderError("Groq request failed.", retryable=True, attempts=attempts)

    @staticmethod
    def _retry_after_seconds(exc: Exception) -> float | None:
        response = getattr(exc, "response", None)
        headers = getattr(response, "headers", None)
        if headers is None:
            return None
        try:
            raw = headers.get("retry-after")
        except Exception:
            return None
        if raw is None:
            return None
        try:
            return max(0.0, min(float(raw), 10.0))
        except (TypeError, ValueError):
            return None

    # ------------------------------------------------------------ request cycle

    def generate_structured(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        schema: type[SchemaT],
        temperature: float = 0.0,
        max_tokens: int = 800,
    ) -> StructuredGenerationResult[SchemaT]:
        """Run one structured Groq request and validate the JSON output."""
        if not self.is_configured():
            raise GroqNotConfiguredError(
                "Groq is not configured. Set GROQ_API_KEY and GROQ_MODEL."
            )

        model_name = settings.groq_model
        sdk_client = self._get_sdk_client()

        try:
            self._verify_model(sdk_client)
        except GroqClientError as exc:
            self._monitor.record_failure(exc.code)
            logger.warning(
                "Groq model verification failed code=%s model=%s", exc.code, model_name
            )
            raise

        try:
            max_retries = max(0, int(settings.groq_max_retries))
        except (TypeError, ValueError):
            max_retries = 0
        try:
            backoff = max(0.0, float(settings.groq_retry_backoff_seconds))
        except (TypeError, ValueError):
            backoff = 0.0

        started = time.monotonic()
        attempts = 0
        response: Any = None
        last_error: GroqClientError | None = None
        total_attempts = max_retries + 1

        reasoning_effort = (settings.groq_reasoning_effort or "").strip()
        extra_options: dict[str, Any] = {}
        if reasoning_effort:
            extra_options["reasoning_effort"] = reasoning_effort

        for attempt in range(1, total_attempts + 1):
            attempts = attempt
            try:
                response = sdk_client.chat.completions.create(
                    model=model_name,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    temperature=temperature,
                    max_tokens=max_tokens,
                    response_format={"type": "json_object"},
                    **extra_options,
                )
                break
            except Exception as exc:
                error = self._classify_exception(exc, attempts=attempt)
                status = self._status_code(exc)
                if isinstance(exc, groq.NotFoundError) or status == 404:
                    with self._lock:
                        self._verified_model = None
                        self._verified_at_monotonic = None
                    error = GroqModelUnavailableError(
                        f"Configured Groq model '{model_name}' is not available.",
                        attempts=attempt,
                    )
                    last_error = error
                    break
                last_error = error
                if not error.retryable or attempt >= total_attempts:
                    break
                delay = backoff * (2 ** (attempt - 1))
                retry_after = self._retry_after_seconds(exc)
                if retry_after is not None:
                    delay = max(delay, retry_after)
                delay = min(delay, 10.0)
                logger.info(
                    "Groq request retry attempt=%s code=%s delay_seconds=%.2f",
                    attempt + 1,
                    error.code,
                    delay,
                )
                if delay > 0:
                    self._sleep(delay)

        if response is None:
            failure = last_error or GroqProviderError("Groq request failed.")
            failure.attempts = attempts
            self._monitor.record_failure(failure.code)
            logger.warning(
                "Groq request failed code=%s model=%s attempts=%s",
                failure.code,
                model_name,
                attempts,
            )
            raise failure

        try:
            content = response.choices[0].message.content
        except Exception as exc:
            self._monitor.record_failure("invalid_output")
            logger.warning("Groq response had no usable message model=%s", model_name)
            raise GroqInvalidOutputError(
                "Groq response did not contain a message.", attempts=attempts
            ) from exc

        try:
            data = self._parse_json_object(content)
            parsed = schema.model_validate(data)
        except GroqInvalidOutputError as exc:
            self._monitor.record_failure("invalid_output")
            logger.warning(
                "Groq output rejected code=invalid_output model=%s attempts=%s",
                model_name,
                attempts,
            )
            raise GroqInvalidOutputError(str(exc), attempts=attempts) from exc
        except ValidationError as exc:
            self._monitor.record_failure("invalid_output")
            logger.warning(
                "Groq output failed schema validation model=%s error_count=%s",
                model_name,
                exc.error_count(),
            )
            raise GroqInvalidOutputError(
                "Groq output failed schema validation.", attempts=attempts
            ) from exc

        latency_ms = int((time.monotonic() - started) * 1000)
        self._monitor.record_success()
        logger.info(
            "Groq request succeeded model=%s attempts=%s latency_ms=%s",
            model_name,
            attempts,
            latency_ms,
        )
        request_id = getattr(response, "id", None)
        return StructuredGenerationResult(
            output=parsed,
            provider="groq",
            model_name=model_name,
            attempts=attempts,
            latency_ms=latency_ms,
            request_id=request_id if isinstance(request_id, str) else None,
        )

    @staticmethod
    def _parse_json_object(content: Any) -> dict[str, Any]:
        if not isinstance(content, str) or not content.strip():
            raise GroqInvalidOutputError("Groq returned an empty response.")
        text = content.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].strip().startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise GroqInvalidOutputError("Groq response was not valid JSON.") from exc
        if not isinstance(data, dict):
            raise GroqInvalidOutputError("Groq response must be a JSON object.")
        return data

    def availability(self) -> dict[str, Any]:
        """Return the in-memory provider availability status."""
        return self._monitor.snapshot(configured=self.is_configured())


_cached_client: GroqAIClient | None = None
_cached_client_lock = threading.Lock()


def get_groq_client() -> GroqAIClient:
    """Return the central Groq client instance."""
    global _cached_client
    with _cached_client_lock:
        if _cached_client is None:
            _cached_client = GroqAIClient()
        return _cached_client


def reset_groq_client_cache() -> None:
    """Clear the cached client (used by tests)."""
    global _cached_client
    with _cached_client_lock:
        _cached_client = None


__all__ = [
    "GroqAIClient",
    "GroqAuthError",
    "GroqClientError",
    "GroqGuardrailError",
    "GroqInvalidOutputError",
    "GroqModelUnavailableError",
    "GroqNotConfiguredError",
    "GroqProviderError",
    "GroqRateLimitError",
    "GroqTimeoutError",
    "StructuredGenerationResult",
    "get_groq_client",
    "reset_groq_client_cache",
]
