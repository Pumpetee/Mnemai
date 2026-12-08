"""Схема и кривые вызовы инструментов: неполный вызов не роняет шаг — модель получает корректирующее
сообщение и до двух попыток; после двух неудач шаг останавливается с понятной причиной и повторяется на
другой модели. Модели неизвестных вендоров не ставятся на инструментальные шаги, пока есть известная."""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())

from mnema.chat import engine as CH, planner as PL, providers as PR, tools as TL  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import Vault  # noqa: E402

BROKEN_SEARCH = "```mnema web_search\n```"  # без обязательного query
GOOD_SEARCH = '```mnema web_search query="погода в казани"\n```'
BROKEN_MCP = "```mnema mcp_call\n{}\n```"  # без имени инструмента


def _vault() -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    PR.save(v, "openai", models=["m1"], key="sk-test-0000000000000000")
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


def _plan(model: str = "openai:m1", name: str = "m1") -> dict:
    return {
        "id": "fast",
        "title": "Быстро",
        "note": "",
        "task": "Узнай погоду в Казани",
        "steps": [
            {
                "role": "Ответ",
                "instruction": "Найди погоду",
                "out": "черновик",  # инструменты нужны: черновик по файлам — tools=all
                "tools": "all",
                "model": model,
                "model_name": name,
                "provider": name,
            }
        ],
    }


def _run(v: Vault, cid: str, plan: dict, complete) -> dict:
    with (
        patch.object(
            PR,
            "status",
            lambda vault: [
                {"id": "openai", "name": "ChatGPT", "ready": True, "models": [{"id": "m1", "name": "m1"}]},
                {
                    "id": "harness",
                    "name": "DeepSeek Harness",
                    "ready": True,
                    "models": [{"id": "deepseek-flash", "name": "deepseek-flash"}],
                },
            ],
        ),
        patch.object(PR, "complete", complete),
        patch.object(CH, "_drain_queue"),
        patch.object(
            CH, "_act", lambda vault, cid, g, call, client, model: "ок"
        ),  # карточку разрешения отвечает владелец
        patch("mnema.mcp_server.run_action", return_value=("ок", "ок", "")),
    ):
        PL.run(v, cid, plan)
        for _ in range(200):
            if (CH._gen.get(cid) or {}).get("done"):
                break
            time.sleep(0.05)
    msgs = CH.load_chat(v, cid)["messages"]
    ready = next(m for m in msgs if m.get("kind") == "plan")
    return ready["plan"]


class Script:
    """PR.complete: по очереди выдаёт ответы; вызовы записываются вместе с системным промптом."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
        self.calls.append({"pid": pid, "system": system, "messages": messages})
        return self.replies.pop(0) if self.replies else "Готово."


class BrokenCalls(unittest.TestCase):
    def test_a_broken_call_gets_a_correction_and_the_step_succeeds(self):
        v = _vault()
        cid = _chat(v)
        s = Script(BROKEN_SEARCH, GOOD_SEARCH, "Погода: +3.")
        plan = _run(v, cid, _plan(), s)
        step = plan["steps"][0]
        self.assertEqual(plan["status"], "done")
        self.assertNotIn("stop_reason", plan)
        self.assertEqual(step["status"], "ok")
        self.assertEqual(step["actions"], 1)  # сломанный вызов действием не считается
        correction = next(
            (m["text"] for m in s.calls[1]["messages"] if m["role"] == "user" and "Ошибка вызова" in m["text"]),
            "",
        )
        self.assertIn(
            "[Ошибка вызова: инструменту web_search нужен параметр query. Повтори вызов правильно.]", correction
        )

    def test_two_broken_calls_stop_the_step_and_retry_on_another_model(self):
        v = _vault()
        cid = _chat(v)

        def complete(vault, pid, model, system, messages, usage=None, meta=None, stop=None):
            if pid == "openai":
                return BROKEN_MCP  # первая модель дважды криво зовёт инструмент
            return "Готово."

        plan = _run(v, cid, _plan(), complete)
        step = plan["steps"][0]
        self.assertEqual(plan["status"], "done")
        self.assertEqual(step["status"], "ok")
        self.assertTrue(step.get("retried"))
        self.assertEqual(step["retried"]["reason"], "tool_error")
        self.assertEqual(step["model"], "harness:deepseek-flash")  # повтор — на другой модели

    def test_broken_calls_on_both_models_stop_the_plan_with_a_reason(self):
        v = _vault()
        cid = _chat(v)

        def complete(vault, pid, model, system, messages, usage=None, meta=None, stop=None):
            return BROKEN_MCP

        plan = _run(v, cid, _plan(), complete)
        step = plan["steps"][0]
        self.assertEqual(plan["status"], "stopped")
        self.assertEqual(plan["stop_reason"], "tool_error")
        self.assertIn("неполными параметрами", step["note"])
        result = next(m for m in CH.load_chat(v, cid)["messages"] if m.get("kind") == "plan_result")
        self.assertIn("неполными параметрами", result["text"])  # причина — понятная


class StrictExecutors(unittest.TestCase):
    STATUS = [
        {
            "id": "openrouter",
            "name": "OpenRouter",
            "ready": True,
            "models": [
                {"id": "ling-3.0-flash", "name": "ling-3.0-flash", "price_in": 0.01, "price_out": 0.01},
                {
                    "id": "deepseek/deepseek-flash",
                    "name": "deepseek/deepseek-flash",
                    "price_in": 0.28,
                    "price_out": 0.42,
                },
            ],
        }
    ]

    def test_unknown_vendor_not_picked_for_tool_steps_when_a_known_model_exists(self):
        v = _vault()
        with patch.object(PR, "status", lambda vault: self.STATUS):
            rows = PL.available(v)
        by = {r["model"]: r for r in rows}
        self.assertEqual(by["openrouter:ling-3.0-flash"]["klass"], "medium")  # flash — но вендор неизвестен
        want_cheap = PL._pick(rows, 1, set())
        self.assertEqual(want_cheap["model"], "openrouter:ling-3.0-flash")  # «Быстро»: неизвестная допустима
        want_tools = PL._pick(rows, 2, set())
        self.assertEqual(want_tools["model"], "openrouter:deepseek/deepseek-flash")  # инструменты — только известная


class PromptForms(unittest.TestCase):
    def test_planner_prompt_carries_the_exact_call_forms(self):
        v = _vault()
        captured = {}

        def fake_complete(vault, pid, mname, system, messages, **kw):
            captured["system"] = system
            raise RuntimeError("нет сети")

        with (
            patch.object(
                PR,
                "status",
                lambda vault: [
                    {
                        "id": "harness",
                        "name": "DeepSeek Harness",
                        "ready": True,
                        "models": [{"id": "deepseek-flash", "name": "deepseek-flash"}],
                    },
                ],
            ),
            patch.object(PR, "complete", side_effect=fake_complete),
            patch.object(PL, "_memory", lambda vault, pid: ""),
            patch.object(PL, "_history", lambda vault, cid: []),
        ):
            PL.propose(v, "Сделай отчёт")
        system = captured["system"]
        self.assertIn('web_search — {"query": "..."}', system)
        self.assertIn('web_fetch — {"url": "..."}', system)
        self.assertIn('mcp_call — {"tool": "<имя>", "args": {...}}', system)
        self.assertIn('read_file — {"path": "..."}', system)
        self.assertIn("Не вызывай инструмент без обязательных параметров", system)


class McpCallSyntax(unittest.TestCase):
    def test_mcp_call_accepts_tool_key_as_the_name(self):
        call = TL.parse('```mnema mcp_call tool="clients_list"\n{}\n```')
        self.assertEqual(call["name"], "clients_list")
        self.assertIsNone(PL._bad_call(call))


if __name__ == "__main__":
    unittest.main()
