import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from typing import Any

from pydantic import ValidationError

from .schema import (
    CLINICAL_GROUPS,
    GROUP_MODELS,
    GROUPS,
    ScribeAIError,
)

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_STATUS_GROUPS = ("findings", "medication_history", "relevant_history", "allergies")

type Item = dict[str, Any]
type Payload = dict[str, list[Item]]


def _norm_key(text: str) -> str:
    lowered = unicodedata.normalize("NFC", text).lower()
    return " ".join(_TOKEN_RE.findall(lowered))


def _contains_control_chars(value: Any) -> bool:
    if isinstance(value, str):
        return any(ord(ch) < 32 and ch not in ("\n", "\t") for ch in value)
    if isinstance(value, list):
        return any(_contains_control_chars(item) for item in value)
    if isinstance(value, dict):
        return any(_contains_control_chars(v) for v in value.values())
    return False


def _core_label(group: str, item: Item) -> str:
    if group == "findings":
        loc = item.get("location")
        return f"{item['symptom']} ({loc})" if loc else item["symptom"]
    if group == "medication_history":
        return item["medication"]
    if group == "relevant_history":
        rel = item.get("relationship")
        return f"{item['condition']} ({rel})" if rel else item["condition"]
    if group == "allergies":
        return item["substance"]
    if group == "reported_vitals":
        unit = f" {item['unit']}" if item.get("unit") else ""
        return f"{item['name']}: {item['value']}{unit}"
    return item["text"]


_BOOKING_EXTRA_KEYS: dict[str, tuple[str, ...]] = {
    "findings": (
        "duration",
        "frequency",
        "severity",
        "progression",
        "aggravating_factors",
        "relieving_factors",
    ),
    "medication_history": ("dose", "duration", "response"),
    "relevant_history": ("timeframe",),
    "allergies": ("reaction",),
    "reported_vitals": ("measured_at",),
}


def _has_token_sequence(needle: str, haystack: str) -> bool:
    n_tokens = _norm_key(needle).split()
    h_tokens = _norm_key(haystack).split()
    width = len(n_tokens)
    if width == 0 or width > len(h_tokens):
        return False
    return any(
        h_tokens[i : i + width] == n_tokens for i in range(len(h_tokens) - width + 1)
    )


def _make_item_id(group: str, item_body: Item) -> str:
    canonical = json.dumps(
        {"group": group, **item_body},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
    return f"{group}:{digest}"


def _validate_item(
    group: str,
    raw_item: Any,
    source_roles: dict[str, str],
    source_order: dict[str, int],
    drops: Counter[str],
) -> Item | None:
    model_cls = GROUP_MODELS[group]
    if (
        not isinstance(raw_item, dict)
        or any(key not in model_cls.model_fields for key in raw_item)
        or _contains_control_chars(raw_item)
    ):
        drops["invalid_schema"] += 1
        return None

    try:
        parsed = model_cls.model_validate(raw_item)
    except ValidationError:
        drops["invalid_schema"] += 1
        return None

    item = {k: v for k, v in parsed.model_dump(exclude_none=True).items() if v != ""}
    refs = set(item["sources"])
    if any(ref not in source_roles for ref in refs):
        drops["invalid_source_ref"] += 1
        return None

    if group == "conflicts" and len(refs) < 2:
        drops["invalid_conflict_sources"] += 1
        return None
    if group == "unconfirmed_booking_details":
        if refs != {"r1"}:
            drops["invalid_booking_detail_source"] += 1
            return None
    else:
        required_role = "DOCTOR" if group == "unanswered_questions" else "PATIENT"
        if not any(source_roles[ref] == required_role for ref in refs):
            drops["invalid_source_role"] += 1
            return None

    item["sources"] = sorted(refs, key=lambda ref: source_order[ref])
    return item


def _covered_by_conflict(group: str, item: Item, conflicts: list[Item]) -> bool:
    if group in ("conflicts", "unanswered_questions"):
        return False
    category = item.get("category", group)
    item_label = _core_label(group, item)
    item_refs = set(item["sources"])
    return any(
        c["category"] == category
        and item_refs.issubset(c["sources"])
        and _has_token_sequence(item_label, c["text"])
        for c in conflicts
    )


def _covered_by_booking(
    category: str,
    item_label: str,
    booking_text: str,
    booking_items: list[Item],
) -> bool:
    norm_label = _norm_key(item_label)
    norm_full = _norm_key(booking_text)
    return any(
        b["category"] == category
        and _norm_key(b["text"].split(",", 1)[0]) in (norm_label, norm_full)
        for b in booking_items
    )


def _dedupe_key(group: str, item: Item) -> tuple | str:
    if group == "conflicts":
        return item["category"], _norm_key(item["text"]), tuple(item["sources"])
    if group == "unconfirmed_booking_details":
        return item["category"], _norm_key(item["text"])
    if group == "unanswered_questions":
        return _norm_key(item["text"]), tuple(item["sources"])
    return _make_item_id(group, item)


def _move_to_booking(
    group: str, item: Item, booking: list[Item], drops: Counter[str]
) -> None:
    label = _core_label(group, item)
    extras = [item[k] for k in _BOOKING_EXTRA_KEYS[group] if item.get(k)]
    text = ", ".join([label, *extras])
    if _covered_by_booking(group, label, text, booking):
        drops["superseded_by_booking_detail"] += 1
        return

    booking.append(
        {
            "category": group,
            "text": text,
            "status": item.get("status", "reported"),
            "data": {k: v for k, v in item.items() if k != "sources"},
            "sources": ["r1"],
        }
    )


def _apply_priorities(payload: Payload, drops: Counter[str]) -> None:
    """Keep explicit conflicts first, then booking details, then clinical items."""
    for group in (
        "conflicts",
        "unconfirmed_booking_details",
        *CLINICAL_GROUPS,
        "unanswered_questions",
    ):
        unique = {}
        for item in payload[group]:
            if _covered_by_conflict(group, item, payload["conflicts"]):
                drops["superseded_by_conflict"] += 1
                continue
            if group in CLINICAL_GROUPS and item["sources"] == ["r1"]:
                _move_to_booking(
                    group, item, payload["unconfirmed_booking_details"], drops
                )
                continue

            key = _dedupe_key(group, item)
            if key in unique:
                drops["duplicate_item"] += 1
            else:
                unique[key] = item
        payload[group] = list(unique.values())


def _promote_contradictions(
    payload: Payload, source_order: dict[str, int], drops: Counter[str]
) -> None:
    conflicts = payload["conflicts"]
    seen = {_dedupe_key("conflicts", item) for item in conflicts}
    for group in _STATUS_GROUPS:
        if len(payload[group]) < 2:
            continue

        by_topic = defaultdict(list)
        for item in payload[group]:
            by_topic[_norm_key(_core_label(group, item))].append(item)

        removed = set()
        for topic, items in by_topic.items():
            statuses = {item["status"] for item in items}
            if "denied" not in statuses or statuses.isdisjoint(
                {"reported", "used", "current"}
            ):
                continue

            removed.add(topic)
            refs = {ref for item in items for ref in item["sources"]}
            if len(refs) < 2:
                drops["conflicting_same_source"] += len(items)
                continue

            conflict = {
                "category": group,
                "text": f"Thông tin trái ngược về: {_core_label(group, items[0])}",
                "sources": sorted(refs, key=lambda ref: source_order[ref]),
            }
            key = _dedupe_key("conflicts", conflict)
            if key not in seen:
                seen.add(key)
                conflicts.append(conflict)

        payload[group] = [
            item
            for item in payload[group]
            if _norm_key(_core_label(group, item)) not in removed
        ]


def validate_payload(
    raw_payload: Any, sources: list[dict[str, Any]]
) -> tuple[Payload, dict[str, int]]:
    """Validate raw model output item-by-item without LLM repair."""
    if not isinstance(raw_payload, dict):
        raise ScribeAIError("invalid_output", "Model output must be a JSON object.")
    if not any(group in raw_payload for group in GROUPS):
        raise ScribeAIError(
            "invalid_schema", "Model output contains no expected groups."
        )

    drops: Counter[str] = Counter()
    source_roles = {s["ref"]: s["role"] for s in sources}
    source_order = {s["ref"]: idx for idx, s in enumerate(sources)}
    payload: Payload = {group: [] for group in GROUPS}
    for group, raw_items in raw_payload.items():
        if group not in payload:
            drops["unknown_group"] += 1
            continue
        if not isinstance(raw_items, list):
            drops["invalid_group_type"] += 1
            continue
        for raw_item in raw_items:
            item = _validate_item(group, raw_item, source_roles, source_order, drops)
            if item is not None:
                payload[group].append(item)

    _apply_priorities(payload, drops)
    _promote_contradictions(payload, source_order, drops)

    if drops and not any(payload.values()):
        raise ScribeAIError(
            "unreliable_output", "No reliable items remained after validation."
        )

    for group, items in payload.items():
        payload[group] = [{"id": _make_item_id(group, item), **item} for item in items]
    return payload, dict(drops)
