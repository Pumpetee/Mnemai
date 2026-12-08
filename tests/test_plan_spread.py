"""«Схема» подбирает разных исполнителей под задачу, а не один и тот же набор ИИ.

Владелец (25.11.2026): «Под любую задачу в мнеами всегда в „Схема“ выдается один и тот же набор ИИ».
Две причины найдены и закрыты: (1) экономическая ступень «не дороже 2× дешёвого шага» сваливала все дорогие
шаги на одну и ту же дешёвую модель; (2) обязательные пункты, файл-результат и вставленный «Сбор фактов» копировали
модель первого шага. Теперь каждый такой шаг получает своего исполнителя, а ступень раскладывает замены по разным
дешёвым моделям.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())

from mnema.chat import planner as PL, providers as PR  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import Vault  # noqa: E402

TASK_ALL = (
    "Проверь систему: диск, память и версию ОС. Создай Идеи.xlsx, открой источники по теме, "
    "покажи уведомление и запиши итог в буфер обмена."
)

# цены — как у каталога: дешёвая полоса в несколько моделей, дорогие модели сильно выше
PRICES = {
    ("local", "qwen3"): (0.0, 0.0),
    ("openrouter", "model a"): (0.05, 0.05),
    ("openrouter", "model b"): (0.08, 0.08),
    ("openrouter", "model c"): (0.1, 0.1),
    ("openrouter", "model d"): (0.2, 0.2),
    ("openrouter", "model strong"): (10.0, 10.0),
    ("openrouter", "model dear"): (30.0, 30.0),
}


def _price(pid: str, name: str) -> tuple[float, float]:
    return PRICES.get((pid, str(name).lower()), (1.0, 3.0))


def _row(mid: str, name: str, klass: str, pin: float, pout: float, tools: bool = True) -> dict:
    return {
        "model": "openrouter:" + mid,
        "name": name,
        "provider": "OpenRouter",
        "pid": "openrouter",
        "free": False,
        "tier": PL._TIER.get(klass, 2),
        "klass": klass,
        "canonical": "",  # unknown vendor: _pick keeps every ordinary row of the ladder
        "tools": tools,
        "ctx": 128000,
        "price_in": pin,
        "price_out": pout,
    }


ROWS = [
    _row("model-a", "Model A", "medium", 0.05, 0.05),
    _row("model-b", "Model B", "medium", 0.08, 0.08),
    _row("model-c", "Model C", "medium", 0.1, 0.1),
    _row("model-d", "Model D", "medium", 0.2, 0.2),
    _row("model-strong", "Model Strong", "strong", 10.0, 10.0),
    _row("model-dear", "Model Dear", "top", 30.0, 30.0),
]


def _step(role: str, model: str, name: str, out: str = "черновик", tools: str = "all") -> dict:
    return {
        "role": role,
        "instruction": f"инструкция {role}",
        "out": out,
        "tools": tools,
        "model": model,
        "model_name": name,
        "provider": "OpenRouter",
    }


class MandatoryStepsGetTheirOwnExecutors(unittest.TestCase):
    def test_mandatory_steps_do_not_copy_the_first_step_model(self):
        plan = {"steps": [_step("Черновик", "openrouter:model-strong", "Model Strong")]}
        with patch.object(PL, "_price", side_effect=_price):
            out = PL._ensure_mandatory(plan, TASK_ALL, ROWS)
        roles = [s["role"] for s in out["steps"]]
        for role in ("Создать файлы", "Открыть источники", "Проверить систему", "Уведомление", "Буфер"):
            self.assertIn(role, roles)
        added = [s for s in out["steps"] if s.get("mandatory")]
        models = [s["model"] for s in added]
        self.assertGreaterEqual(len(set(models)), 3, models)  # не пять одинаковых строк
        self.assertNotIn("openrouter:model-strong", models)  # и не копия первого шага
        for s in added:
            self.assertTrue(s["model"], s)  # у каждого шага есть модель

    def test_mandatory_steps_stay_tool_capable(self):
        rows = [dict(r, tools=False) for r in ROWS] + [_row("model-tools", "Model Tools", "medium", 0.3, 0.3)]
        plan = {"steps": [_step("Черновик", "openrouter:model-tools", "Model Tools")]}
        with patch.object(PL, "_price", side_effect=_price):
            out = PL._ensure_mandatory(plan, TASK_ALL, rows)
        by_model = {r["model"]: r["tools"] for r in rows}
        for s in out["steps"]:
            if s.get("mandatory"):
                self.assertTrue(by_model.get(s["model"], True), s["model"])  # шаг с инструментами — tool-модель

    def test_result_step_uses_its_own_executor(self):
        plan = {"steps": [_step("Черновик", "openrouter:model-strong", "Model Strong")]}
        with patch.object(PL, "_price", side_effect=_price):
            out = PL._ensure_result_step(plan, "Проанализируй договоры и сделай выводы", ROWS)
        step = next(s for s in out["steps"] if s["role"] == "Сохранить результат")
        self.assertNotEqual(step["model"], "openrouter:model-strong")
        self.assertTrue(step["model"])

    def test_fact_step_uses_its_own_executor(self):
        plan = {"steps": [_step("Ответ", "openrouter:model-dear", "Model Dear", out="ответ", tools="none")]}
        with patch.object(PL, "_price", side_effect=_price):
            out = PL._ensure_fact_step(plan, "Сравни цены на ноутбуки", ROWS)
        self.assertEqual(out["steps"][0]["role"], "Сбор фактов")
        self.assertNotEqual(out["steps"][0]["model"], "openrouter:model-dear")
        self.assertTrue(out["steps"][0]["model"])


class EconomySpreadsInsteadOfCollapsing(unittest.TestCase):
    def _plan(self) -> dict:
        return {
            "steps": [
                _step("Разбор", "openrouter:model-a", "Model A", out="план", tools="none"),
                _step("Черновик", "openrouter:model-strong", "Model Strong"),
                _step("Сверка", "openrouter:model-strong", "Model Strong"),
                _step("Сборка", "openrouter:model-strong", "Model Strong"),
            ]
        }

    def test_dear_steps_do_not_land_on_one_and_the_same_model(self):
        plan = self._plan()
        cap = 0.1 * 2.0  # дешёвый шаг Model A (0.05+0.05) — ступень 2×
        with patch.object(PL, "_price", side_effect=_price):
            PL._cap_expensive_steps(plan, ROWS, "Задача", 0)
            models = [s["model"] for s in plan["steps"]]
            self.assertGreaterEqual(len(set(models)), 3, models)  # дешёвая полоса, а не одна модель на всё
            for s in plan["steps"][1:]:
                self.assertLessEqual(PL._plan_price(s), cap + 1e-9, s["model"])
                self.assertTrue(s["downgraded"])

    def test_the_cap_never_makes_a_step_dearer(self):
        plan = {
            "steps": [
                _step("Разбор", "openrouter:model-a", "Model A", out="план", tools="none"),
                _step("Черновик", "openrouter:model-strong", "Model Strong"),
            ]
        }
        dear = _step("X", "openrouter:model-strong", "Model Strong")
        with patch.object(PL, "_price", side_effect=_price):
            before = PL._plan_price(dear)
            PL._cap_expensive_steps(plan, ROWS, "Задача", 0)
            self.assertLess(PL._plan_price(plan["steps"][1]), before)

    def test_a_routine_system_check_is_not_a_quality_step(self):
        plan = {
            "steps": [
                _step("Разбор", "openrouter:model-a", "Model A", out="план", tools="none"),
                _step("Проверить систему", "openrouter:model-strong", "Model Strong"),
                _step("Проверка", "openrouter:model-strong", "Model Strong", out="критика", tools="none"),
            ]
        }
        with patch.object(PL, "_price", side_effect=_price):
            PL._cap_expensive_steps(plan, ROWS, "Задача", 0)
            # df/free/uname — механика: шаг уходит в дешёвую полосу, а «Проверка» остаётся качественной
            self.assertLessEqual(PL._plan_price(plan["steps"][1]), 0.2 + 1e-9)
            self.assertTrue(plan["steps"][1]["downgraded"])
            self.assertEqual(plan["steps"][2]["model"], "openrouter:model-strong")
            self.assertNotIn("downgraded", plan["steps"][2])

    def test_free_steps_stay_untouched_and_critical_keeps_two(self):
        plan = {
            "steps": [
                {
                    "role": "Разбор",
                    "instruction": "разбор",
                    "out": "план",
                    "tools": "none",
                    "model": "local:qwen3",
                    "model_name": "qwen3",
                    "provider": "local",
                },
                _step("Проверка", "openrouter:model-dear", "Model Dear", out="критика", tools="none"),
                _step("Финал", "openrouter:model-dear", "Model Dear", out="финал", tools="none"),
                _step("Черновик", "openrouter:model-strong", "Model Strong"),
            ]
        }
        with patch.object(PL, "_price", side_effect=_price):
            PL._cap_expensive_steps(plan, ROWS, "Задача", 0)
            self.assertEqual(plan["steps"][0]["model"], "local:qwen3")
            self.assertNotIn("downgraded", plan["steps"][0])
            self.assertEqual(plan["steps"][1]["model"], "openrouter:model-dear")  # критика — качество важнее
            self.assertEqual(plan["steps"][2]["model"], "openrouter:model-dear")  # финал — второй дорогой шаг
            # обычный шаг дешевле 2× самого дешёвого платного — его не трогают
            self.assertEqual(plan["steps"][3]["model"], "openrouter:model-strong")
            self.assertNotIn("downgraded", plan["steps"][3])


class PlansDoNotRepeatOneModel(unittest.TestCase):
    STATUS = [
        {
            "id": "openrouter",
            "name": "OpenRouter",
            "ready": True,
            "models": [
                {"id": "model-a", "name": "Model A", "price_in": 0.05, "price_out": 0.05},
                {"id": "model-b", "name": "Model B", "price_in": 0.08, "price_out": 0.08},
                {"id": "model-c", "name": "Model C", "price_in": 0.1, "price_out": 0.1},
                {"id": "model-d", "name": "Model D", "price_in": 0.2, "price_out": 0.2},
                {"id": "model-strong", "name": "Model Strong", "price_in": 10.0, "price_out": 10.0},
            ],
        }
    ]

    def test_fallback_scheme_has_a_spread_of_executors(self):
        v = Vault(Path(tempfile.mkdtemp()))
        init_vault(v)
        with (
            patch.object(PR, "status", lambda vault: self.STATUS),
            patch.object(PL, "_price", side_effect=_price),
        ):
            plans = PL.fallback_plans(v, TASK_ALL)
        for plan in plans:
            models = [s["model"] for s in plan["steps"]]
            if len(models) >= 4:
                self.assertGreaterEqual(
                    len(set(models)), 3, (plan["id"], [(s["role"], s["model"]) for s in plan["steps"]])
                )  # раньше все обязательные строки были одной моделью


class PromptAsksForDifferentExecutors(unittest.TestCase):
    def test_the_plan_prompt_forbids_one_model_on_every_step(self):
        self.assertIn("Исполнители в одном плане", PL.PLAN_PROMPT)
        self.assertIn("не больше двух шагов", PL.PLAN_PROMPT)


if __name__ == "__main__":
    unittest.main()
