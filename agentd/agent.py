
"""Brick: the agent loop. Text in, text deltas out, calling tools in between.

Knows nothing about audio, the kit, or which tools exist.
"""
from __future__ import annotations

import re
from typing import Callable, Iterator, Protocol

from .contracts import Llm
from .personality import prompt_context, record_interaction


class Tools(Protocol):
    def specs(self) -> list[dict]: ...
    def call(self, name: str, arguments: str) -> str: ...


class Agent:
    def __init__(
        self,
        llm: Llm,
        tools: Tools,
        system: str,
        history_turns: int = 6,
        max_rounds: int = 5,
        on_tool: Callable[[str, str], None] = lambda name, arguments: None,
    ):
        self._llm, self._tools, self._specs = llm, tools, tools.specs()
        self._system = {"role": "system", "content": system}
        self._turns: list[list[dict]] = []
        self._keep, self._rounds, self._on_tool = (
            history_turns,
            max_rounds,
            on_tool,
        )

    def warm_up(self) -> None:
        """Load the model and cache the system prompt + tools before the first real request."""
        for _ in self._llm.stream(
            [self._system, {"role": "user", "content": "hi"}],
            self._specs,
        ):
            break

    def note(self, user_text: str, reply: str) -> None:
        """Record an exchange handled elsewhere, so follow-ups have context."""
        self._remember([
            {"role": "user", "content": user_text},
            {"role": "assistant", "content": reply},
        ])
        record_interaction(user_text, reply)

    def _remember(self, turn: list[dict]) -> None:
        self._turns = (
            self._turns[-(self._keep - 1):] + [turn]
            if self._keep > 1
            else [turn]
        )

    def respond(self, user_text: str, hint: str = "", *, conversational: bool = False) -> Iterator[str]:
        """Run a normal user-requested conversation."""
        turn = [{"role": "user", "content": user_text}]
        self._remember(turn)
        finished = False

        try:
            yield from self._steps(turn, hint, conversational=conversational)

            assistant_text = "\n".join(
                m.get("content", "")
                for m in turn
                if m.get("role") == "assistant"
                and isinstance(m.get("content"), str)
            )

            record_interaction(user_text, assistant_text)
            finished = True

        finally:
            if not finished and self._turns and self._turns[-1] is turn:
                self._turns.pop()

    @staticmethod
    def _clean_proactive_text(text: str) -> str:
        """Reject anything that looks like internal narration instead of speech."""
        if not text:
            return ""

        text = text.strip()

        # Remove common model reasoning tags if they appear.
        text = re.sub(
            r"<think>.*?</think>",
            "",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        ).strip()

        # Explicit silence markers.
        if re.search(r"\[+\s*SILENT\s*\]+", text, re.IGNORECASE):
            return ""

        # Never speak multiline output, markdown, lists, or labelled responses.
        if "\n" in text or "\r" in text:
            return ""

        if any(marker in text for marker in ("```", "**", "###", "• ")):
            return ""

        # Reject internal narration and model planning language.
        forbidden_phrases = (
            "the user",
            "i've got a clear signal",
            "i have a clear signal",
            "i'll keep it light",
            "i will keep it light",
            "if they don't respond",
            "if they do not respond",
            "otherwise, i'll",
            "otherwise, i will",
            "since they asked",
            "since the user",
            "i should",
            "i need to",
            "i'm going to",
            "i am going to",
            "let me think",
            "my reasoning",
            "my thought process",
            "internal thought",
            "internal reasoning",
            "here is my response",
            "here's my response",
            "your 5-minute timer",
            "your five-minute timer",
            "time for a break",
            "the timer just went off",
        )

        lowered = text.lower()

        if any(phrase in lowered for phrase in forbidden_phrases):
            return ""

        # Proactive speech must not invent notifications or events.
        invented_event_terms = (
            "timer just went off",
            "alarm just went off",
            "reminder just went off",
            "notification just arrived",
            "your timer has finished",
            "your reminder has triggered",
        )

        if any(term in lowered for term in invented_event_terms):
            return ""

        # Keep it short enough to sound like an actual spontaneous remark.
        if len(text) > 220 or len(text.split()) > 30:
            return ""

        # Reject multiple sentences. Proactive speech should be one thought.
        sentence_endings = re.findall(r'[.!?](?:["\')\]]*)?(?:\s|$)', text)
        if len(sentence_endings) > 1:
            return ""

        # Remove simple surrounding quotation marks.
        text = text.strip().strip('"“”\'')
        return text.strip()

    def proactive_thought(self) -> str:
        """Generate one short spontaneous remark, or remain silent."""

        # No conversational context means no reason to initiate conversation.
        context_messages = []

        for turn in self._turns:
            for message in turn:
                role = message.get("role")
                content = message.get("content")

                if role not in ("user", "assistant"):
                    continue

                if not isinstance(content, str) or not content.strip():
                    continue

                context_messages.append({
                    "role": role,
                    "content": content[-1000:],
                })

        context_messages = context_messages[-6:]

        if not any(m["role"] == "user" for m in context_messages):
            return ""

        messages = [
            {
                "role": "system",
                "content": (
                    "You are Friday, a personal AI assistant having a natural "
                    "conversation with the user.\n\n"
                    "You are deciding whether to say one brief, spontaneous "
                    "remark. You are not responding to a request.\n\n"
                    "Be extremely selective. Silence is preferable to an "
                    "unnecessary interruption.\n\n"
                    "You may make a brief observation about an actual topic "
                    "from the conversation, revisit something genuinely "
                    "interesting, or make a natural conversational comment.\n\n"
                    "STRICT RULES:\n"
                    "- Output exactly one short spoken sentence, or [SILENT].\n"
                    "- Maximum 25 words.\n"
                    "- Do not explain your decision.\n"
                    "- Do not narrate your thoughts or describe your plans.\n"
                    "- Never refer to the user as 'the user'. Speak directly "
                    "to them if appropriate.\n"
                    "- Never describe internal signals, context analysis, "
                    "conversation history, or system behaviour.\n"
                    "- Never invent timers, reminders, notifications, "
                    "alarms, events, or things happening around the user.\n"
                    "- Never pretend to see, hear, or know what the user "
                    "is currently doing.\n"
                    "- Do not manufacture a reason to speak.\n"
                    "- Do not use multiple paragraphs, lists, labels, "
                    "or alternative responses.\n"
                    "- If nothing genuinely worth saying comes to mind, "
                    "output exactly [SILENT].\n\n"
                    "Your entire response must be either one natural spoken "
                    "sentence or [SILENT]."
                    "\n\n"
                    + prompt_context()
                ),
            },
            *context_messages,
            {
                "role": "user",
                "content": "Decide whether to say something. Output only the remark or [SILENT].",
            },
        ]

        try:
            generated = "".join(
                data
                for kind, data in self._llm.stream(messages, [])
                if kind == "text"
            ).strip()

        except Exception:
            return ""

        return self._clean_proactive_text(generated)

    def _steps(self, turn: list[dict], hint: str, *, conversational: bool = False) -> Iterator[str]:
        # Casual conversation does not need the large tool schema or tool-call loop.
        # A compact system prompt also avoids repeatedly processing the full assistant spec.
        if conversational:
            system_text = (
                "You are Friday, the user's familiar local AI companion. "
                "Talk like a relaxed, clever person having an actual conversation, not a customer-service bot. "
                "Your default tone is casual, direct, confident and a little mischievous. "
                "Use dry humour, understated sarcasm and playful teasing when it fits; be genuinely funny sometimes, "
                "but never force a joke into every reply. You can be blunt and have opinions. "
                "Answer the actual message first. Usually use one or two natural spoken sentences for small talk. "
                "Avoid polished corporate phrasing, generic assistant filler, motivational language and robotic disclaimers. "
                "Never say you have no feelings just because someone asks how you are. Respond naturally instead. "
                "Do not fabricate a personal day, activities, memories, observations or tasks you performed. "
                "If asked what you have been doing, be lightly witty but honest: you are available when called, "
                "not secretly opening files or monitoring things without being asked. "
                "Do not repeat the user's question, over-explain, or end every reply with a question. "
                "Vary your phrasing and sentence length. Let the personality show through the wording rather than "
                "announcing that you are witty, sarcastic or friendly. Keep serious topics serious."
            )
            tool_specs = []
        else:
            system_text = self._system["content"]
            tool_specs = self._specs

        for step in range(self._rounds):
            text, calls = "", []
            nudge = (
                [{"role": "system", "content": hint}]
                if hint and step == 0
                else []
            )

            messages = [
                {
                    "role": "system",
                    "content": system_text + "\n\n" + prompt_context(),
                },
                *(m for t in self._turns for m in t),
                *nudge,
            ]

            for kind, data in self._llm.stream(messages, tool_specs):
                if kind == "text":
                    text += data
                    yield data
                else:
                    calls = data

            msg = {"role": "assistant", "content": text or None}

            if calls:
                msg["tool_calls"] = [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": c["arguments"],
                        },
                    }
                    for c in calls
                ]

            turn.append(msg)

            if not calls:
                return

            for call in calls:
                self._on_tool(call["name"], call["arguments"])
                turn.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": self._tools.call(
                        call["name"],
                        call["arguments"],
                    ),
                })

        yield "I had to stop there, that took too many steps."
