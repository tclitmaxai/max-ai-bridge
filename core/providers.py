"""
Реестр провайдеров нейросетей — персональный, на пользователя.

Источники (по убыванию приоритета при совпадении имени):
  1. user_providers в БД — личные провайдеры пользователя (свои ключи,
     добавляются через !ai setkey или !ai provider add).
  2. core/config.py → PROVIDERS — общие провайдеры из .env (AI_PROVIDERS).
     Удобны, если админ хочет дать всем общий доступ без личных ключей.

Каждый пользователь видит только свои личные провайдеры + общие из .env.
Настройки другого пользователя (provider/model) не видны и не используются.
"""
import core.config as cfg
from core.config import ProviderConfig
from core.storage import Storage

# Известные пресеты для быстрого добавления ключа командой !ai setkey.
# Пользователю не нужно помнить kind/base_url — только имя пресета и ключ.
PRESETS: dict[str, dict] = {
    "openrouter": {
        "kind": "openai_compatible",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "meta-llama/llama-3.3-70b-instruct:free",
    },
    "groq": {
        "kind": "openai_compatible",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
    },
    "gemini": {
        "kind": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "default_model": "gemini-2.0-flash",
    },
}


async def all_providers(storage: Storage, user_id: int) -> dict[str, ProviderConfig]:
    """Провайдеры, доступные пользователю: общие из .env + личные из БД (личные приоритетнее)."""
    user_p = await storage.get_user_providers(user_id)
    return {**cfg.PROVIDERS, **user_p}


async def get(storage: Storage, user_id: int, name: str | None) -> ProviderConfig | None:
    """Провайдер по имени, доступный данному пользователю, или None если не найден."""
    if not name:
        return None
    return (await all_providers(storage, user_id)).get(name)


async def resolve_default(storage: Storage, user_id: int) -> str | None:
    """
    Имя провайдера по умолчанию для пользователя (если явно не выбран):
      1. AI_DEFAULT_PROVIDER из .env (если такой провайдер ему доступен)
      2. Единственный доступный провайдер (если он ровно один)
      3. None — нужно выбрать явно командой !ai provider [имя] или добавить ключ !ai setkey
    """
    providers = await all_providers(storage, user_id)
    if cfg.DEFAULT_PROVIDER and cfg.DEFAULT_PROVIDER in providers:
        return cfg.DEFAULT_PROVIDER
    if len(providers) == 1:
        return next(iter(providers))
    return None
