"""
Конфигурация бота — все переменные окружения в одном месте.

Переменные читаются при старте один раз из .env (локально) или из
окружения Render/Railway (на сервере). Изменение .env требует рестарта.

Провайдеры нейросетей задаются через AI_PROVIDERS (JSON) или командой
!ai provider add прямо из чата — подробнее в docs/providers.md.
"""
import json
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _get_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Провайдер нейросети
# ---------------------------------------------------------------------------

@dataclass
class ProviderConfig:
    name: str
    kind: str        # openai_compatible | gemini
    base_url: str
    api_key: str
    default_model: str


def _load_providers() -> dict[str, ProviderConfig]:
    """
    Загружает провайдеры из переменной AI_PROVIDERS (JSON).

    Формат AI_PROVIDERS:
      {
        "openrouter": {"kind": "openai_compatible", "base_url": "...", "api_key": "...", "default_model": "..."},
        "gemini":     {"kind": "gemini",             "base_url": "...", "api_key": "...", "default_model": "..."}
      }

    Ключи объекта — имена провайдеров для команды !ai provider <имя>.
    Если AI_PROVIDERS не задан — пробуем устаревший формат AI_BASE_URL/AI_MODEL.
    Провайдеры также можно добавить из чата командой !ai provider add (хранятся в БД).
    """
    raw = os.environ.get("AI_PROVIDERS")
    result: dict[str, ProviderConfig] = {}

    if raw:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"AI_PROVIDERS: некорректный JSON — {e}") from e

        for name, cfg in data.items():
            for field in ("base_url", "default_model"):
                if field not in cfg:
                    raise RuntimeError(f"AI_PROVIDERS: у провайдера {name!r} не задано поле {field!r}")
            result[name] = ProviderConfig(
                name=name,
                kind=cfg.get("kind", "openai_compatible"),
                base_url=cfg["base_url"],
                api_key=cfg.get("api_key", ""),
                default_model=cfg["default_model"],
            )

    # Устаревший формат (обратная совместимость)
    if not result and os.environ.get("AI_BASE_URL") and os.environ.get("AI_MODEL"):
        result["default"] = ProviderConfig(
            name="default",
            kind=os.environ.get("AI_KIND", "openai_compatible"),
            base_url=os.environ["AI_BASE_URL"],
            api_key=os.environ.get("AI_API_KEY", ""),
            default_model=os.environ["AI_MODEL"],
        )

    return result


PROVIDERS = _load_providers()

DEFAULT_PROVIDER = os.environ.get("AI_DEFAULT_PROVIDER") or None
if DEFAULT_PROVIDER and PROVIDERS and DEFAULT_PROVIDER not in PROVIDERS:
    raise RuntimeError(
        f"AI_DEFAULT_PROVIDER={DEFAULT_PROVIDER!r} не найден среди AI_PROVIDERS: {list(PROVIDERS)}"
    )

# ---------------------------------------------------------------------------
# MAX
# ---------------------------------------------------------------------------

MAX_PHONE = os.environ["MAX_PHONE"]
TRIGGER_PREFIX = os.environ.get("TRIGGER_PREFIX", "@a ")
COMMAND_PREFIX = os.environ.get("COMMAND_PREFIX", "!ai")

# ID пользователей MAX с правами администратора бота.
# Если не задан — настройки доступны всем (подходит для личного userbot).
# Подробнее — docs/commands.md, раздел «Права доступа».
ADMIN_IDS: set[int] = {
    int(x) for x in os.environ.get("ADMIN_IDS", "").split(",") if x.strip().isdigit()
}

# ---------------------------------------------------------------------------
# История диалогов
# ---------------------------------------------------------------------------

HISTORY_CONTEXT_TURNS = _get_int("HISTORY_CONTEXT_TURNS", 6)

# ---------------------------------------------------------------------------
# Веб-поиск
# ---------------------------------------------------------------------------

SEARCH_ENGINE_DEFAULT = os.environ.get("SEARCH_ENGINE", "none")   # none | searxng | keenable
SEARXNG_URL = os.environ.get("SEARXNG_URL", "")
KEENABLE_API_KEY = os.environ.get("KEENABLE_API_KEY", "")
SEARCH_MAX_RESULTS = _get_int("SEARCH_MAX_RESULTS", 5)

# ---------------------------------------------------------------------------
# Shell-выполнение команд в контейнере (!ai sh)
# ---------------------------------------------------------------------------

# ВЫКЛЮЧЕНО по умолчанию — фактически удалённый шелл на сервере.
# Подробнее о рисках — docs/shell.md.
SHELL_EXEC_ENABLED = os.environ.get("SHELL_EXEC_ENABLED", "false").strip().lower() in (
    "1", "true", "yes", "on",
)
SHELL_EXEC_TIMEOUT = _get_int("SHELL_EXEC_TIMEOUT", 30)
