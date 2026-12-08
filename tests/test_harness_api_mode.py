"""DeepSeek Harness: два равноправных пункта в списке моделей — по входу в аккаунт и по ключу API."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mnema.agent import profile as P  # noqa: E402
from mnema.chat import providers as PR  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import Vault  # noqa: E402


def _vault() -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    P.save(v, {"subscriptions_on": True})  # «Подключить подписки» нажата — пункты harness видны
    return v


class TwoEntries(unittest.TestCase):
    def test_both_entries_exist_with_the_same_models(self):
        v = _vault()
        with (
            mock.patch.object(PR, "dsh_exe", return_value=True),
            mock.patch.object(PR, "harness_account_signed_in", return_value=True),
            mock.patch.object(PR, "harness_api_key", return_value="sk-0123456789abcdef"),
        ):
            status = {p["id"]: p for p in PR.status(v)}
        self.assertIn("harness", status)
        self.assertIn("harness_api", status)
        self.assertEqual([m["id"] for m in status["harness"]["models"]], ["deepseek-flash", "deepseek-v4-pro"])
        self.assertEqual(status["harness"]["models"], status["harness_api"]["models"])
        self.assertIn("аккаунт", status["harness"]["name"])
        self.assertIn("ключ", PR.PROVIDERS["harness_api"]["name"].lower())

    def test_account_entry_needs_the_sign_in(self):
        v = _vault()
        with (
            mock.patch.object(PR, "dsh_exe", return_value=True),
            mock.patch.object(PR, "harness_account_signed_in", return_value=False),
            mock.patch.object(PR, "harness_api_key", return_value=""),
        ):
            status = {p["id"]: p for p in PR.status(v)}
        self.assertFalse(status["harness"]["ready"])
        self.assertIn("вход", status["harness"]["problem"])

    def test_key_entry_needs_the_deepseek_key(self):
        v = _vault()
        with (
            mock.patch.object(PR, "dsh_exe", return_value=True),
            mock.patch.object(PR, "harness_account_signed_in", return_value=True),
            mock.patch.object(PR, "harness_api_key", return_value=""),
        ):
            status = {p["id"]: p for p in PR.status(v)}
        self.assertFalse(status["harness_api"]["ready"])
        self.assertIn("ключ", status["harness_api"]["problem"])
        self.assertTrue(status["harness"]["ready"])  # аккаунт работает независимо от ключа


class Dispatch(unittest.TestCase):
    """У каждого пункта свой способ, автоповтора нет; поведение одинаковое (тот же harness и промпт)."""

    def _capture(self, pid, key):
        seen = {}

        def fake(vault, model, system, messages, stop, usage, mode, api_key):
            seen.update(mode=mode, api_key=api_key, system=system)
            yield "ответ"

        v = _vault()
        with (
            mock.patch.object(PR, "harness_api_key", return_value=key),
            mock.patch.object(PR, "_stream_harness_mode", side_effect=fake),
        ):
            out = list(PR.stream(v, pid, "deepseek-flash", "система", [{"role": "user", "text": "привет"}]))
        return out, seen

    def test_account_entry_goes_by_the_account(self):
        out, seen = self._capture("harness", key="")
        self.assertEqual(out, ["ответ"])
        self.assertEqual(seen["mode"], "account")
        self.assertEqual(seen["api_key"], "")

    def test_key_entry_goes_by_the_api_key(self):
        out, seen = self._capture("harness_api", key="sk-0123456789abcdef")
        self.assertEqual(out, ["ответ"])
        self.assertEqual(seen["mode"], "api")
        self.assertEqual(seen["api_key"], "sk-0123456789abcdef")

    def test_key_entry_without_a_key_says_what_to_do(self):
        v = _vault()
        with (
            mock.patch.object(PR, "harness_api_key", return_value=""),
            mock.patch.object(PR, "_stream_harness_mode") as spawned,
        ):
            with self.assertRaises(Exception) as caught:
                list(PR.stream(v, "harness_api", "deepseek-flash", "", [{"role": "user", "text": "привет"}]))
        self.assertIn("ключ DeepSeek", str(caught.exception))
        spawned.assert_not_called()


class PatchMode(unittest.TestCase):
    def test_api_mode_profile_uses_the_api_key_provider(self):
        path = PR.harness_patch("deepseek-flash", "sk-0123456789abcdef")
        text = path.read_text(encoding="utf-8")
        self.assertIn("@deepseek-ai/dsh-llm-deepseek-api-key", text)
        self.assertIn("apiKeyEnv: DEEPSEEK_API_KEY", text)
        self.assertIn("provider: deepseek-official", text)
        # локальное хранилище секретов выключено: иначе оно главнее окружения и ключ из env не прочитается
        self.assertIn('id: credentials\n  name: "@deepseek-ai/dsh-credentials-local"\n  disabled: true', text)
        self.assertIn("-api.yml", path.name)

    def test_account_mode_profile_stays_when_account_is_used(self):
        path = PR.harness_patch("deepseek-v4-pro", "")
        text = path.read_text(encoding="utf-8")
        self.assertNotIn("dsh-llm-deepseek-api-key", text)
        self.assertIn("provider: deepseek-account", text)
        self.assertIn("model: deepseek-v4-pro", text)
        self.assertNotIn("-api.yml", path.name)

    def test_api_key_comes_from_the_deepseek_provider_settings(self):
        v = _vault()
        PR.save(v, "deepseek", key="sk-0123456789abcdef")
        self.assertEqual(PR.harness_api_key(v), "sk-0123456789abcdef")

    def test_openrouter_key_is_not_taken_as_a_deepseek_key(self):
        v = _vault()
        PR.save(v, "openrouter", key="sk-or-v1-0123456789abcdef")
        self.assertEqual(PR.harness_api_key(v), "")


if __name__ == "__main__":
    unittest.main()
