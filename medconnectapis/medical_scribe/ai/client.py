import json
import socket
import time
from typing import Any

from .schema import (
    GROUPS,
    PROMPT_VERSION,
    SCHEMA_VERSION,
    SYSTEM_PROMPT,
    ScribeAIError,
    ScribeExtractionOutput,
)
from .validate import validate_payload

_TIMEOUT_CLASS_NAMES = frozenset(
    {
        "TimeoutException",
        "ReadTimeout",
        "ConnectTimeout",
        "WriteTimeout",
        "PoolTimeout",
    }
)
_NETWORK_CLASS_NAMES = frozenset(
    {
        "ConnectError",
        "NetworkError",
        "RemoteProtocolError",
        "TransportError",
    }
)


def _classify_error(exc: Exception) -> ScribeAIError:
    if isinstance(exc, ScribeAIError):
        return exc

    cls_name = type(exc).__name__
    if (
        isinstance(exc, (TimeoutError, socket.timeout))
        or cls_name in _TIMEOUT_CLASS_NAMES
    ):
        return ScribeAIError("timeout", "Provider request timed out.", retryable=True)
    if isinstance(exc, (ConnectionError, OSError)) or cls_name in _NETWORK_CLASS_NAMES:
        return ScribeAIError("network_error", "Provider network error.", retryable=True)

    status_code = getattr(exc, "code", None)
    if status_code is None:
        status_code = getattr(exc, "status_code", None)
    if isinstance(status_code, int) and not isinstance(status_code, bool):
        if status_code == 429:
            return ScribeAIError(
                "rate_limited", "Provider rate limit reached.", retryable=True
            )
        if status_code == 408:
            return ScribeAIError(
                "timeout", "Provider request timed out.", retryable=True
            )
        if 500 <= status_code < 600:
            return ScribeAIError(
                "provider_unavailable",
                "Provider temporarily unavailable.",
                retryable=True,
            )
        if status_code in (401, 403):
            return ScribeAIError(
                "auth_error", "Provider authentication failed.", retryable=False
            )
        if 400 <= status_code < 500:
            return ScribeAIError(
                "provider_request_error",
                "Provider rejected the request.",
                retryable=False,
            )

    return ScribeAIError("provider_error", "Provider request failed.", retryable=False)


def _build_gemini_client(api_key: str, timeout_ms: int) -> Any:
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=timeout_ms,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


def _build_generate_config() -> Any:
    from google.genai import types

    return types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        response_mime_type="application/json",
        response_schema=ScribeExtractionOutput,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )


def _nonneg_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _extract_tokens(response: Any) -> tuple[int | None, int | None]:
    usage = getattr(response, "usage_metadata", None)
    if usage is None:
        return None, None
    return (
        _nonneg_int(getattr(usage, "prompt_token_count", None)),
        _nonneg_int(getattr(usage, "candidates_token_count", None)),
    )


def _parse_response_json(response: Any) -> dict[str, Any]:
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        finish_reason = str(getattr(candidates[0], "finish_reason", "") or "")
        if "MAX_TOKENS" in finish_reason:
            raise ScribeAIError(
                "truncated_output", "Model output was truncated.", retryable=False
            )

    try:
        raw_text = getattr(response, "text", None)
    except ValueError:
        raise ScribeAIError(
            "empty_output", "Model returned no usable text.", retryable=False
        ) from None

    if not isinstance(raw_text, str) or not raw_text.strip():
        raise ScribeAIError(
            "empty_output", "Model returned empty output.", retryable=False
        )

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError:
        raise ScribeAIError(
            "invalid_output", "Model output is not valid JSON.", retryable=False
        ) from None

    if not isinstance(parsed, dict):
        raise ScribeAIError(
            "invalid_output", "Model output must be a JSON object.", retryable=False
        )
    return parsed


def _build_prompt_payload(sources: list[dict[str, Any]]) -> str:
    minimal_sources = [
        {
            "ref": s["ref"],
            "role": s["role"],
            "created_at": s.get("created_at"),
            "text": s["text"],
        }
        for s in sources
    ]
    return json.dumps({"sources": minimal_sources}, ensure_ascii=False)


def _validate_sources(sources: list[dict[str, Any]]) -> None:
    seen_refs: set[str] = set()
    for s in sources:
        ref = s.get("ref")
        role = s.get("role")
        text = s.get("text")
        if (
            not isinstance(ref, str)
            or not ref.strip()
            or ref in seen_refs
            or role not in ("PATIENT", "DOCTOR")
            or not isinstance(text, str)
            or not text.strip()
        ):
            raise ScribeAIError(
                "invalid_input", "Sources must be normalized first.", retryable=False
            )
        seen_refs.add(ref)


def extract(
    sources: list[dict[str, Any]],
    *,
    model: str,
    api_key: str,
    timeout_ms: int,
) -> dict[str, Any]:
    """Extract and validate a consultation draft using Gemini structured output."""
    _validate_sources(sources)

    model_name = model.strip() if isinstance(model, str) else ""
    if not model_name or len(model_name) > 50:
        raise ScribeAIError("invalid_input", "Invalid model name.", retryable=False)
    if not isinstance(api_key, str) or not api_key.strip():
        raise ScribeAIError("invalid_input", "API key is required.", retryable=False)
    if (
        isinstance(timeout_ms, bool)
        or not isinstance(timeout_ms, int)
        or timeout_ms <= 0
    ):
        raise ScribeAIError(
            "invalid_input", "timeout_ms must be a positive integer.", retryable=False
        )

    if not sources:
        return {
            "structured_payload": {group: [] for group in GROUPS},
            "validation_drop_counts": {},
            "input_tokens": 0,
            "output_tokens": 0,
            "latency_ms": 0,
            "model_name": model_name,
            "prompt_version": PROMPT_VERSION,
            "schema_version": SCHEMA_VERSION,
        }

    start = time.monotonic()
    try:
        with _build_gemini_client(api_key.strip(), timeout_ms) as gemini_client:
            response = gemini_client.models.generate_content(
                model=model_name,
                contents=_build_prompt_payload(sources),
                config=_build_generate_config(),
            )
    except Exception as exc:
        raise _classify_error(exc) from None

    latency_ms = max(0, int((time.monotonic() - start) * 1000))
    raw_payload = _parse_response_json(response)
    structured_payload, drop_counts = validate_payload(raw_payload, sources)
    input_tokens, output_tokens = _extract_tokens(response)

    return {
        "structured_payload": structured_payload,
        "validation_drop_counts": drop_counts,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "latency_ms": latency_ms,
        "model_name": model_name,
        "prompt_version": PROMPT_VERSION,
        "schema_version": SCHEMA_VERSION,
    }
