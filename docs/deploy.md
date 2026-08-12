# Деплой на Render

## 1. Подготовка сессии MAX (один раз, локально)

Авторизуйтесь локально — PyMax запросит SMS-код:
```bash
python main.py   # вводите код, затем Ctrl+C
```

Экспортируйте сессию в base64:
```bash
python core/session.py export
```
Скопируйте вывод — это значение переменной `MAX_SESSION`.

## 2. Настройка Turso (рекомендуется)

Без Turso история и настройки теряются при каждом рестарте контейнера.

```bash
turso db create max-ai-bridge
turso db show max-ai-bridge           # URL вида libsql://...turso.io
turso db tokens create max-ai-bridge  # JWT-токен
```

## 3. Загрузка кода на GitHub

```bash
git init && git add . && git commit -m "init"
git remote add origin https://github.com/ВАШ_USERNAME/max-ai-bridge.git
git push -u origin main
```

`cache/` в `.gitignore` — сессия живёт в переменной окружения, не в репозитории.

## 4. Создание сервиса на Render

1. [render.com](https://render.com) → New → **Web Service**
2. Подключите GitHub-репозиторий
3. Runtime: **Docker**
4. Заполните переменные окружения:

| Переменная               | Значение                                      |
|--------------------------|-----------------------------------------------|
| `MAX_PHONE`              | +7XXXXXXXXXX                                  |
| `MAX_SESSION`            | вывод `python core/session.py export`         |
| `TURSO_URL`              | libsql://your-db.turso.io                     |
| `TURSO_AUTH_TOKEN`       | JWT-токен из шага 2                           |
| `AI_PROVIDERS`           | JSON с провайдерами (см. .env.example)        |
| `AI_DEFAULT_PROVIDER`    | имя провайдера по умолчанию                   |
| `TRIGGER_PREFIX`         | `@a ` (с пробелом)                            |
| `COMMAND_PREFIX`         | `!ai`                                         |

5. Нажмите **Create Web Service**

## 5. Keepalive (Free тариф)

На Free тарифе Web Service засыпает при отсутствии входящих запросов ~15 минут.
Чтобы этого не происходило:

1. После деплоя скопируйте публичный URL сервиса (вида `https://max-ai-bridge.onrender.com`)
2. Добавьте переменную: `KEEPALIVE_URL=https://max-ai-bridge.onrender.com/healthz`
3. `render_utils.py` будет пинговать этот URL каждые 5 минут

## Что переживает рестарт

| Данные             | Где хранится  | Переживает рестарт |
|--------------------|---------------|--------------------|
| История диалогов   | Turso         | ✅                  |
| Настройки чатов    | Turso         | ✅                  |
| Провайдеры из чата | Turso         | ✅                  |
| Сессия MAX         | MAX_SESSION   | ✅                  |

## Если сессия протухнет

```bash
python main.py              # авторизуйтесь заново локально
python core/session.py export   # скопируйте вывод
```
Обновите `MAX_SESSION` в Render Dashboard → Environment. Render перезапустит сервис автоматически.
