"""Собирает базу описаний моделей с OpenRouter: чем модель полезна, сколько стоит, какой у неё контекст.

Запуск: python3 tools/fetch_model_cards.py

Источник — публичный каталог OpenRouter (`/api/v1/models`): описание, контекст, модальности, поддержка
инструментов, цены, бенчмарки Artificial Analysis. Из него получается:

  mnema/knowledge/models_db.json  — машинная база для выбора исполнителей (класс, роли, сильные стороны);
  docs/ai-models.md               — человеческая таблица «что за модель и для чего» по классам.

База ключуется каноническим id модели (`mnema.chat.model_rank.canonical`), поэтому одна и та же модель
у разных агрегаторов (OpenRouter, будущие Requesty и т.п.) находит одну и ту же карточку: агент,
подключающий новый агрегатор, получает описания автоматически.

Запускать руками, когда нужны свежие модели/цены: результаты складываются в репозиторий и в commits.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mnema.chat import model_rank as MR  # noqa: E402

SOURCE = "https://openrouter.ai/api/v1/models"
DB = ROOT / "mnema" / "knowledge" / "models_db.json"
DOC = ROOT / "docs" / "ai-models.md"

# ключевые слова описания → сильные стороны (человеческие формулировки в доке, машинные теги в базе)
STRENGTHS = {
    "reasoning": ("reasoning", "chain-of-thought", "thinking model", "problem solving", "mathematical"),
    "coding": ("code", "coding", "programming", "software engineering"),
    "vision": ("image", "vision", "visual", "screenshot"),
    "audio": ("audio", "speech", "voice"),
    "long-context": ("long context", "million-token", "1m context"),
    "multilingual": ("multilingual", "translation", "language"),
    "agentic": ("agent", "agentic", "tool use", "function calling", "tool calling"),
    "fast": ("fast", "low latency", "speed", "efficient"),
}
ROLE_BY_CLASS = {
    "top": ["critic", "final", "planner"],
    "strong": ["critic", "final", "draft", "planner"],
    "medium": ["draft", "routine", "planner"],
    "cheap": ["routine"],
    "special": [],
}


def fetch() -> list[dict]:
    req = urllib.request.Request(SOURCE, headers={"User-Agent": "mnemai-model-cards/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read())["data"]


def per_1m(raw) -> float:
    try:
        return round(float(raw) * 1_000_000, 4)
    except (TypeError, ValueError):
        return 0.0


def aa_metrics(model: dict) -> dict:
    aa = (model.get("benchmarks") or {}).get("artificial_analysis") or {}
    out = {}
    # OpenRouter's Artificial Analysis block has domain indexes: intelligence, engineering (coding-ish), cyber,
    # multilingual, economics. There is no «coding_index» — engineering is the honest coding proxy.
    for key, name in (
        ("intelligence_index", "intelligence"),
        ("engineering_index", "engineering"),
        ("cyber_index", "cyber"),
        ("multilingual_index", "multilingual"),
    ):
        value = aa.get(key)
        if isinstance(value, (int, float)):
            out[name] = round(float(value), 1)
    return out


def description_strengths(text: str) -> list[str]:
    low = (text or "").lower()
    return [tag for tag, words in STRENGTHS.items() if any(w in low for w in words)]


def name_strengths(mid: str) -> list[str]:
    low = (mid or "").lower()
    tags = []
    if any(w in low for w in ("reason", "r1", "thinking")):
        tags.append("reasoning")
    if any(w in low for w in ("code", "coder", "codex")):
        tags.append("coding")
    if any(w in low for w in ("vl", "vision", "omni")):
        tags.append("vision")
    return tags


def klass(model: dict, aa: dict, price_in: float, price_out: float) -> str:
    """Класс качества: бенчмарк intelligennce решает больше имени, имя/цена — подстраховка."""
    mid = model["id"]
    by_name = MR.klass(mid, price_hint=price_in + price_out)
    score = aa.get("intelligence")
    if score is None:
        return by_name
    # thresholds follow the published index spread: top ~10% (52+), strong ~25%, medium ~50%, the rest cheap
    if score >= 52:
        by_aa = "top"
    elif score >= 36:
        by_aa = "strong"
    elif score >= 20:
        by_aa = "medium"
    else:
        by_aa = "cheap"
    # special (extract/summarize) остаётся special: это узкие помощники, а не общие исполнители
    if by_name == "special":
        return "special"
    return by_aa  # measurement beats the name: the benchmark is the honest class


def build(rows: list[dict]) -> dict:
    models: dict[str, dict] = {}
    for m in rows:
        mid = str(m.get("id") or "")
        if not mid:
            continue
        arch = m.get("architecture") or {}
        params = set(m.get("supported_parameters") or [])
        price_in = per_1m((m.get("pricing") or {}).get("prompt"))
        price_out = per_1m((m.get("pricing") or {}).get("completion"))
        aa = aa_metrics(m)
        cls = klass(m, aa, price_in, price_out)
        strengths = set(description_strengths(m.get("description") or "")) | set(name_strengths(mid))
        if (aa.get("intelligence") or 0) >= 40:
            strengths.add("reasoning")
        if (aa.get("engineering") or 0) >= 40:
            strengths.add("coding")
        if (aa.get("cyber") or 0) >= 40:
            strengths.add("agentic")
        strengths = sorted(strengths)
        if "tools" in params:
            strengths.append("tools")
        if int(m.get("context_length") or 0) >= 200_000:
            strengths.append("long-context")
        key = MR.canonical(mid)
        models[key] = {
            "id": mid,
            "name": m.get("name") or mid,
            "canonical_slug": m.get("canonical_slug") or "",
            "class": cls,
            "roles": ROLE_BY_CLASS.get(cls, []),
            "context": int(m.get("context_length") or 0),
            "max_out": int(((m.get("top_provider") or {}).get("max_completion_tokens")) or 0),
            "input_modalities": arch.get("input_modalities") or [],
            "output_modalities": arch.get("output_modalities") or [],
            "tools": "tools" in params,
            "reasoning": bool(m.get("reasoning")) or "reasoning" in params,
            "free": price_in == 0 and price_out == 0,
            "price_in": price_in,
            "price_out": price_out,
            "aa": aa,
            "strengths": sorted(set(strengths)),
            "description": " ".join(str(m.get("description") or "").split())[:400],
        }
    return {
        "_format": (
            "База описаний моделей (генерируется tools/fetch_model_cards.py). Ключ — канонический id "
            "(mnema.chat.model_rank.canonical). class — top/strong/medium/cheap/special; roles — для каких "
            "ролей схемы модель годится; strengths — теги (reasoning/coding/vision/tools/long-context/…); "
            "aa — бенчмарки Artificial Analysis; цены — $ за 1M токенов; description — официальное описание."
        ),
        "source": SOURCE,
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "models": dict(sorted(models.items())),
    }


def money(v: float) -> str:
    if v <= 0:
        return "0"
    return f"{v:.2f}".rstrip("0").rstrip(".")


def write_doc(db: dict) -> str:
    models = db["models"]
    lines = [
        "# Модели: что умеют и для чего их брать",
        "",
        "База для выбора исполнителя в «Схеме»: описание модели, класс, контекст, цена, инструменты и "
        "бенчмарки. Собрана из публичного каталога OpenRouter (`/api/v1/models`), обновляется командой",
        "`python3 tools/fetch_model_cards.py`.",
        "",
        f"Всего моделей: **{len(models)}**. Собрано: {db['fetched_at']}.",
        "",
        "## Как выбрать исполнителя",
        "",
        "- **Критика, финал, план** — класс top или strong с тегом `reasoning` или `coding`: они ищут ошибки и "
        "держат структуру лучше дешёвых.",
        "- **Черновик, разбор, сбор фактов** — класс strong/medium с тегом `tools` (шаг вызывает инструменты).",
        "- **Рутина** — класс medium/cheap: перевод, короткая выжимка, простые вопросы.",
        "- **Картинки/сканы** — только модели с модальностью `image` на входе.",
        "- **Длинные документы** — смотри `context`: 200k+ помечено `long-context`.",
        "- Цены — $ за 1M токенов, вход/выход; `tools` — поддержка вызова инструментов (без неё шаг с "
        "инструментами не поставить).",
        "",
    ]
    order = ["top", "strong", "medium", "cheap", "special"]
    titles = {
        "top": "Топ — лучшие по качеству",
        "strong": "Сильные — качество/цена",
        "medium": "Средние — черновики и разбор",
        "cheap": "Дешёвые — рутина",
        "special": "Специальные — узкие задачи",
    }
    for cls in order:
        group = [(k, m) for k, m in models.items() if m["class"] == cls]
        group.sort(key=lambda km: (-(km[1].get("aa") or {}).get("intelligence", 0), km[1]["price_in"]))
        if not group:
            continue
        lines += [
            f"## {titles[cls]}",
            "",
            "| Модель | Контекст | Вход/выход за 1M | Tools | AA intelligence | Для чего |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for key, m in group:
            ai = (m.get("aa") or {}).get("intelligence")
            why = ", ".join(
                t for t in m["strengths"] if t in ("reasoning", "coding", "vision", "long-context", "agentic")
            )
            lines.append(
                f"| `{m['id']}` | {m['context'] // 1000}k | ${money(m['price_in'])}/${money(m['price_out'])} | "
                f"{'✅' if m['tools'] else '—'} | {ai if ai is not None else '—'} | {why or '—'} |"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def main() -> int:
    MR._DB = {}  # build from the heuristics alone: the previous database must not classify its own next version
    rows = fetch()
    db = build(rows)
    DB.parent.mkdir(parents=True, exist_ok=True)
    DB.write_text(json.dumps(db, ensure_ascii=False, indent=1), encoding="utf-8")
    DOC.write_text(write_doc(db), encoding="utf-8")
    classes: dict[str, int] = {}
    for m in db["models"].values():
        classes[m["class"]] = classes.get(m["class"], 0) + 1
    print(f"моделей: {len(db['models'])} | {classes}", flush=True)
    print(f"база: {DB.relative_to(ROOT)}", flush=True)
    print(f"документ: {DOC.relative_to(ROOT)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
