"""База описаний моделей: класс по бенчмарку, сильные стороны и учёт в выборе исполнителя."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mnema.chat import model_catalog as MC  # noqa: E402
from mnema.chat import model_rank as MR  # noqa: E402


class Database(unittest.TestCase):
    def test_base_is_present_and_complete(self):
        path = ROOT / "mnema" / "knowledge" / "models_db.json"
        self.assertTrue(path.exists(), "нет базы моделей: запусти tools/fetch_model_cards.py")
        db = json.loads(path.read_text(encoding="utf-8"))
        models = db.get("models") or {}
        self.assertGreater(len(models), 300)
        sample = next(iter(models.values()))
        for key in ("class", "roles", "context", "tools", "price_in", "price_out", "strengths"):
            self.assertIn(key, sample)

    def test_card_and_strengths(self):
        card = MR.card("anthropic/claude-opus-5.5")
        self.assertTrue(card, "карточка известной модели должна быть в базе")
        self.assertIn(card["class"], ("top", "strong"))
        self.assertIn("tools" if card.get("tools") else "long-context", card.get("strengths") or [])
        self.assertIsInstance(MR.strengths("anthropic/claude-opus-5.5"), list)
        self.assertIn("intelligence", MR.aa("anthropic/claude-opus-5.5"))

    def test_unknown_model_has_no_card(self):
        self.assertEqual(MR.card("mystery-model"), {})
        self.assertEqual(MR.strengths("mystery-model"), [])
        self.assertEqual(MR.aa("mystery-model"), {})

    def test_benchmark_class_beats_the_name(self):
        db = json.loads((ROOT / "mnema" / "knowledge" / "models_db.json").read_text(encoding="utf-8"))["models"]
        measured = [
            key
            for key, card in db.items()
            if card.get("aa") and card.get("class") in ("top", "strong", "medium", "cheap")
        ]
        self.assertTrue(measured)
        for key in measured[:40]:
            self.assertEqual(MR.klass(key), db[key]["class"], f"класс {key} должен быть из бенчмарка")

    def test_offers_carry_strengths_and_benchmarks(self):
        from unittest.mock import patch

        from mnema.chat import providers as PR

        status = [
            {
                "id": "openrouter",
                "name": "OpenRouter",
                "ready": True,
                "models": [
                    {"id": "anthropic/claude-opus-5.5", "name": "Claude Opus 5.5"},
                    {"id": "scaledown/extract", "name": "scaledown/extract"},
                ],
            }
        ]
        with (
            patch.object(PR, "status", lambda vault: status),
            patch.object(MC, "guide_price", lambda pid, name: (1.0, 2.0)),
        ):
            rows = MC.offers(None)
        opus = next(r for r in rows if "opus" in r["model"])
        self.assertTrue(opus["strengths"])
        self.assertIn("intelligence", opus["aa"])
        self.assertEqual(opus["klass"], "top")
        extract = next(r for r in rows if "extract" in r["model"])
        self.assertEqual(extract["klass"], "special")

    def test_prompt_listing_names_the_strengths(self):
        from unittest.mock import patch

        from mnema.chat import providers as PR

        status = [
            {
                "id": "openrouter",
                "name": "OpenRouter",
                "ready": True,
                "models": [{"id": "anthropic/claude-opus-5.5", "name": "Claude Opus 5.5"}],
            }
        ]
        with (
            patch.object(PR, "status", lambda vault: status),
            patch.object(MC, "guide_price", lambda pid, name: (1.0, 2.0)),
        ):
            text = MC.for_prompt(None, limit=8)
        self.assertIn("IQ", text)
        self.assertIn("сильные", text)


if __name__ == "__main__":
    unittest.main()
