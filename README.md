# max-ai-bridge

AI-бот для мессенджера MAX. Слушает сообщения с префиксом `@a`, отправляет их нейросети и отвечает в том же чате.

## Быстрый старт (локально)

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # заполните MAX_PHONE и AI_PROVIDERS
python main.py
```

При первом запуске PyMax запросит SMS-код. После ввода сессия сохранится в `cache/main.db`.

## Использование

```
@a расскажи анекдот про питона      ← запрос к нейросети (в вашем активном диалоге)
!ai help                             ← список команд бота
!ai setkey openrouter sk-or-...      ← подключить свой ключ (личный, не виден другим)
!ai dialog new работа                ← новый именованный диалог
```

Настройки (провайдер, модель, промпт и т.д.) и диалоги — персональные для
каждого пользователя. Подробнее — `docs/commands.md`.

## Структура проекта

```
main.py              — точка входа, запуск клиента
render_utils.py      — HTTP health-сервер и keepalive для Render
bot/
  handler.py         — маршрутизация входящих сообщений
  commands.py        — обработка команд !ai
core/
  config.py          — все переменные окружения
  storage.py         — БД: пользователи, персональные настройки, провайдеры, диалоги
  ai.py              — запросы к нейросетям (OpenAI-совместимые и Gemini)
  providers.py       — реестр провайдеров (.env + БД)
  websearch.py       — веб-поиск (SearXNG / Keenable)
  session.py         — сессия MAX через переменную окружения
  shell.py           — выполнение команд в контейнере (!ai sh)
docs/
  deploy.md          — деплой на Render + настройка Turso
  commands.md        — все команды и права доступа
  providers.md       — настройка провайдеров нейросетей
  websearch.md       — настройка веб-поиска
  shell.md           — команда !ai sh, риски и настройка
```

## Документация

- **[Деплой на Render](docs/deploy.md)** — пошаговая инструкция
- **[Команды бота](docs/commands.md)** — полный справочник команд и прав
- **[Провайдеры ИИ](docs/providers.md)** — OpenRouter, Groq, Gemini и другие
- **[Веб-поиск](docs/websearch.md)** — SearXNG и Keenable
- **[Shell-команды](docs/shell.md)** — `!ai sh`, риски и безопасность
