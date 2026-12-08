"""Переделанная «Схема»: четыре режима (auto/cheap/normal/quality), адаптивное число шагов по сложности
задачи, реально созданные файлы в plan.docs, рекомендация бюджета и адаптивное правило в промпте."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())

from mnema.chat import engine as CH, planner as PL, providers as PR  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import Vault  # noqa: E402

STATUS = [
    {"id": "local", "name": "На этом компьютере", "ready": True, "models": [{"id": "qwen3", "name": "Qwen3 8B"}]},
    {
        "id": "harness",
        "name": "DeepSeek",
        "ready": True,
        "models": [{"id": "deepseek-flash", "name": "DeepSeek Flash"}],
    },
    {"id": "claude_code", "name": "Claude", "ready": True, "models": [{"id": "haiku", "name": "Claude Haiku"}]},
]


def _vault() -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    PR.save(v, "harness", models=["deepseek-flash"], key="")
    return v


def _chat(v: Vault) -> str:
    chat = {
        "id": "abcdef123456",
        "title": "План",
        "created": CH._now(),
        "session": CH.current_session(v)["id"],
        "messages": [],
    }
    CH.save_chat(v, chat)
    return chat["id"]


class FourModes(unittest.TestCase):
    def test_fallback_gives_four_modes_with_the_right_ids_titles_and_notes(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: STATUS):
            plans = PL.fallback_plans(v, "Сделай отчёт по договорам")
        self.assertEqual([p["id"] for p in plans], ["auto", "cheap", "normal", "quality"])
        self.assertEqual(plans[0]["title"], "Автоматическая")
        self.assertEqual(plans[1]["title"], "Дешёвая")
        self.assertEqual(plans[2]["title"], "Обычная")
        self.assertEqual(plans[3]["title"], "Качественная")
        self.assertEqual(plans[1]["note"], "Дешёвые модели, без лишних шагов")
        self.assertNotIn("минимум времени", plans[1]["note"])  # честно: дешёвая — не значит быстрая
        for p in plans:
            self.assertTrue(p["note"])
            self.assertTrue(p["steps"])
            self.assertNotIn("economy", p)  # экономия больше не выводится

    def test_a_simple_task_gets_two_steps_at_most(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: STATUS):
            plans = PL.fallback_plans(v, "Сколько будет 2+2?")
        self.assertEqual(len(plans), 4)
        for p in plans:
            self.assertLessEqual(len(p["steps"]), 2, (p["id"], [s["role"] for s in p["steps"]]))

    def test_propose_reorders_by_the_chosen_mode(self):
        v = _vault()
        with (
            patch.object(PR, "status", lambda vault: STATUS),
            patch.object(PR, "complete", lambda *a, **k: ""),  # fallback
        ):
            plans = PL.propose(v, "Сделай отчёт", mode="quality")
        self.assertEqual(plans[0]["id"], "quality")
        self.assertEqual({p["id"] for p in plans}, set(PL.PLAN_MODES))


class CreatedDocs(unittest.TestCase):
    def test_plan_docs_collects_files_created_during_the_run(self):
        v = _vault()
        cid = _chat(v)
        make = '```mnema make_document path="00 Inbox/Отчёт.docx"\nдокумент\n```'
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "Сделай отчёт",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Создай документ",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }
        s = Script(make, "Готово: 00 Inbox/Отчёт.docx.")
        with (
            patch.object(PR, "status", lambda vault: [r for r in STATUS if r["id"] == "harness"]),
            patch.object(PR, "complete", s),
            patch.object(CH, "_drain_queue"),
            patch("mnema.chat.tools.docx_bytes", return_value=b"doc"),  # настоящий путь: файл создаётся
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        self.assertTrue((v.root / "00 Inbox" / "Отчёт.docx").is_file())
        msgs = CH.load_chat(v, cid)["messages"]
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        self.assertEqual(ready["docs"], ["00 Inbox/Отчёт.docx"])
        result = next(m for m in msgs if m.get("kind") == "plan_result")
        self.assertEqual(result["plan"]["docs"], ["00 Inbox/Отчёт.docx"])

    def test_plan_without_created_files_has_no_docs(self):
        v = _vault()
        cid = _chat(v)
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "Ответь коротко",
            "steps": [
                {
                    "role": "Ответ",
                    "instruction": "Ответь",
                    "out": "ответ",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }
        s = Script("Короткий ответ.")
        with (
            patch.object(PR, "status", lambda vault: [r for r in STATUS if r["id"] == "harness"]),
            patch.object(PR, "complete", s),
            patch.object(CH, "_drain_queue"),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        self.assertEqual(ready.get("docs"), [])


class Script:
    def __init__(self, *replies):
        self.replies = list(replies)

    def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
        return self.replies.pop(0) if self.replies else "Готово."


class BudgetAndPrompt(unittest.TestCase):
    def test_recommended_budget_still_works_with_four_plans(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: STATUS):
            r = PL.recommend_budget(v, "Составь план поездки в Казань")
        self.assertGreater(r["usd"], 0)
        self.assertIn("note", r)

    def test_the_planner_prompt_carries_the_adaptive_step_rule(self):
        v = _vault()
        captured = {}

        def fake_complete(vault, pid, mname, system, messages, **kw):
            captured["system"] = system
            raise RuntimeError("нет сети")

        with (
            patch.object(PR, "status", lambda vault: STATUS),
            patch.object(PR, "complete", side_effect=fake_complete),
            patch.object(PL, "_memory", lambda vault, pid: ""),
            patch.object(PL, "_history", lambda vault, cid: []),
        ):
            PL.propose(v, "Напиши письмо клиенту")
        system = captured["system"].replace("\n", " ")
        self.assertIn("по сложности задачи", system)
        self.assertIn("1–2 шага", system)
        self.assertIn("без фиксированного набора", system)
        self.assertNotIn("Экономия", system)  # упоминаний экономии в промпте больше нет


if __name__ == "__main__":
    unittest.main()
