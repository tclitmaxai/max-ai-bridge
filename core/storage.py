"""
Хранилище данных бота: пользователи, персональные настройки, провайдеры,
именованные диалоги и их история.

Бэкенд выбирается автоматически по наличию переменных окружения:
  TURSO_URL + TURSO_AUTH_TOKEN → Turso (libSQL, данные переживают рестарт)
  иначе                        → локальный SQLite (cache/history.db)

SQLite подходит только для локальной разработки — при рестарте контейнера
данные теряются. Для продакшна используйте Turso (см. docs/deploy.md).

Модель данных (v3, персональная):
  users           — реестр пользователей, допущенных к боту (whitelist)
  user_settings   — персональные настройки (провайдер, модель, промпт, поиск, стриминг)
  user_providers  — личные провайдеры нейросетей (свои ключи, видны только владельцу)
  dialogs         — именованные диалоги: несколько на (user_id, chat_id), один активный
  history         — история сообщений, привязана к dialog_id (не к chat_id)
"""
import asyncio
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from core.config import ProviderConfig

logger = logging.getLogger("max-ai-bridge.storage")

# ---------------------------------------------------------------------------
# Выбор бэкенда
# ---------------------------------------------------------------------------

_TURSO_URL = os.environ.get("TURSO_URL")
_TURSO_TOKEN = os.environ.get("TURSO_AUTH_TOKEN")
_USE_TURSO = bool(_TURSO_URL and _TURSO_TOKEN)

if _USE_TURSO:
    import libsql_client
    logger.info("Хранилище: Turso (%s)", _TURSO_URL)
else:
    logger.warning(
        "⚠️  TURSO_URL / TURSO_AUTH_TOKEN не заданы — используется локальный SQLite.\n"
        "   История и настройки будут потеряны при рестарте контейнера.\n"
        "   Для постоянного хранения настройте Turso: https://turso.tech"
    )

_LOCAL_DB_PATH = Path("cache/history.db")

DEFAULT_DIALOG_NAME = "основной"

# ---------------------------------------------------------------------------
# Схема БД
# ---------------------------------------------------------------------------

_DDL = [
    # Реестр допущенных к боту пользователей (whitelist, см. bot/commands.py: invite/revoke)
    """
    CREATE TABLE IF NOT EXISTS users (
        user_id    INTEGER PRIMARY KEY,
        created_at TEXT NOT NULL
    )
    """,
    # Персональные настройки — один ряд на пользователя, не на чат
    """
    CREATE TABLE IF NOT EXISTS user_settings (
        user_id        INTEGER PRIMARY KEY,
        provider       TEXT,
        model          TEXT,
        system_prompt  TEXT,
        search_enabled INTEGER NOT NULL DEFAULT 0,
        search_engine  TEXT,
        stream_enabled INTEGER NOT NULL DEFAULT 0
    )
    """,
    # Личные провайдеры (свои ключи) — видны и используются только владельцем
    """
    CREATE TABLE IF NOT EXISTS user_providers (
        user_id       INTEGER NOT NULL,
        name          TEXT NOT NULL,
        kind          TEXT NOT NULL,
        base_url      TEXT NOT NULL,
        api_key       TEXT NOT NULL,
        default_model TEXT NOT NULL,
        PRIMARY KEY (user_id, name)
    )
    """,
    # Именованные диалоги: несколько на пару (user_id, chat_id), один активный
    """
    CREATE TABLE IF NOT EXISTS dialogs (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id    INTEGER NOT NULL,
        chat_id    INTEGER NOT NULL,
        name       TEXT NOT NULL,
        created_at TEXT NOT NULL,
        is_active  INTEGER NOT NULL DEFAULT 0,
        UNIQUE(user_id, chat_id, name)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_dialogs_owner ON dialogs(user_id, chat_id)",
    # История — привязана к диалогу, а не напрямую к чату
    """
    CREATE TABLE IF NOT EXISTS history (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        dialog_id  INTEGER NOT NULL,
        role       TEXT NOT NULL,
        content    TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_history_dialog ON history(dialog_id, id)",
]

# ---------------------------------------------------------------------------
# Модели данных
# ---------------------------------------------------------------------------

@dataclass
class UserSettings:
    user_id: int
    provider: str | None = None
    model: str | None = None
    system_prompt: str | None = None
    search_enabled: bool = False
    search_engine: str | None = None
    stream_enabled: bool = False


@dataclass
class Dialog:
    id: int
    user_id: int
    chat_id: int
    name: str
    is_active: bool

# ---------------------------------------------------------------------------
# Бэкенд: Turso
# ---------------------------------------------------------------------------

class _TursoBackend:
    def __init__(self):
        self._client = libsql_client.create_client(url=_TURSO_URL, auth_token=_TURSO_TOKEN)

    async def init(self) -> None:
        for ddl in _DDL:
            await self._client.execute(ddl)

    async def close(self) -> None:
        await self._client.close()

    async def execute(self, sql: str, params: list = None):
        return await self._client.execute(sql, params or [])


# ---------------------------------------------------------------------------
# Бэкенд: локальный SQLite
# ---------------------------------------------------------------------------

class _SQLiteResult:
    def __init__(self, rows):
        self.rows = [tuple(r) for r in rows]


class _SQLiteBackend:
    def __init__(self):
        _LOCAL_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(_LOCAL_DB_PATH), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    async def init(self) -> None:
        await asyncio.get_event_loop().run_in_executor(None, self._sync_init)

    def _sync_init(self):
        cur = self._conn.cursor()
        for ddl in _DDL:
            cur.execute(ddl)
        self._conn.commit()

    async def close(self) -> None:
        self._conn.close()

    async def execute(self, sql: str, params: list = None):
        return await asyncio.get_event_loop().run_in_executor(
            None, self._sync_execute, sql, params or []
        )

    def _sync_execute(self, sql: str, params: list):
        cur = self._conn.cursor()
        cur.execute(sql, params)
        self._conn.commit()
        return _SQLiteResult(cur.fetchall())


# ---------------------------------------------------------------------------
# Публичный фасад Storage
# ---------------------------------------------------------------------------

class Storage:
    """Единый интерфейс хранилища — не зависит от выбранного бэкенда."""

    def __init__(self):
        self._db = _TursoBackend() if _USE_TURSO else _SQLiteBackend()

    async def init_db(self) -> None:
        await self._db.init()

    async def close(self) -> None:
        await self._db.close()

    # ---- Whitelist пользователей (invite/revoke) ----

    async def invite_user(self, user_id: int) -> None:
        await self._db.execute(
            "INSERT INTO users (user_id, created_at) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO NOTHING",
            [user_id, datetime.now(timezone.utc).isoformat()],
        )

    async def revoke_user(self, user_id: int) -> None:
        await self._db.execute("DELETE FROM users WHERE user_id = ?", [user_id])

    async def is_invited(self, user_id: int) -> bool:
        rs = await self._db.execute("SELECT 1 FROM users WHERE user_id = ?", [user_id])
        return bool(rs.rows)

    async def list_invited(self) -> list[int]:
        rs = await self._db.execute("SELECT user_id FROM users ORDER BY created_at")
        return [r[0] for r in rs.rows]

    # ---- Персональные настройки ----

    async def get_user_settings(self, user_id: int) -> UserSettings:
        rs = await self._db.execute(
            "SELECT * FROM user_settings WHERE user_id = ?", [user_id]
        )
        if not rs.rows:
            return UserSettings(user_id=user_id)
        r = rs.rows[0]
        return UserSettings(
            user_id=r[0], provider=r[1], model=r[2], system_prompt=r[3],
            search_enabled=bool(r[4]), search_engine=r[5], stream_enabled=bool(r[6]),
        )

    async def save_user_settings(self, settings: UserSettings) -> None:
        await self._db.execute(
            """
            INSERT INTO user_settings
                (user_id, provider, model, system_prompt, search_enabled, search_engine, stream_enabled)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                provider=excluded.provider, model=excluded.model,
                system_prompt=excluded.system_prompt, search_enabled=excluded.search_enabled,
                search_engine=excluded.search_engine, stream_enabled=excluded.stream_enabled
            """,
            [
                settings.user_id, settings.provider, settings.model, settings.system_prompt,
                int(settings.search_enabled), settings.search_engine, int(settings.stream_enabled),
            ],
        )

    # ---- Личные провайдеры ----

    async def add_user_provider(self, user_id: int, provider: ProviderConfig) -> None:
        await self._db.execute(
            """
            INSERT INTO user_providers (user_id, name, kind, base_url, api_key, default_model)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, name) DO UPDATE SET
                kind=excluded.kind, base_url=excluded.base_url,
                api_key=excluded.api_key, default_model=excluded.default_model
            """,
            [user_id, provider.name, provider.kind, provider.base_url, provider.api_key, provider.default_model],
        )

    async def get_user_providers(self, user_id: int) -> dict[str, ProviderConfig]:
        rs = await self._db.execute(
            "SELECT name, kind, base_url, api_key, default_model FROM user_providers WHERE user_id = ?",
            [user_id],
        )
        return {
            r[0]: ProviderConfig(name=r[0], kind=r[1], base_url=r[2], api_key=r[3], default_model=r[4])
            for r in rs.rows
        }

    async def delete_user_provider(self, user_id: int, name: str) -> None:
        await self._db.execute(
            "DELETE FROM user_providers WHERE user_id = ? AND name = ?", [user_id, name]
        )

    # ---- Диалоги ----

    async def list_dialogs(self, user_id: int, chat_id: int) -> list[Dialog]:
        rs = await self._db.execute(
            "SELECT id, user_id, chat_id, name, is_active FROM dialogs "
            "WHERE user_id = ? AND chat_id = ? ORDER BY id",
            [user_id, chat_id],
        )
        return [Dialog(id=r[0], user_id=r[1], chat_id=r[2], name=r[3], is_active=bool(r[4])) for r in rs.rows]

    async def get_dialog_by_name(self, user_id: int, chat_id: int, name: str) -> Dialog | None:
        rs = await self._db.execute(
            "SELECT id, user_id, chat_id, name, is_active FROM dialogs "
            "WHERE user_id = ? AND chat_id = ? AND name = ?",
            [user_id, chat_id, name],
        )
        if not rs.rows:
            return None
        r = rs.rows[0]
        return Dialog(id=r[0], user_id=r[1], chat_id=r[2], name=r[3], is_active=bool(r[4]))

    async def get_active_dialog(self, user_id: int, chat_id: int) -> Dialog:
        """Возвращает активный диалог пользователя в чате, создавая диалог по умолчанию при первом обращении."""
        rs = await self._db.execute(
            "SELECT id, user_id, chat_id, name, is_active FROM dialogs "
            "WHERE user_id = ? AND chat_id = ? AND is_active = 1",
            [user_id, chat_id],
        )
        if rs.rows:
            r = rs.rows[0]
            return Dialog(id=r[0], user_id=r[1], chat_id=r[2], name=r[3], is_active=bool(r[4]))
        return await self.create_dialog(user_id, chat_id, DEFAULT_DIALOG_NAME)

    async def create_dialog(self, user_id: int, chat_id: int, name: str) -> Dialog:
        """Создаёт диалог и делает его активным. Если имя уже занято — переключается на него."""
        existing = await self.get_dialog_by_name(user_id, chat_id, name)
        if existing is not None:
            await self.switch_dialog(user_id, chat_id, name)
            existing.is_active = True
            return existing
        await self._db.execute(
            "UPDATE dialogs SET is_active = 0 WHERE user_id = ? AND chat_id = ?",
            [user_id, chat_id],
        )
        await self._db.execute(
            "INSERT INTO dialogs (user_id, chat_id, name, created_at, is_active) "
            "VALUES (?, ?, ?, ?, 1)",
            [user_id, chat_id, name, datetime.now(timezone.utc).isoformat()],
        )
        # Читаем обратно, а не полагаемся на last-insert-id — он по-разному
        # возвращается бэкендами (Turso не отдаёт rowid в результате INSERT).
        created = await self.get_dialog_by_name(user_id, chat_id, name)
        return created

    async def switch_dialog(self, user_id: int, chat_id: int, name: str) -> bool:
        target = await self.get_dialog_by_name(user_id, chat_id, name)
        if target is None:
            return False
        await self._db.execute(
            "UPDATE dialogs SET is_active = 0 WHERE user_id = ? AND chat_id = ?",
            [user_id, chat_id],
        )
        await self._db.execute(
            "UPDATE dialogs SET is_active = 1 WHERE id = ?", [target.id]
        )
        return True

    async def rename_dialog(self, user_id: int, chat_id: int, new_name: str) -> Dialog:
        active = await self.get_active_dialog(user_id, chat_id)
        await self._db.execute(
            "UPDATE dialogs SET name = ? WHERE id = ?", [new_name, active.id]
        )
        active.name = new_name
        return active

    async def delete_dialog(self, user_id: int, chat_id: int, name: str) -> bool:
        target = await self.get_dialog_by_name(user_id, chat_id, name)
        if target is None:
            return False
        await self._db.execute("DELETE FROM history WHERE dialog_id = ?", [target.id])
        await self._db.execute("DELETE FROM dialogs WHERE id = ?", [target.id])
        if target.is_active:
            remaining = await self.list_dialogs(user_id, chat_id)
            if remaining:
                await self.switch_dialog(user_id, chat_id, remaining[0].name)
            # если диалогов не осталось — новый диалог по умолчанию создастся при следующем обращении
        return True

    # ---- История диалога ----

    async def add_message(self, dialog_id: int, role: str, content: str) -> None:
        await self._db.execute(
            "INSERT INTO history (dialog_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            [dialog_id, role, content, datetime.now(timezone.utc).isoformat()],
        )

    async def get_recent_history(self, dialog_id: int, turns: int) -> list[dict]:
        limit = max(turns, 0) * 2
        if limit == 0:
            return []
        rs = await self._db.execute(
            "SELECT role, content FROM history WHERE dialog_id = ? ORDER BY id DESC LIMIT ?",
            [dialog_id, limit],
        )
        return [{"role": r[0], "content": r[1]} for r in reversed(rs.rows)]

    async def clear_history(self, dialog_id: int) -> None:
        await self._db.execute("DELETE FROM history WHERE dialog_id = ?", [dialog_id])
