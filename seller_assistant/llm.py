"""Thin wrapper around the Anthropic Messages API for structured (JSON schema) calls."""
from __future__ import annotations

import json
from typing import Any, Optional

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ModelRefused(Exception):
    pass


class ModelOutputError(Exception):
    pass


def text_of(message: Any) -> str:
    return "".join(b.text for b in message.content if getattr(b, "type", None) == "text").strip()


async def create(client: Any, *, model: str, system: str, messages: list[dict], max_tokens: int,
                 effort: str, schema: Optional[dict] = None, fallback: bool = False) -> Any:
    output_config: dict = {"effort": effort}
    if schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    kwargs = dict(model=model, max_tokens=max_tokens, system=system, messages=messages,
                  output_config=output_config)
    if fallback:
        msg = await client.beta.messages.create(betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
    else:
        msg = await client.messages.create(**kwargs)
    if msg.stop_reason == "refusal":
        raise ModelRefused()
    return msg


async def create_json(client: Any, **kwargs) -> tuple[dict, str]:
    """Returns (parsed JSON, raw text). Raises ModelOutputError when it isn't a JSON object."""
    msg = await create(client, **kwargs)
    raw = text_of(msg)
    if msg.stop_reason == "max_tokens":
        raise ModelOutputError("The response was cut off.")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ModelOutputError("The response was not valid JSON.") from exc
    if not isinstance(data, dict):
        raise ModelOutputError("The response was not a JSON object.")
    return data, raw
