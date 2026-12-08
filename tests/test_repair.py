"""Авторемонт: выбор мастера (coding+tools, сортировка по engineering (код-прокси AA)), сбор артефактов в 00 Inbox/Ремонт,
чат ремонта с ask_each, и защита: в ремонтном чате каждое действие спрашивается даже при полном доступе MCP."""

import contextlib
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())  # never touch the real home
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnema import repair as RP  # noqa: E402
from mnema.agent import profile as P  # noqa: E402
from mnema.chat import engine as CH  # noqa: E402
from mnema.chat import model_catalog as MC  # noqa: E402
from mnema.chat import model_rank as MR  # noqa: E402
from mnema.chat import providers as PR  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import Vault  # noqa: E402


def _vault() -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    PR.save(v, "openai", models=["m1"], key="sk-test-0000000000000000")
    P.save(v, {"tools_ask": True})
    return v


def _row(
    model="openai:m1",
    klass="strong",
    tools=True,
    strengths=("coding", "tools"),
    engineering=80,
    intelligence=70,
    name="M1",
):
    return {
        "model": model,
        "pid": model.split(":", 1)[0],
        "provider": "Test",
        "name": name,
        "klass": klass,
        "tools": tools,
        "strengths": list(strengths),
        "aa": {"engineering": engineering, "intelligence": intelligence},
        "price_in": 1.0,
        "price_out": 3.0,
    }


class Masters(unittest.TestCase):
    def test_masters_keeps_only_vision_coding_tools_and_sorts_by_engineering(self):
        v = _vault()
        rows = [
            _row("openai:m1", engineering=70, intelligence=90, strengths=("coding", "tools", "vision")),
            _row("openai:m2", engineering=95, intelligence=80, strengths=("coding", "tools", "vision"), name="M2"),
            _row("openai:m3", strengths=("coding", "tools"), engineering=99, name="M3"),  # без vision — мимо
            _row("openai:m4", strengths=("coding", "vision"), engineering=99, name="M4"),  # без tools — мимо
            _row("openai:m5", strengths=("tools", "vision"), engineering=99, name="M5"),  # без coding — мимо
        ]
        with mock.patch.object(MC, "offers", lambda vault: rows), mock.patch.object(MR, "card", return_value={}):
            out = RP.masters(v)["masters"]
        self.assertEqual([m["model"] for m in out], ["openai:m2", "openai:m1"])  # coding 95 → 70
        self.assertEqual(out[0]["engineering"], 95)
        self.assertEqual(out[0]["class"], "strong")

    def test_masters_accepts_image_input_modalities_without_vision_tag(self):
        v = _vault()
        rows = [_row("openai:m1", strengths=("coding", "tools"), engineering=80)]  # vision нет в strengths
        with (
            mock.patch.object(MC, "offers", lambda vault: rows),
            mock.patch.object(MR, "card", return_value={"input_modalities": ["text", "image"]}),
        ):
            out = RP.masters(v)["masters"]
        self.assertEqual([m["model"] for m in out], ["openai:m1"])

    def test_masters_falls_back_to_logs_when_nothing_sees_images(self):
        v = _vault()
        rows = [_row("openai:m1", strengths=("coding", "tools"), engineering=80)]
        with mock.patch.object(MC, "offers", lambda vault: rows), mock.patch.object(MR, "card", return_value={}):
            got = RP.masters(v)
        self.assertEqual([m["model"] for m in got["masters"]], ["openai:m1"])
        self.assertEqual(got["tier"], "no-vision")
        self.assertIn("скриншот", got["note"])

    def test_masters_without_any_ai_says_how_to_connect(self):
        v = _vault()
        with mock.patch.object(MC, "offers", lambda vault: []):
            with self.assertRaises(ValueError) as ctx:
                RP.masters(v)
        self.assertIn("Подключи", str(ctx.exception))


class MastersFromSubscriptions(unittest.TestCase):
    """Claude по подписке и Codex не перечислены в базе поимённо: их способности берутся из семейства."""

    def test_claude_subscription_models_are_masters(self):
        v = _vault()
        status = [
            {
                "id": "claude_code",
                "name": "Claude по подписке",
                "ready": True,
                "models": [{"id": "sonnet", "name": "Claude Sonnet"}, {"id": "opus", "name": "Claude Opus"}],
            }
        ]
        with mock.patch.object(PR, "status", lambda vault: status):
            got = RP.masters(v)
        models = [m["model"] for m in got["masters"]]
        self.assertIn("claude_code:sonnet", models)
        self.assertEqual(got["tier"], "vision")

    def test_deepseek_harness_has_no_vision(self):
        v = _vault()
        status = [
            {
                "id": "harness",
                "name": "DeepSeek Harness (аккаунт)",
                "ready": True,
                "models": [{"id": "deepseek-flash", "name": "DeepSeek Flash"}],
            }
        ]
        with mock.patch.object(PR, "status", lambda vault: status):
            got = RP.masters(v)
        self.assertEqual(got["tier"], "no-vision")
        self.assertIn("скриншот", got["note"])


class Start(unittest.TestCase):
    def _patch_collectors(self):
        return (
            mock.patch.object(RP, "_app_log_tail", return_value="логи приложения\n"),
            mock.patch.object(RP, "_journal_today", return_value="- сегодняшнее событие"),
            mock.patch.object(RP, "_system_probe", return_value="ОС: Test · Python: 3.14"),
            mock.patch.object(RP, "_errors_report", return_value="[chat1] Не получилось: сеть"),
        )

    def _screenshot_ok(self):
        def call(*a, **k):  # автокпированный Mock передаёт (self, name, args)
            args = a[2] if len(a) > 2 and isinstance(a[2], dict) else {}
            Path(args["path"]).write_bytes(b"png")
            return args["path"]

        return call

    def test_start_collects_artifacts_and_starts_the_repair_chat(self):
        v = _vault()
        sent = {}

        def fake_send(vault, text, cid="", model="", sync=False, files=None, **kw):
            sent.update(text=text, cid=cid, model=model, files=list(files or []), kw=kw)
            return {"chat": cid}

        cms = [
            mock.patch.object(MC, "offers", lambda vault: [_row("openai:m1", strengths=("coding", "tools", "vision"))]),
            mock.patch.object(CH, "send", side_effect=fake_send),
            *self._patch_collectors(),
            mock.patch("mnema.mcp_server.Server.call", autospec=True),
        ]
        with contextlib.ExitStack() as stack:
            call_mock = stack.enter_context(cms.pop())
            for cm in cms:
                stack.enter_context(cm)
            call_mock.side_effect = self._screenshot_ok()
            r = RP.start(
                v,
                "openai:m1",
                collect={"logs": True, "journal": True, "screenshot": True, "errors": True, "processes": True},
                ask_each=True,
            )
        folder = Path(r["folder"])
        self.assertTrue(folder.is_dir())
        self.assertTrue((folder / "app.log.txt").is_file())
        self.assertTrue((folder / "journal.md").is_file())
        self.assertTrue((folder / "system.txt").is_file())
        self.assertTrue((folder / "errors.md").is_file())
        self.assertTrue((folder / "screen.png").is_file())
        report = (folder / "report.md").read_text(encoding="utf-8")
        self.assertIn("Инструкция мастеру", report)
        self.assertIn(RP.MNEMA_PKG, report)
        chat = CH.load_chat(v, r["chat"])
        self.assertEqual(chat["model"], "openai:m1")
        self.assertTrue(chat["ask_each"])
        self.assertTrue(chat.get("repair"))
        self.assertEqual(chat["repair_phase"], "diagnose")  # первый этап — только объяснение
        self.assertIn(str(folder), sent["text"])
        self.assertIn(str(folder / "screen.png"), sent["files"])
        self.assertIn(str(folder / "app.log.txt"), sent["files"])
        self.assertIn("диагностика", sent["kw"]["system_extra"])
        self.assertIn("БЕЗ кода", sent["kw"]["system_extra"])
        self.assertIn("не исправляй", sent["kw"]["system_extra"])
        self.assertIn(str(folder), sent["kw"]["system_extra"])
        self.assertIn(RP.MNEMA_PKG, sent["kw"]["system_extra"])
        self.assertEqual(len(r["files"]), 6)

    def test_screenshot_failure_does_not_break_the_start(self):
        v = _vault()
        cms = [
            mock.patch.object(MC, "offers", lambda vault: [_row("openai:m1", strengths=("coding", "tools", "vision"))]),
            mock.patch.object(CH, "send", return_value={"chat": "c"}),
            *self._patch_collectors(),
            mock.patch("mnema.mcp_server.Server.call", side_effect=RuntimeError("нет дисплея")),
        ]
        with contextlib.ExitStack() as stack:
            for cm in cms:
                stack.enter_context(cm)
            r = RP.start(
                v,
                "openai:m1",
                collect={"screenshot": True, "logs": False, "journal": False, "errors": False, "processes": False},
            )
        folder = Path(r["folder"])
        report = (folder / "report.md").read_text(encoding="utf-8")
        self.assertIn("снимок экрана не получен", report)
        self.assertFalse((folder / "screen.png").exists())
        self.assertTrue(r["files"])

    def test_start_without_vision_master_skips_the_screenshot(self):
        v = _vault()
        cms = [
            mock.patch.object(MC, "offers", lambda vault: [_row("openai:m1")]),  # без vision
            mock.patch.object(CH, "send", return_value={"chat": "c"}),
            *self._patch_collectors(),
            mock.patch("mnema.mcp_server.Server.call", autospec=True),
        ]
        with contextlib.ExitStack() as stack:
            call_mock = stack.enter_context(cms.pop())
            for cm in cms:
                stack.enter_context(cm)
            call_mock.side_effect = self._screenshot_ok()
            r = RP.start(
                v,
                "openai:m1",
                collect={"screenshot": True, "logs": False, "journal": False, "errors": False, "processes": False},
            )
        folder = Path(r["folder"])
        self.assertFalse((folder / "screen.png").exists())
        report = (folder / "report.md").read_text(encoding="utf-8")
        self.assertIn("не распознаёт картинки", report)
        call_mock.assert_not_called()

    def test_start_rejects_a_disconnected_master(self):
        v = _vault()
        with mock.patch.object(MC, "offers", lambda vault: [_row("openai:m1")]):
            with self.assertRaises(ValueError):
                RP.start(v, "openai:unknown")


class AskEachChat(unittest.TestCase):
    def setUp(self):
        self.old = PR.stream

    def tearDown(self):
        PR.stream = self.old

    def test_repair_chat_asks_each_action_even_with_full_access(self):
        # глобально — полный доступ MCP, но ремонтный чат спрашивает каждое действие
        v = _vault()
        P.save(v, {"mcp_ask": "never", "tools_ask": False})
        chat = {
            "id": "abcdef123456",
            "title": "Ремонт",
            "created": CH._now(),
            "session": CH.current_session(v)["id"],
            "messages": [],
            "model": "openai:m1",
            "ask_each": True,
        }
        CH.save_chat(v, chat)
        call_block = '```mnema mcp_call name="clients_list"\n{}\n```'

        class Script:
            def __init__(self, *replies):
                self.replies = list(replies)

            def __call__(self, vault, pid, model, system, messages, stop=None, usage=None, meta=None, **kw):
                yield self.replies.pop(0) if self.replies else "Готово."

        asked = []

        class Owner:
            def __init__(self):
                threading.Thread(target=self.loop, daemon=True).start()

            def loop(self):
                end = time.time() + 30
                while time.time() < end:
                    for cid, g in list(CH._gen.items()):
                        p = g.get("pending")
                        if p:
                            asked.append(p["tool"])
                            CH.answer_action(cid, p["id"], "yes")
                            return
                    time.sleep(0.05)

        PR.stream = Script(call_block, "Причину нашёл.")
        Owner()
        with mock.patch("mnema.mcp_server.run_action", return_value=("ок", "ок", "")):
            CH.send(v, "Почини", cid=chat["id"], model="openai:m1", learn=False, sync=True)
        time.sleep(0.3)
        self.assertEqual(asked, ["mcp_call"])  # карточка показана, несмотря на mcp_ask="never"


def _repair_chat(v: Vault, phase: str = "diagnose", offer: bool = False) -> str:
    msgs = []
    if offer:
        msgs.append({"role": "assistant", "kind": "repair_offer", "ts": CH._now(), "text": RP.REPAIR_OFFER_TEXT})
    chat = {
        "id": "abcdef123456",
        "title": "Ремонт",
        "created": CH._now(),
        "session": CH.current_session(v)["id"],
        "messages": msgs,
        "model": "openai:m1",
        "ask_each": True,
        "repair": True,
        "repair_phase": phase,
    }
    CH.save_chat(v, chat)
    return chat["id"]


class TwoPhases(unittest.TestCase):
    def setUp(self):
        self.old = PR.stream

    def tearDown(self):
        PR.stream = self.old

    def test_finished_diagnosis_adds_the_offer_and_ready_phase(self):
        v = _vault()
        P.save(v, {"mcp_ask": "never", "tools_ask": False})
        cid = _repair_chat(v, phase="diagnose")

        class Script:
            def __call__(self, vault, pid, model, system, messages, stop=None, usage=None, meta=None, **kw):
                yield "Причина простая: сеть была недоступна."

        PR.stream = Script()
        with mock.patch("mnema.chat.engine._auto_title"):
            CH.send(v, "Диагностика", cid=cid, model="openai:m1", learn=False, sync=True)
        chat = CH.load_chat(v, cid)
        self.assertEqual(chat["repair_phase"], "ready")  # движок сам перевёл этап и добавил карточку
        offer = next(m for m in chat["messages"] if m.get("kind") == "repair_offer")
        self.assertIn("Исправить?", offer["text"])

    def test_fix_requires_ready_and_starts_generation(self):
        v = _vault()
        cid = _repair_chat(v, phase="ready", offer=True)
        sent = {}

        def fake_send(vault, text, cid="", model="", sync=False, files=None, **kw):
            sent.update(text=text, cid=cid, model=model, kw=kw)
            return {"chat": cid}

        with mock.patch.object(CH, "send", side_effect=fake_send):
            r = RP.fix(v, cid)
        self.assertEqual(r["phase"], "fix")
        self.assertEqual(sent["text"], "Исправить")
        self.assertEqual(sent["kw"]["system_extra"], RP.FIX_SYSTEM)
        chat = CH.load_chat(v, cid)
        self.assertEqual(chat["repair_phase"], "fix")
        offer = next(m for m in chat["messages"] if m.get("kind") == "repair_offer")
        self.assertTrue(offer["fixed"])

    def test_fix_on_diagnose_chat_is_rejected(self):
        v = _vault()
        cid = _repair_chat(v, phase="diagnose")
        with mock.patch.object(CH, "send", side_effect=AssertionError("генерация не должна стартовать")):
            with self.assertRaises(RP.RepairState):
                RP.fix(v, cid)

    def test_decline_sets_phase_and_does_not_start_generation(self):
        v = _vault()
        cid = _repair_chat(v, phase="ready", offer=True)
        with mock.patch.object(CH, "send", side_effect=AssertionError("генерация не должна стартовать")):
            r = RP.decline(v, cid)
        chat = CH.load_chat(v, cid)
        self.assertEqual(r["phase"], "declined")
        self.assertEqual(chat["repair_phase"], "declined")
        offer = next(m for m in chat["messages"] if m.get("kind") == "repair_offer")
        self.assertTrue(offer["declined"])


if __name__ == "__main__":
    unittest.main()
