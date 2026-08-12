"""
max-ai-bridge — точка входа.

Порядок старта:
  1. Восстанавливаем сессию MAX из MAX_SESSION (env)
  2. Запускаем HTTP health-сервер (нужен Render для Web Service)
  3. Запускаем keepalive-петлю (опционально, если задан KEEPALIVE_URL)
  4. Запускаем PyMax-клиент и слушаем сообщения

Обработка сообщений — bot/handler.py
Команды (!ai ...)    — bot/commands.py
"""
import asyncio
import logging
import signal
import sys

from pymax import Client

import core.config as cfg
from bot.handler import MessageHandler
from core.session import restore as restore_session
from core.storage import Storage
from render_utils import start_health_server, start_keepalive_loop

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("max-ai-bridge")

# Восстанавливаем сессию MAX из переменной окружения ДО инициализации клиента.
# Если MAX_SESSION не задана — pymax запросит SMS-код как обычно.
if restore_session():
    logger.info("Сессия MAX восстановлена из переменной окружения MAX_SESSION")
else:
    logger.warning("MAX_SESSION не задана — потребуется авторизация через SMS")

client = Client(phone=cfg.MAX_PHONE, work_dir="cache", session_name="main.db")
storage = Storage()
handler = MessageHandler(client, storage)


@client.on_start()
async def on_start(client: Client) -> None:
    await storage.init_db()
    logger.info("Хранилище: таблицы проверены/созданы")
    logger.info("Триггер: %r  |  Команды: %r", cfg.TRIGGER_PREFIX, cfg.COMMAND_PREFIX)
    logger.info("Аккаунт ID: %s", client.me.contact.id if client.me else "unknown")


@client.on_message()
async def on_message(message, client: Client) -> None:
    await handler.handle(message, client)


async def main() -> None:
    health_server = None
    keepalive_stop = None
    stop_requested = asyncio.Event()

    def _request_stop(*_args) -> None:
        stop_requested.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda *_: _request_stop())
        except ValueError:
            pass

    try:
        health_server = start_health_server()
        keepalive_stop = start_keepalive_loop()
        await client.start()
    except KeyboardInterrupt:
        logger.info("Завершение по KeyboardInterrupt")
    finally:
        if keepalive_stop is not None:
            keepalive_stop.set()
        if health_server is not None:
            health_server.shutdown()
            health_server.server_close()
        await storage.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (SystemExit, KeyboardInterrupt):
        sys.exit(0)
