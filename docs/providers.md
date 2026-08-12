# Провайдеры нейросетей

Провайдеры и ключи — **личные**: каждый пользователь бота подключает свои,
они не видны другим и запросы идут через ключ того, кто их добавил.

## Способ 1 — быстрый ключ по пресету (из чата)

```
!ai setkey openrouter sk-or-ВАШ_КЛЮЧ
!ai setkey groq gsk-ВАШ_КЛЮЧ
!ai setkey gemini AIzaВАШ_КЛЮЧ
```

Формат: `!ai setkey [имя пресета] [api_key]`. Пресет уже знает `kind`,
`base_url` и модель по умолчанию — вводить их не нужно.

## Способ 2 — произвольный провайдер (из чата)

```
!ai provider add [имя] [kind] [base_url] [модель] [api_key]
```

- `kind`: `openai_compatible` или `gemini`
- Провайдер сохраняется в БД (личный, привязан к вашему ID) и переживает рестарт (если настроен Turso)
- Бот автоматически удаляет сообщение с ключом из чата
- Доступно любому допущенному к боту пользователю — для своих же настроек

Переключить: `!ai provider openrouter`
Удалить: `!ai provider remove openrouter`

## Способ 3 — общий провайдер в .env (до запуска, опционально)

```env
AI_PROVIDERS={"openrouter":{"kind":"openai_compatible","base_url":"https://openrouter.ai/api/v1","api_key":"sk-or-...","default_model":"meta-llama/llama-3.3-70b-instruct:free"}}
AI_DEFAULT_PROVIDER=openrouter
```

Такой провайдер доступен всем пользователям бота без личного ключа — удобно,
если админ хочет дать общий доступ. При совпадении имени личный провайдер
пользователя имеет приоритет над общим из `.env`.

## Поддерживаемые провайдеры

### openai_compatible

Любой API, совместимый с OpenAI Chat Completions.

| Провайдер | base_url | Примечание |
|---|---|---|
| OpenRouter | `https://openrouter.ai/api/v1` | агрегатор, есть бесплатные модели |
| Groq | `https://api.groq.com/openai/v1` | быстрый инференс |
| OpenAI | `https://api.openai.com/v1` | оригинальный API |
| Любой self-hosted | URL вашего инстанса | Ollama, vLLM, LM Studio и др. |

### gemini

Нативный Google Gemini API (AI Studio).

```
kind: gemini
base_url: https://generativelanguage.googleapis.com/v1beta
api_key: AIza...
default_model: gemini-2.0-flash
```

## Смена своей модели

```
!ai model gpt-4o
!ai model claude-3-5-sonnet-20241022
```

Сбросить на модель по умолчанию провайдера: просто переключитесь на того же провайдера
(`!ai provider [то же имя]` сбрасывает модель на дефолтную).
