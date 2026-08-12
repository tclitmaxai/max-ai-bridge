"""
Обработчик входящих сообщений MAX.

Маршрутизирует входящее сообщение:
  - сообщения с COMMAND_PREFIX  → bot/commands.py
  - сообщения с TRIGGER_PREFIX  → core/ai.py (запрос к нейросети)
  - остальные                   → игнорируются
"""
import asyncio
import logging
import random

import httpx
from pymax import Client, Message
from pymax.exceptions import ApiError

import core.config as cfg
import core.providers as providers
import core.websearch as websearch
from bot import commands
from core.ai import ask, ask_stream
from core.storage import Storage
from datetime import datetime, timezone

logger = logging.getLogger("max-ai-bridge.handler")

# Ограничение длины одного сообщения MAX
MAX_MSG_LEN = 3800
# Интервал обновления стримингового сообщения (секунды)
STREAM_FLUSH_MIN = 2.0
STREAM_FLUSH_MAX = 3.0


class MessageHandler:
    def __init__(self, client: Client, storage: Storage):
        self.client = client
        self.storage = storage

    async def handle(self, message: Message, client: Client) -> None:
        try:
            await self._dispatch(message, client)
        except ApiError as e:
            logger.error("ApiError (chat=%s): %s", message.chat_id, e)
        except Exception:
            logger.exception("Необработанное исключение (chat=%s)", message.chat_id)

    async def _dispatch(self, message: Message, client: Client) -> None:
        text = (message.text or "").strip()
        if not text:
            return

        if text.startswith(cfg.COMMAND_PREFIX):
            await self._handle_command(message, client, text)
        elif text.startswith(cfg.TRIGGER_PREFIX):
            if not await commands.is_allowed(self.storage, message.sender):
                await message.answer(commands.ACCESS_DENIED_TEXT.format(prefix=cfg.COMMAND_PREFIX))
                return
            await self._handle_ai(message, text)

    # ------------------------------------------------------------------
    # Команды (!ai ...)
    # ------------------------------------------------------------------

    async def _handle_command(self, message: Message, client: Client, text: str) -> None:
        cmd_text = text[len(cfg.COMMAND_PREFIX):].strip()
        owner_id = client.me.contact.id if client.me else None
        logger.info(
            "CMD chat=%r sender=%r owner=%r cmd=%r",
            message.chat_id, message.sender, owner_id, cmd_text,
        )
        try:
            reply = await commands.handle(
                self.storage, message.chat_id, message.sender, cmd_text,
                message=message, owner_id=owner_id,
            )
        except Exception:
            logger.exception("Ошибка команды %r в чате %s", cmd_text, message.chat_id)
            await message.answer("⚠️ Внутренняя ошибка при обработке команды.")
            return
        if reply:
            await self._send(message, reply)

    # ------------------------------------------------------------------
    # Запрос к нейросети (@a ...)
    # ------------------------------------------------------------------

    async def _handle_ai(self, message: Message, text: str) -> None:
        prompt = text[len(cfg.TRIGGER_PREFIX):].strip()
        if not prompt:
            return

        sender_id = message.sender
        settings = await self.storage.get_user_settings(sender_id)
        provider_name = settings.provider or await providers.resolve_default(self.storage, sender_id)

        if provider_name is None:
            await message.answer(
                "⚠️ У вас не настроен провайдер нейросети. Добавьте свой ключ:\n"
                f"{cfg.COMMAND_PREFIX} setkey openrouter [ваш ключ]"
            )
            return

        provider = await providers.get(self.storage, sender_id, provider_name)
        if provider is None:
            await message.answer(
                f"⚠️ Провайдер {provider_name!r} не найден. "
                f"Проверьте: {cfg.COMMAND_PREFIX} providers"
            )
            return

        model = settings.model or provider.default_model
        system_prompt = self._build_system_prompt(settings.system_prompt)
        dialog = await self.storage.get_active_dialog(sender_id, message.chat_id)
        history = await self.storage.get_recent_history(dialog.id, cfg.HISTORY_CONTEXT_TURNS)
        extra_context = await self._web_search(prompt, settings)

        try:
            if settings.stream_enabled:
                answer = await self._send_streaming(message, ask_stream(
                    provider, model, system_prompt, history, prompt, extra_context
                ))
            else:
                answer = await ask(provider, model, system_prompt, history, prompt, extra_context)
                await self._send(message, answer)
        except httpx.HTTPStatusError as e:
            logger.error("Провайдер %s: HTTP %s — %s", provider.name, e.response.status_code, e.response.text[:500])
            await message.answer(f"⚠️ Нейросеть вернула ошибку {e.response.status_code}")
            return
        except Exception:
            logger.exception("Ошибка при запросе к провайдеру %s (%s)", provider.name, model)
            await message.answer("⚠️ Не удалось получить ответ от нейросети.")
            return

        if answer:
            await self.storage.add_message(dialog.id, "user", prompt)
            await self.storage.add_message(dialog.id, "assistant", answer)

    # ------------------------------------------------------------------
    # Вспомогательные методы
    # ------------------------------------------------------------------

    @staticmethod
    def _build_system_prompt(custom: str | None) -> str:
        now = datetime.now()
        now_utc = datetime.now(timezone.utc)
        time_line = (
            f"Текущая дата и время: {now.strftime('%d.%m.%Y %H:%M')} (локальное), "
            f"{now_utc.strftime('%d.%m.%Y %H:%M')} UTC."
        )
        base = custom or "Ты полезный ассистент. Отвечай на том языке, на котором задан вопрос."
        return f"{time_line}\n\n{base}"

    async def _web_search(self, prompt: str, settings) -> str | None:
        engine = settings.search_engine or cfg.SEARCH_ENGINE_DEFAULT
        if not settings.search_enabled or engine == "none":
            return None
        try:
            results = await websearch.search(
                engine, prompt,
                searxng_url=cfg.SEARXNG_URL,
                keenable_api_key=cfg.KEENABLE_API_KEY,
                max_results=cfg.SEARCH_MAX_RESULTS,
            )
            return websearch.format_results(results)
        except Exception:
            logger.warning("Веб-поиск (%s) не удался — отвечаем без него", engine, exc_info=True)
            return None

    @staticmethod
    def _escape_html(text: str) -> str:
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    @staticmethod
    def _split(text: str) -> list[str]:
        if len(text) <= MAX_MSG_LEN:
            return [text]
        parts = []
        while text:
            if len(text) <= MAX_MSG_LEN:
                parts.append(text)
                break
            cut = text.rfind("\n", 0, MAX_MSG_LEN) or text.rfind(" ", 0, MAX_MSG_LEN) or MAX_MSG_LEN
            parts.append(text[:cut].rstrip())
            text = text[cut:].lstrip()
        return parts

    async def _send(self, message: Message, text: str) -> None:
        for i, part in enumerate(self._split(text)):
            try:
                await message.answer(self._escape_html(part))
            except ApiError as e:
                logger.error("ApiError при отправке части %d: %s", i + 1, e)
                raise

    async def _send_streaming(self, message: Message, answer_chunks) -> str:
        full_text = ""
        window = ""
        current_msg = None
        last_flush = asyncio.get_event_loop().time()
        flush_interval = random.uniform(STREAM_FLUSH_MIN, STREAM_FLUSH_MAX)

        async def flush(final: bool = False) -> None:
            nonlocal current_msg, last_flush, flush_interval
            if not window.strip():
                return
            escaped = self._escape_html(window)
            try:
                if current_msg is None:
                    current_msg = await message.answer(escaped)
                else:
                    await current_msg.edit(escaped)
            except ApiError as e:
                logger.error("ApiError при стриминге: %s", e)
                return
            last_flush = asyncio.get_event_loop().time()
            if not final:
                flush_interval = random.uniform(STREAM_FLUSH_MIN, STREAM_FLUSH_MAX)

        async for chunk in answer_chunks:
            full_text += chunk
            window += chunk
            now = asyncio.get_event_loop().time()

            if len(window) >= MAX_MSG_LEN - 200:
                cut = (window.rfind("\n\n", 0, MAX_MSG_LEN)
                       or window.rfind("\n", 0, MAX_MSG_LEN)
                       or window.rfind(" ", 0, MAX_MSG_LEN)
                       or MAX_MSG_LEN)
                rest = window[cut:].lstrip()
                window = window[:cut].rstrip()
                await flush(final=True)
                current_msg = None
                window = rest
                last_flush = asyncio.get_event_loop().time()
                flush_interval = random.uniform(STREAM_FLUSH_MIN, STREAM_FLUSH_MAX)
                continue

            if now - last_flush >= flush_interval:
                await flush()

        if window.strip():
            await flush(final=True)

        return full_text
