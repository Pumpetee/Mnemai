"""Каталог качества моделей: канонический id один на всех агрегаторов, класс по каталогу/имени/цене, выбор
шага — нужный класс → фильтры (инструменты, контекст) → самое дешёвое предложение этой модели среди
подключённых агрегаторов."""

import os
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())

from mnema.chat import model_catalog as MC, model_rank as MR, planner as PL, providers as PR  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import Vault  # noqa: E402


def _vault() -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    return v


# одна и та же модель продаётся тремя способами: OpenRouter двумя id (новым и старым написанием) и Requesty
TWO_AGGREGATORS = [
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "ready": True,
        "models": [
            {
                "id": "anthropic/claude-opus-4.5",
                "name": "anthropic/claude-opus-4.5",
                "price_in": 5.0,
                "price_out": 25.0,
                "ctx": 200000,
                "tools": True,
            },
            {
                "id": "anthropic/claude-opus-4-5",
                "name": "claude-opus-4-5",
                "price_in": 15.0,
                "price_out": 75.0,
                "ctx": 200000,
                "tools": True,
            },
        ],
    },
    {
        "id": "harness",
        "name": "DeepSeek Harness",
        "ready": True,
        "models": [{"id": "deepseek-flash", "name": "deepseek-flash"}],
    },
    {
        "id": "requesty",
        "name": "Requesty",
        "ready": True,
        "models": [
            {
                "id": "claude-opus-4.5",
                "name": "Claude Opus 4.5",
                "price_in": 3.0,
                "price_out": 15.0,
                "ctx": 200000,
                "tools": True,
            }
        ],
    },
]


class CanonicalId(unittest.TestCase):
    def test_vendor_case_and_version_normalize_to_one_id(self):
        self.assertEqual(MR.canonical("anthropic/claude-opus-4.5"), "claude-opus-4.5")
        self.assertEqual(MR.canonical("Claude-Opus-4-5"), "claude-opus-4.5")
        self.assertEqual(MR.canonical("openrouter:anthropic/claude-opus-4-5"), "claude-opus-4.5")
        self.assertEqual(MR.canonical("models/anthropic/claude-opus-4.5"), "claude-opus-4.5")

    def test_versions_normalize_but_parameter_sizes_do_not(self):
        self.assertEqual(MR.canonical("claude-opus-4-1"), "claude-opus-4.1")
        self.assertEqual(MR.canonical("meta-llama/llama-3.3-70b"), "llama-3.3-70b")  # 70b — не версия

    def test_free_variant_stays_its_own_offer(self):
        self.assertEqual(MR.canonical("deepseek/deepseek-chat:free"), "deepseek-chat:free")

    def test_catalog_aliases_collapse(self):
        self.assertEqual(MR.canonical("scaledown/extract"), "scaledown-extract")
        self.assertEqual(MR.canonical("summarize"), "scaledown-summarize")


class QualityClass(unittest.TestCase):
    def test_classes_come_from_the_measured_base(self):
        # the generated base (tools/fetch_model_cards.py) carries Artificial Analysis classes: the benchmark wins
        card = MR.card("anthropic/claude-opus-5")
        if card:
            self.assertEqual(MR.klass("anthropic/claude-opus-5"), card["class"])
        self.assertEqual(MR.klass("anthropic/claude-sonnet-4.5"), "strong")
        self.assertEqual(MR.klass("deepseek-flash"), "medium")
        self.assertEqual(MR.klass("gemini-2.0-flash-lite"), "cheap")
        self.assertEqual(MR.klass("scaledown/extract"), "special")
        self.assertEqual(MR.klass("qwen/qwen3-coder"), "special")

    def test_unknown_names_fall_back_to_the_price(self):
        self.assertEqual(MR.klass("mystery-model"), "medium")  # цены нет — средний класс по умолчанию
        self.assertEqual(MR.klass("mystery-model", price_hint=0.1), "cheap")
        self.assertEqual(MR.klass("mystery-model", price_hint=4.0), "medium")
        self.assertEqual(MR.klass("mystery-model", price_hint=20.0), "strong")
        self.assertEqual(MR.klass("mystery-model", price_hint=100.0), "top")


class OffersAcrossAggregators(unittest.TestCase):
    def test_one_model_from_three_sellers_has_one_canonical(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: TWO_AGGREGATORS):
            offers = MC.offers(v)
        opus = [o for o in offers if o["canonical"] == "claude-opus-4.5"]
        self.assertEqual(len(opus), 3)  # OpenRouter (два написания) + Requesty
        self.assertTrue(all(o["klass"] == "top" for o in opus))

    def test_offer_metadata_and_defaults(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: TWO_AGGREGATORS):
            by = {o["model"]: o for o in MC.offers(v)}
        self.assertEqual(by["openrouter:anthropic/claude-opus-4.5"]["ctx"], 200000)
        self.assertTrue(by["openrouter:anthropic/claude-opus-4.5"]["tools"])
        # провайдер без метаданных: значения по умолчанию из каталога
        self.assertTrue(by["harness:deepseek-flash"]["tools"])
        self.assertEqual(by["harness:deepseek-flash"]["ctx"], 65536)
        self.assertFalse(by["harness:deepseek-flash"]["free"])
        self.assertGreater(by["harness:deepseek-flash"]["price_in"], 0)

    def test_best_takes_the_cheapest_offer_of_the_class(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: TWO_AGGREGATORS):
            row = MC.best(v, {"strong", "top"})
        self.assertEqual(row["model"], "requesty:claude-opus-4.5")  # 3/15 против 5/25 и 15/75

    def test_best_skips_models_without_tools(self):
        v = _vault()
        status = [
            {
                "id": "openrouter",
                "name": "OpenRouter",
                "ready": True,
                "models": [
                    {
                        "id": "anthropic/claude-opus-4.5",
                        "name": "anthropic/claude-opus-4.5",
                        "price_in": 1.0,
                        "price_out": 1.0,
                        "ctx": 1000,
                        "tools": False,
                    }
                ],
            }
        ]
        with patch.object(PR, "status", lambda vault: status):
            self.assertIsNone(MC.best(v, {"top"}, need_tools=True))  # без инструментов в исполнители не берётся
            self.assertIsNotNone(MC.best(v, {"top"}, need_tools=False))

    def test_best_requires_enough_context(self):
        v = _vault()
        status = [
            {
                "id": "openrouter",
                "name": "OpenRouter",
                "ready": True,
                "models": [
                    {
                        "id": "anthropic/claude-opus-4.5",
                        "name": "anthropic/claude-opus-4.5",
                        "price_in": 1.0,
                        "price_out": 1.0,
                        "ctx": 4000,
                        "tools": True,
                    }
                ],
            }
        ]
        with patch.object(PR, "status", lambda vault: status):
            self.assertIsNone(MC.best(v, {"top"}, need_ctx=8000))
            self.assertIsNotNone(MC.best(v, {"top"}, need_ctx=4000))

    def test_compare_lists_the_offers_cheapest_first(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: TWO_AGGREGATORS):
            offers = MC.compare("claude-opus-4.5", v)
        self.assertEqual(
            [o["model"] for o in offers],
            [
                "requesty:claude-opus-4.5",
                "openrouter:anthropic/claude-opus-4.5",
                "openrouter:anthropic/claude-opus-4-5",
            ],
        )


class PromptListing(unittest.TestCase):
    def _big_catalog(self) -> list[dict]:
        rows = [
            {"id": "zzz/model-%03d" % i, "name": "zzz/model-%03d" % i, "price_in": 0.6, "price_out": 1.8}
            for i in range(390)
        ]
        rows += [
            {
                "id": "anthropic/claude-opus-4.5",
                "name": "anthropic/claude-opus-4.5",
                "price_in": 5.0,
                "price_out": 25.0,
            },
            {"id": "aaa/first-alphabetical", "name": "aaa/first-alphabetical", "price_in": 0.6, "price_out": 1.8},
        ]
        return [{"id": "openrouter", "name": "OpenRouter", "ready": True, "models": rows}]

    def test_strong_models_first_not_alphabetical_junk(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: self._big_catalog()):
            listing = MC.for_prompt(v)
        lines = listing.splitlines()
        self.assertLessEqual(len(lines), 24)
        self.assertIn("claude-opus-4.5", lines[0])  # топовая модель первой, а не «aaa/…»
        self.assertNotIn("aaa/first-alphabetical", lines[0])
        self.assertTrue(any("класс top" in line for line in lines))
        self.assertTrue(any("класс medium" in line for line in lines))

    def test_propose_uses_the_catalog_listing_and_the_only_from_list_rule(self):
        v = _vault()
        captured = {}

        def fake_complete(vault, pid, mname, system, messages, **kw):
            captured["system"] = system
            raise RuntimeError("нет сети")  # упавший планировщик → встроенные схемы

        with (
            patch.object(PR, "status", lambda vault: TWO_AGGREGATORS),
            patch.object(PR, "complete", side_effect=fake_complete),
            patch.object(PL, "_memory", lambda vault, pid: ""),
            patch.object(PL, "_history", lambda vault, cid: []),
        ):
            plans = PL.propose(v, "Сделай отчёт")
        self.assertEqual(len(plans), 4)
        system = captured["system"]
        self.assertIn("выбирай исполнителей только из этого списка", system)
        self.assertIn("класс top", system)  # листинг каталога, а не первые 40 по алфавиту
        self.assertIn("requesty:claude-opus-4.5", system)
        self.assertIn("harness:deepseek-flash", system)


class PlannerPicksCheapestOffer(unittest.TestCase):
    def test_pick_takes_the_cheaper_aggregator_for_the_same_model(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: TWO_AGGREGATORS):
            rows = PL.available(v)
        want_top = PL._pick(rows, 3, set())
        self.assertEqual(want_top["model"], "requesty:claude-opus-4.5")
        self.assertEqual(want_top["klass"], "top")
        want_medium = PL._pick(rows, 2, set())
        self.assertEqual(want_medium["model"], "harness:deepseek-flash")  # medium — самый дешёвый в лестнице

    def test_available_rows_carry_class_and_canonical(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: TWO_AGGREGATORS):
            rows = PL.available(v)
        by = {r["model"]: r for r in rows}
        self.assertEqual(by["requesty:claude-opus-4.5"]["canonical"], "claude-opus-4.5")
        self.assertEqual(by["requesty:claude-opus-4.5"]["klass"], "top")
        self.assertEqual(by["harness:deepseek-flash"]["klass"], "medium")
        self.assertEqual(by["harness:deepseek-flash"]["tier"], 2)


class ProviderMeta(unittest.TestCase):
    def test_fetch_openrouter_stores_ctx_and_tools(self):
        v = _vault()
        data = [
            {
                "id": "models/anthropic/claude-opus-4.5",
                "created": 1700000000,
                "pricing": {"prompt": "0.000015", "completion": "0.000075"},
                "context_length": 200000,
                "supported_parameters": ["tools", "reasoning"],
            },
            {  # метаданных нет: в meta не пишется — действует умолчание из каталога
                "id": "models/qwen/qwen3-coder",
                "created": 1700000001,
                "pricing": {"prompt": "0.0000002", "completion": "0.0000008"},
            },
        ]

        def fake_get(url, headers):
            if url.endswith("/key"):
                raise urllib.error.HTTPError(url, 402, "Payment Required", {}, None)
            return {"data": data}

        with patch.object(PR, "_get", side_effect=fake_get), patch.object(PR, "key_of", return_value="sk-test"):
            with self.assertRaises(urllib.error.HTTPError):
                PR.fetch_models(v, "openrouter")
        meta = PR.load(v)["openrouter"]["meta"]
        self.assertEqual(meta["anthropic/claude-opus-4.5"], {"ctx": 200000, "tools": True})
        self.assertNotIn("qwen/qwen3-coder", meta)

    def test_status_exposes_ctx_and_tools(self):
        v = _vault()
        PR.save(
            v,
            "openrouter",
            models=["anthropic/claude-opus-4.5"],
            meta={"anthropic/claude-opus-4.5": {"ctx": 200000, "tools": False}},
        )
        with patch.object(PR, "key_of", return_value="sk-test"):
            p = next(x for x in PR.status(v) if x["id"] == "openrouter")
        m = p["models"][0]
        self.assertEqual(m["ctx"], 200000)
        self.assertFalse(m["tools"])


if __name__ == "__main__":
    unittest.main()
