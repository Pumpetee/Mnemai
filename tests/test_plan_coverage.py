"""Покрытие задачи: что владелец явно просил — то и должно быть сделано. После прогона план сверяет задачу
с фактическими инструментами и файлами и честно пишет warnings; обязательные пункты не выбрасываются ни в одном
режиме; «Проверка»/«Финал»/«Итог» всегда последние; несколько листов Excel — правило в промптах."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())  # never touch the real home
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnema.agent import profile as P  # noqa: E402
from mnema.chat import engine as CH, planner as PL, providers as PR  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import Vault  # noqa: E402

STATUS = [
    {
        "id": "harness",
        "name": "DeepSeek Harness",
        "ready": True,
        "models": [{"id": "deepseek-flash", "name": "DeepSeek Flash"}],
    }
]

STATUS2 = [
    {
        "id": "harness",
        "name": "DeepSeek Harness",
        "ready": True,
        "models": [{"id": "deepseek-flash", "name": "DeepSeek Flash"}],
    },
    {"id": "local", "name": "Local", "ready": True, "models": [{"id": "qwen3", "name": "qwen3"}]},
]
TASK = (
    "Найди цены на распознавание, открой страницы с источниками, проверь систему (память и диск), "
    "пошли уведомление, запиши в буфер, создай Идеи.xlsx и Выбор.docx"
)


def _vault() -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    PR.save(v, "harness", models=["deepseek-flash"], key="")
    return v


class CoverageWarnings(unittest.TestCase):
    def test_missing_items_are_listed(self):
        plan = {
            "tools_used": ["web_search", "memory_context", "make_document", "read_file"],
            "docs": ["00 Inbox/Выбор.docx"],
        }
        warnings = PL._coverage_warnings(plan, TASK)
        self.assertIn("в задаче просили уведомление — не выполнено", warnings)
        self.assertIn("в задаче просили запись в буфер обмена — не выполнено", warnings)
        self.assertIn("в задаче просили проверка системы — не выполнено", warnings)
        self.assertIn("страницы не открывались: цифры и даты не подтверждены источниками", warnings)  # поиск был
        self.assertIn("в задаче просили файл Идеи.xlsx — не создан", warnings)
        self.assertFalse(any("Выбор.docx" in w for w in warnings))  # созданный файл — не предупреждение

    def test_a_fully_covered_task_has_no_warnings(self):
        plan = {
            "tools_used": ["web_search", "web_fetch", "pc_notify", "pc_clipboard_set", "run_command", "make_document"],
            "docs": ["00 Inbox/Идеи.xlsx"],
        }
        self.assertEqual(
            PL._coverage_warnings(plan, "открой страницы, уведоми, буфер, проверь систему, создай Идеи.xlsx"), []
        )

    def test_plain_tasks_have_no_coverage(self):
        plan = {"tools_used": [], "docs": []}
        self.assertEqual(PL._coverage_warnings(plan, "Напиши поздравление с днём рождения"), [])


class MandatoryAndOrder(unittest.TestCase):
    def test_mandatory_items_get_their_own_step(self):
        plan = {
            "steps": [
                {
                    "role": "Разбор",
                    "out": "план",
                    "tools": "none",
                    "instruction": "Разбей задачу",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ]
        }
        out = PL._ensure_mandatory(plan, "проверь систему, пошли уведомление и создай Идеи.xlsx")
        roles = [s["role"] for s in out["steps"]]
        self.assertIn("Создать файлы", roles)
        self.assertIn("Проверить систему", roles)
        self.assertIn("Уведомление", roles)
        self.assertNotIn("Сделать обязательные пункты", roles)  # мега-шаг разбит на отдельные
        text = " ".join(s["instruction"] for s in out["steps"]).lower()
        self.assertIn("уведомление", text)
        self.assertIn("проверь систему", text)
        self.assertIn("идеи.xlsx", text)

    def test_covered_items_add_no_step(self):
        plan = {
            "steps": [
                {
                    "role": "Открыть источники",
                    "out": "черновик",
                    "tools": "all",
                    "instruction": "открой web_fetch страницы",
                    "model": "harness:deepseek-flash",
                },
                {
                    "role": "Создать файлы",
                    "out": "черновик",
                    "tools": "all",
                    "instruction": "создай Идеи.xlsx через make_document",
                    "model": "harness:deepseek-flash",
                },
            ]
        }
        out = PL._ensure_mandatory(plan, "открой страницы и создай Идеи.xlsx")
        self.assertEqual(len(out["steps"]), 2)  # dedicated-роли покрывают пункты — дублей нет

    def test_final_roles_move_to_the_end(self):
        plan = {
            "steps": [
                {"role": "Проверка", "out": "критика", "tools": "none", "instruction": "проверь", "model": "x"},
                {"role": "Черновик", "out": "черновик", "tools": "all", "instruction": "сделай", "model": "x"},
                {"role": "Финал", "out": "финал", "tools": "none", "instruction": "собери", "model": "x"},
            ]
        }
        out = PL._order_steps(plan)
        self.assertEqual([s["role"] for s in out["steps"]], ["Черновик", "Проверка", "Финал"])

    def test_cheap_fallback_keeps_the_mandatory_items(self):
        v = _vault()
        with mock.patch.object(PR, "status", lambda vault: STATUS):
            plans = PL.fallback_plans(v, "проверь систему и создай Идеи.xlsx")
        cheap = next(p for p in plans if p["id"] == "cheap")
        roles = [s["role"] for s in cheap["steps"]]
        for s in cheap["steps"]:  # слитые шаги тоже считаются
            roles.extend(s.get("merged_roles") or [])
        self.assertIn("Создать файлы", roles)  # «Дешёвая» не выбрасывает обязательные пункты
        self.assertIn("Проверить систему", roles)


class UniquePrompts(unittest.TestCase):
    def test_fallback_instructions_mention_the_task_topic(self):
        v = _vault()
        with mock.patch.object(PR, "status", lambda vault: STATUS):
            plans = PL.fallback_plans(v, "Сравни цены Whisper и faster-whisper")
        for plan in plans:
            for step in plan["steps"]:
                self.assertIn("whisper", step["instruction"].lower(), (plan["id"], step["role"]))
                self.assertNotIn("Разбей задачу на простые подзадачи", step["instruction"])


class PromptRules(unittest.TestCase):
    def test_the_planner_prompt_demands_mandatory_items_and_final_steps_last(self):
        v = _vault()
        captured = {}

        def fake_complete(vault, pid, mname, system, messages, **kw):
            captured["system"] = system
            raise RuntimeError("нет сети")

        with (
            mock.patch.object(PR, "status", lambda vault: STATUS),
            mock.patch.object(PR, "complete", side_effect=fake_complete),
            mock.patch.object(PL, "_memory", lambda vault, pid: ""),
            mock.patch.object(PL, "_history", lambda vault, cid: []),
        ):
            PL.propose(v, "Сделай отчёт")
        system = captured["system"].replace("\n", " ")
        self.assertIn("не выбрасывает обязательные пункты", system)
        self.assertIn("ставь последними", system)
        self.assertIn("уникальная под задачу", system)
        self.assertIn("Запрещены шаблоны", system)

    def test_the_executor_rule_mentions_multiple_sheets(self):
        v = _vault()
        cid = "abcdef123456"
        chat = {
            "id": cid,
            "title": "План",
            "created": CH._now(),
            "session": CH.current_session(v)["id"],
            "messages": [],
        }
        CH.save_chat(v, chat)
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "Сделай таблицу с двумя листами",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Сделай таблицу",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }
        captured = {}

        def fake_complete(vault, pid, model, system, messages, usage=None, meta=None, stop=None):
            captured.setdefault("system", system)
            return "Готово."

        with (
            mock.patch.object(PR, "status", lambda vault: STATUS),
            mock.patch.object(PR, "complete", fake_complete),
            mock.patch.object(CH, "_drain_queue"),
            mock.patch.object(CH, "_act", lambda *a, **k: "ок"),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        self.assertIn("несколько листов/вкладок", captured["system"])

    def test_done_plan_has_no_coverage_warnings(self):
        v = _vault()
        cid = "abcdef123456"
        chat = {
            "id": cid,
            "title": "План",
            "created": CH._now(),
            "session": CH.current_session(v)["id"],
            "messages": [],
        }
        CH.save_chat(v, chat)
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "пошли уведомление и создай Идеи.xlsx",
            "steps": [
                {
                    "role": "Ответ",
                    "instruction": "Сделай",
                    "out": "ответ",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }

        class Script:
            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                return "Готово."

        with (
            mock.patch.object(PR, "status", lambda vault: STATUS),
            mock.patch.object(PR, "complete", Script()),
            mock.patch.object(CH, "_drain_queue"),
            mock.patch.object(CH, "_act", lambda *a, **k: "ок"),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        self.assertEqual(ready["status"], "done")
        self.assertFalse(ready.get("warnings"))  # done — значит, всё сделано; warnings только у остановленных


class MandatorySplit(unittest.TestCase):
    def test_mandatory_items_are_split_into_separate_steps(self):
        plan = {
            "steps": [
                {"role": "Разбор", "out": "план", "tools": "none", "instruction": "Разбей", "model": "x"},
                {"role": "Проверка", "out": "критика", "tools": "none", "instruction": "Проверь", "model": "x"},
            ]
        }
        out = PL._ensure_mandatory(
            plan, "проверь систему, пошли уведомление, запиши в буфер, открой страницы и создай Идеи.xlsx"
        )
        roles = [s["role"] for s in out["steps"]]
        for role in ("Создать файлы", "Открыть источники", "Проверить систему", "Уведомление", "Буфер"):
            self.assertIn(role, roles)
        self.assertLess(roles.index("Создать файлы"), roles.index("Проверить систему"))  # файлы раньше проверки
        self.assertLess(roles.index("Открыть источники"), roles.index("Уведомление"))
        self.assertEqual(roles[-1], "Проверка")  # проверка осталась последней
        files_step = next(s for s in out["steps"] if s["role"] == "Создать файлы")
        self.assertIn("Идеи.xlsx", files_step["instruction"])
        self.assertIn("make_document", files_step["instruction"])
        self.assertIn("не читай существующие файлы", files_step["instruction"].lower())

    def test_an_old_file_gives_the_stale_warning(self):
        v = _vault()
        p = v.root / "00 Inbox" / "Идеи.xlsx"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"old")
        old_ts = time.time() - 3600
        os.utime(p, (old_ts, old_ts))
        warnings = PL._coverage_warnings({"tools_used": [], "docs": []}, "создай Идеи.xlsx", vault=v)
        self.assertTrue(any("не создан в этом прогоне" in w and "старый от" in w for w in warnings))

    def test_a_missing_file_without_an_old_copy_keeps_the_plain_message(self):
        v = _vault()
        warnings = PL._coverage_warnings({"tools_used": [], "docs": []}, "создай Идеи.xlsx", vault=v)
        self.assertEqual(warnings, ["в задаче просили файл Идеи.xlsx — не создан"])


class FinalHonestyAndTopup(unittest.TestCase):
    def _run_two_step(self, v, cid, script, task="Создай Идеи.xlsx"):
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": task,
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Сделай",
                    "out": "черновик",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
                {
                    "role": "Финал",
                    "instruction": "Собери итог",
                    "out": "финал",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
            ],
        }
        systems = []

        def fake_complete(vault, pid, model, system, messages, usage=None, meta=None, stop=None):
            systems.append(system)
            return script(vault, pid, model, system, messages, usage=usage, meta=meta, stop=stop)

        def fake_act(vault, cid2, g, call, client, model):
            path = str(call.get("path") or "")
            if call.get("tool") in ("write_file", "make_document") and path:
                p = (vault.root / path.lstrip("/")).resolve()
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("данные", encoding="utf-8")
                return "создано"
            return "ок"

        with (
            mock.patch.object(PR, "status", lambda vault: STATUS),
            mock.patch.object(PR, "complete", fake_complete),
            mock.patch.object(CH, "_drain_queue"),
            mock.patch.object(CH, "_act", fake_act),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        return ready, systems

    def test_final_prompt_lists_created_docs_and_forbids_inventing(self):
        v = _vault()
        cid = "abcdef123456"
        chat = {
            "id": cid,
            "title": "План",
            "created": CH._now(),
            "session": CH.current_session(v)["id"],
            "messages": [],
        }
        CH.save_chat(v, chat)

        class Script:
            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                return "Итог: всё готово."

        ready, systems = self._run_two_step(v, cid, Script())
        self.assertFalse(any(s2["role"].startswith("Добор") for s2 in ready["steps"]))  # доборов нет
        self.assertEqual(ready["status"], "done")
        self.assertTrue(any("Фактически созданные файлы" in sys and "не выдумывай" in sys for sys in systems))

    def test_retry_on_another_model_creates_the_missing_file(self):
        v = _vault()
        cid = "abcdef123456"
        chat = {
            "id": cid,
            "title": "План",
            "created": CH._now(),
            "session": CH.current_session(v)["id"],
            "messages": [],
        }
        CH.save_chat(v, chat)
        make = '```mnema make_document path="00 Inbox/Идеи.xlsx"\nданные\n```'
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "Создай Идеи.xlsx",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Создай Идеи.xlsx инструментом make_document",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                return "Готово. " + "x" * 200 if self.n == 1 else make if self.n == 2 else "Создал."

        import contextlib

        def fake_act(vault, cid2, g, call, client, model):
            path = str(call.get("path") or "")
            if call.get("tool") in ("write_file", "make_document") and path:
                p = (vault.root / path.lstrip("/")).resolve()
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("данные", encoding="utf-8")
                return "создано"
            return "ок"

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(PR, "status", lambda vault: STATUS2))
            stack.enter_context(mock.patch.object(PR, "complete", Script()))
            stack.enter_context(mock.patch.object(CH, "_drain_queue"))
            stack.enter_context(mock.patch.object(CH, "_act", fake_act))
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        self.assertEqual(ready["status"], "done")
        self.assertTrue((v.root / "00 Inbox" / "Идеи.xlsx").is_file())  # повтор на другой модели создал файл
        self.assertTrue(ready["steps"][0].get("shortfall_retried"))
        self.assertFalse(any(s2["role"].startswith("Добор") for s2 in ready["steps"]))
        self.assertFalse(any("файл Идеи.xlsx" in w for w in ready.get("warnings") or []))


class ResultFileStep(unittest.TestCase):
    def test_a_plain_task_gets_a_save_result_step(self):
        plan = {
            "steps": [
                {"role": "Разбор", "out": "план", "tools": "none", "instruction": "Разбей", "model": "x"},
                {"role": "Проверка", "out": "критика", "tools": "none", "instruction": "Проверь", "model": "x"},
            ]
        }
        out = PL._ensure_result_step(plan, "Проанализируй договоры и сделай выводы")
        roles = [s["role"] for s in out["steps"]]
        self.assertIn("Сохранить результат", roles)
        self.assertEqual(roles[-1], "Проверка")  # результат сохраняется до проверки
        step = next(s for s in out["steps"] if s["role"] == "Сохранить результат")
        self.assertIn("make_document", step["instruction"])
        self.assertIn("00 Inbox/", step["instruction"])
        name = step["instruction"].split("00 Inbox/", 1)[1].split(" ")[0]
        self.assertRegex(name, r"^[a-z0-9-]+-\d{4}-\d{2}-\d{2}\.md$")  # транслит, без кириллицы

    def test_a_question_or_chat_only_gets_no_step(self):
        plan = {"steps": [{"role": "Ответ", "out": "ответ", "tools": "none", "instruction": "Ответь", "model": "x"}]}
        self.assertEqual(len(PL._ensure_result_step(plan, "Сколько будет 2+2?")["steps"]), 1)
        self.assertEqual(len(PL._ensure_result_step(plan, "ответь в чат, без файлов")["steps"]), 1)

    def test_a_plan_with_make_document_gets_no_extra_step(self):
        plan = {
            "steps": [
                {
                    "role": "Черновик",
                    "out": "черновик",
                    "tools": "all",
                    "instruction": "создай файл через make_document",
                    "model": "x",
                }
            ]
        }
        self.assertEqual(len(PL._ensure_result_step(plan, "Сделай отчёт по продажам")["steps"]), 1)


class RememberDocs(unittest.TestCase):
    def _run_creating_plan(self, v, cid, memory_ok=True):
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "Создай Идеи.xlsx",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Создай Идеи.xlsx инструментом make_document",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }
        make = '```mnema make_document path="00 Inbox/Идеи.xlsx"\nданные\n```'

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                return "Готово. " + "x" * 200 if self.n == 1 else make if self.n == 2 else "Создал."

        def fake_act(vault, cid2, g, call, client, model):
            path = str(call.get("path") or "")
            if call.get("tool") in ("write_file", "make_document") and path:
                p = (vault.root / path.lstrip("/")).resolve()
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("данные", encoding="utf-8")
                return "создано"
            return "ок"

        with (
            mock.patch.object(PR, "status", lambda vault: STATUS2),
            mock.patch.object(PR, "complete", Script()),
            mock.patch.object(CH, "_drain_queue"),
            mock.patch.object(CH, "_act", fake_act),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        return next(m for m in msgs if m.get("kind") == "plan")["plan"]

    def _chat(self, v, cid):
        chat = {
            "id": cid,
            "title": "План",
            "created": CH._now(),
            "session": CH.current_session(v)["id"],
            "messages": [],
        }
        CH.save_chat(v, chat)

    def test_created_docs_are_remembered_without_duplicates(self):
        v = _vault()
        self._chat(v, "abcdef123456")
        ready = self._run_creating_plan(v, "abcdef123456")
        self.assertTrue(ready["remembered"])
        inbox = v.read_raw("00 Inbox/Inbox.md") or ""
        self.assertIn("00 Inbox/Идеи.xlsx", inbox)
        self.assertIn("Создан документ «Идеи.xlsx»", inbox)
        # повторный прогон не дублирует строку
        self._chat(v, "abcdef789012")
        self._run_creating_plan(v, "abcdef789012")
        inbox = v.read_raw("00 Inbox/Inbox.md") or ""
        self.assertEqual(inbox.count("00 Inbox/Идеи.xlsx"), 1)

    def test_memory_off_still_creates_the_file_but_does_not_remember(self):
        v = _vault()
        P.save(v, {"memory_on": False})
        self._chat(v, "abcdef123456")
        ready = self._run_creating_plan(v, "abcdef123456")
        self.assertTrue((v.root / "00 Inbox" / "Идеи.xlsx").is_file())
        self.assertFalse(ready["remembered"])
        self.assertEqual(ready.get("remember_skip"), "память выключена")
        self.assertNotIn("00 Inbox/Идеи.xlsx", v.read_raw("00 Inbox/Inbox.md") or "")

    def test_remember_crash_does_not_break_the_plan(self):
        v = _vault()
        self._chat(v, "abcdef123456")
        with mock.patch("mnema.memory.remember", side_effect=RuntimeError("диск полон")):
            ready = self._run_creating_plan(v, "abcdef123456")
        self.assertEqual(ready["status"], "done")
        self.assertTrue((v.root / "00 Inbox" / "Идеи.xlsx").is_file())
        self.assertFalse(ready["remembered"])


class SystemCheckTask(unittest.TestCase):
    TASK = (
        "Разбери цены на распознавание речи, открой страницы с источниками. Система: проверь свободное место "
        "на диске, объём памяти и версию операционной системы. Создай файлы Выбор.docx и Сравнение.xlsx, "
        "пошли уведомление."
    )

    def test_the_task_gets_system_files_and_notification_steps_but_no_result_step(self):
        v = _vault()
        with mock.patch.object(PR, "status", lambda vault: STATUS):
            plans = PL.fallback_plans(v, self.TASK)
        cheap = next(p for p in plans if p["id"] == "cheap")
        roles = [s["role"] for s in cheap["steps"]]
        for s in cheap["steps"]:  # слитые шаги тоже считаются
            roles.extend(s.get("merged_roles") or [])
        self.assertIn("Создать файлы", roles)
        # «Открыть источники» отдельным шагом не нужен: исследовательская инструкция уже называет web_fetch
        self.assertIn("Проверить систему", roles)  # «Система: проверь…» — обязательный шаг
        self.assertIn("Уведомление", roles)
        self.assertNotIn("Сохранить результат", roles)  # файлы уже создаёт обязательный шаг
        text = " ".join(s["instruction"] for s in cheap["steps"]).lower()
        self.assertIn("диск", text)
        self.assertIn("объём памяти", text)


class MergeSameModel(unittest.TestCase):
    def test_consecutive_steps_on_one_model_merge(self):
        plan = {
            "steps": [
                {"role": "Создать файлы", "out": "черновик", "tools": "all", "instruction": "Создай A", "model": "m1"},
                {
                    "role": "Открыть источники",
                    "out": "черновик",
                    "tools": "all",
                    "instruction": "Открой B",
                    "model": "m1",
                },
                {"role": "Уведомление", "out": "черновик", "tools": "all", "instruction": "Уведоми C", "model": "m1"},
                {"role": "Финал", "out": "финал", "tools": "none", "instruction": "Собери", "model": "m1"},
            ]
        }
        out = PL._merge_same_model_steps(plan)
        self.assertEqual([s["role"] for s in out["steps"]], ["Создать файлы", "Финал"])
        merged = out["steps"][0]
        self.assertIn("Затем: Открой B", merged["instruction"])
        self.assertIn("Затем: Уведоми C", merged["instruction"])
        self.assertEqual(merged["merged_roles"], ["Создать файлы", "Открыть источники", "Уведомление"])

    def test_different_models_or_tools_do_not_merge(self):
        plan = {
            "steps": [
                {"role": "A", "out": "черновик", "tools": "all", "instruction": "x", "model": "m1"},
                {"role": "B", "out": "черновик", "tools": "all", "instruction": "y", "model": "m2"},
                {"role": "C", "out": "план", "tools": "none", "instruction": "z", "model": "m1"},
            ]
        }
        out = PL._merge_same_model_steps(plan)
        self.assertEqual(len(out["steps"]), 3)


class FinalCleaning(unittest.TestCase):
    def test_final_text_drops_recap_and_paths(self):
        text = (
            "Сводка по задаче:\n"
            "1. Собраны факты о ценах\n"
            "2. Проверка системных ресурсов: не выполнена\n"
            "Пути к файлам:\n00 Inbox/Выбор.docx\n00 Inbox/Сравнение.xlsx\n"
            "Главный вывод: цены выросли на 5%. Рекомендация — использовать faster-whisper."
        )
        out = PL._clean_final_text(text)
        self.assertIn("Главный вывод: цены выросли", out)
        self.assertIn("faster-whisper", out)
        self.assertNotIn("Сводка по задаче", out)
        self.assertNotIn("Собраны факты", out)
        self.assertNotIn("Проверка системных ресурсов", out)
        self.assertNotIn("00 Inbox", out)

    def test_exact_duplicate_paths_are_not_a_warning(self):
        warnings = PL._doc_dupes(["00 Inbox/Выбор.docx", "00 Inbox/Выбор.docx"])
        self.assertEqual(warnings, [])  # тот же путь второй раз — перезапись (replace), не дубль
        warnings = PL._doc_dupes(["00 Inbox/Выбор.docx", "00 Inbox/Выбор (2).docx"])
        self.assertTrue(warnings)  # разные файлы с одним именем — дубли


class StrictCoverage(unittest.TestCase):
    TASK = (
        "Покажи системное уведомление, запиши в буфер обмена. Система: проверь свободное место на диске. "
        "Открой обе страницы."
    )

    def test_plain_words_do_not_cover_mandatory_items(self):
        plan = {
            "steps": [
                {
                    "role": "Черновик",
                    "out": "черновик",
                    "tools": "all",
                    "instruction": "Покажи системное уведомление, проверь свободное место на диске, открой обе "
                    "страницы и запиши в буфер обмена — по памяти, без инструментов.",
                    "model": "x",
                }
            ]
        }
        out = PL._ensure_mandatory(plan, self.TASK)
        roles = [s["role"] for s in out["steps"]]
        self.assertIn("Уведомление", roles)  # слово «уведомление» в тексте — не покрытие
        self.assertIn("Проверить систему", roles)
        self.assertIn("Открыть источники", roles)
        self.assertIn("Буфер", roles)
        by_role = {s["role"]: s["instruction"] for s in out["steps"]}
        self.assertIn("pc_notify", by_role["Уведомление"])
        self.assertIn("run_command", by_role["Проверить систему"])
        self.assertIn("web_fetch", by_role["Открыть источники"])
        self.assertIn("pc_clipboard_set", by_role["Буфер"])

    def test_tool_mentions_in_a_generic_step_do_not_cover(self):
        plan = {
            "steps": [
                {
                    "role": "Черновик",
                    "out": "черновик",
                    "tools": "all",
                    "instruction": "pc_notify, run_command, web_fetch и pc_clipboard_set",
                    "model": "x",
                }
            ]
        }
        out = PL._ensure_mandatory(plan, self.TASK)
        roles = [s["role"] for s in out["steps"]]
        # «Черновик» упомянул инструменты, но это не dedicated-шаг: пункты всё равно получают свои шаги
        for role in ("Уведомление", "Проверить систему", "Открыть источники", "Буфер"):
            self.assertIn(role, roles)


class RetryFailure(unittest.TestCase):
    def test_a_failed_retry_stops_the_plan_with_step_failed(self):
        v = _vault()
        cid = "abcdef123456"
        chat = {
            "id": cid,
            "title": "План",
            "created": CH._now(),
            "session": CH.current_session(v)["id"],
            "messages": [],
        }
        CH.save_chat(v, chat)
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "Создай Идеи.xlsx",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Создай Идеи.xlsx инструментом make_document",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
                {
                    "role": "Финал",
                    "instruction": "Собери итог",
                    "out": "финал",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
            ],
        }

        class Script:
            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                return "Готово. " + "x" * 200  # и первая попытка, и повтор — без make_document

        with (
            mock.patch.object(PR, "status", lambda vault: STATUS2),
            mock.patch.object(PR, "complete", Script()),
            mock.patch.object(CH, "_drain_queue"),
            mock.patch.object(CH, "_act", lambda *a, **k: "ок"),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        self.assertEqual(ready["status"], "stopped")
        self.assertEqual(ready.get("stop_reason"), "step_failed")
        step = ready["steps"][0]
        self.assertIn("не выполнено даже после повтора", step["note"])
        self.assertTrue(step.get("shortfall_retried"))
        self.assertTrue(step.get("retry_model"))
        # следующие шаги не выполнялись
        self.assertEqual(ready["steps"][1]["status"], "stopped")
        self.assertIn("схема прервана на шаге 1", ready["steps"][1]["note"])
        # warnings покрытия — для остановленного плана
        self.assertTrue(any("файл Идеи.xlsx" in w for w in ready.get("warnings") or []))
        self.assertFalse(any(s2["role"].startswith("Добор") for s2 in ready["steps"]))


class RetryOnShortfall(unittest.TestCase):
    def _run(self, v, cid, plan, script, acts=None, status=STATUS2):
        import contextlib

        def fake_act(vault, cid2, g, call, client, model):
            if acts is not None:
                acts.append(str(call.get("name") or call.get("tool") or ""))
            return "выполнено"

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(PR, "status", lambda vault: status))
            stack.enter_context(mock.patch.object(PR, "complete", script))
            stack.enter_context(mock.patch.object(CH, "_drain_queue"))
            stack.enter_context(mock.patch.object(CH, "_act", fake_act))
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        return next(m for m in msgs if m.get("kind") == "plan")["plan"]

    def _chat(self, v, cid="abcdef123456"):
        chat = {
            "id": cid,
            "title": "План",
            "created": CH._now(),
            "session": CH.current_session(v)["id"],
            "messages": [],
        }
        CH.save_chat(v, chat)
        return cid

    def _step_plan(self, task, instruction, role="Черновик", tools="all"):
        return {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": task,
            "steps": [
                {
                    "role": role,
                    "instruction": instruction,
                    "out": "черновик",
                    "tools": tools,
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }

    def test_mentioned_but_unused_web_fetch_gets_a_retry(self):
        v = _vault()
        cid = self._chat(v)
        fetch = '```mnema web_fetch url="https://news.ru"\n```'

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                # первые три захода модель игнорирует нáджи (без вызовов) → shortfall → повтор вызывает web_fetch
                if self.n <= 3:
                    return "Новости собраны. " + "x" * 200
                return fetch if self.n == 4 else "Открыла страницы."

        acts = []
        plan = self._step_plan("открой страницы и выпиши 2 факта", "открой web_fetch страницы и выпиши факты")
        ready = self._run(v, cid, plan, Script(), acts)
        self.assertEqual(ready["status"], "done")
        self.assertTrue(ready["steps"][0].get("shortfall_retried"))  # повтор на другой модели
        self.assertIn("web_fetch", acts)
        self.assertIn("web_fetch", ready.get("tools_used") or [])
        self.assertFalse(ready.get("warnings"))
        self.assertFalse(any(s2["role"].startswith("Добор") for s2 in ready["steps"]))

    def test_missing_notification_gets_a_retry_call(self):
        v = _vault()
        cid = self._chat(v)
        notify = '```mnema mcp_call name="pc_notify"\n{"text": "Готово"}\n```'

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                return "Готово. " + "x" * 200 if self.n == 1 else notify if self.n == 2 else "Уведомила."

        acts = []
        plan = self._step_plan("пошли уведомление", "покажи pc_notify с итогом")
        ready = self._run(v, cid, plan, Script(), acts)
        self.assertEqual(ready["status"], "done")
        self.assertIn("pc_notify", acts)
        self.assertFalse(ready.get("warnings"))

    def test_a_retry_that_still_fails_stops_the_plan(self):
        v = _vault()
        cid = self._chat(v)

        class Script:
            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                return "Готово. " + "x" * 200  # ни вызова ни в первый раз, ни в повтор

        plan = self._step_plan("пошли уведомление", "покажи pc_notify с итогом")
        ready = self._run(v, cid, plan, Script())
        self.assertEqual(ready["status"], "stopped")
        self.assertEqual(ready.get("stop_reason"), "step_failed")
        self.assertIn("pc_notify не вызван", ready["steps"][0]["note"])
        self.assertTrue(any("уведомление" in w for w in ready.get("warnings") or []))  # покрытие для остановленного

    def test_only_two_shortfall_retries_per_plan(self):
        v = _vault()
        cid = self._chat(v)
        notify = '```mnema mcp_call name="pc_notify"\n{"text": "Готово"}\n```'
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "пошли три уведомления",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "покажи pc_notify",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
                for _ in range(3)
            ],
        }

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                # шаги 1–2: первый заход без вызова, повтор — с вызовом; шаг 3: повторы исчерпаны
                return notify if self.n in (2, 5) else "Готово. " + "x" * 200

        ready = self._run(v, cid, plan, Script())
        self.assertTrue(ready["steps"][0].get("shortfall_retried"))  # повтор 1 израсходован
        self.assertTrue(ready["steps"][1].get("shortfall_retried"))  # повтор 2 израсходован
        self.assertEqual(ready["status"], "stopped")  # третий шаг прерван без третьего повтора
        self.assertEqual(ready.get("stop_reason"), "step_failed")
        third = ready["steps"][2]
        self.assertFalse(third.get("retry_model"))  # повторов больше не осталось


class ToolsNormalization(unittest.TestCase):
    def test_english_roles_with_tool_names_get_tools_all(self):
        plan = {
            "steps": [
                {
                    "role": "Screenshot",
                    "instruction": "Сделай pc_screenshot и сохрани в 00 Inbox/чек-ин.png",
                    "out": "черновик",
                    "tools": "none",
                    "model": "m1",
                },
                {
                    "role": "Sub-Agent",
                    "instruction": "Делегируй вопрос через subagent_run",
                    "out": "черновик",
                    "tools": "none",
                    "model": "m1",
                },
                {
                    "role": "Search",
                    "instruction": "Вызови web_search",
                    "out": "черновик",
                    "tools": "none",
                    "model": "m1",
                },
                {"role": "План", "instruction": "Подумай", "out": "план", "tools": "none", "model": "m1"},
            ]
        }
        out = PL._normalize_tools(plan)
        tools = {s["role"]: s["tools"] for s in out["steps"]}
        self.assertEqual(tools["Screenshot"], "all")  # инструмент в инструкции → tools=all
        self.assertEqual(tools["Sub-Agent"], "all")
        self.assertEqual(tools["Search"], "all")
        self.assertEqual(tools["План"], "none")  # плановый шаг остаётся без инструментов

    def test_tools_none_does_not_cover_an_item(self):
        plan = {
            "steps": [
                {
                    "role": "File Search",
                    "instruction": "найди файлы через find_files",
                    "out": "черновик",
                    "tools": "none",
                    "model": "x",
                }
            ]
        }
        out = PL._ensure_mandatory(plan, "найди файлы по маске *.md")
        roles = [s["role"] for s in out["steps"]]
        # сверка не считает покрытым шаг без инструментов: обязательный шаг добавляется
        self.assertIn("Найти файлы", roles)
        added = [s for s in out["steps"] if s["role"] == "Найти файлы"]
        self.assertEqual(added[0]["tools"], "all")
        self.assertIn("find_files", added[0]["instruction"])


class FinalStepGuarantee(unittest.TestCase):
    def test_a_plan_without_final_gets_an_itog_step(self):
        plan = {
            "steps": [
                {"role": "Черновик", "instruction": "Сделай", "out": "черновик", "tools": "all", "model": "m1"},
                {"role": "Буфер", "instruction": "Запиши в буфер", "out": "черновик", "tools": "all", "model": "m1"},
            ]
        }
        out = PL._ensure_final_step(plan, "Собери отчёт по продажам")
        self.assertEqual(out["steps"][-1]["role"], "Итог")
        self.assertEqual(out["steps"][-1]["out"], "финал")
        self.assertEqual(out["steps"][-1]["tools"], "none")

    def test_a_simple_question_gets_no_itog(self):
        plan = {"steps": [{"role": "Ответ", "instruction": "Ответь", "out": "ответ", "tools": "none", "model": "m1"}]}
        out = PL._ensure_final_step(plan, "Сколько будет 2+2?")
        self.assertEqual(len(out["steps"]), 1)

    def test_the_final_text_comes_from_itog_not_the_buffer(self):
        v = _vault()
        cid = "abcdef123456"
        chat = {
            "id": cid,
            "title": "План",
            "created": CH._now(),
            "session": CH.current_session(v)["id"],
            "messages": [],
        }
        CH.save_chat(v, chat)
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "Собери отчёт по продажам",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Сделай",
                    "out": "черновик",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
                {
                    "role": "Буфер",
                    "instruction": "Запиши в буфер",
                    "out": "черновик",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
                {
                    "role": "Итог",
                    "instruction": "Собери итоговую сводку",
                    "out": "финал",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
            ],
        }

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                if self.n == 1:
                    return "Данные собраны. " + "x" * 200
                if self.n == 2:
                    return "pc_clipboard_set вызван 1 раз"
                return "Итоговая сводка: продажи выросли на 5%."

        with (
            mock.patch.object(PR, "status", lambda vault: STATUS),
            mock.patch.object(PR, "complete", Script()),
            mock.patch.object(CH, "_drain_queue"),
            mock.patch.object(CH, "_act", lambda *a, **k: "ок"),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        texts = [str(m.get("text") or "") for m in msgs]
        self.assertTrue(any("Итоговая сводка: продажи выросли" in t for t in texts))
        self.assertFalse(any("pc_clipboard_set вызван" in t for t in texts))  # не «Буфер»


class SoftCleaning(unittest.TestCase):
    def test_paths_become_names_and_phrases_survive(self):
        text = (
            "Свежий файл: 00 Inbox/чек-ин.png\n"
            "Скриншот: ![Screenshot](00 Inbox/чек-ин.png)\n"
            "Главный вывод: всё работает.\n"
            "Пустое поле: ;"
        )
        out = PL._clean_final_text(text)
        self.assertIn("чек-ин.png", out)  # путь → имя файла
        self.assertIn("Свежий файл: чек-ин.png", out)  # подпись с именем — содержательная
        self.assertIn("Главный вывод: всё работает.", out)  # фраза не порвана
        self.assertNotIn("00 Inbox", out)
        self.assertNotIn("Пустое поле: ;", out)  # пустая подпись не остаётся

    def test_a_standalone_path_line_is_dropped(self):
        out = PL._clean_final_text("Пути к файлам:\n00 Inbox/Отчёт.docx\nИтог готов.")
        self.assertNotIn("00 Inbox", out)
        self.assertIn("Итог готов.", out)


if __name__ == "__main__":
    unittest.main()
