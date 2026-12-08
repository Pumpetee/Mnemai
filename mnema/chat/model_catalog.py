"""Каталог качества моделей, независимый от провайдера.

Одна и та же модель (канонический id) может продаваться разными агрегаторами (OpenRouter, будущие Requesty и
т.п.) по разным ценам. Каталог собирает все готовые предложения, сводит их к каноническим моделям с классом
качества (top/strong/medium/cheap/special — из mnema/chat/model_rank.klass) и умеет выбирать: нужный класс →
фильтры (инструменты, контекст) → самое дешёвое предложение этой модели среди подключённых агрегаторов.

Точные цены берутся из метаданных провайдера (OpenRouter отдаёт их публично), у остальных — ориентир по имени
модели; локальные модели бесплатны. Метрики инструментов и контекста: OpenRouter отдаёт по каждой модели
(supported_parameters, context_length), остальные провайдеры покрываются значениями по умолчанию из
knowledge/models.json.
"""

from __future__ import annotations

from ..vault import Vault
from . import model_rank as MR
from . import providers as PR

CLASSES = ("special", "cheap", "medium", "strong", "top")
CLASS_RANK = MR.CLASS_RANK  # higher is better: special=0 … top=4
# want → the classes a step of that quality may take (planner._pick)
LADDERS: dict[int, set[str]] = {1: {"cheap", "medium"}, 2: {"medium", "strong"}, 3: {"strong", "top"}}
FREE = {"local", "ollama", "strata"}  # runs on this computer: no token price

# Провайдеры, чьи модели продаются «набором» (подписка/CLI), в базе описаний не перечислены поимённо:
# их способности известны по семейству. Без этого Claude по подписке, Codex и OpenCode Go выпадали из выбора
# мастера авторемонта и из подбора схемы — метки coding/vision просто неоткуда было взять.
PROVIDER_STRENGTHS = {
    "claude_code": {"coding", "tools", "vision", "reasoning"},
    "codex": {"coding", "tools", "vision", "reasoning"},
    "opencode_go": {"coding", "tools", "reasoning"},
    "anthropic": {"coding", "tools", "vision"},
    "openai": {"coding", "tools", "vision"},
    "gemini": {"coding", "tools", "vision", "long-context"},
    "harness": {"tools", "reasoning"},
    "harness_api": {"tools", "reasoning"},
    "deepseek": {"tools", "reasoning"},
}

ROLE_HINTS = {
    "top": "критика/проверка/итог",
    "strong": "критика/проверка/итог",
    "medium": "черновик/разбор/рутина",
    "cheap": "простая рутина",
    "special": "узкие помощники",
}

# USD per 1M tokens: an approximate list price, only to compare offers with each other. The exact price is
# taken from the provider's metadata when it reported one; this table is the guide by model name otherwise.
_PRICE_IN_OUT = {
    "local": (0.0, 0.0),
    "ollama": (0.0, 0.0),
    "strata": (0.0, 0.0),
    "harness": (0.28, 0.42),
    "harness_api": (0.28, 0.42),
    "deepseek": (0.28, 0.42),
    "claude_code": (3.0, 15.0),
    "anthropic": (3.0, 15.0),
    "openai": (2.5, 10.0),
    "gemini": (0.3, 1.2),
    "openrouter": (0.6, 1.8),
    "yandex": (0.5, 1.5),
    "codex": (2.5, 10.0),
    "cursor": (2.5, 10.0),
    "opencode_go": (0.5, 1.5),
}


def guide_price(pid: str, name: str) -> tuple[float, float]:
    """The price by the provider and the model name, when the provider reported no exact one."""
    name = (name or "").lower()
    if pid == "claude_code":
        if "haiku" in name:
            return (1.0, 5.0)
        if "opus" in name:
            return (15.0, 75.0)
        return (3.0, 15.0)
    if pid in ("harness", "deepseek"):
        return (1.0, 3.0) if "pro" in name else (0.28, 0.42)
    if pid == "openrouter":
        if "extract" in name or "summarize" in name:
            return (0.001, 0.001)
        if "lite" in name or "nano" in name or "tiny" in name:
            return (0.05, 0.1)
        if "mini" in name or "flash" in name:
            return (0.2, 0.8)
        if "opus" in name:
            return (15.0, 75.0)
        if "haiku" in name:
            return (1.0, 5.0)
        if "sonnet" in name:
            return (3.0, 15.0)
        if "gemini" in name:
            return (0.3, 1.2)
        if "gpt" in name:
            return (2.5, 10.0)
        if "aion-3.5" in name:
            return (1.0, 3.0)
        return (0.6, 1.8)
    return _PRICE_IN_OUT.get(pid, (1.0, 3.0))


def _defaults(pid: str) -> dict:
    return (MR._catalog().get("providers") or {}).get(pid) or {}


def offers(vault: Vault) -> list[dict]:
    """Every model that can answer right now, one row per seller:
    provider, pid, model («pid:model»), canonical, klass, name, price_in/out, ctx, tools, free, old."""
    out: list[dict] = []
    for p in PR.status(vault):
        if not p.get("ready"):
            continue
        pid = p["id"]
        defaults = _defaults(pid)
        for m in p.get("models") or []:
            mid = m.get("id")
            if not mid:
                continue
            name = m.get("name") or mid
            pin = m.get("price_in")
            pout = m.get("price_out")
            if pin is None or pout is None:
                pin, pout = guide_price(pid, name)
            pin, pout = float(pin), float(pout)
            ctx = m.get("ctx")
            if ctx is None:
                ctx = defaults.get("ctx") or 0
            tools = m.get("tools")
            if tools is None:
                tools = bool(defaults.get("tools"))
            out.append(
                {
                    "provider": p.get("name") or pid,
                    "pid": pid,
                    "model": f"{pid}:{mid}",
                    "canonical": MR.canonical(mid),
                    "klass": MR.klass(mid, price_hint=pin + pout),
                    "name": name,
                    "price_in": pin,
                    "price_out": pout,
                    "ctx": int(ctx or 0),
                    "tools": bool(tools),
                    "free": pid in FREE,
                    "old": bool(m.get("old")),
                    # способности модели: карточка из базы + известные способности её семейства
                    "strengths": sorted(set(MR.strengths(mid)) | set(PROVIDER_STRENGTHS.get(pid) or ())),
                    "aa": MR.aa(mid),
                }
            )
    return out


def _cheapest(rows: list[dict]) -> dict:
    """The cheapest offer (one row already per canonical model, by the caller's choice)."""
    return min(rows, key=lambda r: (r["price_in"] + r["price_out"], r["name"].lower()))


def _price_key(r: dict) -> tuple:
    return (r["price_in"] + r["price_out"], CLASS_RANK.get(r.get("klass"), 2), r["name"].lower())


def best(
    vault: Vault,
    klass_ladder: set[str] | list[str],
    need_tools: bool = True,
    need_ctx: int = 0,
    estimate_cost: float | None = None,
) -> dict | None:
    """One model for a step: among the offers of the wanted classes (or a better class), with tools and enough
    context — per canonical model the cheapest offer, then the best by class first and price second.

    estimate_cost is reserved for the future budget-aware choice and does not change the order yet."""
    del estimate_cost  # the choice stays «class, then price» — the parameter is for the budget-aware step later
    ladder = {str(c) for c in klass_ladder} if isinstance(klass_ladder, (list, tuple, set)) else {str(klass_ladder)}
    rows = [
        r
        for r in offers(vault)
        if CLASS_RANK.get(r.get("klass"), 0) >= min((CLASS_RANK.get(c, 2) for c in ladder), default=2)
        and (not need_tools or r["tools"])
        and int(r.get("ctx") or 0) >= int(need_ctx or 0)
    ]
    if not rows:
        return None
    per_model: dict[str, list[dict]] = {}
    for r in rows:
        per_model.setdefault(r["canonical"], []).append(r)
    cheapest = [_cheapest(group) for group in per_model.values()]
    return max(
        cheapest,
        key=lambda r: (
            CLASS_RANK.get(r.get("klass"), 0),
            (r.get("aa") or {}).get("intelligence") or 0,  # measured quality first
            -(r["price_in"] + r["price_out"]),
        ),
    )


def compare(canonical: str, vault: Vault) -> list[dict]:
    """All offers of one canonical model, cheapest first — for the future UI «дешевле у X»."""
    rows = [r for r in offers(vault) if r["canonical"] == MR.canonical(canonical)]
    rows.sort(key=_price_key)
    return [
        {
            "provider": r["provider"],
            "pid": r["pid"],
            "model": r["model"],
            "price_in": r["price_in"],
            "price_out": r["price_out"],
            "free": r["free"],
            "ctx": r["ctx"],
            "tools": r["tools"],
        }
        for r in rows
    ]


def _money(v: float) -> str:
    if v <= 0:
        return "$0"
    return f"${v:.4f}" if v < 0.01 else f"${v:.2f}"


# how many models of each class the planner sees: a handful of the best-known of every class beats a wall of
# obscure mid-price models, and the cheap routine band stays short
PROMPT_PER_CLASS = {"top": 6, "strong": 8, "medium": 6, "cheap": 4}
PROMPT_UNKNOWN_PER_CLASS = 2  # an obscure vendor entry is noise: two per class are enough to believe the market


def _known(canonical: str) -> bool:
    """The model is in the hand-kept catalog: a real family the owner knows, not an unknown vendor entry."""
    return canonical in (MR._catalog().get("models") or {})


def for_prompt(vault: Vault, limit: int = 24) -> str:
    """A compact listing for the planner prompt: the strong classes first, a few of every class, known families
    before unknown ones, every line with the price and the roles the model suits — never alphabetical junk."""
    per_model: dict[str, list[dict]] = {}
    for r in offers(vault):
        if r["klass"] == "special":
            continue  # extract/summarize/… are not general executors and only confuse the planner
        per_model.setdefault(r["canonical"], []).append(r)
    cheapest = [_cheapest(group) for group in per_model.values()]
    by_class: dict[str, list[dict]] = {}
    for r in cheapest:
        by_class.setdefault(r["klass"], []).append(r)
    lines = []
    for klass in ("top", "strong", "medium", "cheap"):
        group = by_class.get(klass) or []
        group.sort(key=lambda r: (not _known(r["canonical"]), r["price_in"] + r["price_out"]))
        shown, unknown = 0, 0
        for r in group:
            if not _known(r["canonical"]):
                if unknown >= PROMPT_UNKNOWN_PER_CLASS:
                    continue  # a couple of unknown models is enough to see the market; the rest would be noise
                unknown += 1
            shown += 1
            roles = ROLE_HINTS.get(klass, "")
            tags = [t for t in (r.get("strengths") or []) if t in ("reasoning", "coding", "vision", "tools", "agentic")]
            iq = (r.get("aa") or {}).get("intelligence")
            extra = f" — IQ {iq}" if iq else ""
            extra += f" — сильные: {', '.join(tags)}" if tags else ""
            lines.append(
                f"- {r['model']} — {r['name']} — класс {klass} — "
                f"{_money(r['price_in'])}/{_money(r['price_out'])} за 1M — роли: {roles}{extra}"
            )
            if shown >= PROMPT_PER_CLASS.get(klass, 4) or len(lines) >= limit:
                break
        if len(lines) >= limit:
            return "\n".join(lines)
    return "\n".join(lines)
