"""Схема не должна галлюцинировать: заявленный путь документа проверяется (корректирующий турн с
инструментами), несуществующие файлы попадают в warnings; «исследовательская» задача без единого вызова
инструмента получает предупреждение; промпт планировщика требует шаг «Сбор фактов» для цен."""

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
    {
        "id": "harness",
        "name": "DeepSeek Harness",
        "ready": True,
        "models": [{"id": "deepseek-flash", "name": "deepseek-flash"}],
    }
]
STATUS2 = [
    {
        "id": "harness",
        "name": "DeepSeek Harness",
        "ready": True,
        "models": [{"id": "deepseek-flash", "name": "deepseek-flash"}],
    },
    {"id": "local", "name": "Local", "ready": True, "models": [{"id": "qwen3", "name": "qwen3"}]},
]
CLAIM = "Готово: документ в 00 Inbox/Отчёт.xlsx."
FIX = '```mnema write_file path="00 Inbox/Отчёт.xlsx"\nданные\n```'
FINAL = "Отчёт готов: 00 Inbox/Отчёт.xlsx."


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


def _plan(task: str, out: str = "черновик") -> dict:
    return {
        "id": "fast",
        "title": "Быстро",
        "note": "",
        "task": task,
        "steps": [
            {
                "role": "Роль",
                "instruction": "Сделай",
                "out": out,
                "tools": "all",
                "model": "harness:deepseek-flash",
                "model_name": "DeepSeek Flash",
                "provider": "DeepSeek",
            }
        ],
    }


def _fake_act(vault, cid, g, call, client, model):
    """Карточка разрешения в тесте не нужна; write_file/make_document создают файл по-настоящему."""
    path = str(call.get("path") or "")
    if call.get("tool") in ("write_file", "make_document") and path:
        p = (vault.root / path.lstrip("/")).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("тестовый документ", encoding="utf-8")
        return "создано"
    return "ок"


class Script:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
        self.calls.append(messages)
        return self.replies.pop(0) if self.replies else "Готово."


def _run(v: Vault, cid: str, plan: dict, complete) -> dict:
    with (
        patch.object(PR, "status", lambda vault: STATUS),
        patch.object(PR, "complete", complete),
        patch.object(CH, "_drain_queue"),
        patch.object(CH, "_act", _fake_act),
    ):
        PL.run(v, cid, plan)
        for _ in range(400):
            if (CH._gen.get(cid) or {}).get("done"):
                break
            time.sleep(0.02)
    msgs = CH.load_chat(v, cid)["messages"]
    ready = next(m for m in msgs if m.get("kind") == "plan")
    return ready["plan"]


def _run2(v: Vault, cid: str, plan: dict, complete, acts=None) -> dict:
    """Прогон с двумя моделями: повтор шага на другой модели возможен."""
    import contextlib

    def fake_act(vault, cid2, g, call, client, model):
        if acts is not None:
            acts.append(str(call.get("name") or call.get("tool") or ""))
        path = str(call.get("path") or "")
        if call.get("tool") in ("write_file", "make_document") and path:
            p = (vault.root / path.lstrip("/")).resolve()
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(str(call.get("body") or "тестовый документ"), encoding="utf-8")
            return "создано"
        return "ок"

    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(PR, "status", lambda vault: STATUS2))
        stack.enter_context(patch.object(PR, "complete", complete))
        stack.enter_context(patch.object(CH, "_drain_queue"))
        stack.enter_context(patch.object(CH, "_act", fake_act))
        PL.run(v, cid, plan)
        for _ in range(400):
            if (CH._gen.get(cid) or {}).get("done"):
                break
            time.sleep(0.02)
    msgs = CH.load_chat(v, cid)["messages"]
    ready = next(m for m in msgs if m.get("kind") == "plan")
    return ready["plan"]


class ClaimedArtifacts(unittest.TestCase):
    def test_a_claimed_missing_file_gets_a_corrective_turn_and_is_fixed(self):
        v = _vault()
        cid = _chat(v)
        s = Script(CLAIM, FIX, FINAL)
        plan = _run(v, cid, _plan("Сделай отчёт"), s)
        self.assertEqual(plan["status"], "done")
        self.assertNotIn("warnings", plan)
        self.assertTrue((v.root / "00 Inbox" / "Отчёт.xlsx").is_file())  # файл создан инструментом
        self.assertEqual(plan["steps"][0]["actions"], 1)
        self.assertTrue(any("не создан" in m["text"] for c in s.calls for m in c if m["role"] == "user"))

    def test_a_file_still_missing_after_the_turn_stops_the_plan(self):
        v = _vault()
        cid = _chat(v)
        s = Script(CLAIM, CLAIM, CLAIM, CLAIM)  # и корректирующий турн, и повтор — только заявляют путь
        plan = _run2(v, cid, _plan("Сделай отчёт"), s)
        self.assertEqual(plan["status"], "stopped")  # повтор на другой модели тоже не создал → прерывание
        self.assertEqual(plan.get("stop_reason"), "step_failed")
        self.assertIn("заявлен файл, которого нет: 00 Inbox/Отчёт.xlsx", plan["steps"][0]["note"])

    def test_a_real_file_in_the_text_is_not_a_warning(self):
        v = _vault()
        (v.root / "00 Inbox" / "Заметка.md").write_text("настоящая", encoding="utf-8")
        cid = _chat(v)
        s = Script("Готово: смотри 00 Inbox/Заметка.md.")
        plan = _run(v, cid, _plan("Заметка: смотри результат"), s)
        self.assertEqual(plan["status"], "done")
        self.assertNotIn("warnings", plan)


class PlannedPathClaims(unittest.TestCase):
    def test_a_planning_step_may_mention_a_file_created_later(self):
        v = _vault()
        cid = _chat(v)
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "Подготовь 00 Inbox/Предложение.md",
            "steps": [
                {
                    "role": "Разбор",
                    "instruction": "Подумай и составь план: создадим 00 Inbox/Предложение.md",
                    "out": "план",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
                {
                    "role": "Создать файлы",
                    "instruction": "Создай 00 Inbox/Предложение.md инструментом make_document",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
            ],
        }
        make = '```mnema make_document path="00 Inbox/Предложение.md"\nтело\n```'
        s = Script("План: создадим 00 Inbox/Предложение.md.", make, "Создан файл.")
        result = _run(v, cid, plan, s)
        self.assertEqual(result["status"], "done")
        self.assertFalse(any("упомянут файл" in w for w in result.get("warnings") or []))

    def test_a_planning_step_with_an_arbitrary_missing_path_gets_no_warning(self):
        v = _vault()
        cid = _chat(v)
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "Подготовь отчёт",
            "steps": [
                {
                    "role": "Разбор",
                    "instruction": "Разложи задачу",
                    "out": "план",
                    "tools": "none",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }
        s = Script("Будущий черновик ляжет в 00 Inbox/Такого-файла-нет.docx.")
        result = _run(v, cid, plan, s)
        self.assertEqual(result["status"], "done")
        self.assertNotIn("warnings", result)  # планировочный шаг может называть будущие файлы

    def test_a_work_step_claiming_an_unplanned_file_gets_a_retry_and_abort(self):
        v = _vault()
        cid = _chat(v)
        claim = "Создан файл 00 Inbox/Придуманный.docx. " + "x" * 200
        s = Script(claim, claim, claim, claim)  # ни корректирующий турн, ни повтор файл не создают
        plan = _run2(v, cid, _plan("Сделай отчёт"), s)
        self.assertEqual(plan["status"], "stopped")
        self.assertEqual(plan.get("stop_reason"), "step_failed")
        self.assertIn("заявлен файл, которого нет: 00 Inbox/Придуманный.docx", plan["steps"][0]["note"])


class DocsNormalization(unittest.TestCase):
    def test_absolute_and_relative_paths_collapse_to_one(self):
        v = _vault()
        cid = _chat(v)
        abs_path = str((v.root / "00 Inbox" / "Предложение.md").resolve())
        w1 = '```mnema write_file path="00 Inbox/Предложение.md"\nтело\n```'
        w2 = f'```mnema write_file path="{abs_path}"\nтело\n```'
        s = Script(w1, w2, "Создано.")
        plan = _run(v, cid, _plan("Сделай документы"), s)
        self.assertEqual(plan["docs"], ["00 Inbox/Предложение.md"])  # один относительный путь, без дубля


class CreateFilesCompleteness(unittest.TestCase):
    TASK = "Создай Предложение.md, Предложение.docx и Улучшения.xlsx"

    def test_create_files_step_creates_every_claimed_file(self):
        v = _vault()
        cid = _chat(v)
        plan = {
            "id": "fast",
            "title": "Быстро",
            "note": "",
            "task": self.TASK,
            "steps": [
                {
                    "role": "Создать файлы",
                    "instruction": (
                        "Создай заявленные файлы инструментом make_document: Предложение.md, Предложение.docx, "
                        "Улучшения.xlsx. Сначала создай или перезапиши файлы, только потом читай что-либо."
                    ),
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }
        m = '```mnema make_document path="00 Inbox/{name}"\nтело\n```'
        long_ok = "Все готовы. " + "x" * 200
        s = Script(
            m.format(name="Предложение.md"),
            "Первый готов.",
            m.format(name="Предложение.docx"),
            "Второй готов.",
            m.format(name="Улучшения.xlsx"),
            long_ok,
        )
        result = _run(v, cid, plan, s)
        for name in ("Предложение.md", "Предложение.docx", "Улучшения.xlsx"):
            self.assertTrue((v.root / "00 Inbox" / name).is_file(), name)
        self.assertEqual(result["steps"][0]["actions"], 3)
        self.assertTrue(any("Ты создал не все файлы" in m2["text"] for c in s.calls for m2 in c))
        self.assertFalse(any("файл Предложение" in w for w in result.get("warnings") or []))


class TopupTwoFiles(unittest.TestCase):
    def test_retry_on_another_model_creates_both_files(self):
        v = _vault()
        cid = _chat(v)
        plan = {
            "id": "fast",
            "title": "Быстро",
            "note": "",
            "task": "Создай Выбор.docx и Сравнение.xlsx",
            "steps": [
                {
                    "role": "Создать файлы",
                    "instruction": "Создай заявленные файлы инструментом make_document: Выбор.docx, Сравнение.xlsx",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                }
            ],
        }
        m = '```mnema make_document path="00 Inbox/{name}"\nтело\n```'
        s = Script("Сделано.", m.format(name="Выбор.docx"), m.format(name="Сравнение.xlsx"), "Создал оба файла.")
        result = _run(v, cid, plan, s)
        self.assertEqual(result["status"], "done")
        for name in ("Выбор.docx", "Сравнение.xlsx"):
            self.assertTrue((v.root / "00 Inbox" / name).is_file(), name)
        self.assertFalse(any(s2["role"].startswith("Добор") for s2 in result["steps"]))  # доборов нет
        self.assertFalse(any("файл Выбор" in w or "файл Сравнение" in w for w in result.get("warnings") or []))


class EditFileRobustness(unittest.TestCase):
    def test_edit_file_applies_with_different_indentation(self):
        from mnema.chat import tools as TL

        v = _vault()
        note = v.root / "00 Inbox" / "Заметка.md"
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text("строка первая\n    строка вторая\n", encoding="utf-8")
        block = '```mnema edit_file path="00 Inbox/Заметка.md"\n<<<\nстрока вторая\n===\nновая\n>>>\n```'
        call = TL.parse(block)
        self.assertIsNotNone(call)
        TL.run(v, call, "owner")
        text = note.read_text(encoding="utf-8")
        self.assertIn("новая", text)
        self.assertNotIn("строка вторая", text)

    def test_two_edit_file_failures_get_the_rewrite_hint(self):
        v = _vault()
        cid = _chat(v)
        bad1 = '```mnema edit_file path="00 Inbox/Нет.md"\n<<<\nнет такого\n===\nx\n>>>\n```'
        bad2 = '```mnema edit_file path="00 Inbox/Нет.md"\n<<<\nнет такого 2\n===\nx\n>>>\n```'
        s = Script(bad1, bad2, "Готово.")

        def fake_act(vault, cid2, g, call, client, model):
            if str(call.get("tool") or "") == "edit_file":
                return "такого файла нет"
            return "ок"

        plan = _plan("Поправь заметку")
        with (
            patch.object(PR, "status", lambda vault: STATUS),
            patch.object(PR, "complete", s),
            patch.object(CH, "_drain_queue"),
            patch.object(CH, "_act", fake_act),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        self.assertTrue(any("перезапиши файл целиком" in m["text"] for c in s.calls for m in c))


class ResearchWarning(unittest.TestCase):
    def test_a_research_task_without_any_tool_call_gets_a_warning(self):
        v = _vault()
        cid = _chat(v)
        s = Script("Whisper стоит около $0.006 за минуту.")
        plan = _run(v, cid, _plan("Сравни цены OpenAI Whisper и faster-whisper", out="критика"), s)
        self.assertEqual(plan["status"], "done")
        self.assertTrue(all(s["actions"] == 0 for s in plan["steps"]))
        self.assertIn(PL.INTERNET_WARNING, plan["warnings"])

    def test_a_plain_text_task_without_calls_has_no_warning(self):
        v = _vault()
        cid = _chat(v)
        s = Script("Поздравляю с днём рождения! Желаю счастья.")
        plan = _run(v, cid, _plan("Напиши поздравление с днём рождения", out="финал"), s)
        self.assertEqual(plan["status"], "done")
        self.assertNotIn("warnings", plan)

    def test_a_research_task_with_files_but_no_web_still_gets_a_warning(self):
        v = _vault()
        cid = _chat(v)
        s = Script('```mnema write_file path="00 Inbox/Цены.txt"\nданные\n```', "Цены собраны.")
        plan = _run(v, cid, _plan("Сравни цены OpenAI Whisper и faster-whisper"), s)
        self.assertEqual(plan["status"], "done")
        self.assertGreater(plan["steps"][0]["actions"], 0)  # файл создан, но веб не вызывался
        self.assertIn(PL.INTERNET_WARNING, plan["warnings"])

    def test_a_research_task_with_web_search_has_no_warning(self):
        v = _vault()
        cid = _chat(v)
        s = Script('```mnema web_search query="цены whisper"\n```', "Цены получены.")
        plan = _run(v, cid, _plan("Сравни цены OpenAI Whisper и faster-whisper"), s)
        self.assertEqual(plan["status"], "done")
        self.assertNotIn("warnings", plan)
        self.assertIn("web_search", plan["tools_used"])


class PlannerPrompt(unittest.TestCase):
    def test_the_prompt_demands_a_fact_collection_step_for_prices(self):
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
            PL.propose(v, "Сравни цены Whisper")
        system = captured["system"].replace("\n", " ")
        self.assertIn("Сбор фактов", system)
        self.assertIn('"tools":"all"', system)
        self.assertIn("вызови web_search/web_fetch и приведи источники с датами", system)
        self.assertIn("не пиши путь, пока файл не создан", system)
        self.assertIn("Запрещено упоминать пути файлов, которые не созданы", system)


class IdempotentDocuments(unittest.TestCase):
    def test_make_document_with_replace_overwrites_instead_of_numbering(self):
        from mnema.chat import tools as TL

        v = _vault()
        p = v.root / "00 Inbox" / "Выбор.docx"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"old")
        call = {"tool": "make_document", "path": str(p), "body": "новый документ", "replace": True}
        with patch("mnema.chat.tools.docx_bytes", return_value=b"new"):
            TL.run(v, call)
        self.assertEqual(p.read_bytes(), b"new")  # перезаписан, «(2)» не появился
        self.assertFalse((p.parent / "Выбор (2).docx").exists())

    def test_make_document_without_replace_keeps_the_old_behavior(self):
        from mnema.chat import tools as TL

        v = _vault()
        p = v.root / "00 Inbox" / "Выбор.docx"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"old")
        call = {"tool": "make_document", "path": str(p), "body": "новый документ"}
        with patch("mnema.chat.tools.docx_bytes", return_value=b"new"):
            TL.run(v, call)
        self.assertEqual(p.read_bytes(), b"old")  # вне плана чужое не перезаписывается
        self.assertTrue((p.parent / "Выбор (2).docx").exists())

    def test_plan_step_overwrites_its_own_document_without_numbering(self):
        v = _vault()
        cid = _chat(v)
        make = '```mnema make_document path="00 Inbox/Выбор.docx"\nдокумент\n```'
        s = Script(make, "Первый вариант готов.", make, "Готово: 00 Inbox/Выбор.docx.")
        plan = {
            "id": "fast",
            "title": "Быстро",
            "note": "",
            "task": "Сделай документ",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Первый",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
                {
                    "role": "Финал",
                    "instruction": "Второй",
                    "out": "финал",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
            ],
        }
        with (
            patch.object(PR, "status", lambda vault: STATUS),
            patch.object(PR, "complete", s),
            patch.object(CH, "_drain_queue"),
            patch("mnema.chat.tools.docx_bytes", return_value=b"doc"),  # настоящий путь: engine ставит replace=True
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        self.assertTrue((v.root / "00 Inbox" / "Выбор.docx").is_file())
        self.assertFalse((v.root / "00 Inbox" / "Выбор (2).docx").exists())
        msgs = CH.load_chat(v, cid)["messages"]
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        self.assertEqual(ready["tools_used"], ["make_document"])
        self.assertEqual(ready["steps"][0]["tools_called"], ["make_document"])


class DuplicateDocuments(unittest.TestCase):
    def test_duplicate_documents_get_a_warning(self):
        v = _vault()
        cid = _chat(v)
        plan = {
            "id": "fast",
            "title": "Быстро",
            "note": "",
            "task": "Сделай документы",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Первый",
                    "out": "черновик",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
                {
                    "role": "Финал",
                    "instruction": "Второй",
                    "out": "финал",
                    "tools": "all",
                    "model": "harness:deepseek-flash",
                    "model_name": "DeepSeek Flash",
                    "provider": "DeepSeek",
                },
            ],
        }
        write1 = '```mnema write_file path="00 Inbox/Дубль.md"\nданные\n```'
        write2 = '```mnema write_file path="00 Inbox/Дубль (2).md"\nданные\n```'
        # длинные ответы: шаг не зацикливается на «продолжаю», каждый шаг пишет файл один раз
        long1 = "Первый готов. " + "x" * 200
        long2 = "Второй готов. " + "x" * 200
        s = Script(write1, long1, write2, long2)
        result = _run(v, cid, plan, s)
        self.assertTrue(any("созданы дубли" in w for w in result.get("warnings") or []))
        self.assertIn("00 Inbox/Дубль.md", result["warnings"][0])


class FactCollectionStep(unittest.TestCase):
    def test_a_research_plan_without_a_web_step_gets_a_fact_collection_step(self):
        plan = {
            "steps": [
                {
                    "role": "Разбор",
                    "out": "план",
                    "tools": "none",
                    "instruction": "Разбей задачу",
                    "model": "harness:deepseek-flash",
                },
                {
                    "role": "Финал",
                    "out": "финал",
                    "tools": "none",
                    "instruction": "Собери",
                    "model": "harness:deepseek-flash",
                },
            ]
        }
        out = PL._ensure_fact_step(plan, "Сравни цены Whisper")
        self.assertEqual(out["steps"][0]["role"], "Сбор фактов")
        self.assertEqual(out["steps"][0]["tools"], "all")
        self.assertIn("web_search", out["steps"][0]["instruction"])

    def test_a_plan_with_a_web_step_and_plain_tasks_stay_untouched(self):
        ok = PL._ensure_fact_step(
            {"steps": [{"role": "Сбор фактов", "out": "черновик", "tools": "all", "instruction": "вызови web_search"}]},
            "Сравни цены Whisper",
        )
        self.assertEqual(len(ok["steps"]), 1)
        plain = PL._ensure_fact_step(
            {"steps": [{"role": "Разбор", "out": "план", "tools": "none", "instruction": "Разбей"}]},
            "Напиши поздравление",
        )
        self.assertEqual(plain["steps"][0]["role"], "Разбор")


def _tool_plan(
    task: str, instruction: str, role: str = "Сбор фактов", out: str = "черновик", tools: str = "all"
) -> dict:
    return {
        "id": "fast",
        "title": "Быстро",
        "note": "",
        "task": task,
        "steps": [
            {
                "role": role,
                "instruction": instruction,
                "out": out,
                "tools": tools,
                "model": "harness:deepseek-flash",
                "model_name": "DeepSeek Flash",
                "provider": "DeepSeek",
            }
        ],
    }


class ToolNudging(unittest.TestCase):
    def test_a_tool_step_that_answered_from_memory_gets_a_corrective_turn(self):
        v = _vault()
        cid = _chat(v)
        s = Script(
            "Whisper стоит около $0.006 за минуту.",
            '```mnema web_search query="цены whisper"\n```',
            "Цены собраны из источников.",
        )
        plan = _run(v, cid, _tool_plan("Сравни цены Whisper", "Найди в интернете цены Whisper"), s)
        self.assertEqual(plan["status"], "done")
        self.assertEqual(plan["steps"][0]["actions"], 1)  # после корректировки инструмент вызван
        self.assertTrue(
            any("не вызвал ни одного инструмента" in m["text"] for c in s.calls for m in c if m["role"] == "user")
        )
        self.assertNotIn("warnings", plan)

    def test_two_failed_corrections_give_a_warning_with_the_step_name(self):
        v = _vault()
        cid = _chat(v)
        s = Script("по памяти раз", "по памяти два", "по памяти три")
        plan = _run(v, cid, _tool_plan("Сравни цены Whisper", "Найди в интернете цены Whisper"), s)
        self.assertEqual(plan["status"], "done")
        self.assertIn(
            "Интернет не использовался: шаг «Сбор фактов» не вызвал инструменты — цифры не проверены",
            plan["warnings"],
        )
        self.assertNotIn(PL.INTERNET_WARNING, plan["warnings"])  # без дубля общего предупреждения
        self.assertIn("инструменты не вызывались", plan["steps"][0]["note"])

    def test_a_plain_text_step_gets_no_correction(self):
        v = _vault()
        cid = _chat(v)
        s = Script("С днём рождения! Желаю счастья.")
        plan = _run(
            v,
            cid,
            _tool_plan("Напиши поздравление", "Напиши тёплое поздравление", role="Ответ", out="ответ", tools="none"),
            s,
        )
        self.assertEqual(plan["status"], "done")
        self.assertFalse(
            any("не вызвал ни одного инструмента" in m["text"] for c in s.calls for m in c if m["role"] == "user")
        )


class ToolStepModels(unittest.TestCase):
    def test_fallback_does_not_put_weak_or_unknown_models_on_tool_steps(self):
        v = _vault()
        status = [
            {"id": "local", "name": "На этом компьютере", "ready": True, "models": [{"id": "qwen3", "name": "Qwen3"}]},
            {
                "id": "harness",
                "name": "DeepSeek Harness",
                "ready": True,
                "models": [
                    {"id": "deepseek-flash", "name": "DeepSeek Flash"},
                    {"id": "amazon/nova-lite-v1", "name": "Nova Lite"},
                    {"id": "deepseek-v4-pro", "name": "DeepSeek V4 Pro"},
                ],
            },
        ]
        with patch.object(PR, "status", lambda vault: status):
            plans = PL.fallback_plans(v, "Сравни цены Whisper")
        for plan in plans:
            tool_steps = [s for s in plan["steps"] if s.get("tools") == "all"]
            self.assertTrue(tool_steps, plan["id"])
            for s in tool_steps:
                # слабые lite-модели на шаги с инструментами не ставятся: есть нормальный выбор
                self.assertNotIn("nova-lite", s["model"], (plan["id"], s["role"]))

    def test_tool_steps_prefer_fast_families(self):
        # инструменты быстрые, тормозит турн модели вокруг вызова: на инструментальные шаги — flash-модель
        v = _vault()
        status = [
            {
                "id": "harness",
                "name": "DeepSeek Harness",
                "ready": True,
                "models": [
                    {"id": "deepseek-flash", "name": "DeepSeek Flash"},
                    {"id": "deepseek-v4-pro", "name": "DeepSeek V4 Pro"},
                ],
            },
        ]
        with patch.object(PR, "status", lambda vault: status):
            rows = PL.available(v)
        s = PL._step(rows, set(), "Черновик", "черновик", "Сделай", want=2, tools=True)
        self.assertEqual(s["model"], "harness:deepseek-flash")  # свободная быстрая модель — для инструментов
        # занятая flash не заставляет повторяться и не ломает экономику: берётся следующая по лестнице
        s2 = PL._step(rows, {"harness:deepseek-flash"}, "Черновик", "черновик", "Сделай", want=2, tools=True)
        self.assertEqual(s2["model"], "harness:deepseek-v4-pro")


class MemoryProtection(unittest.TestCase):
    def test_write_file_to_inbox_md_is_refused(self):
        from mnema.chat import tools as TL

        v = _vault()
        block = '```mnema write_file path="00 Inbox/Inbox.md"\n# своё\n```'
        call = TL.parse(block)
        self.assertIsNotNone(call)
        with self.assertRaises(TL.Refused):
            TL.run(v, call, "owner")
        self.assertNotIn("# своё", v.read_raw("00 Inbox/Inbox.md") or "")  # файл не тронут

    def test_inbox_md_never_lands_in_docs_or_remember(self):
        v = _vault()
        cid = _chat(v)
        bad = '```mnema write_file path="00 Inbox/Inbox.md"\n# своё\n```'
        good = '```mnema write_file path="00 Inbox/Отчёт.md"\nтело\n```'
        s = Script(bad, good, "Готово. " + "x" * 200)
        result = _run(v, cid, _plan("Сделай отчёт"), s)
        self.assertIn("00 Inbox/Отчёт.md", result["docs"])
        self.assertNotIn("Inbox.md", " ".join(result["docs"]))  # системный файл не артефакт и не в памяти
        self.assertNotIn("Inbox.md", v.read_raw("00 Inbox/Inbox.md") or "")


class PravkaStep(unittest.TestCase):
    def test_a_task_with_pravka_gets_the_step(self):
        plan = {
            "steps": [
                {
                    "role": "Черновик",
                    "out": "черновик",
                    "tools": "all",
                    "instruction": "Напиши Записка.md",
                    "model": "x",
                }
            ]
        }
        out = PL._ensure_mandatory(
            plan, "Правка: прочитай черновик Записка.md, добавь рекомендации, перепиши с пометкой Изменения (v2)"
        )
        roles = [s["role"] for s in out["steps"]]
        self.assertIn("Правка черновика", roles)
        step = next(s for s in out["steps"] if s["role"] == "Правка черновика")
        self.assertIn("Записка.md", step["instruction"])
        self.assertIn("edit_file", step["instruction"])
        self.assertIn("Изменения (v2)", step["instruction"])

    def test_an_editing_step_with_file_and_tool_covers_pravka(self):
        plan = {
            "steps": [
                {
                    "role": "Правки",
                    "out": "черновик",
                    "tools": "all",
                    "instruction": "перепиши Записка.md через write_file",
                    "model": "x",
                }
            ]
        }
        out = PL._ensure_mandatory(plan, "перепиши черновик с пометкой v2")
        self.assertEqual(len(out["steps"]), 1)  # инструмент + файл — покрыто


class StubDetection(unittest.TestCase):
    def test_stubs_cause_a_retry_and_then_abort(self):
        v = _vault()
        cid = _chat(v)
        make = '```mnema make_document path="00 Inbox/Записка.md"\nРаздел 1\nзаполняется на шаге 4\n```'

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                return make if self.n == 1 else "Готово. " + "x" * 200

        def fake_act(vault, cid2, g, call, client, model):
            path = str(call.get("path") or "")
            if call.get("tool") in ("write_file", "make_document") and path:
                p = (vault.root / path.lstrip("/")).resolve()
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(str(call.get("body") or "тестовый документ"), encoding="utf-8")
                return "создано"
            return "ок"

        result = _run2(v, cid, _plan("Сделай записку"), Script())
        self.assertEqual(result["status"], "stopped")  # повтор тоже не заполнил — прерывание
        self.assertEqual(result.get("stop_reason"), "step_failed")
        self.assertIn("заглушки", result["steps"][0]["note"])
        self.assertFalse(any(s["role"].startswith("Добор") for s in result["steps"]))  # доборов нет


class SheetCheck(unittest.TestCase):
    def test_xlsx_sheets_reader(self):
        import zipfile

        v = _vault()
        p = v.root / "00 Inbox" / "Листы.xlsx"
        p.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(p, "w") as z:
            z.writestr(
                "xl/workbook.xml",
                '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheet/2006/main">'
                '<sheets><sheet name="Источники" sheetId="1"/></sheets></workbook>',
            )
        self.assertEqual(PL._xlsx_sheets(p), ["Источники"])

    def test_missing_requested_sheet_causes_a_retry_and_then_abort(self):
        v = _vault()
        cid = _chat(v)
        make = '```mnema make_document path="00 Inbox/Свод.xlsx"\nданные\n```'
        # _fake_act пишет текст, а не настоящий xlsx: лист «Выводы» не появится → повтор не поможет → прерывание

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                return make if self.n == 1 else "Готово. " + "x" * 200

        result = _run2(v, cid, _plan('Создай Свод.xlsx с листами «Источники» и «Выводы»'), Script())
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result.get("stop_reason"), "step_failed")
        self.assertIn("нет листов", result["steps"][0]["note"])
        self.assertFalse(any(s["role"].startswith("Добор") for s in result["steps"]))


class FinalResultText(unittest.TestCase):
    def test_plan_result_uses_the_final_step_not_the_topup(self):
        v = _vault()
        cid = _chat(v)
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "запиши итог в буфер обмена",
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
        clip = '```mnema mcp_call name="pc_clipboard_set"\n{"text": "итог"}\n```'

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                if self.n == 1:
                    return "Готово. " + "x" * 200
                if self.n == 2:
                    return "Финальная версия записки. " + "x" * 200
                return clip

        with (
            patch.object(PR, "status", lambda vault: STATUS),
            patch.object(PR, "complete", Script()),
            patch.object(CH, "_drain_queue"),
            patch.object(CH, "_act", lambda *a, **k: "выполнено"),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        texts = [str(m.get("text") or "") for m in msgs]
        self.assertTrue(any("Финальная версия записки" in t for t in texts))  # итог — текст «Финала»
        self.assertFalse(any("pc_clipboard_set вызван" in t for t in texts))  # не вывод добора


class FinalDocs(unittest.TestCase):
    def test_final_docs_exclude_drafts_and_working_tables(self):
        docs = ["00 Inbox/Записка.md", "00 Inbox/Записка-черновик.md", "00 Inbox/Сравнение.xlsx"]
        self.assertEqual(PL._final_docs([], docs), ["00 Inbox/Записка.md"])

    def test_final_step_names_the_final_files_when_everything_else_is_service(self):
        steps = [{"role": "Финал", "out": "финал", "output": "Итог собран в 00 Inbox/Аудит.docx."}]
        docs = ["00 Inbox/Аудит-черновик.md", "00 Inbox/Аудит-таблица.xlsx", "00 Inbox/Аудит.docx"]
        self.assertEqual(PL._final_docs(steps, docs), ["00 Inbox/Аудит.docx"])  # не-служебный документ

    def test_service_tables_and_drafts_are_not_final(self):
        docs = ["00 Inbox/Аудит-черновик.md", "00 Inbox/Аудит-таблица.xlsx", "00 Inbox/Аудит.docx"]
        self.assertEqual(PL._final_docs([], docs), ["00 Inbox/Аудит.docx"])

    def test_inbox_md_is_not_in_docs_or_final_docs(self):
        v = _vault()
        cid = _chat(v)
        bad = '```mnema write_file path="00 Inbox/Inbox.md"\n# своё\n```'
        good = '```mnema write_file path="00 Inbox/Отчёт.md"\nтело\n```'
        s = Script(bad, good, "Готово. " + "x" * 200)
        result = _run(v, cid, _plan("Сделай отчёт"), s)
        self.assertNotIn("Inbox.md", " ".join(result["docs"]))
        self.assertNotIn("Inbox.md", " ".join(result.get("final_docs") or []))

    def test_ui_shows_the_final_summary_and_badges(self):
        import pathlib

        js = pathlib.Path("mnema/ui/js/41-plan.js").read_text(encoding="utf-8")
        self.assertIn('${tr("Итог")}', js)  # строка «Итог: …» в рендере
        self.assertIn("planDocBadge", js)
        self.assertIn("MEMORY_SYSTEM_FILES", js)
        self.assertIn("inbox.md", js)  # системные файлы памяти скрыты


class FinalTextRegression(unittest.TestCase):
    def test_three_clipboard_topup_calls_do_not_replace_the_final_text(self):
        v = _vault()
        cid = _chat(v)
        plan = {
            "id": "auto",
            "title": "Автоматическая",
            "note": "",
            "task": "запиши итог в буфер обмена",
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
        clip = '```mnema mcp_call name="pc_clipboard_set"\n{"text": "итог"}\n```'

        class Script:
            def __init__(self):
                self.n = 0

            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                self.n += 1
                if self.n == 1:
                    return "Готово. " + "x" * 200
                if self.n == 2:
                    return "Финальная версия аналитической записки. " + "x" * 200
                if self.n <= 5:
                    return clip  # три вызова в доборе буфера
                return "Готово. " + "x" * 200

        with (
            patch.object(PR, "status", lambda vault: STATUS),
            patch.object(PR, "complete", Script()),
            patch.object(CH, "_drain_queue"),
            patch.object(CH, "_act", lambda *a, **k: "выполнено"),
        ):
            PL.run(v, cid, plan)
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        texts = [str(m.get("text") or "") for m in msgs]
        self.assertTrue(any("Финальная версия аналитической записки" in t for t in texts))
        self.assertFalse(any("pc_clipboard_set вызван" in t for t in texts))  # не текст добора
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        self.assertIn("final_docs", ready)  # ключ всегда присутствует, даже пустой


class NewToolTopup(unittest.TestCase):
    def test_read_file_marker_gets_a_retry_on_another_model(self):
        v = _vault()
        cid = _chat(v)
        read = '```mnema read_file path="00 Inbox/Записка.md"\n```'
        plan = {
            "id": "fast",
            "title": "Быстро",
            "note": "",
            "task": "прочитай файл Записка.md",
            "steps": [
                {
                    "role": "Черновик",
                    "instruction": "Прочитай файл Записка.md (read_file)",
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
                return "Готово. " + "x" * 200 if self.n == 1 else read if self.n == 2 else "Прочитала файл."

        acts = []

        def fake_act(vault, cid2, g, call, client, model):
            acts.append(str(call.get("name") or call.get("tool") or ""))
            return "текст файла"

        ready = _run2(v, cid, plan, Script(), acts)
        self.assertEqual(ready["status"], "done")
        self.assertTrue(ready["steps"][0].get("shortfall_retried"))
        self.assertIn("read_file", acts)  # повтор реально прочитал
        self.assertFalse(any(s["role"].startswith("Добор") for s in ready["steps"]))


if __name__ == "__main__":
    unittest.main()
