"""Скорость схемы: критика/финал/план/ответ работают без инструментов, не больше 4 вызовов инструментов на
шаг, мягкий лимит шага 180 с, таймаут одного MCP-вызова 60 с с одним повтором, оценка времени учитывает
ожидаемые инструменты и измеренную статистику моделей."""

import contextlib
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())

from mnema.agent import profile as P  # noqa: E402
from mnema.chat import engine as CH, planner as PL, providers as PR, tools as TL  # noqa: E402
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
TOOL = '```mnema read_file path="notes.md"\n```'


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


def _plan(out: str, tools: str | None = None) -> dict:
    step = {
        "role": "Роль",
        "instruction": "Сделай",
        "out": out,
        "model": "harness:deepseek-flash",
        "model_name": "DeepSeek Flash",
        "provider": "DeepSeek",
    }
    if tools:
        step["tools"] = tools
    return {"id": "fast", "title": "Быстро", "note": "", "task": "Задача", "steps": [step]}


class Script:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
        self.calls.append({"system": system, "messages": messages})
        return self.replies.pop(0) if self.replies else "Готово."


def _run(v: Vault, cid: str, plan: dict, complete, *patches):
    cms = [
        patch.object(PR, "status", lambda vault: STATUS),
        patch.object(PR, "complete", complete),
        patch.object(CH, "_drain_queue"),
        patch.object(CH, "_act", lambda *a, **k: "ок"),
    ]
    cms += [patch.object(t, a, n) for t, a, n in patches]
    with contextlib.ExitStack() as stack:
        for cm in cms:
            stack.enter_context(cm)
        PL.run(v, cid, plan)
        for _ in range(400):
            if (CH._gen.get(cid) or {}).get("done"):
                break
            time.sleep(0.02)
    msgs = CH.load_chat(v, cid)["messages"]
    ready = next(m for m in msgs if m.get("kind") == "plan")
    return ready["plan"]


class NoToolsForCritic(unittest.TestCase):
    def test_critic_step_gets_no_tools_and_the_rule(self):
        v = _vault()
        cid = _chat(v)
        s = Script('```mnema web_search query="погода"\n```', "Критика готова.")
        with patch.object(TL, "parse", side_effect=AssertionError("парсер не должен вызываться без инструментов")):
            plan = _run(v, cid, _plan("критика"), s)
        step = plan["steps"][0]
        self.assertEqual(plan["status"], "done")
        self.assertEqual(step["status"], "ok")
        self.assertEqual(step["tools"], "none")
        self.assertIn("Инструменты на этом шаге недоступны", s.calls[0]["system"])

    def test_final_step_gets_no_tools_by_default(self):
        self.assertEqual(PL._step_tools({"out": "финал"}), "none")
        self.assertEqual(PL._step_tools({"out": "план"}), "none")
        self.assertEqual(PL._step_tools({"out": "ответ"}), "none")
        self.assertEqual(PL._step_tools({"out": "черновик"}), "all")
        self.assertEqual(PL._step_tools({"out": "критика", "tools": "all"}), "all")  # явное поле сильнее


class StepLimits(unittest.TestCase):
    def _tools(self, n: int) -> list[str]:
        return [f'```mnema read_file path="notes{i}.md"\n```' for i in range(n)]  # разные вызовы: не «цикл»

    def test_a_step_with_tools_is_limited_to_ten_calls(self):
        v = _vault()
        cid = _chat(v)
        make = [f'```mnema make_document path="00 Inbox/d{i}.md"\nданные\n```' for i in range(4)]
        read = self._tools(4)
        fetch = [f'```mnema web_fetch url="https://s{i}.ru"\n```' for i in range(3)]
        s = Script(*make, *read[:3], *fetch, read[3], "Итог: пункты.")  # 11-й блок — превышение общего лимита
        plan = _run(v, cid, _plan("черновик"), s)
        step = plan["steps"][0]
        self.assertEqual(plan["status"], "done")
        self.assertEqual(step["actions"], 10)  # одиннадцатый вызов не выполняется
        self.assertIn("достигнут лимит вызовов инструментов", step["note"])

    def test_web_search_is_limited_to_two_calls_per_step(self):
        v = _vault()
        cid = _chat(v)
        ws = [f'```mnema web_search query="цены {i}"\n```' for i in range(3)]
        s = Script(*ws, "Итог: цены собраны.")
        executed = []
        seen = []

        def fake_act(vault, cid2, g, call, client, model):
            executed.append(1)
            return "результат поиска"

        def complete(vault, pid, model, system, messages, usage=None, meta=None, stop=None):
            seen.extend(m["text"] for m in messages)
            return s(vault, pid, model, system, messages, usage=usage, meta=meta, stop=stop)

        cms = [
            patch.object(PR, "status", lambda vault: STATUS),
            patch.object(PR, "complete", complete),
            patch.object(CH, "_drain_queue"),
            patch.object(CH, "_act", fake_act),
        ]
        with contextlib.ExitStack() as stack:
            for cm in cms:
                stack.enter_context(cm)
            PL.run(v, cid, _plan("черновик"))
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        step = ready["steps"][0]
        self.assertEqual(step["actions"], 2)  # третий web_search не выполняется
        self.assertEqual(len(executed), 2)
        self.assertTrue(any("лимит на этот инструмент в шаге исчерпан" in t for t in seen))

    def test_step_stops_after_120_seconds_without_progress(self):
        v = _vault()
        cid = _chat(v)
        clock = {"now": 1000.0}

        class BrokenScript:
            def __call__(self, vault, pid, model, system, messages, usage=None, meta=None, stop=None):
                return "```mnema web_search\n```"  # всегда сломанный вызов: коррекции не считаются прогрессом

        def fake_time():
            return clock["now"]

        def complete(vault, pid, model, system, messages, usage=None, meta=None, stop=None):
            clock["now"] += 65.0
            return BrokenScript()(vault, pid, model, system, messages, usage=usage, meta=meta, stop=stop)

        plan = _run(
            v,
            cid,
            _plan("черновик"),
            complete,
            (PL, "time", SimpleNamespace(time=fake_time, monotonic=fake_time, strftime=time.strftime)),
        )
        step = plan["steps"][0]
        self.assertIn("нет прогресса 120 с", step["note"])  # бездействие остановило шаг, а не старый лимит 180 с

    def test_step_has_a_hard_600_second_cap(self):
        v = _vault()
        cid = _chat(v)
        clock = {"now": 1000.0}
        make = [f'```mnema make_document path="00 Inbox/h{i}.md"\nданные\n```' for i in range(4)]
        read = self._tools(3)
        s = Script(*make, *read, "Итог.")  # 7 вызовов: 4 make_document + 3 read_file — в пределах лимитов

        def fake_time():
            return clock["now"]

        def complete(vault, pid, model, system, messages, usage=None, meta=None, stop=None):
            clock["now"] += 100.0  # 7 турнов по 100 с: восьмой тур не успевает до 600 с
            return s(vault, pid, model, system, messages, usage=usage, meta=meta, stop=stop)

        plan = _run(
            v,
            cid,
            _plan("черновик"),
            complete,
            (PL, "time", SimpleNamespace(time=fake_time, monotonic=fake_time, strftime=time.strftime)),
        )
        step = plan["steps"][0]
        self.assertEqual(plan["status"], "done")
        self.assertIn("превышен максимум времени шага (600 с)", step["note"])
        self.assertEqual(step["actions"], 7)

    def test_a_duplicate_tool_call_is_served_from_cache(self):
        v = _vault()
        cid = _chat(v)
        tool = '```mnema web_search query="цены whisper"\n```'
        s = Script(tool, tool, "Цены собраны.")
        executed = []
        seen = []

        def fake_act(vault, cid2, g, call, client, model):
            executed.append(1)
            return "результат поиска"

        def complete(vault, pid, model, system, messages, usage=None, meta=None, stop=None):
            seen.extend(m["text"] for m in messages)
            return s(vault, pid, model, system, messages, usage=usage, meta=meta, stop=stop)

        cms = [
            patch.object(PR, "status", lambda vault: STATUS),
            patch.object(PR, "complete", complete),
            patch.object(CH, "_drain_queue"),
            patch.object(CH, "_act", fake_act),
        ]
        with contextlib.ExitStack() as stack:
            for cm in cms:
                stack.enter_context(cm)
            PL.run(v, cid, _plan("черновик"))
            for _ in range(400):
                if (CH._gen.get(cid) or {}).get("done"):
                    break
                time.sleep(0.02)
        msgs = CH.load_chat(v, cid)["messages"]
        ready = next(m for m in msgs if m.get("kind") == "plan")["plan"]
        step = ready["steps"][0]
        self.assertEqual(step["actions"], 1)  # второй одинаковый вызов не выполняется
        self.assertEqual(len(executed), 1)
        self.assertTrue(any("уже вызывал этот инструмент" in t for t in seen))  # модели отдан кэш с пометкой


class ToolStepModelPick(unittest.TestCase):
    def test_tool_steps_skip_slow_reasoning_models(self):
        v = _vault()
        status = [
            {
                "id": "harness",
                "name": "DeepSeek Harness",
                "ready": True,
                "models": [
                    {"id": "qwen3-32b", "name": "qwen3-32b"},
                    {"id": "deepseek-flash", "name": "DeepSeek Flash"},
                ],
            },
        ]
        with patch.object(PR, "status", lambda vault: status):
            rows = PL.available(v)
        s = PL._step(rows, set(), "Черновик", "черновик", "Сделай", want=2, tools=True, mode="auto")
        self.assertEqual(s["model"], "harness:deepseek-flash")  # медленная reasoning-модель не берётся
        # если быстрой нет — берётся та, что есть: шаг не остаётся без исполнителя
        only_slow = [r for r in rows if "flash" not in r["name"].lower()]
        s2 = PL._step(only_slow, set(), "Черновик", "черновик", "Сделай", want=2, tools=True, mode="auto")
        self.assertEqual(s2["model"], "harness:qwen3-32b")


class McpCallTimeout(unittest.TestCase):
    def test_mcp_call_times_out_in_60_seconds_with_one_retry(self):
        v = _vault()
        calls = []

        def slow(vault, call, client):
            calls.append(1)
            time.sleep(0.2)
            return ("ок", "ок", "")

        with patch("mnema.chat.engine.MCP_CALL_SECONDS", 0.05), patch("mnema.mcp_server.run_action", slow):
            with self.assertRaises(TimeoutError):
                CH._mcp_call_with_timeout(v, {"tool": "mcp_call", "name": "clients_list"}, "owner")
        self.assertEqual(len(calls), 2)  # один повтор

    def test_mcp_call_retry_succeeds_when_the_first_attempt_hangs(self):
        v = _vault()
        state = {"n": 0}

        def flaky(vault, call, client):
            state["n"] += 1
            if state["n"] == 1:
                time.sleep(0.2)
            return ("ок", "ок", "")

        with patch("mnema.chat.engine.MCP_CALL_SECONDS", 0.05), patch("mnema.mcp_server.run_action", flaky):
            out = CH._mcp_call_with_timeout(v, {"tool": "mcp_call", "name": "clients_list"}, "owner")
        self.assertEqual(out, ("ок", "ок", ""))
        self.assertEqual(state["n"], 2)  # первый просрочен, второй ответил


class EstimateWithTools(unittest.TestCase):
    def test_estimate_adds_the_expected_tool_time(self):
        with_tools = {"steps": [dict(_plan("черновик")["steps"][0], tools="all")]}
        without_tools = {"steps": [dict(_plan("черновик")["steps"][0], tools="none")]}
        PL.estimate(with_tools, "Задача", 0)
        PL.estimate(without_tools, "Задача", 0)
        diff = with_tools["steps"][0]["est"]["seconds"] - without_tools["steps"][0]["est"]["seconds"]
        self.assertAlmostEqual(diff, 24.0, delta=0.01)  # 12 с × 2 вызова у быстрой модели (flash)

    def test_estimate_uses_the_measured_model_seconds_when_they_exist(self):
        v = _vault()
        P.save(v, {"model_avg_seconds": {"harness:deepseek-flash": 7.5}})
        plan = _plan("критика")
        PL.estimate(plan, "Задача", 0, vault=v)
        self.assertEqual(plan["steps"][0]["est"]["seconds"], 13.5)  # 7.5 + 6 с облачной базовой задержки

    def test_estimate_without_statistics_keeps_the_table(self):
        v = _vault()
        plan = _plan("критика")
        PL.estimate(plan, "Задача", 0, vault=v)
        self.assertGreater(plan["steps"][0]["est"]["seconds"], 0)


class PlannerPrompt(unittest.TestCase):
    def test_the_planner_prompt_carries_the_tools_field_and_the_rule(self):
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
            PL.propose(v, "Сделай отчёт")
        system = captured["system"]
        self.assertIn('"tools"', system)
        self.assertIn("Критик, финал, план и ответ инструменты не вызывают", system)
        self.assertIn('"tools":"all"', system)


if __name__ == "__main__":
    unittest.main()
