"""Pure text helpers: thinking extraction and chat-title cleanup."""

from __future__ import annotations

import re

THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
CODE_TAG_RE = re.compile(r"</?code>", re.IGNORECASE)


def strip_think_tags(text: str) -> str:
    return THINK_TAG_RE.sub("", text or "").strip()


def _code_action(memory_step) -> str:
    """Return the Python action recorded by a CodeAgent, if it has one.

    ``code_action`` is populated by smolagents after it has parsed the model
    response and before the step callback runs.  Reading it rather than only
    the raw model output matters: current smolagents versions wrap actions in
    ``<code>`` tags, and a model may format its response differently.
    """
    action = getattr(memory_step, "code_action", None)
    if action is None and isinstance(memory_step, dict):
        action = memory_step.get("code_action")
    return str(action).strip() if action else ""


def _without_code_action(model_output: str, code_action: str) -> str:
    """Keep the model's prose while leaving one canonical copy of its code."""
    text = model_output
    if code_action:
        text = text.replace(code_action, "", 1)
    text = re.sub(r"<end_code>", "", text, flags=re.IGNORECASE)
    text = CODE_TAG_RE.sub("", text)
    # Removing a code action can leave an otherwise empty Markdown fence.
    return re.sub(r"```(?:python|py)?\s*```", "", text, flags=re.IGNORECASE).strip()


def extract_thinking(memory_step) -> str:
    """Return the model's reasoning, executed Python, and step result.

    The returned Markdown is shared by the GUI and CLI, so both show exactly
    the Python action that the CodeAgent executed, including failed actions.
    """
    parts = []

    msg = getattr(memory_step, "model_output_message", None)
    reasoning = getattr(msg, "reasoning_content", None) if msg else None
    if reasoning:
        parts.append(str(reasoning).strip())

    code_action = _code_action(memory_step)

    model_output = getattr(memory_step, "model_output", None)
    if isinstance(model_output, list):
        model_output = " ".join(str(x) for x in model_output)
    if model_output:
        text = str(model_output)
        text = re.sub(r"</?think>", "", text, flags=re.IGNORECASE)
        text = _without_code_action(text, code_action)
        if text:
            parts.append(text)

    if code_action:
        parts.append(f"**Executed code**\n\n```python\n{code_action}\n```")

    observation = getattr(memory_step, "observations", None)
    if observation:
        parts.append(f"```text\n{str(observation).strip()[:4000]}\n```")

    error = getattr(memory_step, "error", None)
    if error:
        parts.append(f"```text\n{str(error).strip()[:2000]}\n```")

    return "\n\n".join(parts)


def join_thinking(chunks) -> str | None:
    return "\n\n".join(c for c in chunks if c).strip() or None


def clean_title(text: str) -> str:
    """Fallback title: the user's request, shortened."""
    text = re.sub(r"\s+", " ", text).strip()
    return (text[:34] + "…") if len(text) > 35 else (text or "New chat")


def clean_chat_name(raw: str, fallback: str) -> str:
    """Turn the agent's answer into a short sidebar title (max 5 words)."""
    text = strip_think_tags(raw or "")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    first = lines[0] if lines else ""
    first = first.strip().strip("\"'`*#.:;!?").strip()
    title = " ".join(first.split()[:5])
    return title or clean_title(fallback)
