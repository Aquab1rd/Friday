"""Friday's persistent personality state engine."""
from __future__ import annotations

import json
import time
from pathlib import Path
from threading import RLock

_STATE_DIR = Path(__file__).resolve().parent.parent / "data" / "personality"
_LOCK = RLock()

_DEFAULT = {
    "emotion": "calm",
    "emotion_intensity": 0.25,
    "energy": 80.0,
    "affinity": 100.0,
    "interactions": 0,
    "last_interaction": 0.0,
    "updated_at": 0.0,
}

def _path(persona: str = "friday") -> Path:
    safe = "".join(c for c in persona.lower() if c.isalnum() or c in "-_")
    return _STATE_DIR / f"{safe or 'friday'}.json"

def load_state(persona: str = "friday") -> dict:
    with _LOCK:
        path = _path(persona)
        state = dict(_DEFAULT)
        if path.exists():
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(saved, dict):
                    state.update({k: v for k, v in saved.items() if k in _DEFAULT})
            except (OSError, ValueError, TypeError):
                pass

        now = time.time()
        last = float(state.get("last_interaction") or 0)
        if last:
            # Energy recovers gradually while Friday is inactive.
            elapsed_hours = max(0.0, now - last) / 3600.0
            state["energy"] = min(100.0, float(state["energy"]) + elapsed_hours * 5.0)

        return state

def save_state(state: dict, persona: str = "friday") -> None:
    with _LOCK:
        path = _path(persona)
        path.parent.mkdir(parents=True, exist_ok=True)
        state = dict(state)
        state["updated_at"] = time.time()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(path)

def record_interaction(user_text: str, assistant_text: str = "",
                       persona: str = "friday") -> dict:
    """Update lightweight state from conversational signals."""
    state = load_state(persona)
    text = (user_text or "").lower()

    positive = ("thanks", "thank you", "great", "awesome", "love it",
                "that's helpful", "well done", "good job")
    negative = ("annoying", "useless", "wrong", "stupid", "frustrating",
                "you failed", "that's not what")
    excited = ("amazing", "excited", "fantastic", "brilliant", "let's go")
    tired = ("exhausted", "tired", "sleepy", "overwhelmed")

    affinity_delta = 0.0
    if any(term in text for term in positive):
        affinity_delta = 2.0
    elif any(term in text for term in negative):
        affinity_delta = -2.0

    if any(term in text for term in excited):
        emotion, intensity, energy_delta = "excited", 0.65, 3.0
    elif any(term in text for term in tired):
        emotion, intensity, energy_delta = "concerned", 0.55, -2.0
    elif any(term in text for term in negative):
        emotion, intensity, energy_delta = "frustrated", 0.45, -1.0
    elif any(term in text for term in positive):
        emotion, intensity, energy_delta = "pleased", 0.5, 2.0
    else:
        emotion, intensity, energy_delta = "calm", 0.25, -0.5

    state["emotion"] = emotion
    state["emotion_intensity"] = intensity
    state["energy"] = max(0.0, min(100.0, float(state["energy"]) + energy_delta))
    state["affinity"] = max(0.0, min(1200.0, float(state["affinity"]) + affinity_delta))
    state["interactions"] = int(state["interactions"]) + 1
    state["last_interaction"] = time.time()
    save_state(state, persona)
    return state

def prompt_context(persona: str = "friday") -> str:
    state = load_state(persona)
    energy = float(state["energy"])
    energy_style = (
        "low-key and concise" if energy < 20 else
        "measured and relaxed" if energy < 45 else
        "naturally conversational" if energy < 75 else
        "lively and engaged"
    )
    return (
        "[FRIDAY'S CURRENT INTERNAL STATE]\n"
        f"Current mood: {state['emotion']} "
        f"(intensity {state['emotion_intensity']:.2f}/1.00).\n"
        f"Conversational energy: {energy:.0f}/100; style: {energy_style}.\n"
        f"Affinity: {float(state['affinity']):.0f}/1200.\n"
        "Let this subtly influence your tone. Do not announce these values, "
        "describe yourself as running an emotion simulation, or force the mood "
        "into the conversation. Stay natural and let the conversation lead.\n"
        "[END INTERNAL STATE]"
    )
