import hashlib
import json
import unicodedata
from datetime import datetime
from typing import Any

from .schema import (
    MAX_MESSAGES,
    MAX_SOURCE_TEXT_CHARS,
    MAX_TOTAL_INPUT_CHARS,
    PROMPT_VERSION,
    SCHEMA_VERSION,
    SYSTEM_PROMPT,
    VERIFIER_MODE,
    ScribeAIError,
    ScribeExtractionOutput,
)

VALID_ROLES = frozenset({"PATIENT", "DOCTOR"})


def _normalize_text(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ScribeAIError(
            "invalid_input", "Source text must be a string.", retryable=False
        )
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", text).strip()


def _normalize_iso_timestamp(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ScribeAIError(
            "invalid_input", "Timestamp must be an ISO string.", retryable=False
        )
    raw = value.strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise ScribeAIError(
            "invalid_input", "Invalid ISO timestamp.", retryable=False
        ) from None
    return parsed.isoformat()


def _normalize_sender_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize(reason: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize booking reason and ordered chat messages into cited sources."""
    if len(messages) > MAX_MESSAGES:
        raise ScribeAIError(
            "input_too_large", "Too many messages for extraction.", retryable=False
        )

    sources: list[dict[str, Any]] = []
    total_chars = 0

    cleaned_reason = _normalize_text(reason)
    if cleaned_reason:
        if len(cleaned_reason) > MAX_SOURCE_TEXT_CHARS:
            raise ScribeAIError(
                "input_too_large", "Booking reason exceeds max length.", retryable=False
            )
        total_chars += len(cleaned_reason)
        sources.append(
            {
                "ref": "r1",
                "id": None,
                "text": cleaned_reason,
                "role": "PATIENT",
                "sender_id": None,
                "created_at": None,
                "updated_at": None,
            }
        )

    seen_ids: set[str] = set()
    msg_index = 0
    for msg in messages:
        raw_id = msg.get("id")
        msg_id = "" if raw_id is None else str(raw_id).strip()
        if not msg_id:
            raise ScribeAIError(
                "invalid_input", "Message id is required.", retryable=False
            )
        if msg_id in seen_ids:
            raise ScribeAIError(
                "invalid_input", "Duplicate message id.", retryable=False
            )
        seen_ids.add(msg_id)

        role = str(msg.get("role", "")).strip().upper()
        if role not in VALID_ROLES:
            raise ScribeAIError(
                "invalid_input", "Invalid message speaker role.", retryable=False
            )

        cleaned_text = _normalize_text(msg.get("text"))
        if not cleaned_text:
            continue
        if len(cleaned_text) > MAX_SOURCE_TEXT_CHARS:
            raise ScribeAIError(
                "input_too_large", "Message text exceeds max length.", retryable=False
            )
        total_chars += len(cleaned_text)
        if total_chars > MAX_TOTAL_INPUT_CHARS:
            raise ScribeAIError(
                "input_too_large", "Total input exceeds max length.", retryable=False
            )

        msg_index += 1
        sources.append(
            {
                "ref": f"m{msg_index}",
                "id": msg_id,
                "text": cleaned_text,
                "role": role,
                "sender_id": _normalize_sender_id(msg.get("sender_id")),
                "created_at": _normalize_iso_timestamp(msg.get("created_at")),
                "updated_at": _normalize_iso_timestamp(msg.get("updated_at")),
            }
        )

    return sources


def _sha256_json(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def hashes(sources: list[dict[str, Any]], model: str) -> tuple[str, str]:
    """Return (input_hash, config_hash) for draft cache lookup."""
    model_name = model.strip() if isinstance(model, str) else ""
    if not model_name:
        raise ScribeAIError("invalid_input", "Model name is required.", retryable=False)

    canonical_sources = [
        {
            "order": idx,
            "ref": s["ref"],
            "id": s.get("id"),
            "role": s["role"],
            "sender_id": s.get("sender_id"),
            "text": s["text"],
            "created_at": s.get("created_at"),
            "updated_at": s.get("updated_at"),
        }
        for idx, s in enumerate(sources)
    ]
    input_hash = _sha256_json(canonical_sources)

    config_hash = _sha256_json(
        {
            "model": model_name,
            "prompt_version": PROMPT_VERSION,
            "prompt_hash": hashlib.sha256(SYSTEM_PROMPT.encode("utf-8")).hexdigest(),
            "schema_version": SCHEMA_VERSION,
            "schema": ScribeExtractionOutput.model_json_schema(),
            "verifier_mode": VERIFIER_MODE,
        }
    )
    return input_hash, config_hash
