"""Подписки и CLI — только по кнопке владельца: пока флаг subscriptions_on выключен (по умолчанию),
claude_code/codex/opencode_go/harness/harness_api заперты (ready=False, models=[], locked=True) и в списки
моделей не попадают; обычные key-провайдеры не затронуты. После включения — поведение как раньше."""

import contextlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())  # never touch the real home
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnema import http_router as HR  # noqa: E402
from mnema.agent import profile as P  # noqa: E402
from mnema.chat import engine as CH  # noqa: E402
from mnema.chat import planner as PL  # noqa: E402
from mnema.chat import providers as PR  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import Vault  # noqa: E402

SUBS = {"claude_code", "codex", "opencode_go", "harness", "harness_api"}
KEYS = {"openrouter", "deepseek", "anthropic", "openai", "gemini", "yandex"}


def _vault() -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    return v


@contextlib.contextmanager
def _detection_on():
    """Все проверки подписки/CLI отвечают «найдено и работает» — как на машине, где всё установлено."""
    cms = [
        mock.patch.object(PR, "claude_exe", return_value="/usr/bin/claude"),
        mock.patch.object(PR, "claude_signed_in", return_value=True),
        mock.patch.object(PR, "_codex_found", return_value=True),
        mock.patch.object(PR, "_codex_signed_in", return_value=True),
        mock.patch.object(PR, "dsh_exe", return_value=True),
        mock.patch.object(PR, "harness_account_signed_in", return_value=True),
        mock.patch.object(PR, "harness_api_key", return_value="sk-0123456789abcdef"),
    ]
    with contextlib.ExitStack() as stack:
        for cm in cms:
            stack.enter_context(cm)
        yield


class DefaultLocked(unittest.TestCase):
    def test_by_default_subscription_providers_are_locked(self):
        v = _vault()
        with _detection_on():
            st = {p["id"]: p for p in PR.status(v)}
        for pid in SUBS:
            self.assertFalse(st[pid]["ready"], pid)
            self.assertEqual(st[pid]["models"], [], pid)
            self.assertTrue(st[pid]["locked"], pid)
            self.assertEqual(st[pid]["problem"], "", pid)  # проблему не пишем — просто «не подключено»

    def test_enabling_the_flag_unlocks_the_detection(self):
        v = _vault()
        P.save(v, {"subscriptions_on": True})
        with _detection_on():
            st = {p["id"]: p for p in PR.status(v)}
        for pid in SUBS:
            self.assertFalse(st[pid]["locked"], pid)
        self.assertTrue(st["claude_code"]["ready"])
        self.assertTrue(st["codex"]["ready"])
        self.assertTrue(st["harness"]["ready"])
        self.assertTrue(st["harness_api"]["ready"])
        self.assertTrue(st["claude_code"]["models"])  # модели на месте, как раньше

    def test_the_flag_is_in_the_profile_and_the_agent_allowlist(self):
        v = _vault()
        P.save(v, {"subscriptions_on": True})
        self.assertTrue(P.load(v)["subscriptions_on"])
        # и через /api/agent (allowlist)
        HR._post_agent(v, HR.Ctx(path="/api/agent", query={}, body={"subscriptions_on": False}, params={}))
        self.assertFalse(P.load(v)["subscriptions_on"])

    def test_key_providers_are_not_touched_by_the_flag(self):
        v = _vault()
        PR.save(v, "openai", models=["m1"], key="sk-test-0000000000000000")
        PR.save(v, "anthropic", models=["m2"], key="sk-test-0000000000000000")
        with _detection_on():
            st = {p["id"]: p for p in PR.status(v)}
        for pid in KEYS:
            if pid in st:
                self.assertFalse(st[pid]["locked"], pid)  # обычные key-провайдеры не запираются
        self.assertTrue(st["openai"]["ready"])
        self.assertTrue(st["anthropic"]["ready"])


class ModelLists(unittest.TestCase):
    def test_locked_providers_do_not_reach_the_model_lists(self):
        v = _vault()
        # на машине «всё установлено», но кнопку не нажимали: списки моделей без подписок
        with _detection_on():
            self.assertEqual(CH.default_model(v), "")  # ничего не подключено — честно
            offers = PL.available(v)
        self.assertFalse(any(r["pid"] in SUBS for r in offers))

    def test_unlocked_providers_join_the_lists(self):
        v = _vault()
        P.save(v, {"subscriptions_on": True})
        with _detection_on():
            self.assertTrue(CH.default_model(v))  # первый готовый ИИ с моделями — из подписок/CLI
            offers = PL.available(v)
        self.assertTrue(any(r["pid"] == "claude_code" for r in offers))


class Router(unittest.TestCase):
    def test_subscriptions_endpoint_switches_the_flag_and_returns_status(self):
        v = _vault()
        with _detection_on():
            code, payload = HR._post_providers_subscriptions(
                v, HR.Ctx(path="/api/providers/subscriptions", query={}, body={}, params={"enabled": True})
            )
        self.assertEqual(code, 200)
        self.assertTrue(P.load(v)["subscriptions_on"])
        st = {p["id"]: p for p in payload["providers"]}
        self.assertTrue(st["claude_code"]["ready"])
        self.assertFalse(st["claude_code"]["locked"])


if __name__ == "__main__":
    unittest.main()
