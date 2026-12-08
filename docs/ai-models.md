# Модели: что умеют и для чего их брать

База для выбора исполнителя в «Схеме»: описание модели, класс, контекст, цена, инструменты и бенчмарки. Собрана из публичного каталога OpenRouter (`/api/v1/models`), обновляется командой
`python3 tools/fetch_model_cards.py`.

Всего моделей: **476**. Собрано: 2026-11-23T18:13:30Z.

## Как выбрать исполнителя

- **Критика, финал, план** — класс top или strong с тегом `reasoning` или `coding`: они ищут ошибки и держат структуру лучше дешёвых.
- **Черновик, разбор, сбор фактов** — класс strong/medium с тегом `tools` (шаг вызывает инструменты).
- **Рутина** — класс medium/cheap: перевод, короткая выжимка, простые вопросы.
- **Картинки/сканы** — только модели с модальностью `image` на входе.
- **Длинные документы** — смотри `context`: 200k+ помечено `long-context`.
- Цены — $ за 1M токенов, вход/выход; `tools` — поддержка вызова инструментов (без неё шаг с инструментами не поставить).

## Топ — лучшие по качеству

| Модель | Контекст | Вход/выход за 1M | Tools | AA intelligence | Для чего |
| --- | --- | --- | --- | --- | --- |
| `anthropic/claude-fable-5.2:batch` | 1000k | $4/$20 | ✅ | 64.6 | coding, long-context, reasoning, vision |
| `anthropic/claude-fable-5.2` | 1000k | $8/$40 | ✅ | 64.6 | coding, long-context, reasoning, vision |
| `openai/gpt-6.2-astra:batch` | 1050k | $4/$20 | ✅ | 62.1 | agentic, coding, long-context, reasoning |
| `openai/gpt-6.2-astra` | 1050k | $8/$40 | ✅ | 62.1 | agentic, coding, long-context, reasoning |
| `google/gemini-4-neon:batch` | 1048k | $1.5/$7.5 | ✅ | 61.4 | agentic, coding, long-context, reasoning |
| `google/gemini-4-neon` | 1048k | $3/$15 | ✅ | 61.4 | agentic, coding, long-context, reasoning |
| `google/gemini-4-carbon:batch` | 1048k | $1/$5 | ✅ | 60.0 | agentic, coding, long-context, reasoning, vision |
| `google/gemini-4-carbon` | 1048k | $2/$10 | ✅ | 60.0 | agentic, coding, long-context, reasoning, vision |
| `anthropic/claude-opus-5.5:batch` | 1000k | $2/$10 | ✅ | 59.1 | agentic, coding, long-context, reasoning |
| `anthropic/claude-opus-5.5` | 1000k | $4/$20 | ✅ | 59.1 | agentic, coding, long-context, reasoning |
| `openai/gpt-6.2-sol:batch` | 1050k | $1/$5 | ✅ | 57.3 | coding, long-context, reasoning |
| `openai/gpt-6.2-sol` | 1050k | $2/$10 | ✅ | 57.3 | coding, long-context, reasoning |
| `openai/gpt-6-astra:batch` | 1050k | $5/$25 | ✅ | 56.9 | coding, long-context, reasoning |
| `openai/gpt-6-astra` | 1050k | $10/$50 | ✅ | 56.9 | coding, long-context, reasoning |
| `openai/gpt-6.1-sol:batch` | 1050k | $1/$5 | ✅ | 54.6 | agentic, coding, long-context, reasoning |
| `openai/gpt-6.1-sol` | 1050k | $2/$10 | ✅ | 54.6 | agentic, coding, long-context, reasoning |
| `anthropic/claude-sonnet-5.5:batch` | 1000k | $1/$5 | ✅ | 54.5 | coding, long-context, reasoning |
| `anthropic/claude-sonnet-5.5` | 1000k | $2/$10 | ✅ | 54.5 | coding, long-context, reasoning |
| `google/gemini-4-hydrogen:batch` | 1048k | $0.75/$3.75 | ✅ | 53.9 | agentic, coding, long-context, reasoning |
| `google/gemini-4-hydrogen` | 1048k | $1.5/$7.5 | ✅ | 53.9 | agentic, coding, long-context, reasoning |
| `~deepseek/deepseek-pro-latest` | 1048k | $0.1/$5 | ✅ | — | long-context |
| `openai/gpt-5.4-nano:batch` | 400k | $0.1/$0.62 | ✅ | — | long-context, vision |
| `openai/gpt-5.6-luna-pro:batch` | 1050k | $0.1/$0.6 | ✅ | — | long-context, reasoning |
| `openai/gpt-5.4-nano` | 400k | $0.2/$1.25 | ✅ | — | long-context, vision |
| `openai/gpt-5.6-luna-pro` | 1050k | $0.2/$1.2 | ✅ | — | long-context, reasoning |
| `openai/gpt-5.1-codex-mini` | 400k | $0.25/$2 | ✅ | — | coding, long-context |
| `openai/gpt-5.4-mini:batch` | 400k | $0.38/$2.25 | ✅ | — | coding, long-context, reasoning, vision |
| `openai/gpt-5.1:batch` | 400k | $0.62/$5 | ✅ | — | long-context, reasoning |
| `openai/gpt-5:batch` | 400k | $0.62/$5 | ✅ | — | coding, long-context, reasoning |
| `openai/gpt-5.4-mini` | 400k | $0.75/$4.5 | ✅ | — | coding, long-context, reasoning, vision |
| `openai/gpt-5.2:batch` | 400k | $0.88/$7 | ✅ | — | agentic, long-context, reasoning |
| `openai/gpt-5.6-terra-pro:batch` | 1050k | $1/$6 | ✅ | — | long-context, reasoning |
| `openai/o3:batch` | 200k | $1/$4 | ✅ | — | coding, long-context, reasoning, vision |
| `google/gemini-2.5-pro` | 1048k | $1.25/$10 | ✅ | — | coding, long-context, reasoning |
| `google/gemini-2.5-pro-preview` | 1048k | $1.25/$10 | ✅ | — | coding, long-context, reasoning |
| `openai/gpt-5` | 400k | $1.25/$10 | ✅ | — | coding, long-context, reasoning |
| `openai/gpt-5.1` | 400k | $1.25/$10 | ✅ | — | long-context, reasoning |
| `openai/gpt-5.1-codex` | 400k | $1.25/$10 | ✅ | — | coding, long-context |
| `openai/gpt-5.1-codex-max` | 400k | $1.25/$10 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-5.4:batch` | 1050k | $1.25/$7.5 | ✅ | — | coding, long-context |
| `openai/gpt-5.2` | 400k | $1.75/$14 | ✅ | — | agentic, long-context, reasoning |
| `openai/gpt-5.2-chat` | 128k | $1.75/$14 | ✅ | — | reasoning |
| `openai/gpt-5.2-codex` | 400k | $1.75/$14 | ✅ | — | coding, long-context |
| `openai/gpt-5.3-codex` | 400k | $1.75/$14 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-5.6-sol-pro:batch` | 1050k | $2/$10 | ✅ | — | long-context, reasoning |
| `openai/gpt-5.6-sol:batch` | 1050k | $2/$10 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-5.6-terra-pro` | 1050k | $2/$12 | ✅ | — | long-context, reasoning |
| `openai/o3` | 200k | $2/$8 | ✅ | — | coding, long-context, reasoning, vision |
| `anthropic/claude-opus-4.5:batch` | 200k | $2.5/$12.5 | ✅ | — | agentic, coding, long-context, reasoning |
| `anthropic/claude-opus-4.6:batch` | 1000k | $2.5/$12.5 | ✅ | — | agentic, coding, long-context |
| `anthropic/claude-opus-4.7:batch` | 1000k | $2.5/$12.5 | ✅ | — | agentic, coding, long-context |
| `anthropic/claude-opus-4.8:batch` | 1000k | $2.5/$12.5 | ✅ | — | long-context, reasoning, vision |
| `openai/gpt-5.4` | 1050k | $2.5/$15 | ✅ | — | coding, long-context |
| `openai/gpt-5.5:batch` | 1050k | $2.5/$15 | ✅ | — | long-context, reasoning |
| `openai/gpt-5.6-sol` | 1050k | $4/$20 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-5.6-sol-pro` | 1050k | $4/$20 | ✅ | — | long-context, reasoning |
| `~anthropic/claude-opus-latest` | 1000k | $4/$20 | ✅ | — | long-context |
| `anthropic/claude-opus-4.5` | 200k | $5/$25 | ✅ | — | agentic, coding, long-context, reasoning |
| `anthropic/claude-opus-4.6` | 1000k | $5/$25 | ✅ | — | agentic, coding, long-context |
| `anthropic/claude-opus-4.7` | 1000k | $5/$25 | ✅ | — | agentic, coding, long-context |
| `anthropic/claude-opus-4.8` | 1000k | $5/$25 | ✅ | — | long-context, reasoning, vision |
| `openai/gpt-5.5` | 1050k | $5/$30 | ✅ | — | long-context, reasoning |
| `openai/gpt-chat-latest` | 400k | $5/$30 | ✅ | — | long-context |
| `sakana/fugu-ultra` | 1000k | $5/$30 | ✅ | — | agentic, long-context |
| `sakana/fugu-ultra-v2` | 1000k | $5/$30 | ✅ | — | agentic, long-context |
| `anthropic/claude-opus-4.1:batch` | 200k | $7.5/$37.5 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-5-pro:batch` | 400k | $7.5/$60 | ✅ | — | coding, long-context, reasoning |
| `openai/gpt-6.2-astra-pro` | 1050k | $8/$40 | ✅ | — | long-context, reasoning |
| `~anthropic/claude-fable-latest` | 1000k | $8/$40 | ✅ | — | long-context |
| `~openai/gpt-astra-latest` | 1050k | $8/$40 | ✅ | — | long-context |
| `anthropic/claude-fable-5` | 1000k | $10/$50 | ✅ | — | coding, long-context, reasoning, vision |
| `openai/gpt-6-astra-pro` | 1050k | $10/$50 | ✅ | — | long-context, reasoning |
| `openai/gpt-5.2-pro:batch` | 400k | $10.5/$84 | ✅ | — | agentic, coding, long-context, reasoning |
| `anthropic/claude-opus-4.1` | 200k | $15/$75 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-5-pro` | 400k | $15/$120 | ✅ | — | coding, long-context, reasoning |
| `openai/gpt-5.4-pro:batch` | 1050k | $15/$90 | ✅ | — | long-context, reasoning |
| `openai/gpt-5.5-pro:batch` | 1050k | $15/$90 | ✅ | — | long-context, reasoning |
| `openai/o3-pro` | 200k | $20/$80 | ✅ | — | long-context, reasoning |
| `openai/gpt-5.2-pro` | 400k | $21/$168 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-4` | 8k | $30/$60 | ✅ | — | reasoning |
| `openai/gpt-5.4-pro` | 1050k | $30/$180 | ✅ | — | long-context, reasoning |
| `openai/gpt-5.5-pro` | 1050k | $30/$180 | ✅ | — | long-context, reasoning |

## Сильные — качество/цена

| Модель | Контекст | Вход/выход за 1M | Tools | AA intelligence | Для чего |
| --- | --- | --- | --- | --- | --- |
| `openai/gpt-6.1-terra:batch` | 1050k | $0.5/$2.5 | ✅ | 51.3 | agentic, coding, long-context, reasoning, vision |
| `openai/gpt-6.1-terra` | 1050k | $1/$5 | ✅ | 51.3 | agentic, coding, long-context, reasoning, vision |
| `google/gemini-4-argon:batch` | 1048k | $1/$5 | ✅ | 50.4 | agentic, coding, long-context, reasoning |
| `google/gemini-4-argon` | 1048k | $2/$10 | ✅ | 50.4 | agentic, coding, long-context, reasoning |
| `anthropic/claude-fable-5.1:batch` | 1000k | $5/$25 | ✅ | 50.0 | agentic, coding, long-context, reasoning, vision |
| `anthropic/claude-fable-5.1` | 1000k | $10/$50 | ✅ | 50.0 | agentic, coding, long-context, reasoning, vision |
| `moonshotai/kimi-k3.1-pro` | 1048k | $0.24/$8.4 | ✅ | 46.5 | agentic, coding, long-context, reasoning |
| `moonshotai/kimi-k3.1-pro:batch` | 1048k | $0.37/$5.58 | ✅ | 46.5 | agentic, coding, long-context, reasoning |
| `openai/gpt-6-sol:batch` | 1050k | $1/$5 | ✅ | 44.2 | coding, long-context, reasoning |
| `openai/gpt-6-sol` | 1050k | $2/$10 | ✅ | 44.2 | coding, long-context, reasoning |
| `anthropic/claude-opus-5:batch` | 1000k | $2.5/$12.5 | ✅ | 44.2 | agentic, coding, long-context, reasoning, vision |
| `anthropic/claude-opus-5` | 1000k | $5/$25 | ✅ | 44.2 | agentic, coding, long-context, reasoning, vision |
| `meta/muse-wonder` | 1048k | $4/$20 | ✅ | 43.6 | agentic, coding, long-context, reasoning, vision |
| `qwen/qwen4-max` | 1000k | $1.43/$4.28 | ✅ | 42.9 | coding, long-context, reasoning, vision |
| `meta/muse-spark-1.3` | 1048k | $1.25/$4.25 | ✅ | 36.6 | agentic, coding, long-context, reasoning |
| `anthropic/claude-haiku-5.5:batch` | 1000k | $0.05/$0.25 | ✅ | 36.5 | agentic, coding, long-context |
| `anthropic/claude-haiku-5.5` | 1000k | $0.1/$0.5 | ✅ | 36.5 | agentic, coding, long-context |
| `meta/muse-ember` | 1048k | $0.1/$0.5 | ✅ | 36.0 | agentic, coding, long-context, reasoning |
| `openai/gpt-5-nano:batch` | 400k | $0.03/$0.2 | ✅ | — | long-context, reasoning |
| `openai/gpt-5-nano` | 400k | $0.05/$0.4 | ✅ | — | long-context, reasoning |
| `qwen/qwen3-32b` | 131k | $0.08/$0.28 | ✅ | — | reasoning |
| `google/gemini-2.5-flash-lite` | 1048k | $0.1/$0.4 | ✅ | — | long-context, reasoning |
| `meta-llama/llama-4-scout` | 1310k | $0.1/$0.3 | ✅ | — | long-context |
| `openai/gpt-5-mini:batch` | 400k | $0.12/$1 | ✅ | — | long-context, reasoning |
| `z-ai/glm-4.5-air` | 131k | $0.13/$0.85 | ✅ | — | agentic |
| `qwen/qwen3-235b-a22b-2507` | 262k | $0.14/$0.8 | ✅ | — | long-context |
| `~moonshotai/kimi-latest` | 1048k | $0.18/$11.01 | ✅ | — | long-context |
| `openai/gpt-5-mini` | 400k | $0.25/$2 | ✅ | — | long-context, reasoning |
| `google/gemini-2.5-flash` | 1048k | $0.3/$2.5 | ✅ | — | coding, long-context, reasoning |
| `meta-llama/llama-4-maverick` | 524k | $0.35/$1 | ✅ | — | long-context |
| `mistralai/mistral-medium-3` | 131k | $0.44/$2.2 | ✅ | — | reasoning |
| `mistralai/mistral-medium-3.1` | 131k | $0.44/$2.2 | ✅ | — | — |
| `qwen/qwen3-235b-a22b-thinking-2507` | 128k | $0.45/$3.5 | ✅ | — | reasoning |
| `moonshotai/kimi-k2.5` | 262k | $0.5/$2.5 | ✅ | — | agentic, coding, long-context, vision |
| `mistralai/mistral-large-2512` | 262k | $0.5/$1.5 | ✅ | — | long-context |
| `openai/o3-mini:batch` | 200k | $0.55/$2.2 | ✅ | — | coding, long-context, reasoning |
| `openai/o4-mini:batch` | 200k | $0.55/$2.2 | ✅ | — | agentic, long-context, reasoning |
| `moonshotai/kimi-k2` | 131k | $0.57/$2.3 | ✅ | — | — |
| `deepseek/deepseek-r1-0528` | 163k | $0.57/$2.29 | ✅ | — | reasoning |
| `moonshotai/kimi-k2-0905` | 262k | $0.6/$2.5 | ✅ | — | long-context |
| `moonshotai/kimi-k2-thinking` | 262k | $0.6/$2.5 | ✅ | — | agentic, long-context, reasoning |
| `moonshotai/kimi-k2.7-code` | 262k | $0.6/$3 | ✅ | — | coding, long-context |
| `writer/palmyra-x5` | 1040k | $0.6/$6 | — | — | agentic, long-context |
| `z-ai/glm-4.5` | 131k | $0.6/$2.2 | ✅ | — | agentic |
| `z-ai/glm-4.5v` | 65k | $0.6/$1.8 | ✅ | — | agentic, vision |
| `moonshotai/kimi-k2.6` | 262k | $0.65/$3.41 | ✅ | — | agentic, coding, long-context |
| `meta-llama/llama-3.3-70b-instruct` | 131k | $0.71/$0.71 | ✅ | — | — |
| `amazon/nova-pro-v1` | 300k | $0.8/$3.2 | ✅ | — | long-context |
| `anthropic/claude-sonnet-5:batch` | 1000k | $1/$5 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-4.1:batch` | 1047k | $1/$4 | ✅ | — | coding, long-context, reasoning |
| `openai/gpt-4o:batch` | 128k | $1.25/$5 | ✅ | — | vision |
| `anthropic/claude-sonnet-4.5:batch` | 1000k | $1.5/$7.5 | ✅ | — | agentic, coding, long-context |
| `anthropic/claude-sonnet-4.6:batch` | 1000k | $1.5/$7.5 | ✅ | — | agentic, coding, long-context |
| `z-ai/glm-5.3-prime` | 1000k | $1.68/$5.28 | ✅ | — | long-context |
| `anthropic/claude-sonnet-5` | 1000k | $2/$10 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-4.1` | 1047k | $2/$8 | ✅ | — | coding, long-context, reasoning |
| `openai/gpt-6-sol-pro` | 1050k | $2/$10 | ✅ | — | long-context, reasoning |
| `openai/gpt-6.1-sol-pro` | 1050k | $2/$10 | ✅ | — | long-context, reasoning |
| `openai/gpt-6.2-sol-pro` | 1050k | $2/$10 | ✅ | — | long-context, reasoning |
| `x-ai/grok-4.5` | 500k | $2/$6 | ✅ | — | coding, long-context |
| `mistralai/mistral-large` | 128k | $2/$6 | ✅ | — | coding, reasoning |
| `mistralai/mixtral-8x22b-instruct` | 65k | $2/$6 | ✅ | — | coding |
| `mistralai/pixtral-large-2502` | 128k | $2/$6 | — | — | vision |
| `qwen/qwen3.8-2.4t-a95b` | 1048k | $2/$6 | ✅ | — | long-context |
| `sakana/fugu-max` | 1000k | $2/$6 | ✅ | — | agentic, long-context |
| `perplexity/sonar-deep-research` | 128k | $2/$8 | — | — | reasoning |
| `perplexity/sonar-reasoning-pro` | 128k | $2/$8 | — | — | reasoning |
| `~anthropic/claude-sonnet-latest` | 1000k | $2/$10 | ✅ | — | long-context |
| `~openai/gpt-sol-latest` | 1050k | $2/$10 | ✅ | — | long-context |
| `~x-ai/grok-latest` | 500k | $2/$6 | ✅ | — | long-context |
| `anthracite-org/magnum-v4-72b` | 32k | $2.5/$5 | — | — | — |
| `cohere/command-a` | 256k | $2.5/$10 | ✅ | — | agentic, coding, long-context |
| `openai/gpt-4o` | 128k | $2.5/$10 | ✅ | — | vision |
| `openai/gpt-4o-2024-08-06` | 128k | $2.5/$10 | ✅ | — | — |
| `openai/gpt-4o-2024-11-20` | 128k | $2.5/$10 | ✅ | — | — |
| `amazon/nova-premier-v1` | 1000k | $2.5/$12.5 | ✅ | — | long-context, reasoning |
| `unbiased/pareto-26.9` | 262k | $2.5/$7.5 | ✅ | — | agentic, coding, long-context |
| `aion-labs/aion-3.0` | 131k | $3/$6 | ✅ | — | — |
| `anthropic/claude-sonnet-4.5` | 1000k | $3/$15 | ✅ | — | agentic, coding, long-context |
| `anthropic/claude-sonnet-4.6` | 1000k | $3/$15 | ✅ | — | agentic, coding, long-context |
| `fireworks/ember-1` | 1048k | $3/$15 | ✅ | — | long-context, reasoning |
| `perplexity/sonar-pro` | 200k | $3/$15 | — | — | long-context, reasoning |
| `perplexity/sonar-pro-search` | 200k | $3/$15 | — | — | agentic, long-context, reasoning |
| `openai/gpt-6.2-astra-pro:batch` | 1050k | $4/$20 | ✅ | — | long-context, reasoning |
| `qwen/qwen3.8-max-prime` | 1000k | $4/$12 | ✅ | — | long-context, vision |
| `xiaomi/mimo-v2.6-pro-ultraspeed` | 1048k | $4.35/$8.7 | ✅ | — | long-context |
| `anthropic/claude-fable-5:batch` | 1000k | $5/$25 | ✅ | — | coding, long-context, reasoning, vision |
| `openai/gpt-4-turbo:batch` | 128k | $5/$15 | ✅ | — | agentic, vision |
| `openai/gpt-4o-2024-05-13` | 128k | $5/$15 | ✅ | — | vision |
| `openai/gpt-6-astra-pro:batch` | 1050k | $5/$25 | ✅ | — | long-context, reasoning |

## Средние — черновики и разбор

| Модель | Контекст | Вход/выход за 1M | Tools | AA intelligence | Для чего |
| --- | --- | --- | --- | --- | --- |
| `x-ai/grok-4.7:batch` | 500k | $1.6/$4.8 | ✅ | 35.5 | agentic, coding, long-context |
| `x-ai/grok-4.7` | 500k | $2/$6 | ✅ | 35.5 | agentic, coding, long-context |
| `tencent/hy4` | 1048k | $0.42/$1.25 | ✅ | 34.6 | agentic, coding, long-context |
| `qwen/qwen3.8-max-0902:batch` | 262k | $1.15/$3.45 | ✅ | 33.7 | long-context, vision |
| `qwen/qwen3.8-max-0902` | 1000k | $2/$6 | ✅ | 33.7 | long-context, vision |
| `deepseek/deepseek-v4.1-flash-1017` | 1048k | $0.03/$0.2 | ✅ | 32.6 | agentic, long-context |
| `deepseek/deepseek-v4.1-flash-1017:batch` | 1048k | $0.04/$0.15 | ✅ | 32.6 | agentic, long-context |
| `openai/gpt-5.6-terra:batch` | 1050k | $1/$6 | ✅ | 32.3 | agentic, coding, long-context, reasoning |
| `openai/gpt-5.6-terra` | 1050k | $2/$12 | ✅ | 32.3 | agentic, coding, long-context, reasoning |
| `z-ai/glm-5.3` | 1048k | $0.07/$1.4 | ✅ | 31.7 | agentic, coding, long-context, reasoning |
| `z-ai/glm-5.3:batch` | 1048k | $0.28/$1.25 | ✅ | 31.7 | agentic, coding, long-context, reasoning |
| `x-ai/grok-4.6:batch` | 500k | $1.6/$4.8 | ✅ | 31.0 | coding, long-context |
| `x-ai/grok-4.6` | 500k | $2/$6 | ✅ | 31.0 | coding, long-context |
| `google/gemini-3.8-flash:batch` | 1048k | $0.38/$1.88 | ✅ | 30.8 | agentic, coding, long-context, reasoning |
| `google/gemini-3.8-flash` | 1048k | $0.82/$4.12 | ✅ | 30.8 | agentic, coding, long-context, reasoning |
| `thinkingmachines/inkling-2-small` | 1048k | $0.3/$1 | ✅ | 30.6 | long-context, reasoning |
| `xiaomi/mimo-v2.6-pro` | 1048k | $0.43/$0.87 | ✅ | 29.9 | agentic, long-context |
| `inclusionai/ling-3.1-flash` | 1048k | $0.06/$0.18 | ✅ | 29.6 | long-context, reasoning |
| `minimax/minimax-m3.1-flash` | 1048k | $0.07/$0.3 | ✅ | 29.1 | agentic, coding, long-context |
| `qwen/qwen3.8-flash` | 1000k | $0.15/$0.47 | ✅ | 28.6 | agentic, coding, long-context, reasoning, vision |
| `stepfun/step-5-preview` | 1000k | $1/$2.7 | ✅ | 28.5 | agentic, coding, long-context |
| `openai/gpt-6-luna:batch` | 1050k | $0.05/$0.25 | ✅ | 27.9 | agentic, long-context |
| `openai/gpt-6-luna` | 1050k | $0.1/$0.5 | ✅ | 27.9 | agentic, long-context |
| `z-ai/glm-5.3-flash:batch` | 1048k | $0.02/$0.07 | ✅ | 27.8 | agentic, coding, long-context |
| `z-ai/glm-5.3-flash` | 1048k | $0.04/$0.07 | ✅ | 27.8 | agentic, coding, long-context |
| `xiaomi/mimo-v2.6-flash` | 1048k | $0.14/$0.28 | ✅ | 26.7 | long-context |
| `mistralai/mistral-large-4-0` | 1048k | $0.7/$2.1 | ✅ | 26.1 | agentic, coding, long-context, reasoning, vision |
| `meta/muse-spark-open` | 1048k | $1.25/$4.25 | ✅ | 24.9 | agentic, coding, long-context |
| `openai/gpt-5.6-luna:batch` | 1050k | $0.1/$0.6 | ✅ | 23.8 | agentic, long-context, reasoning |
| `openai/gpt-5.6-luna` | 1050k | $0.2/$1.2 | ✅ | 23.8 | agentic, long-context, reasoning |
| `deepseek/deepseek-v4-pro-0813` | 1048k | $1.32/$3.96 | ✅ | 23.1 | long-context |
| `deepseek/deepseek-v4-pro` | 1048k | $0.9/$1.5 | ✅ | 20.8 | coding, long-context, reasoning |
| `qwen/qwen3.8-27b` | 1024k | $0.04/$1.5 | ✅ | 20.1 | agentic, coding, long-context, vision |
| `thinkingmachines/inkling-2-mini` | 1048k | $0.07/$0.3 | ✅ | 20.1 | long-context, reasoning |
| `qwen/qwen3.8-27b:batch` | 262k | $0.16/$2 | ✅ | 20.1 | agentic, coding, long-context, vision |
| `baidu/ernie-5.5-flash-preview:free` | 1024k | $0/$0 | ✅ | — | agentic, coding, long-context |
| `inclusionai/ling-3.2-flash:free` | 1048k | $0/$0 | ✅ | — | long-context, reasoning, vision |
| `meta-llama/llama-3.1-8b-instruct` | 131k | $0.02/$0.04 | ✅ | — | — |
| `inclusionai/ling-3.0-flash` | 262k | $0.02/$0.06 | ✅ | — | agentic, long-context |
| `nex-agi/nex-n2.5-mini` | 262k | $0.03/$0.1 | — | — | agentic, coding, long-context, vision |
| `mistralai/mistral-nemo` | 131k | $0.03/$0.03 | ✅ | — | — |
| `qwen/qwen3.7-flash` | 1000k | $0.03/$0.13 | ✅ | — | agentic, coding, long-context, reasoning, vision |
| `~deepseek/deepseek-flash-latest` | 1048k | $0.03/$0.2 | ✅ | — | long-context |
| `amazon/nova-micro-v1` | 128k | $0.04/$0.14 | ✅ | — | — |
| `tencent/hy4-flash` | 1048k | $0.04/$0.14 | ✅ | — | agentic, coding, long-context |
| `cohere/command-r7b-12-2024` | 128k | $0.04/$0.15 | ✅ | — | agentic, reasoning |
| `~z-ai/glm-flash-latest` | 1048k | $0.04/$0.07 | ✅ | — | long-context |
| `deepseek/deepseek-v4-flash-0731` | 1048k | $0.04/$0.3 | ✅ | — | agentic, coding, long-context, reasoning, vision |
| `~deepseek/deepseek-v4-flash-latest` | 1048k | $0.04/$0.3 | ✅ | — | long-context |
| `deepseek/deepseek-v4-flash-0731:batch` | 1048k | $0.05/$0.14 | ✅ | — | agentic, coding, long-context, reasoning, vision |
| `deepseek/deepseek-v4.1-flash` | 1048k | $0.05/$0.2 | ✅ | — | agentic, coding, long-context |
| `deepseek/deepseek-v4.1-flash:batch` | 1048k | $0.05/$0.15 | ✅ | — | agentic, coding, long-context |
| `liquid/lfm-2.5-24b-a2b` | 128k | $0.05/$0.7 | ✅ | — | agentic, reasoning |
| `mistralai/mistral-small-24b-instruct-2501` | 32k | $0.05/$0.08 | — | — | — |
| `qwen/qwen3.6-35b-a3b` | 262k | $0.05/$0.7 | ✅ | — | long-context |
| `upstage/solar-mini4` | 524k | $0.05/$0.2 | ✅ | — | agentic, long-context |
| `inclusionai/ling-3.0-flash-vl` | 131k | $0.06/$0.18 | ✅ | — | vision |
| `z-ai/glm-4.7-flash` | 200k | $0.06/$0.4 | ✅ | — | agentic, coding, long-context |
| `qwen/qwen3.5-flash-02-23` | 1000k | $0.07/$0.26 | ✅ | — | long-context, vision |
| `~z-ai/glm-latest` | 1048k | $0.07/$1.4 | ✅ | — | long-context |
| `particle-ai/particle-1` | 1048k | $0.07/$0.5 | ✅ | — | agentic, coding, long-context |
| `microsoft/phi-4` | 16k | $0.07/$0.14 | — | — | reasoning |
| `openai/gpt-4o-mini:batch` | 128k | $0.07/$0.3 | ✅ | — | vision |
| `mistralai/mistral-small-3.2-24b-instruct` | 256k | $0.07/$0.2 | ✅ | — | agentic, long-context |
| `prism-ml/ternary-bonsai-2-27b` | 262k | $0.07/$0.5 | ✅ | — | agentic, coding, long-context, reasoning, vision |
| `google/gemma-3-27b-it` | 131k | $0.08/$0.16 | ✅ | — | reasoning, vision |
| `deepseek/deepseek-v4-flash` | 1048k | $0.09/$0.18 | ✅ | — | long-context |
| `bytedance-seed/seed-2.0-mini` | 262k | $0.1/$0.4 | ✅ | — | long-context, reasoning |
| `openai/gpt-6-luna-pro` | 1050k | $0.1/$0.5 | ✅ | — | long-context, reasoning |
| `mistralai/ministral-3b-2512` | 131k | $0.1/$0.1 | ✅ | — | vision |
| `qwen/qwen3-next-80b-a3b-instruct` | 262k | $0.1/$1.1 | ✅ | — | coding, long-context, reasoning |
| `rekaai/reka-flash-3` | 65k | $0.1/$0.2 | — | — | agentic, coding |
| `~anthropic/claude-haiku-latest` | 1000k | $0.1/$0.5 | ✅ | — | long-context |
| `~openai/gpt-luna-latest` | 1050k | $0.1/$0.5 | ✅ | — | long-context |
| `nex-agi/nex-n2.6` | 262k | $0.12/$0.4 | ✅ | — | agentic, coding, long-context |
| `qwen/qwen3-30b-a3b` | 40k | $0.12/$0.5 | ✅ | — | agentic, reasoning |
| `qwen/qwen3.5-35b-a3b` | 262k | $0.14/$1 | ✅ | — | long-context, vision |
| `tencent/hy3` | 262k | $0.14/$0.58 | ✅ | — | agentic, long-context, reasoning |
| `cohere/command-r-08-2024` | 128k | $0.15/$0.6 | ✅ | — | agentic, coding, reasoning |
| `openai/gpt-4o-mini-2024-07-18` | 128k | $0.15/$0.6 | ✅ | — | vision |
| `mistralai/ministral-8b-2512` | 262k | $0.15/$0.15 | ✅ | — | long-context, vision |
| `perceptron/perceptron-mk1` | 32k | $0.15/$1.5 | — | — | reasoning, vision |
| `perceptron/perceptron-mk1.5` | 36k | $0.15/$1.5 | ✅ | — | agentic, reasoning, vision |
| `qwen/qwen3-vl-30b-a3b-instruct` | 262k | $0.15/$0.6 | ✅ | — | long-context, vision |
| `qwen/qwen3.8-omni-flash` | 1000k | $0.15/$0.47 | ✅ | — | agentic, long-context, reasoning, vision |
| `radixark/daisyrose-27b` | 262k | $0.15/$1.88 | ✅ | — | agentic, long-context, reasoning |
| `qwen/qwen3.6-flash` | 1000k | $0.19/$1.12 | ✅ | — | long-context, vision |
| `cognitivecomputations/dolphin-mistral-24b-venice-edition` | 128k | $0.2/$0.9 | — | — | — |
| `openai/gpt-4.1-mini:batch` | 1047k | $0.2/$0.8 | ✅ | — | long-context |
| `kt/midm-k-3.0-pro` | 261k | $0.2/$0.8 | ✅ | — | long-context, reasoning |
| `mistralai/ministral-14b-2512` | 262k | $0.2/$0.2 | ✅ | — | long-context |
| `mistralai/mistral-saba` | 32k | $0.2/$0.6 | ✅ | — | — |
| `stepfun/step-3.7-flash` | 262k | $0.2/$1.15 | ✅ | — | coding, long-context, vision |
| `qwen/qwen3-vl-235b-a22b-instruct` | 262k | $0.21/$1.9 | ✅ | — | long-context, vision |
| `deepseek/deepseek-v4-flash-vision-exp` | 1048k | $0.22/$0.65 | ✅ | — | agentic, long-context, vision |
| `qwen/qwen3.7-plus:batch` | 262k | $0.23/$0.92 | ✅ | — | long-context, vision |
| `deepseek/deepseek-chat-v3-0324` | 163k | $0.25/$1 | ✅ | — | — |
| `deepseek/deepseek-chat-v3.1` | 163k | $0.25/$0.95 | ✅ | — | reasoning |
| `google/gemini-3-flash-preview:batch` | 1048k | $0.25/$1.5 | ✅ | — | agentic, coding, long-context, reasoning |
| `qwen/qwen3-vl-8b-instruct` | 262k | $0.25/$0.75 | ✅ | — | long-context, reasoning, vision |
| `deepseek/deepseek-chat` | 163k | $0.26/$1.03 | ✅ | — | coding |
| `deepseek/deepseek-v3.2` | 163k | $0.26/$0.38 | ✅ | — | agentic, reasoning |
| `qwen/qwen-plus` | 1000k | $0.26/$0.78 | ✅ | — | long-context |
| `qwen/qwen3.5-122b-a10b` | 262k | $0.26/$2.08 | ✅ | — | long-context, vision |
| `qwen/qwen3.5-27b` | 262k | $0.26/$2.6 | ✅ | — | long-context, vision |
| `qwen/qwen3.5-plus-02-15` | 1000k | $0.26/$1.56 | ✅ | — | long-context, vision |
| `deepseek/deepseek-v3.1-terminus` | 163k | $0.27/$1 | ✅ | — | agentic |
| `deepseek/deepseek-v3.2-exp` | 163k | $0.27/$0.41 | ✅ | — | — |
| `minimax/minimax-m2.5` | 198k | $0.27/$0.95 | ✅ | — | coding |
| `mistralai/codestral-2508` | 256k | $0.3/$0.9 | ✅ | — | coding, long-context |
| `gryphe/mythomax-l2-13b` | 8k | $0.3/$0.5 | — | — | — |
| `mancer/weaver` | 8k | $0.3/$0.5 | — | — | — |
| `moondream/moondream3-preview` | 32k | $0.3/$2.5 | — | — | reasoning, vision |
| `moondream/moondream3.1-9b-a2b` | 32k | $0.3/$2.5 | — | — | vision |
| `motif-technologies/motif-3` | 262k | $0.3/$1.2 | ✅ | — | long-context |
| `qwen/qwen3.5-plus-20260420` | 1000k | $0.3/$1.8 | ✅ | — | long-context, vision |
| `thedrummer/cydonia-24b-v4.1` | 131k | $0.3/$0.5 | — | — | — |
| `undi95/remm-slerp-l2-13b` | 6k | $0.3/$0.5 | — | — | — |
| `z-ai/glm-4.6v` | 131k | $0.3/$0.9 | ✅ | — | reasoning, vision |
| `qwen/qwen3.6-27b` | 262k | $0.32/$3.2 | ✅ | — | long-context, vision |
| `qwen/qwen3.7-plus` | 1000k | $0.32/$1.28 | ✅ | — | long-context, vision |
| `z-ai/glm-5.2:batch` | 1048k | $0.32/$0.99 | ✅ | — | agentic, coding, long-context, reasoning |
| `qwen/qwen3.6-plus` | 1000k | $0.33/$1.95 | ✅ | — | long-context |
| `mistralai/mistral-small-3.1-24b-instruct` | 128k | $0.35/$0.56 | ✅ | — | reasoning |
| `qwen/qwen-2.5-72b-instruct` | 32k | $0.36/$0.4 | ✅ | — | coding |
| `z-ai/glm-5.3-flashx` | 1048k | $0.37/$1.25 | ✅ | — | long-context |
| `z-ai/glm-5.3-flashx-legal` | 1048k | $0.37/$1.25 | ✅ | — | long-context, vision |
| `google/gemini-3.6-flash:batch` | 1048k | $0.38/$1.88 | ✅ | — | agentic, coding, long-context |
| `google/gemini-3.7-flash:batch` | 1048k | $0.38/$1.88 | ✅ | — | agentic, coding, long-context, reasoning |
| `mistralai/devstral-2512` | 262k | $0.4/$2 | ✅ | — | agentic, coding, long-context |
| `openai/gpt-4.1-mini` | 1047k | $0.4/$1.6 | ✅ | — | long-context |
| `morph/morph-v3-fast:batch` | 81k | $0.4/$0.6 | — | — | coding |
| `thedrummer/unslopnemo-12b` | 1024k | $0.4/$0.4 | — | — | long-context |
| `xiaomi/mimo-v2.5` | 1000k | $0.4/$2 | ✅ | — | agentic, long-context, vision |
| `morph/morph-v3-large:batch` | 262k | $0.45/$0.95 | — | — | coding, long-context |
| `qwen/qwen3.5-397b-a17b` | 262k | $0.45/$3 | ✅ | — | long-context, vision |
| `xiaomi/mimo-v2.5-pro` | 262k | $0.48/$1.8 | ✅ | — | agentic, coding, long-context |
| `bytedance-seed/seed-2-1-turbo` | 262k | $0.5/$2.5 | ✅ | — | agentic, coding, long-context, vision |
| `google/gemini-3-flash-preview` | 1048k | $0.5/$3 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-6.1-terra-pro:batch` | 1050k | $0.5/$2.5 | ✅ | — | long-context, reasoning |
| `z-ai/glm-4.6` | 204k | $0.5/$2 | ✅ | — | long-context |
| `thedrummer/skyfall-36b-v2` | 32k | $0.55/$0.8 | — | — | — |
| `elorian/glimpse` | 262k | $0.6/$3 | ✅ | — | long-context, reasoning, vision |
| `minimax/minimax-m2.7` | 196k | $0.6/$1.8 | ✅ | — | agentic |
| `z-ai/glm-4.7` | 204k | $0.6/$2.2 | ✅ | — | agentic, coding, long-context, reasoning |
| `z-ai/glm-5.2` | 1048k | $0.62/$2.42 | ✅ | — | agentic, coding, long-context, reasoning |
| `google/gemma-2-27b-it` | 8k | $0.65/$0.65 | — | — | — |
| `aion-labs/aion-3.0-mini` | 131k | $0.7/$1.4 | ✅ | — | — |
| `meta-llama/llama-3.1-70b-instruct` | 131k | $0.72/$0.72 | ✅ | — | — |
| `google/gemini-3.5-flash:batch` | 1048k | $0.75/$4.5 | ✅ | — | agentic, coding, long-context, reasoning |
| `google/gemini-3.6-flash` | 1048k | $0.75/$3.75 | ✅ | — | agentic, coding, long-context |
| `google/gemini-3.7-flash` | 1048k | $0.75/$3.75 | ✅ | — | agentic, coding, long-context, reasoning |
| `~openai/gpt-mini-latest` | 400k | $0.75/$4.5 | ✅ | — | long-context |
| `tencent/hy4-preview` | 1048k | $0.75/$2.25 | ✅ | — | agentic, coding, long-context |
| `aion-labs/aion-2.0` | 131k | $0.8/$1.6 | ✅ | — | — |
| `aion-labs/aion-rp-llama-3.1-8b` | 32k | $0.8/$1.6 | — | — | — |
| `morph/morph-v3-fast` | 262k | $0.8/$1.2 | — | — | coding, long-context |
| `qwen/qwen2.5-vl-72b-instruct` | 128k | $0.8/$1 | — | — | vision |
| `unbiased/pareto-26.10` | 1048k | $0.8/$3.2 | ✅ | — | agentic, coding, long-context |
| `unbiased/pareto-26.10-preview` | 1048k | $0.8/$3.2 | ✅ | — | agentic, coding, long-context |
| `~unbiased/pareto-latest` | 1048k | $0.8/$3.2 | ✅ | — | long-context |
| `relace/relace-apply-3` | 256k | $0.85/$1.25 | — | — | coding, long-context |
| `sao10k/l3.1-euryale-70b` | 131k | $0.85/$0.85 | — | — | — |
| `morph/morph-v3-large` | 262k | $0.9/$1.9 | — | — | coding, long-context |
| `sakana/sakana-namazu` | 262k | $0.95/$4 | ✅ | — | long-context, reasoning |
| `google/gemini-3.1-pro-preview:batch` | 1048k | $1/$6 | ✅ | — | agentic, coding, long-context, reasoning |
| `openai/gpt-6-sol-pro:batch` | 1050k | $1/$5 | ✅ | — | long-context, reasoning |
| `openai/gpt-6.1-sol-pro:batch` | 1050k | $1/$5 | ✅ | — | long-context, reasoning |
| `openai/gpt-6.1-terra-pro` | 1050k | $1/$5 | ✅ | — | long-context, reasoning |
| `openai/gpt-6.2-sol-pro:batch` | 1050k | $1/$5 | ✅ | — | long-context, reasoning |
| `x-ai/grok-4.3:batch` | 1000k | $1/$2 | ✅ | — | agentic, long-context, reasoning, vision |
| `nousresearch/hermes-4-405b` | 131k | $1/$3 | — | — | reasoning |
| `relace/relace-search` | 256k | $1/$3 | ✅ | — | agentic, coding, long-context |
| `perplexity/sonar` | 127k | $1/$1 | — | — | — |
| `z-ai/glm-5` | 204k | $1/$3.2 | ✅ | — | agentic, coding, long-context |
| `~openai/gpt-terra-latest` | 1050k | $1/$5 | ✅ | — | long-context |
| `baidu/ernie-light-dt-1.0-intl` | 1024k | $1.13/$3.94 | ✅ | — | long-context |
| `z-ai/glm-5-turbo` | 202k | $1.2/$4 | ✅ | — | agentic, long-context |
| `z-ai/glm-5v-turbo` | 202k | $1.2/$4 | ✅ | — | agentic, coding, long-context, vision |
| `x-ai/grok-4.20` | 2000k | $1.25/$2.5 | ✅ | — | agentic, long-context, reasoning |
| `x-ai/grok-4.20-multi-agent` | 2000k | $1.25/$2.5 | — | — | agentic, long-context |
| `x-ai/grok-4.3` | 1000k | $1.25/$2.5 | ✅ | — | agentic, long-context, reasoning, vision |
| `meta/muse-spark-1.1` | 1048k | $1.25/$4.25 | ✅ | — | agentic, long-context, reasoning, vision |
| `meta/muse-spark-1.2` | 1048k | $1.25/$4.25 | ✅ | — | agentic, long-context, reasoning, vision |
| `z-ai/glm-5.1` | 204k | $1.4/$4.4 | ✅ | — | coding, long-context |
| `qwen/qwen3.7-max` | 1000k | $1.48/$4.42 | ✅ | — | agentic, coding, long-context |
| `google/gemini-3.5-flash` | 1048k | $1.5/$9 | ✅ | — | agentic, coding, long-context, reasoning |
| `google/gemini-omni-1.1-flash` | 131k | $1.5/$9 | — | — | vision |
| `google/gemini-omni-1.2-flash` | 131k | $1.5/$9 | — | — | vision |
| `~google/gemini-flash-latest` | 1048k | $1.5/$7.5 | ✅ | — | long-context |
| `google/gemini-3.1-pro-preview` | 1048k | $2/$12 | ✅ | — | agentic, coding, long-context, reasoning |
| `google/gemini-3.1-pro-preview-customtools` | 1048k | $2/$12 | ✅ | — | long-context |
| `~google/gemini-pro-latest` | 1048k | $2/$10 | ✅ | — | long-context |
| `cohere/command-r-plus-08-2024` | 128k | $2.5/$10 | ✅ | — | — |

## Дешёвые — рутина

| Модель | Контекст | Вход/выход за 1M | Tools | AA intelligence | Для чего |
| --- | --- | --- | --- | --- | --- |
| `minimax/minimax-m3:batch` | 524k | $0.22/$0.88 | ✅ | 18.9 | agentic, coding, long-context, vision |
| `minimax/minimax-m3` | 1048k | $0.3/$1.2 | ✅ | 18.9 | agentic, coding, long-context, vision |
| `reflection/beam-1.0-501b-a23b` | 1048k | $0.25/$1 | ✅ | 17.7 | agentic, coding, long-context, reasoning |
| `moonshotai/kimi-k3` | 1048k | $0.19/$16 | ✅ | 17.4 | agentic, coding, long-context, reasoning |
| `moonshotai/kimi-k3:batch` | 1048k | $2.28/$11.4 | ✅ | 17.4 | agentic, coding, long-context, reasoning |
| `upstage/solar-pro4` | 524k | $0.15/$0.6 | ✅ | 14.2 | agentic, long-context |
| `nvidia/nemotron-3.5-super-vl:free` | 1000k | $0/$0 | ✅ | 13.6 | long-context, vision |
| `nvidia/nemotron-3.5-super-vl` | 1048k | $0.15/$0.47 | ✅ | 13.6 | long-context, vision |
| `thinkingmachines/inkling-small:batch` | 524k | $0.36/$0.96 | ✅ | 12.9 | long-context, reasoning |
| `thinkingmachines/inkling-small` | 524k | $0.45/$1.2 | ✅ | 12.9 | long-context, reasoning |
| `thinkingmachines/inkling` | 524k | $1/$4.05 | ✅ | 12.5 | agentic, coding, long-context, reasoning |
| `nvidia/nemotron-3-ultra-550b-a55b:free` | 1000k | $0/$0 | ✅ | 11.8 | long-context, reasoning |
| `nvidia/nemotron-3-ultra-550b-a55b` | 262k | $0.5/$2.2 | ✅ | 11.8 | long-context, reasoning |
| `google/gemini-3.5-flash-lite:batch` | 1048k | $0.15/$1.25 | ✅ | 11.7 | agentic, long-context |
| `google/gemini-3.5-flash-lite` | 1048k | $0.3/$2.5 | ✅ | 11.7 | agentic, long-context |
| `anthropic/claude-haiku-4.5:batch` | 200k | $0.5/$2.5 | ✅ | 7.4 | long-context |
| `anthropic/claude-haiku-4.5` | 200k | $1/$5 | ✅ | 7.4 | long-context |
| `meta/muse-glimmer-30b:batch` | 131k | $0.24/$0.96 | ✅ | 6.3 | agentic |
| `meta/muse-glimmer-30b` | 131k | $0.35/$1.5 | ✅ | 6.3 | agentic |
| `google/gemini-3.1-flash-lite-preview` | 1048k | $0.25/$1.5 | ✅ | 6.2 | long-context |
| `cohere/command-a-plus` | 192k | $0.3/$1.5 | ✅ | 6.2 | agentic, vision |
| `liquid/lfm-3-1.7b:free` | 262k | $0/$0 | ✅ | 6.0 | agentic, long-context |
| `liquid/lfm-3-1.7b` | 262k | $0.08/$0.2 | ✅ | 6.0 | agentic, long-context |
| `nvidia/nemotron-3.5-lightning:free` | 1000k | $0/$0 | ✅ | 5.5 | agentic, long-context |
| `nvidia/nemotron-3.5-lightning` | 1048k | $0.07/$0.2 | ✅ | 5.5 | agentic, long-context |
| `ibm-granite/granite-4.2-8b` | 131k | $0.06/$0.15 | ✅ | 5.1 | agentic, coding, reasoning |
| `mistralai/mistral-medium-3-5:batch` | 262k | $0.75/$3.75 | ✅ | 4.6 | agentic, coding, long-context, vision |
| `mistralai/mistral-medium-3-5` | 262k | $1.5/$7.5 | ✅ | 4.6 | agentic, coding, long-context, vision |
| `google/gemma-4-31b-it:free` | 262k | $0/$0 | ✅ | 4.4 | long-context, reasoning, vision |
| `google/gemma-4-31b-it` | 262k | $0.2/$0.4 | ✅ | 4.4 | long-context, reasoning, vision |
| `mistralai/mistral-small-2603` | 262k | $0.15/$0.6 | ✅ | 4.3 | long-context, reasoning |
| `openai/gpt-oss-120b:batch` | 131k | $0.03/$0.14 | ✅ | 3.8 | agentic, reasoning |
| `openai/gpt-oss-120b` | 131k | $0.05/$0.25 | ✅ | 3.8 | agentic, reasoning |
| `openrouter/auto` | 2000k | $0/$0 | ✅ | — | long-context, reasoning |
| `openrouter/auto-beta` | 2000k | $0/$0 | ✅ | — | long-context |
| `openrouter/auto-code` | 2000k | $0/$0 | ✅ | — | agentic, coding, long-context |
| `openrouter/bodybuilder` | 128k | $0/$0 | — | — | — |
| `openrouter/fusion` | 1000k | $0/$0 | — | — | long-context |
| `openrouter/pareto-code` | 2000k | $0/$0 | ✅ | — | coding, long-context |
| `nvidia/switchyard` | 1000k | $0/$0 | — | — | long-context |
| `typesafe/jev-router` | 1000k | $0/$0 | ✅ | — | long-context, reasoning |
| `dots-studio/dots-3-note-preview:free` | 512k | $0/$0 | ✅ | — | long-context |
| `openrouter/free` | 200k | $0/$0 | ✅ | — | long-context |
| `google/gemma-4-26b-a4b-it:free` | 262k | $0/$0 | ✅ | — | long-context |
| `google/lyria-3-clip-preview` | 1048k | $0/$0 | — | — | long-context |
| `google/lyria-3-pro-preview` | 1048k | $0/$0 | — | — | long-context |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | 256k | $0/$0 | ✅ | — | agentic, long-context, reasoning, vision |
| `particle-ai/particle-1:free` | 1048k | $0/$0 | ✅ | — | agentic, coding, long-context |
| `recursive/flint-v1.0:free` | 262k | $0/$0 | ✅ | — | agentic, coding, long-context |
| `inclusionai/ling-3.0-tiny` | 262k | $0.01/$0.04 | ✅ | — | agentic, long-context |
| `openai/gpt-oss-20b:batch` | 131k | $0.02/$0.11 | ✅ | — | — |
| `openai/gpt-oss-20b` | 131k | $0.03/$0.13 | ✅ | — | — |
| `inference-net/schematron-v2-turbo` | 128k | $0.03/$0.15 | — | — | — |
| `google/gemma-3-4b-it` | 131k | $0.04/$0.05 | — | — | reasoning, vision |
| `sao10k/l3-lunaris-8b` | 8k | $0.04/$0.05 | — | — | — |
| `tencent/hy-mt2-1.8b` | 8k | $0.04/$0.18 | — | — | — |
| `google/gemma-3-12b-it` | 131k | $0.05/$0.15 | ✅ | — | reasoning, vision |
| `openai/gpt-4.1-nano:batch` | 1047k | $0.05/$0.2 | ✅ | — | long-context |
| `openai/gpt-6-luna-pro:batch` | 1050k | $0.05/$0.25 | ✅ | — | long-context, reasoning |
| `inference-net/schematron-v2-small` | 128k | $0.05/$0.23 | — | — | — |
| `meta-llama/llama-3.2-3b-instruct` | 131k | $0.05/$0.33 | — | — | reasoning |
| `nvidia/nemotron-3-nano-30b-a3b` | 262k | $0.06/$0.24 | ✅ | — | agentic, long-context |
| `amazon/nova-lite-v1` | 300k | $0.06/$0.24 | ✅ | — | long-context, vision |
| `tencent/hy-mt2-30b-a3b` | 8k | $0.07/$0.29 | — | — | — |
| `tencent/hy-mt2-7b` | 8k | $0.07/$0.29 | — | — | — |
| `nvidia/nemotron-3-super-120b-a12b` | 262k | $0.07/$0.4 | ✅ | — | agentic, long-context |
| `nex-agi/nex-n2.5-pro` | 262k | $0.07/$0.25 | ✅ | — | agentic, coding, long-context, vision |
| `prism-ml/ternary-bonsai-2-9b` | 262k | $0.08/$0.13 | ✅ | — | agentic, long-context, reasoning |
| `google/gemma-4-26b-a4b-it` | 262k | $0.09/$0.3 | ✅ | — | long-context |
| `bytedance/ui-tars-1.5-7b` | 128k | $0.1/$0.2 | — | — | agentic, vision |
| `openai/gpt-4.1-nano` | 1047k | $0.1/$0.4 | ✅ | — | long-context |
| `meta/muse-spark-1.2-contributor` | 1048k | $0.1/$0.2 | ✅ | — | long-context, reasoning |
| `meta/muse-spark-1.3-contributor` | 1048k | $0.1/$0.2 | ✅ | — | agentic, coding, long-context, reasoning |
| `qwen/qwen3-30b-a3b-instruct-2507` | 262k | $0.1/$0.3 | ✅ | — | long-context |
| `rekaai/reka-edge` | 16k | $0.1/$0.1 | ✅ | — | vision |
| `ricursiveai/ripple-65b-preview` | 1048k | $0.1/$0.3 | ✅ | — | agentic, long-context |
| `mistralai/voxtral-small-24b-2507` | 32k | $0.1/$0.3 | ✅ | — | — |
| `qwen/qwen3-14b` | 40k | $0.12/$0.24 | ✅ | — | reasoning |
| `google/gemini-3.1-flash-lite:batch` | 1048k | $0.12/$0.75 | ✅ | — | agentic, long-context, vision |
| `openai/gpt-4o-mini` | 128k | $0.15/$0.6 | ✅ | — | vision |
| `qwen/qwen3.5-9b` | 262k | $0.17/$0.25 | ✅ | — | coding, long-context, reasoning, vision |
| `bytedance-seed/seed-2.0-lite` | 262k | $0.25/$2 | ✅ | — | agentic, long-context |
| `google/gemini-3.1-flash-lite` | 1048k | $0.25/$1.5 | ✅ | — | agentic, long-context, vision |
| `amazon/nova-2-lite-v1` | 1000k | $0.3/$2.5 | ✅ | — | long-context, reasoning, vision |
| `aion-labs/aion-3.5-mini` | 262k | $0.7/$1.4 | ✅ | — | long-context |
| `openai/gpt-3.5-turbo-0613` | 4k | $1/$2 | ✅ | — | coding |
| `google/gemini-nano-banana-2.1` | 65k | $1.5/$7.5 | ✅ | — | vision |
| `aion-labs/aion-3.5` | 262k | $3/$6 | ✅ | — | long-context |
| `openai/gpt-3.5-turbo-16k` | 16k | $3/$4 | ✅ | — | — |

## Специальные — узкие задачи

| Модель | Контекст | Вход/выход за 1M | Tools | AA intelligence | Для чего |
| --- | --- | --- | --- | --- | --- |
| `scaledown/extract` | 1000k | $0.04/$0 | — | — | long-context |
| `scaledown/summarize` | 1000k | $0.04/$0 | — | — | long-context |
| `qwen/qwen3-coder-30b-a3b-instruct` | 262k | $0.07/$0.28 | ✅ | — | agentic, coding, long-context |
| `openai/gpt-oss-safeguard-20b` | 131k | $0.07/$0.3 | ✅ | — | reasoning |
| `qwen/qwen3-coder-next` | 262k | $0.12/$0.8 | ✅ | — | agentic, coding, long-context |
| `meta-llama/llama-guard-4-12b` | 163k | $0.18/$0.18 | — | — | — |
| `qwen/qwen3-coder-flash` | 1000k | $0.2/$0.97 | ✅ | — | agentic, coding, long-context |
| `nvidia/nemotron-3.5-content-safety` | 131k | $0.2/$0.2 | — | — | — |
| `google/gemini-3.1-flash-lite-image` | 65k | $0.25/$1.5 | — | — | vision |
| `google/gemini-2.5-flash-image` | 32k | $0.3/$2.5 | — | — | vision |
| `qwen/qwen3-coder` | 262k | $0.3/$1 | ✅ | — | agentic, coding, long-context, reasoning |
| `google/gemini-3.1-flash-image` | 131k | $0.5/$3 | — | — | vision |
| `google/gemini-3.1-flash-image-preview` | 65k | $0.5/$3 | — | — | vision |
| `openai/gpt-audio-mini` | 128k | $0.6/$2.4 | ✅ | — | coding |
| `qwen/qwen-2.5-coder-32b-instruct` | 32k | $0.66/$1 | — | — | coding, reasoning |
| `google/gemini-3-pro-image` | 131k | $2/$12 | ✅ | — | reasoning, vision |
| `google/gemini-3-pro-image-preview` | 65k | $2/$12 | — | — | reasoning, vision |
| `openai/gpt-5-image-mini` | 400k | $2.5/$2 | — | — | long-context, vision |
| `openai/gpt-audio` | 128k | $2.5/$10 | ✅ | — | coding |
| `openai/gpt-5.4-image-2` | 272k | $8/$15 | — | — | coding, long-context, reasoning, vision |
| `openai/gpt-5-image` | 400k | $10/$10 | — | — | coding, long-context, reasoning, vision |

