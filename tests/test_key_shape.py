"""Ключ от другого сервиса: Mnemai должна сказать это сразу, а не «не принял ключ» после запроса."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mnema.chat import providers as PR  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import Vault  # noqa: E402


def _vault() -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    return v


class KeyShape(unittest.TestCase):
    def test_openrouter_key_in_the_deepseek_field(self):
        hint = PR.key_problem("deepseek", "sk-or-v1-0123456789abcdef")
        self.assertIsNotNone(hint)
        self.assertIn("OpenRouter", hint)
        self.assertIn("platform.deepseek.com", hint)

    def test_deepseek_key_looks_right(self):
        self.assertIsNone(PR.key_problem("deepseek", "sk-0123456789abcdef"))

    def test_openrouter_field_wants_its_own_prefix(self):
        hint = PR.key_problem("openrouter", "sk-0123456789abcdef")
        self.assertIn("sk-or-", hint or "")

    def test_anthropic_key_in_gemini_field(self):
        hint = PR.key_problem("gemini", "sk-ant-api03-0123456789")
        self.assertIn("Anthropic", hint or "")

    def test_empty_key_is_not_a_shape_problem(self):
        self.assertIsNone(PR.key_problem("deepseek", ""))


class CheckWithoutNetwork(unittest.TestCase):
    def test_check_reports_the_shape_before_knocking_on_the_api(self):
        v = _vault()
        PR.save(v, "deepseek", key="sk-or-v1-0123456789abcdef")  # ключ OpenRouter в поле DeepSeek
        with patch("urllib.request.urlopen") as knocked:  # сети быть не должно
            result = PR.check(v, "deepseek")
        self.assertFalse(result["ok"])
        self.assertIn("OpenRouter", result["error"])
        knocked.assert_not_called()
        status = {p["id"]: p for p in PR.status(v)}
        self.assertFalse(status["deepseek"]["ready"])
        self.assertIn("OpenRouter", status["deepseek"]["problem"])

    def test_a_right_shaped_key_goes_to_the_api(self):
        v = _vault()
        PR.save(v, "deepseek", key="sk-0123456789abcdef")
        self.assertIsNone(PR.key_problem("deepseek", PR.key_of(v, "deepseek")))


if __name__ == "__main__":
    unittest.main()
