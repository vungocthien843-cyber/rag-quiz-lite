"""Lớp gọi LLM duy nhất của bản lite: SDK `openai` gọi thẳng OpenAI.

Bản đầy đủ dùng LiteLLM (nhiều nhà cung cấp), nhưng LiteLLM cùng các phụ thuộc nặng ~250 MB, vượt giới hạn
gói hàm Python của Vercel. Bản lite chỉ còn chatbot gọi OpenAI nên dùng SDK gốc. Tên model trong config.yaml
giữ định dạng LiteLLM ("openai/<model>"); tiền tố "openai/" được bỏ khi gọi.
"""
import json
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal

from app.config import get_config, get_settings
from app.singleton import thread_safe_cache

log = logging.getLogger(__name__)

Role = Literal["chat_rewriter", "chat_answer"]       # bản lite chỉ còn chatbot gọi LLM


@dataclass
class LLMResult:
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int


JSON_MODE = {"type": "json_object"}
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def parse_json(text: str) -> dict:
    """Đọc JSON từ output LLM, bỏ ```json ... ``` nếu model lỡ bọc."""
    return json.loads(_FENCE.sub("", text.strip()))


@thread_safe_cache
def _client():
    from openai import AsyncOpenAI          # import lười: chỉ instance có người chat mới nạp

    cfg = get_config().llm
    return AsyncOpenAI(api_key=get_settings().openai_api_key or None, timeout=cfg.timeout,
                       max_retries=cfg.max_retries)


def _model_for(role: Role) -> str:
    model = getattr(get_config().models, role)
    if not model:
        raise ValueError(f"Chưa cấu hình model cho vai trò '{role}' trong config.yaml")
    if "/" in model:
        provider, model = model.split("/", 1)
        if provider != "openai":
            raise ValueError(f"Bản lite chỉ hỗ trợ OpenAI, model '{provider}/{model}' không dùng được")
    return model


def _reasoning_kwargs() -> dict:
    """Model có reasoning (dòng gpt-6) chỉ nhận temperature khác 1 khi reasoning_effort = 'none'."""
    effort = get_config().llm.reasoning_effort
    return {"reasoning_effort": effort} if effort else {}


async def acomplete(
    role: Role,
    messages: list[dict],
    *,
    temperature: float,
    response_format: dict | None = None,
) -> LLMResult:
    model = _model_for(role)
    extra = {"response_format": response_format} if response_format else {}
    resp = await _client().chat.completions.create(
        model=model, messages=messages, temperature=temperature, **extra, **_reasoning_kwargs())
    usage = resp.usage
    result = LLMResult(text=resp.choices[0].message.content or "", model=model,
                       prompt_tokens=usage.prompt_tokens if usage else 0,
                       completion_tokens=usage.completion_tokens if usage else 0)
    log.info("llm model=%s in=%d out=%d", model, result.prompt_tokens, result.completion_tokens)
    return result


async def astream(role: Role, messages: list[dict], *, temperature: float) -> AsyncIterator[str]:
    """Stream từng đoạn text (dùng cho chatbot)."""
    stream = await _client().chat.completions.create(
        model=_model_for(role), messages=messages, temperature=temperature, stream=True, **_reasoning_kwargs())
    async for chunk in stream:
        if chunk.choices and (delta := chunk.choices[0].delta.content):
            yield delta
