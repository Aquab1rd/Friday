"""User-defined voice tasks: natural-language definitions become validated JSON actions."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from .tools import clipboard


class CustomTasks:
    """Persist and execute user-authored tasks using a small, explicit action allowlist."""

    def __init__(self, data_dir: Path, llm, toolbox):
        self._path = Path(data_dir) / "custom_tasks.json"
        self._llm = llm
        self._toolbox = toolbox
        self._lock = threading.RLock()
        self._path.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _normalise(text: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()

    def _load(self) -> list[dict]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except (OSError, ValueError, TypeError):
            return []

    def _save(self, tasks: list[dict]) -> None:
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(tasks, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self._path)

    def learn_selected(self) -> str:
        selected = clipboard.copy_selection()
        if selected in ("nothing is selected", "error: clipboard busy"):
            return selected
        prompt = (
            "Convert the user's task instructions into JSON. Return JSON only, no markdown. "
            "Schema: {\"tasks\":[{\"name\":string,\"triggers\":[string],\"actions\":[action,...]}]}. "
            "Allowed actions only: {\"type\":\"open_app\",\"name\":string}, "
            "{\"type\":\"close_app\",\"name\":string}, and "
            "{\"type\":\"close_all_apps\",\"exclude\":[string,...]}, "
            "{\"type\":\"spotify_play_playlist\",\"query\":string}, "
            "{\"type\":\"spotify_pause\"}, {\"type\":\"spotify_resume\"}, "
            "{\"type\":\"spotify_next\"}, {\"type\":\"spotify_previous\"}, "
            "{\"type\":\"spotify_set_volume\",\"volume_percent\":integer}. "
            "Use spotify_play_playlist when an instruction says to play a named Spotify playlist; "
            "put only the playlist name or supplied Spotify link in query. Use the other Spotify "
            "actions for pause, resume, skip, previous, or volume instructions. "
            "Use close_all_apps for instructions to close every currently open application. "
            "Preserve exclusions exactly; when PowerShell is excluded, include powershell and pwsh, "
            "and also windowsterminal/conhost so the terminal hosting the assistant is not closed. "
            "Each task must have at least one short, speakable trigger phrase and at least one action. "
            "Do not invent extra actions, URLs, commands, scripts, or file operations. "
            "Split distinct 'when I say' rules into separate tasks."
        )
        try:
            generated = "".join(
                part for kind, part in self._llm.stream(
                    [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": selected},
                    ],
                    [],
                ) if kind == "text"
            ).strip()
            generated = re.sub(r"^```(?:json)?\s*|\s*```$", "", generated, flags=re.I)
            parsed = json.loads(generated)
            incoming = parsed.get("tasks") if isinstance(parsed, dict) else None
            if not isinstance(incoming, list) or not incoming:
                return "I couldn't find any complete tasks in that selection."
            validated = [self._validate_task(item) for item in incoming]
            with self._lock:
                existing = self._load()
                for task in validated:
                    existing = [t for t in existing if self._normalise(t.get("name", "")) != self._normalise(task["name"])]
                    existing.append(task)
                self._save(existing)
            names = ", ".join(task["name"] for task in validated)
            return f"Saved {len(validated)} custom task(s): {names}."
        except (ValueError, TypeError, KeyError) as exc:
            return f"I couldn't safely understand those task instructions: {exc}. Nothing was saved."
        except Exception as exc:
            return f"Task creation failed: {type(exc).__name__}: {exc}. Nothing was saved."

    @staticmethod
    def _validate_task(item: dict) -> dict:
        if not isinstance(item, dict):
            raise ValueError("a task was not an object")
        name = str(item.get("name", "")).strip()[:80]
        triggers = item.get("triggers")
        actions = item.get("actions")
        if not name or not isinstance(triggers, list) or not isinstance(actions, list):
            raise ValueError("a task is missing its name, triggers, or actions")
        clean_triggers = []
        for trigger in triggers:
            phrase = str(trigger).strip()[:100]
            if phrase and phrase not in clean_triggers:
                clean_triggers.append(phrase)
        if not clean_triggers or not actions or len(actions) > 20:
            raise ValueError(f"task '{name}' needs triggers and 1-20 actions")
        clean_actions = []
        for action in actions:
            if not isinstance(action, dict):
                raise ValueError(f"task '{name}' contains an invalid action")
            kind = action.get("type")
            if kind in ("open_app", "close_app"):
                app = str(action.get("name", "")).strip()[:120]
                if not app:
                    raise ValueError(f"task '{name}' has an app action without a name")
                clean_actions.append({"type": kind, "name": app})
            elif kind == "close_all_apps":
                exclude = action.get("exclude", [])
                if not isinstance(exclude, list):
                    raise ValueError("close_all_apps exclusions must be a list")
                clean_exclude = [str(x).strip()[:80] for x in exclude if str(x).strip()]
                if not clean_exclude:
                    clean_exclude = ["powershell", "pwsh"]
                normalized_exclusions = {CustomTasks._normalise(x) for x in clean_exclude}
                if normalized_exclusions.intersection({"powershell", "pwsh"}):
                    for terminal in ("windowsterminal", "conhost"):
                        if terminal not in normalized_exclusions:
                            clean_exclude.append(terminal)
                clean_actions.append({"type": kind, "exclude": clean_exclude})
            elif kind == "spotify_play_playlist":
                query = str(action.get("query", "")).strip()[:240]
                if not query:
                    raise ValueError(f"task '{name}' has a Spotify playlist action without a playlist name or link")
                clean_actions.append({"type": kind, "query": query})
            elif kind in ("spotify_pause", "spotify_resume", "spotify_next", "spotify_previous"):
                clean_actions.append({"type": kind})
            elif kind == "spotify_set_volume":
                try:
                    volume = int(action.get("volume_percent"))
                except (TypeError, ValueError):
                    raise ValueError("Spotify volume must be an integer from 0 to 100")
                if not 0 <= volume <= 100:
                    raise ValueError("Spotify volume must be from 0 to 100")
                clean_actions.append({"type": kind, "volume_percent": volume})
            else:
                raise ValueError(f"unsupported action type: {kind!r}")
        return {"name": name, "triggers": clean_triggers, "actions": clean_actions}

    def list_tasks(self) -> str:
        with self._lock:
            tasks = self._load()
        if not tasks:
            return "You haven't taught me any custom tasks yet."
        return "Your saved tasks: " + "; ".join(
            f"{t['name']} (say: {', '.join(t['triggers'])})" for t in tasks
        )

    def forget_task(self, name: str) -> str:
        wanted = self._normalise(name)
        with self._lock:
            tasks = self._load()
            kept = [t for t in tasks if self._normalise(t.get("name", "")) != wanted]
            if len(kept) == len(tasks):
                return f"I couldn't find a saved task named {name}."
            self._save(kept)
        return f"Forgot the custom task {name}."

    def rename_task(self, old_name: str, new_name: str) -> str:
        old_key, new_name = self._normalise(old_name), new_name.strip()[:80]
        if not new_name:
            return "I need a new name to rename that task."
        with self._lock:
            tasks = self._load()
            target = next((t for t in tasks if self._normalise(t.get("name", "")) == old_key), None)
            if target is None:
                return f"I couldn't find a saved task named {old_name}."
            if any(self._normalise(t.get("name", "")) == self._normalise(new_name) for t in tasks):
                return f"A task named {new_name} already exists."
            target["name"] = new_name
            self._save(tasks)
        return f"Renamed the task to {new_name}. Its trigger phrases and actions are unchanged."

    def run_if_matched(self, utterance: str) -> str | None:
        said = self._normalise(utterance)
        with self._lock:
            tasks = self._load()
        for task in tasks:
            for trigger in task.get("triggers", []):
                key = self._normalise(trigger)
                if key and (said == key or said == "run " + key or said == "please " + key):
                    results = []
                    for action in task["actions"]:
                        if action["type"] == "open_app":
                            result = self._toolbox.call("open_app", json.dumps({"name": action["name"]}))
                        elif action["type"] == "close_app":
                            result = self._toolbox.call("close_app", json.dumps({"name": action["name"]}))
                        elif action["type"] == "close_all_apps":
                            result = self._toolbox.call(
                                "close_all_apps", json.dumps({"exclude": ",".join(action["exclude"])})
                            )
                        elif action["type"] == "spotify_play_playlist":
                            result = self._toolbox.call(
                                "spotify_play_playlist", json.dumps({"query": action["query"]})
                            )
                        elif action["type"] == "spotify_set_volume":
                            result = self._toolbox.call(
                                "spotify_set_volume", json.dumps({"volume_percent": action["volume_percent"]})
                            )
                        else:
                            result = self._toolbox.call(action["type"], "{}")
                        results.append(result)
                        if result.startswith(("error", "cancelled")):
                            break
                    completed = sum(not r.startswith(("error", "cancelled")) for r in results)
                    return f"Running {task['name']}: {completed} of {len(task['actions'])} action(s) completed. " + " ".join(results)
        return None
