"""
Обработчик команд бота (!ai ...).

Модель прав (v3):
  - is_bot_admin()  — глобальный админ бота (из ADMIN_IDS в .env).
                       Может приглашать/отзывать пользователей (invite/revoke)
                       и выполнять !ai sh.
  - is_allowed()    — допущен ли пользователь к боту вообще (whitelist).
                       Если ADMIN_IDS не задан — открытый доступ всем (личный userbot).
                       Если задан — только ADMIN_IDS + приглашённые через !ai invite.

Все настройки (провайдер, модель, промпт, поиск, стриминг) и провайдеры
с ключами — персональные, у каждого пользователя свои, невидимые другим.
Диалоги — именованные, несколько на пару (пользователь, чат).

Подробнее — docs/commands.md.
"""
from datetime import datetime, timezone

from pymax import File

import core.config as cfg
import core.providers as providers
import core.websearch as websearch
from core.config import ProviderConfig
from core.shell import run as shell_run
from core.storage import Storage

# ВАЖНО: в подсказках использовать только [] для аргументов, не <>.
# MAX может пересылать текст через Telegram Bot API с parse_mode=HTML,
# где <имя> интерпретируется как HTML-тег и вызывает ошибку.
HELP_TEXT = (
    "Команды бота:\n"
    f"{cfg.COMMAND_PREFIX} help — эта справка\n"
    f"{cfg.COMMAND_PREFIX} id — узнать свой ID\n"
    f"{cfg.COMMAND_PREFIX} status — ваши текущие настройки и активный диалог\n"
    "\n— Провайдеры и ключи (личные) —\n"
    f"{cfg.COMMAND_PREFIX} providers — список доступных вам провайдеров\n"
    f"{cfg.COMMAND_PREFIX} setkey [openrouter|groq|gemini] [api_key] — быстро добавить свой ключ\n"
    f"{cfg.COMMAND_PREFIX} provider add [имя] [kind] [base_url] [модель] [api_key] — добавить свой провайдер вручную\n"
    f"{cfg.COMMAND_PREFIX} provider remove [имя] — удалить свой провайдер\n"
    f"{cfg.COMMAND_PREFIX} provider [имя] — выбрать провайдер (личный или общий)\n"
    f"{cfg.COMMAND_PREFIX} model [модель] — выбрать модель\n"
    "\n— Диалоги —\n"
    f"{cfg.COMMAND_PREFIX} dialog new [имя] — создать и переключиться на новый диалог\n"
    f"{cfg.COMMAND_PREFIX} dialog list — список ваших диалогов в этом чате\n"
    f"{cfg.COMMAND_PREFIX} dialog switch [имя] — переключиться на диалог\n"
    f"{cfg.COMMAND_PREFIX} dialog rename [новое имя] — переименовать текущий диалог\n"
    f"{cfg.COMMAND_PREFIX} dialog delete [имя] — удалить диалог\n"
    f"{cfg.COMMAND_PREFIX} reset — очистить историю текущего диалога\n"
    f"{cfg.COMMAND_PREFIX} history [n] — последние n обменов в текущем диалоге (по умолчанию 5)\n"
    "\n— Прочие настройки —\n"
    f"{cfg.COMMAND_PREFIX} system [текст] — задать системный промпт\n"
    f"{cfg.COMMAND_PREFIX} system clear — сбросить системный промпт\n"
    f"{cfg.COMMAND_PREFIX} search on|off — вкл/выкл автоматический веб-поиск\n"
    f"{cfg.COMMAND_PREFIX} stream on|off — вкл/выкл стриминг ответа\n"
    f"{cfg.COMMAND_PREFIX} engine searxng|keenable — выбрать поисковый движок\n"
    f"{cfg.COMMAND_PREFIX} find [запрос] — разовый веб-поиск без ИИ\n"
    "\n— Администрирование (ADMIN_IDS) —\n"
    f"{cfg.COMMAND_PREFIX} invite [id] — допустить пользователя к боту\n"
    f"{cfg.COMMAND_PREFIX} revoke [id] — отозвать доступ\n"
    f"{cfg.COMMAND_PREFIX} users — список допущенных пользователей\n"
    f"{cfg.COMMAND_PREFIX} sh [команда] — выполнить команду в контейнере (если включено)\n"
)

ACCESS_DENIED_TEXT = (
    "⛔ Доступ к боту ограничен.\n"
    "Узнайте свой ID: {prefix} id — и передайте его администратору для приглашения."
)


def is_bot_admin(sender_id: int | None) -> bool:
    """Глобальный админ бота — из ADMIN_IDS в .env. Управляет whitelist и !ai sh."""
    if not cfg.ADMIN_IDS:
        return False
    return sender_id in cfg.ADMIN_IDS


async def is_allowed(storage: Storage, sender_id: int | None) -> bool:
    """
    Допущен ли пользователь к боту вообще.
    Если ADMIN_IDS не задан — открытый доступ (личный userbot).
    Если задан — только ADMIN_IDS + приглашённые через !ai invite (whitelist в БД).
    """
    if not cfg.ADMIN_IDS:
        return True
    if sender_id in cfg.ADMIN_IDS:
        return True
    if sender_id is None:
        return False
    return await storage.is_invited(sender_id)


def is_strict_admin(sender_id: int | None, owner_id: int | None) -> bool:
    """
    Чувствительная команда !ai sh.
    Если ADMIN_IDS задан — только список. Если не задан — только владелец аккаунта.
    """
    if cfg.ADMIN_IDS:
        return sender_id in cfg.ADMIN_IDS
    return owner_id is not None and sender_id == owner_id


async def _try_delete(message) -> str:
    """Пытается удалить сообщение (в нём может быть API-ключ)."""
    if message is None:
        return ""
    try:
        await message.delete(for_me=False)
        return " Сообщение с ключом удалено из чата."
    except Exception:
        return " ⚠️ Не удалось удалить сообщение с ключом — удалите вручную."


async def handle(
    storage: Storage,
    chat_id: int,
    sender_id: int | None,
    text: str,
    message=None,
    owner_id: int | None = None,
) -> str | None:
    parts = text.strip().split(maxsplit=1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""

    # ---- Команды без ограничений (доступны даже до приглашения) ----

    if sub in ("help", ""):
        return HELP_TEXT

    if sub in ("id", "whoami"):
        return f"Ваш ID: {sender_id}"

    # ---- Проверка допуска к боту ----

    if not await is_allowed(storage, sender_id):
        return ACCESS_DENIED_TEXT.format(prefix=cfg.COMMAND_PREFIX)

    # ---- Администрирование доступа (только ADMIN_IDS) ----

    if sub in ("invite", "revoke", "users"):
        return await _handle_access(storage, sender_id, sub, rest)

    if sub == "status":
        return await _status(storage, chat_id, sender_id)

    # ---- Выполнение shell-команды (строгая проверка прав) ----

    if sub == "sh":
        if not cfg.SHELL_EXEC_ENABLED:
            return "⛔ Выполнение команд отключено (SHELL_EXEC_ENABLED=false)"
        if not is_strict_admin(sender_id, owner_id):
            return "⛔ Команда доступна только пользователям из ADMIN_IDS"
        if not rest:
            return f"Использование: {cfg.COMMAND_PREFIX} sh [команда]"
        try:
            result = await shell_run(rest, cfg.SHELL_EXEC_TIMEOUT)
        except Exception as e:
            return f"⚠️ Ошибка выполнения: {e}"
        if not result.truncated or message is None:
            return result.display_text
        await message.answer(
            result.display_text,
            attachments=[File(raw=result.full_output.encode("utf-8"), name="output.txt")],
        )
        return None

    # ---- Провайдеры и ключи (личные) ----

    if sub == "provider":
        return await _handle_provider(storage, sender_id, rest, message)

    if sub == "setkey":
        return await _handle_setkey(storage, sender_id, rest, message)

    if sub == "providers":
        all_p = await providers.all_providers(storage, sender_id)
        if not all_p:
            return (
                f"У вас нет доступных провайдеров. Добавьте ключ:\n"
                f"{cfg.COMMAND_PREFIX} setkey openrouter [ваш ключ]\n"
                f"(доступные пресеты: {', '.join(providers.PRESETS)})"
            )
        lines = [f"- {name} ({p.kind}, модель по умолчанию: {p.default_model})" for name, p in all_p.items()]
        return "Доступные вам провайдеры:\n" + "\n".join(lines)

    # ---- Диалоги ----

    if sub == "dialog":
        return await _handle_dialog(storage, chat_id, sender_id, rest)

    if sub == "reset":
        dialog = await storage.get_active_dialog(sender_id, chat_id)
        await storage.clear_history(dialog.id)
        return f"✅ История диалога «{dialog.name}» очищена"

    if sub == "find":
        if not rest:
            return f"Использование: {cfg.COMMAND_PREFIX} find [запрос]"
        return await _find(storage, sender_id, rest)

    if sub == "history":
        n = int(rest) if rest.isdigit() else 5
        dialog = await storage.get_active_dialog(sender_id, chat_id)
        history = await storage.get_recent_history(dialog.id, n)
        if not history:
            return f"Диалог «{dialog.name}» пуст"
        return f"Диалог «{dialog.name}»:\n\n" + "\n\n".join(
            f"[{m['role']}] {m['content']}" for m in history
        )

    # ---- Персональные настройки ----

    if sub == "model":
        if not rest:
            return f"Использование: {cfg.COMMAND_PREFIX} model [название]"
        s = await storage.get_user_settings(sender_id)
        s.model = rest
        await storage.save_user_settings(s)
        return f"✅ Ваша модель: {rest}"

    if sub == "system":
        s = await storage.get_user_settings(sender_id)
        if rest.lower() == "clear":
            s.system_prompt = None
            await storage.save_user_settings(s)
            return "✅ Системный промпт сброшен"
        if not rest:
            return f"Использование: {cfg.COMMAND_PREFIX} system [текст] | clear"
        s.system_prompt = rest
        await storage.save_user_settings(s)
        return "✅ Системный промпт обновлён"

    if sub == "search":
        if rest.lower() not in ("on", "off", "вкл", "выкл"):
            return f"Использование: {cfg.COMMAND_PREFIX} search on|off"
        s = await storage.get_user_settings(sender_id)
        s.search_enabled = rest.lower() in ("on", "вкл")
        await storage.save_user_settings(s)
        return f"✅ Веб-поиск {'включён' if s.search_enabled else 'выключен'}"

    if sub == "stream":
        if rest.lower() not in ("on", "off", "вкл", "выкл"):
            return f"Использование: {cfg.COMMAND_PREFIX} stream on|off"
        s = await storage.get_user_settings(sender_id)
        s.stream_enabled = rest.lower() in ("on", "вкл")
        await storage.save_user_settings(s)
        return f"✅ Стриминг {'включён' if s.stream_enabled else 'выключен'}"

    if sub == "engine":
        if rest not in ("searxng", "keenable"):
            return f"Использование: {cfg.COMMAND_PREFIX} engine searxng|keenable"
        s = await storage.get_user_settings(sender_id)
        s.search_engine = rest
        await storage.save_user_settings(s)
        return f"✅ Поисковый движок: {rest}"

    return f"Неизвестная команда {sub!r}. Наберите «{cfg.COMMAND_PREFIX} help»"


# ------------------------------------------------------------------
# Вспомогательные функции
# ------------------------------------------------------------------

async def _status(storage: Storage, chat_id: int, sender_id: int) -> str:
    s = await storage.get_user_settings(sender_id)
    provider_name = s.provider or await providers.resolve_default(storage, sender_id)
    provider = await providers.get(storage, sender_id, provider_name)
    model = s.model or (provider.default_model if provider else "?")
    engine = s.search_engine or cfg.SEARCH_ENGINE_DEFAULT
    dialog = await storage.get_active_dialog(sender_id, chat_id)
    now = datetime.now()
    now_utc = datetime.now(timezone.utc)
    return (
        f"Диалог: {dialog.name}\n"
        f"Провайдер: {provider_name or '(не выбран)'}\n"
        f"Модель: {model}\n"
        f"Системный промпт: {s.system_prompt or '(по умолчанию)'}\n"
        f"Веб-поиск: {'вкл' if s.search_enabled else 'выкл'} (движок: {engine})\n"
        f"Стриминг: {'вкл' if s.stream_enabled else 'выкл'}\n"
        f"Время сервера: {now.strftime('%d.%m.%Y %H:%M')} / {now_utc.strftime('%H:%M')} UTC"
    )


async def _handle_access(storage: Storage, sender_id: int | None, sub: str, rest: str) -> str:
    if not is_bot_admin(sender_id):
        return "⛔ Управление доступом — только для ADMIN_IDS"

    if sub == "users":
        invited = await storage.list_invited()
        lines = [f"- {uid} (администратор из ADMIN_IDS)" for uid in cfg.ADMIN_IDS]
        lines += [f"- {uid}" for uid in invited if uid not in cfg.ADMIN_IDS]
        return "Допущенные пользователи:\n" + "\n".join(lines) if lines else "Список пуст"

    if not rest.strip().lstrip("-").isdigit():
        return f"Использование: {cfg.COMMAND_PREFIX} {sub} [id]"
    target_id = int(rest.strip())

    if sub == "invite":
        await storage.invite_user(target_id)
        return f"✅ Пользователь {target_id} допущен к боту"

    # revoke
    await storage.revoke_user(target_id)
    return f"✅ Доступ пользователя {target_id} отозван"


async def _handle_provider(storage: Storage, sender_id: int, rest: str, message) -> str:
    action, _, arg = rest.partition(" ")
    action = action.lower()

    if action == "add":
        tokens = arg.split(maxsplit=4)
        if len(tokens) < 4:
            return (
                f"Использование: {cfg.COMMAND_PREFIX} provider add "
                f"[имя] [kind] [base_url] [модель] [api_key]\n"
                f"kind: openai_compatible | gemini"
            )
        name, kind, base_url, model = tokens[:4]
        api_key = tokens[4] if len(tokens) == 5 else ""
        if kind not in ("openai_compatible", "gemini"):
            return "kind должен быть openai_compatible или gemini"
        await storage.add_user_provider(
            sender_id,
            ProviderConfig(name=name, kind=kind, base_url=base_url, api_key=api_key, default_model=model),
        )
        note = await _try_delete(message)
        return f"✅ Ваш провайдер {name!r} добавлен. Переключить: {cfg.COMMAND_PREFIX} provider {name}.{note}"

    if action == "remove":
        if not arg:
            return f"Использование: {cfg.COMMAND_PREFIX} provider remove [имя]"
        await storage.delete_user_provider(sender_id, arg.strip())
        return f"✅ Ваш провайдер {arg.strip()!r} удалён"

    # Переключение провайдера
    name = rest.strip()
    if not name:
        return f"Использование: {cfg.COMMAND_PREFIX} provider [имя]"
    all_p = await providers.all_providers(storage, sender_id)
    if not all_p:
        return f"Вам недоступны провайдеры. Добавьте: {cfg.COMMAND_PREFIX} setkey openrouter [ключ]"
    if name not in all_p:
        return f"Неизвестный провайдер {name!r}. Доступные: {', '.join(all_p)}"
    s = await storage.get_user_settings(sender_id)
    s.provider = name
    s.model = None  # сбрасываем на дефолтную модель нового провайдера
    await storage.save_user_settings(s)
    return f"✅ Ваш провайдер: {name}"


async def _handle_setkey(storage: Storage, sender_id: int, rest: str, message) -> str:
    name, _, api_key = rest.partition(" ")
    name = name.strip().lower()
    api_key = api_key.strip()
    if not name or not api_key:
        return (
            f"Использование: {cfg.COMMAND_PREFIX} setkey [имя] [ключ]\n"
            f"Доступные пресеты: {', '.join(providers.PRESETS)}\n"
            f"Для произвольного провайдера используйте: {cfg.COMMAND_PREFIX} provider add ..."
        )
    preset = providers.PRESETS.get(name)
    if preset is None:
        return (
            f"Неизвестный пресет {name!r}. Доступные: {', '.join(providers.PRESETS)}\n"
            f"Для произвольного провайдера: {cfg.COMMAND_PREFIX} provider add [имя] [kind] [base_url] [модель] [api_key]"
        )
    await storage.add_user_provider(
        sender_id,
        ProviderConfig(
            name=name, kind=preset["kind"], base_url=preset["base_url"],
            api_key=api_key, default_model=preset["default_model"],
        ),
    )
    note = await _try_delete(message)
    return (
        f"✅ Ключ для {name!r} сохранён. Модель по умолчанию: {preset['default_model']}\n"
        f"Переключиться: {cfg.COMMAND_PREFIX} provider {name}.{note}"
    )


async def _handle_dialog(storage: Storage, chat_id: int, sender_id: int, rest: str) -> str:
    action, _, arg = rest.partition(" ")
    action = action.lower()
    arg = arg.strip()

    if action in ("new", "create"):
        if not arg:
            return f"Использование: {cfg.COMMAND_PREFIX} dialog new [имя]"
        dialog = await storage.create_dialog(sender_id, chat_id, arg)
        return f"✅ Диалог «{dialog.name}» создан и активен"

    if action in ("list", "ls", ""):
        dialogs = await storage.list_dialogs(sender_id, chat_id)
        if not dialogs:
            return f"У вас пока нет диалогов в этом чате. Создайте: {cfg.COMMAND_PREFIX} dialog new [имя]"
        lines = [f"- {d.name}{' (активен)' if d.is_active else ''}" for d in dialogs]
        return "Ваши диалоги в этом чате:\n" + "\n".join(lines)

    if action == "switch":
        if not arg:
            return f"Использование: {cfg.COMMAND_PREFIX} dialog switch [имя]"
        ok = await storage.switch_dialog(sender_id, chat_id, arg)
        if not ok:
            return f"⚠️ Диалог {arg!r} не найден. Список: {cfg.COMMAND_PREFIX} dialog list"
        return f"✅ Переключено на диалог «{arg}»"

    if action == "rename":
        if not arg:
            return f"Использование: {cfg.COMMAND_PREFIX} dialog rename [новое имя]"
        dialog = await storage.rename_dialog(sender_id, chat_id, arg)
        return f"✅ Текущий диалог переименован в «{dialog.name}»"

    if action == "delete":
        if not arg:
            return f"Использование: {cfg.COMMAND_PREFIX} dialog delete [имя]"
        ok = await storage.delete_dialog(sender_id, chat_id, arg)
        if not ok:
            return f"⚠️ Диалог {arg!r} не найден"
        return f"✅ Диалог «{arg}» удалён"

    return (
        f"Использование: {cfg.COMMAND_PREFIX} dialog new|list|switch|rename|delete [имя]"
    )


async def _find(storage: Storage, sender_id: int, query: str) -> str:
    s = await storage.get_user_settings(sender_id)
    engine = s.search_engine or cfg.SEARCH_ENGINE_DEFAULT
    if engine == "none":
        return f"Поиск не настроен. Выберите движок: {cfg.COMMAND_PREFIX} engine searxng|keenable"
    try:
        results = await websearch.search(
            engine, query,
            searxng_url=cfg.SEARXNG_URL,
            keenable_api_key=cfg.KEENABLE_API_KEY,
            max_results=cfg.SEARCH_MAX_RESULTS,
        )
    except Exception as e:
        return f"⚠️ Ошибка поиска: {e}"
    return websearch.format_results(results)
