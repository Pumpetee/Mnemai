"""Which models of a provider go on top: the current good ones first, old and special-purpose ones last.

Providers list everything they have, alphabetically or by date: «chatgpt-image-latest», «gpt-3.5-turbo-0125» and
text-to-speech models sit next to the ones people want. The menu shows the top few of each provider; the rest stay
behind «Все модели», with the old ones at the very end. Nothing here names a «best» model by hand: the order comes
from how new a model is (the provider's own date where it gives one) and how big it is (mini, flash, nano are lighter).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

# not a chat model at all, an outdated generation, a dated snapshot of a model that also has a plain name, or a model
# the chat endpoint does not serve (Responses-only, research agents)
_OLD = re.compile(
    r"embed|tts|whisper|transcri|audio|realtime|speech|image|dall-e|imagen|veo|moderation|search|computer-use|"
    r"davinci|babbage|instruct|codex|deep-research|robotics|aqa|learnlm|"
    r"(^|/)gpt-3\.5|(^|/)gpt-4(?![.o])|(^|/)o1(-mini|-preview)?$|(^|/)chatgpt-4o|"
    r"(^|[-/])claude-(instant|2|3)(?!\.7|-7)|"
    r"-\d{4}-\d{2}-\d{2}$|-\d{4}$|-\d{3}$|-exp(-\d+)?$|-preview-\d{2}-\d{2}$|(^|/)gemma|(^|/)(gpt-\d[\w.]*|o\d)-pro$",
    re.I,
)
_LIGHT = re.compile(r"(?<![a-z])mini|flash|haiku|small|fast", re.I)  # not the «mini» inside «gemini»
_LIGHTER = re.compile(r"nano|lite|tiny", re.I)
# OpenRouter offers hundreds of models from everyone: the well-known makers go first
_KNOWN = ("anthropic/", "openai/", "google/", "deepseek/", "x-ai/", "mistralai/", "qwen/", "meta-llama/", "moonshotai/")


def old(mid: str) -> bool:
    return bool(_OLD.search(mid or ""))


def _version(mid: str) -> float:
    """A rough «how new» from the name when the provider gives no date: gpt-5.1 > gpt-4o, gemini-2.5 > gemini-2.0,
    claude-opus-4-1-20250805 → its date."""
    d = re.search(r"(20\d{2})(\d{2})(\d{2})", mid)
    if d:
        return float(d.group(0))
    m = re.search(r"(\d+)(?:[.-](\d))?(?!\d)", mid.split("/")[-1])
    return float(f"{m.group(1)}.{m.group(2) or 0}") if m else 0.0


def rank(pid: str, ids: list[str], created: dict | None = None) -> list[str]:
    """ids ordered: good ones by tier (full, light, lighter) and newness, then the old ones."""
    created = created or {}
    if pid in ("local", "ollama", "strata", "claude_code", "codex", "opencode_go", "yandex"):
        return list(ids)  # what the owner installed, or a fixed short list: kept as it is

    def key(mid: str):
        tier = 2 if _LIGHTER.search(mid) else 1 if _LIGHT.search(mid) else 0
        when = float(created.get(mid) or 0) or _version(mid)
        known = 0 if pid != "openrouter" or mid.startswith(_KNOWN) else 1
        return (old(mid), known, tier, -when, mid)

    return sorted(dict.fromkeys(i for i in ids if i), key=key)


# ---------------------------------------------------------------- one model, many sellers

# a model id may carry an aggregator/vendor prefix («anthropic/claude-opus-4.5») and a dated snapshot suffix;
# the canonical form is the bare model name the same everywhere
_VENDORS = {
    "anthropic",
    "openai",
    "google",
    "gemini",
    "deepseek",
    "x-ai",
    "mistralai",
    "qwen",
    "meta-llama",
    "moonshotai",
    "amazon",
    "microsoft",
    "cohere",
    "ai21",
    "perplexity",
    "nvidia",
    "nousresearch",
    "openrouter",
    "models",
    "liquid",
    "minimax",
    "zhipu",
    "alibaba",
    "baidu",
}
# the makers whose models are known well enough to run tools reliably; an unknown vendor may only take the
# cheapest «Быстро» steps while a known model is connected
_KNOWN_VENDORS = {
    "anthropic",
    "openai",
    "google",
    "gemini",
    "deepseek",
    "qwen",
    "mistralai",
    "mistral",
    "meta-llama",
    "x-ai",
    "moonshotai",
    "cohere",
    "amazon",
    "nvidia",
    "microsoft",
    "perplexity",
    "ai21",
    "zhipu",
    "alibaba",
    "baidu",
    "minimax",
}
_VERSION_DASH = re.compile(r"(?<=\d)[.-](\d)(?!\d)")  # claude-opus-4-5 = claude-opus-4.5, not llama-3.3-70b


_DB: dict | None = None


def _db() -> dict:
    """The generated model cards (tools/fetch_model_cards.py): descriptions, classes, roles, benchmarks."""
    global _DB
    if _DB is None:
        try:
            from pathlib import Path

            path = Path(__file__).resolve().parents[1] / "knowledge" / "models_db.json"
            _DB = (json.loads(path.read_text(encoding="utf-8")).get("models") or {}) if path.exists() else {}
        except Exception:  # noqa: BLE001 — a missing or broken base must not break model selection
            _DB = {}
    return _DB


def card(mid: str) -> dict:
    """The model card by a provider id or a canonical id, or an empty dict when the base does not know it."""
    db = _db()
    key = canonical(mid)
    return db.get(key) or db.get(str(mid or "").lower()) or {}


def canonical(mid: str) -> str:
    """The same model sold by different aggregators collapses to one id: case, vendor prefix, version separators
    and the catalog's aliases are all normalized away."""
    mid = (mid or "").strip().lower().replace("\\", "/")
    mid = mid.removeprefix("models/").removeprefix("openrouter/").removeprefix("openrouter:")
    free = ""
    if mid.endswith(":free"):
        mid, free = mid[: -len(":free")], ":free"
    parts = [p for p in mid.split("/") if p]
    if parts and parts[0] in _VENDORS:
        parts = parts[1:]
    mid = "/".join(parts) or mid
    mid = _VERSION_DASH.sub(r".\1", mid)
    mid = _aliases().get(mid, mid)
    return mid + free


# a quality class by family and name; the price is the fallback only for names the catalog does not know
_SPECIAL_RE = re.compile(
    r"extract|summariz|embed|tts|stt|whisper|audio|speech|image|dall-e|imagen|veo|sora|coder|"
    r"moderation|rerank|sentiment|translate|ocr|guard|safety",
    re.I,
)
_TOP_RE = re.compile(
    r"opus|(^|[-/])gpt-5(?![-.]?(?:mini|nano))|(^|[-/])o3(?![-.]?mini)|(^|[-/])o4(?![-.]?mini)|"
    r"gemini[- ]?2\.5[- ]?pro|gemini[- ]?3[- ]?pro|qwen-max|deepseek[-/.a-z0-9]*-pro",
    re.I,
)
_STRONG_RE = re.compile(
    r"sonnet|gpt-4o(?![-.]?mini)|(^|[-/])gpt-4\.1(?![-.]?(?:mini|nano))|gpt-5[-.]?(?:mini|nano)|"
    r"(^|[-/])o[34][-.]?mini|(^|[-/])o1(?![-.]?mini)|gemini[- ]?2\.[05][- ]?(?:pro|flash)|"
    r"gemini[- ]?2\.5[- ]?flash|deepseek-(?:reasoner|r1)|qwen2?\.5-(?:72b|32b|coder|plus|turbo|instruct)|"
    r"qwen3-(?:32b|235b|coder)|llama-3\.3-70b|llama-4|grok-[23](?![-.]?mini)|kimi-k2|mistral-large|"
    r"mistral-medium|command-a|nova-pro|glm-4\.5|ernie-4",
    re.I,
)
_CHEAP_RE = re.compile(
    r"nano|lite|tiny|(^|[-/])gpt-3\.5|gemma-3-(?:1b|4b)|phi-3|llama-3\.2(?!.*90b)|smol|granite-3|aion-3\.5",
    re.I,
)
_MEDIUM_RE = re.compile(
    r"mini|flash|haiku|gemma-3-27b|gemma-2|deepseek-chat|gpt-4\.1[-.]?(?:mini|nano)|gpt-4o[-.]?mini|"
    r"mistral-small|mistral-nemo|grok-[23][-.]?mini|nova-(?:lite|micro|pro)|phi-4|jamba|aya|command-r|"
    r"llama-3\.[12]",
    re.I,
)
_CLASSES = ("special", "cheap", "medium", "strong", "top")
CLASS_RANK = {name: i for i, name in enumerate(_CLASSES)}

_catalog_cache: dict | None = None
_aliases_cache: dict[str, str] | None = None


def _catalog() -> dict:
    global _catalog_cache
    if _catalog_cache is None:
        path = Path(__file__).resolve().parents[1] / "knowledge" / "models.json"
        try:
            _catalog_cache = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _catalog_cache = {}
    return _catalog_cache


def _aliases() -> dict[str, str]:
    """alias → canonical, from the catalog (both directions: the key itself and its aliases)."""
    global _aliases_cache
    if _aliases_cache is None:
        _aliases_cache = {}
        for name, entry in (_catalog().get("models") or {}).items():
            _aliases_cache[name] = name
            for alias in entry.get("aliases") or []:
                _aliases_cache[str(alias).lower()] = name
    return _aliases_cache


def known(mid: str) -> bool:
    """The model is known: named in the catalog, or made by a vendor whose models are known to handle tools."""
    name = canonical(mid)
    if name in (_catalog().get("models") or {}):
        return True
    vendor = name.split("/", 1)[0]
    return vendor in _KNOWN_VENDORS


def klass(mid: str, price_hint: float | None = None) -> str:
    """ "top"|"strong"|"medium"|"cheap"|"special": the catalog's hand-picked class first, then the family/name
    heuristics, and only for a name nobody recognized — the price."""
    name = canonical(mid)
    entry = (_catalog().get("models") or {}).get(name)
    card_entry = _db().get(name) or {}
    # the generated base carries benchmark-based classes: it wins, except for the hand-picked «special» helpers
    if card_entry.get("class") in _CLASSES and card_entry.get("class") != "special":
        return card_entry["class"]
    if entry and entry.get("class") in _CLASSES:
        return entry["class"]
    if card_entry.get("class") in _CLASSES:
        return card_entry["class"]
    if _SPECIAL_RE.search(name):
        return "special"
    if _TOP_RE.search(name):
        return "top"
    if _STRONG_RE.search(name):
        return "strong"
    if _CHEAP_RE.search(name):
        return "cheap"
    if _MEDIUM_RE.search(name):
        return "medium"
    if price_hint is not None:
        price = float(price_hint)
        if price <= 0.5:
            return "cheap"
        if price <= 6:
            return "medium"
        if price <= 30:
            return "strong"
        return "top"
    return "medium"


def strengths(mid: str) -> list[str]:
    """The tags from the model card: reasoning/coding/vision/tools/long-context/… (empty when unknown)."""
    return list(card(mid).get("strengths") or [])


def aa(mid: str) -> dict:
    """Artificial Analysis metrics from the card: intelligence/coding/agentic/math (empty when unknown)."""
    return dict(card(mid).get("aa") or {})
