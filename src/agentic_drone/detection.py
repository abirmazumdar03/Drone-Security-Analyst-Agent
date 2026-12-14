from __future__ import annotations

import re

from .models import Frame


_NEGATED = re.compile(r"\b(?:no|not|without|neither|never|absence of)\b", re.I)
_OBJECT_PATTERNS: dict[str, tuple[str, ...]] = {
    "person": (r"\bperson\b", r"\bpeople\b", r"\btechnician\b", r"\bstaff member\b", r"\bcourier\b", r"\bworker\b", r"\bman\b", r"\bwoman\b"),
    "truck": (r"\btruck\b", r"\bvan\b", r"\bpickup\b", r"\bf150\b", r"\bbox delivery vehicle\b"),
    "car": (r"\bsedan\b", r"\bhatchback\b", r"\bcar\b", r"\bvehicle\b"),
    "two-wheeler": (r"\bscooter\b", r"\bmotorcycle\b", r"\btwo-wheeler\b", r"\bbike\b"),
    "animal": (r"\bdog\b", r"\bcat\b", r"\banimal\b"),
    "smoke": (r"\bsmoke\b", r"\bsmoky\b"),
    "fire": (r"\bfire\b", r"\bflames?\b", r"\bburning\b"),
    "gate": (r"\bmain gate\b", r"\bgate\b"),
}


def _term_is_positive(text: str, match: re.Match[str]) -> bool:
    boundary = max(text.rfind(mark, max(0, match.start() - 42), match.start()) for mark in ",.;")
    prefix = text[max(boundary + 1, match.start() - 42):match.start()]
    negation = list(_NEGATED.finditer(prefix))
    if not negation:
        return True
    tail = prefix[negation[-1].end():]
    return len(tail.split()) > 3


def extract_objects(description: str) -> tuple[str, ...]:
    """Extract searchable object labels from a description, respecting nearby negation."""
    text = description.lower()
    found: list[str] = []
    for label, patterns in _OBJECT_PATTERNS.items():
        if any((match := re.search(pattern, text)) and _term_is_positive(text, match) for pattern in patterns):
            found.append(label)
    return tuple(found)


def event_facts(frame: Frame) -> dict[str, bool]:
    text = frame.description.lower()
    objects = set(frame.objects or extract_objects(frame.description))
    smoke = "smoke" in objects and not re.search(r"\b(?:no|not|without) smoke\b", text) and "fire extinguisher" not in text
    flames = "fire" in objects and not re.search(r"\b(?:no|not|without) (?:visible )?(?:fire|flames?)\b", text)
    # A generator test exhaust plume is expected and is explicitly excluded.
    if "generator" in text and re.search(r"\b(?:exhaust haze|light haze|test run)\b", text) and not flames:
        smoke = False
    person_present = "person" in objects and not any(token in text for token in ("no person", "no people", "no one"))
    vehicle_present = any(obj in objects for obj in ("truck", "car", "two-wheeler")) and not re.search(r"\bno (?:vehicles?|cars?|trucks?|people or vehicles)\b", text)
    gate_open = bool(re.search(r"\bgate (?:is )?(?:standing )?(?:wide )?open\b|\bopen gate\b|\bgate left open\b", text)) and not bool(re.search(r"\b(?:not open|no open gate|gate closed|gate shut)\b", text))
    person_present = person_present or bool(re.search(r"\b(?:intruder|someone)\b", text))
    fence_crossing = person_present and frame.zone == "back_fence" and bool(re.search(r"\b(?:climb(?:ing)?|cross(?:ing)?|scale[ds]?|jump(?:ing)?)\b.{0,45}\bfence\b|\bfence\b.{0,45}\b(?:climb(?:ing)?|cross(?:ing)?|scale[ds]?|jump(?:ing)?)\b", text))
    storage_presence = person_present and frame.zone == "restricted_storage"
    return {
        "smoke_or_fire": smoke or flames,
        "person": person_present,
        "vehicle": vehicle_present,
        "gate_open": gate_open,
        "fence_crossing": fence_crossing,
        "storage_presence": storage_presence,
        "unmarked_vehicle": vehicle_present and bool(re.search(r"\b(?:unmarked|unidentified|unknown vehicle|no markings)\b", text)),
        "generator_haze": "generator" in text and bool(re.search(r"\b(?:exhaust haze|light haze)\b", text)),
    }


def person_signature(description: str) -> str:
    """A conservative, description-based key; no face recognition is assumed."""
    text = description.lower()
    text = re.sub(r"^(?:thermal view:?|thermal view of|rgb view:?|camera view:?)\s*", "", text)
    text = re.sub(r"\b(?:standing|waiting|looking|just|outside|inside|the premises|at the premises)\b", " ", text)
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    return " ".join(text.split())

