"""
Запросы к нейросетям.

Поддерживаемые типы провайдеров (ProviderConfig.kind):
  openai_compatible — OpenAI API и совместимые (OpenRouter, Groq, и др.)
  gemini            — Google Gemini нативный API (AI Studio)

Публичные функции:
  ask()        — одиночный запрос, возвращает полный текст ответа
  ask_stream() — стриминговый запрос, async-генератор чанков текста
"""
import json
import logging

import httpx

from core.config import ProviderConfig

TIMEOUT = 60
logger = logging.getLogger("max-ai-bridge.ai")


# ---------------------------------------------------------------------------
# Публичный API
# ---------------------------------------------------------------------------

async def ask(
    provider: ProviderConfig,
    model: str,
    system_prompt: str | None,
    history: list[dict],
    prompt: str,
    extra_context: str | None = None,
) -> str:
    if provider.kind == "openai_compatible":
        return await _ask_openai(provider, model, system_prompt, history, prompt, extra_context)
    if provider.kind == "gemini":
        return await _ask_gemini(provider, model, system_prompt, history, prompt, extra_context)
    raise ValueError(f"Неизвестный тип провайдера: {provider.kind!r}")


async def ask_stream(
    provider: ProviderConfig,
    model: str,
    system_prompt: str | None,
    history: list[dict],
    prompt: str,
    extra_context: str | None = None,
):
    """Async-генератор чанков текста по мере поступления от провайдера."""
    if provider.kind == "openai_compatible":
        async for chunk in _stream_openai(provider, model, system_prompt, history, prompt, extra_context):
            yield chunk
    elif provider.kind == "gemini":
        async for chunk in _stream_gemini(provider, model, system_prompt, history, prompt, extra_context):
            yield chunk
    else:
        raise ValueError(f"Неизвестный тип провайдера: {provider.kind!r}")


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def _user_content(prompt: str, extra_context: str | None) -> str:
    """Формирует текст пользовательского сообщения с опциональным контекстом веб-поиска."""
    if not extra_context:
        return prompt
    return (
        f"{prompt}\n\n"
        f"--- Результаты веб-поиска (используй как контекст, не выдумывай источники) ---\n"
        f"{extra_context}"
    )


# ---------------------------------------------------------------------------
# OpenAI-совместимый API
# ---------------------------------------------------------------------------

async def _ask_openai(
    provider: ProviderConfig, model: str, system_prompt: str | None,
    history: list[dict], prompt: str, extra_context: str | None,
) -> str:
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.extend(history)
    messages.append({"role": "user", "content": _user_content(prompt, extra_context)})

    async with httpx.AsyncClient(timeout=TIMEOUT) as http:
        resp = await http.post(
            f"{provider.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {provider.api_key}"},
            json={"model": model, "messages": messages},
        )
        resp.raise_for_status()
        data = resp.json()

    if "error" in data:
        err = data["error"]
        logger.error("Провайдер %s (%s): ошибка в 200-ответе: %s", provider.name, model, err)
        msg = err.get("message") if isinstance(err, dict) else str(err)
        raise RuntimeError(f"Ошибка провайдера: {msg}")

    choices = data.get("choices")
    if not choices:
        logger.error("Провайдер %s (%s): пустой choices. Ответ: %s", provider.name, model, data)
        raise RuntimeError("Провайдер вернул пустой ответ, подробности в логах")

    content = choices[0].get("message", {}).get("content")
    if not content:
        finish = choices[0].get("finish_reason")
        logger.error("Провайдер %s (%s): пустой content, finish_reason=%r", provider.name, model, finish)
        raise RuntimeError(f"Модель вернула пустой ответ (finish_reason={finish!r})")

    return content


async def _stream_openai(
    provider: ProviderConfig, model: str, system_prompt: str | None,
    history: list[dict], prompt: str, extra_context: str | None,
):
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.extend(history)
    messages.append({"role": "user", "content": _user_content(prompt, extra_context)})

    async with httpx.AsyncClient(timeout=TIMEOUT) as http:
        async with http.stream(
            "POST",
            f"{provider.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {provider.api_key}"},
            json={"model": model, "messages": messages, "stream": True},
        ) as resp:
            if resp.status_code != 200:
                await resp.aread()
                raise httpx.HTTPStatusError(
                    f"HTTP {resp.status_code}", request=resp.request, response=resp
                )
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:]
                if data.strip() == "[DONE]":
                    break
                try:
                    obj = json.loads(data)
                except Exception:
                    continue
                if "error" in obj:
                    err = obj["error"]
                    raise RuntimeError(f"Ошибка провайдера: {err.get('message') if isinstance(err, dict) else err}")
                text = obj.get("choices", [{}])[0].get("delta", {}).get("content") or ""
                if text:
                    yield text


# ---------------------------------------------------------------------------
# Google Gemini API
# ---------------------------------------------------------------------------

def _gemini_role(role: str) -> str:
    return "model" if role == "assistant" else "user"


async def _ask_gemini(
    provider: ProviderConfig, model: str, system_prompt: str | None,
    history: list[dict], prompt: str, extra_context: str | None,
) -> str:
    contents = [
        {"role": _gemini_role(m["role"]), "parts": [{"text": m["content"]}]}
        for m in history
    ]
    contents.append({"role": "user", "parts": [{"text": _user_content(prompt, extra_context)}]})

    body: dict = {"contents": contents}
    if system_prompt:
        body["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    url = f"{provider.base_url}/models/{model}:generateContent?key={provider.api_key}"
    async with httpx.AsyncClient(timeout=TIMEOUT) as http:
        resp = await http.post(url, json=body)
        resp.raise_for_status()
        data = resp.json()

    candidates = data.get("candidates")
    if not candidates:
        logger.error("Gemini (%s): нет candidates. Ответ: %s", model, data)
        raise RuntimeError("Gemini вернул пустой ответ, подробности в логах")

    return candidates[0]["content"]["parts"][0]["text"]


async def _stream_gemini(
    provider: ProviderConfig, model: str, system_prompt: str | None,
    history: list[dict], prompt: str, extra_context: str | None,
):
    contents = [
        {"role": _gemini_role(m["role"]), "parts": [{"text": m["content"]}]}
        for m in history
    ]
    contents.append({"role": "user", "parts": [{"text": _user_content(prompt, extra_context)}]})

    body: dict = {"contents": contents}
    if system_prompt:
        body["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    url = f"{provider.base_url}/models/{model}:streamGenerateContent?alt=sse&key={provider.api_key}"
    async with httpx.AsyncClient(timeout=TIMEOUT) as http:
        async with http.stream("POST", url, json=body) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                try:
                    obj = json.loads(line[6:])
                    yield obj["candidates"][0]["content"]["parts"][0]["text"]
                except (KeyError, IndexError, Exception):
                    continue
