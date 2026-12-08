"""Visual task plans: several ways to split one job between the connected AIs.

A plan is a small schema — an ordered chain of steps. Every step has its own AI (from the models that are
connected right now), a role and an instruction; each step gets the task and the previous results. Three
variants are offered (fast, balanced, quality) with estimates of time and tokens, and the owner chooses one.
Running a plan is sequential: no external service, no subscription — only the keys and local models that
are already on this computer.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from collections import Counter
from pathlib import Path

from ..vault import Vault
from . import engine as CH, model_catalog as MC, model_rank as MR, providers as PR

MAX_STEPS = 6
# No wall-clock cap on the whole plan, but one provider request must not hang the plan thread forever.
PROVIDER_SECONDS = 300
STEP_TOOL_CALLS = 10
# лимит на каждый инструмент внутри одного шага: модель не должна висеть на одном и том же
_TOOL_LIMITS = {
    "web_search": 2,
    "web_fetch": 3,
    "read_file": 3,
    "run_command": 3,
    "make_document": 4,
}  # at most this many tool calls per step (повторы дедуплицируются — этого хватает)
STEP_SECONDS = 600  # жёсткий максимум шага: дальше шаг завершается с тем, что есть
STEP_IDLE_SECONDS = 120  # без прогресса (ни вызова, ни нового текста) — шаг останавливается раньше максимума
TOOL_CALL_SECONDS_EST = 25  # один вызов инструмента — это ещё и турн модели вокруг него (10–40 с), честно
FAST_CALL_SECONDS = 12  # у быстрых моделей (flash/mini/lite/nano/haiku/small/fast) турн короче
TOOL_CALLS_EST = 2  # expected tool calls for the estimate, never more than 2
TOOL_CALLS_EST_MAX = 2
CLOUD_BASE_SECONDS = 6  # облачные модели добавляют базовую задержку сети
# the roles that work without tools: a critic that reads files only slows the plan down
NO_TOOLS_OUT = {"критика", "финал", "план", "ответ"}

# a path to a document the model claims to have made: starts with a real top folder of the memory layout
# («00 Inbox/Отчёт.xlsx»), so prose like «сделай файл» is never mistaken for a path.
_CLAIMED_FILE_RE = re.compile(
    r"(?<!\w)(?:[0-9]{2} (?:Inbox|Projects|People|Events|Memory|Meetings|System|Saves|Archive)|10 Now)"
    r"(?:/[\wА-Яа-яЁё0-9 _-]+)*/[\wА-Яа-яЁё0-9 _-]+\.(?:xlsx|docx|pdf|md|txt|csv)\b",
    re.I,
)
# a task that needs fresh data: if no step actually used the web, the answer is likely made up
_RESEARCH_RE = re.compile(
    r"найди в интернете|поищи|узнай|актуальн|новост|свеж|последние (?:новости|данные|цены|версии|публикации)|"
    r"текущие (?:цены|курс|версии|данные)|сравни цены|курс валют|официальн|из интернета|в интернете|"
    r"20[2-9]\d\s*(?:год|году|года)",
    re.I,
)
INTERNET_WARNING = "Интернет не использовался: цифры и данные не проверены, источников нет"
FACT_INSTRUCTION = (
    "Найди в интернете нужные данные (web_search/web_fetch), приведи источники с датами; не выдумывай цифры."
)
_DUPE_SUFFIX = re.compile(r"\s*\(\d+\)$")
# задача «найди/ответь/сколько» — простая; большая или сравнительная — сложная; остальное — обычная
_SIMPLE_TASK_RE = re.compile(
    r"\b(найди|ответь|сколько|кто|что такое|когда|где|как называется|переведи|подскажи|посчитай)\b", re.I
)
_COMPLEX_TASK_RE = re.compile(
    r"\b(сравни|проанализируй|разбери|исследуй|отчёт|подробно|целиком|полностью|план проекта)\b", re.I
)


def _task_size(task: str) -> str:
    """simple — короткий вопрос/поиск (1–2 шага), complex — большая работа (4–6), normal — между ними.
    Строки таблиц с данными не считаем «сложностью»: задача со списком строк и одним действием — обычная, а не
    большая работа, иначе финал такой задачи уезжает на самую дорогую модель."""
    text = "\n".join(line for line in (task or "").splitlines() if " | " not in line)
    words = len(text.split())
    if words <= 18 and ("?" in task or _SIMPLE_TASK_RE.search(task)) and not _COMPLEX_TASK_RE.search(task):
        return "simple"
    if words >= 120 or _COMPLEX_TASK_RE.search(task):
        return "complex"
    return "normal"


# шагу нужны актуальные данные: в инструкции прямо сказано искать в сети — или это «план» исследовательской задачи
_TOOL_NEED_RE = re.compile(r"web_search|web_fetch|найди в интернете|источник|цена|актуальн", re.I)
# быстрые семейства для инструментальных шагов: турн модели вокруг вызова дороже самого вызова
_FAST_FAMILY = re.compile(r"flash|mini|lite|nano|haiku|small|fast", re.I)
# медленные reasoning-модели: для инструментальных шагов в auto/cheap/normal их не берём, если есть быстрые
_SLOW_REASON_RE = re.compile(
    r"reasoner|thinking|\br1\b|deepseek[-.]?v4|opus|\bo[134](?![-.]?mini)|\bqwen3?-32b\b|\bqwen3?-235b\b",
    re.I,
)

# что владелец явно просил в задаче — после прогона сверяем с фактическими инструментами и файлами
_TASK_ITEMS = (
    (re.compile(r"уведомл", re.I), "уведомление", "pc_notify"),
    (re.compile(r"буфер", re.I), "запись в буфер обмена", "pc_clipboard_set"),
    (re.compile(r"диск|памят[ьи]|систем|ОС\b|верси[яи]", re.I), "проверка системы", "run_command"),
    (re.compile(r"открой|страниц|источник|подтверд", re.I), "открытие страниц", "web_fetch"),
    (re.compile(r"правк|улучши|перепиши|доработ|\bv2\b", re.I), "правка черновика", "edit_file"),
    (re.compile(r"найди файл|по маске|\*\.\w+", re.I), "поиск файлов", "find_files"),
    (re.compile(r"список файл|покажи файл|что лежит", re.I), "список файлов", "list_files"),
    (re.compile(r"прочитай|прочти", re.I), "чтение файла", "read_file"),
    (re.compile(r"скриншот|снимок экрана", re.I), "скриншот", "pc_screenshot"),
    (re.compile(r"в фоне|фоновая задач|запусти в фоне", re.I), "фоновая задача", "pc_job_start"),
    (re.compile(r"субагент|делегируй|спроси другую модель", re.I), "субагент", "subagent_run"),
    (re.compile(r"прочитай буфер|что в буфере", re.I), "чтение буфера", "pc_clipboard_get"),
    (re.compile(r"найди в памяти", re.I), "поиск в памяти", "memory_context"),
)
_DOC_FILE_RE = re.compile(r"[\wА-Яа-яЁё-]+\.(?:xlsx|docx|md)\b", re.I)
# проверка/финал/итог — всегда последние шаги: проверять надо готовые артефакты, а не план
_FINAL_STEP_RE = re.compile(r"^(проверка|финал|итог|критик)", re.I)

# задача по умолчанию получает файл-результат, если владелец явно не попросил ответ в чат и это не простой вопрос
_NO_FILE_RE = re.compile(r"без файл|только в чат|не создавай|ответь в чат|не нужн[ыо] файл|просто ответь", re.I)
_SIMPLE_Q_RE = re.compile(r"\b(сколько|что такое|кто|ответь|переведи|подскажи|когда|где|как называется)\b", re.I)
_CYR = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "e",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "sch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}


def _translit(text: str) -> str:
    return "".join(_CYR.get(ch, ch) for ch in (text or "").lower())


def _wants_file(task: str) -> bool:
    """Файл-результат по умолчанию, кроме: явный «ответь в чат/без файлов» или короткий вопрос."""
    t = (task or "").strip()
    if _NO_FILE_RE.search(t):
        return False
    if len(t) <= 140 and (_SIMPLE_Q_RE.search(t) or t.endswith("?")):
        return False
    return True


def _result_name(task: str, date: str) -> str:
    """Короткая тема транслитом, опасные символы убраны, длина ≤60: «sravni-tseny-2026-11-24.xlsx»."""
    topic = " ".join((task or "").split())[:40]
    base = re.sub(r"[^a-z0-9]+", "-", _translit(topic)).strip("-") or "result"
    base = base[:40].rstrip("-") or "result"
    if re.search(r"отч[её]т", task or "", re.I):
        ext = "docx"
    elif re.search(r"сравн", task or "", re.I):
        ext = "xlsx"
    else:
        ext = "md"
    return f"{base}-{date}.{ext}"


def _ensure_result_step(plan: dict, task: str, rows: list[dict] | None = None) -> dict:
    """Схемы по умолчанию создают файл-результат: если ни один шаг не вызывает make_document — добавляется
    шаг «Сохранить результат» перед «Проверкой»/«Финал». Исполнитель у нового шага свой — дешёвый и умеющий
    инструменты, а не копия модели первого шага: иначе в «Схеме» появляется ещё одна точно такая же строка."""
    if not _wants_file(task):
        return plan
    steps = plan.get("steps") or []
    for s in steps:
        text = f"{s.get('role') or ''} {s.get('instruction') or ''}".lower()
        if "make_document" in text or str(s.get('role') or '') in ("Создать файлы", "Сохранить результат"):
            return plan  # файлы уже создаёт существующий шаг
    name = _result_name(task, time.strftime("%Y-%m-%d"))
    used = {str(s.get("model") or "") for s in steps if s.get("model")}
    step = {
        "role": "Сохранить результат",
        "out": "черновик",
        "tools": "all",
        "instruction": (
            f"Создай файл 00 Inbox/{name} инструментом make_document; внутри — итог предыдущих шагов; ничего не читай."
        ),
        "mandatory": True,
    }
    step.update(_executor(rows, used, 1, steps))
    tail = [s for s in steps if _FINAL_STEP_RE.search(str(s.get("role") or ""))]
    head = [s for s in steps if s not in tail]
    plan["steps"] = head + [step] + tail
    return plan


_SERVICE_ROLES = {
    "Буфер",
    "Уведомление",
    "Сохранить результат",
    "Создать файлы",
    "Открыть источники",
    "Проверить систему",
    "Правка черновика",
}


def _ensure_final_step(plan: dict, task: str) -> dict:
    """Обязательный итог: нет шага out=финал/роли «Финал|Итог» — добавляем «Итог» в конец (не для простых вопросов)."""
    for st in plan.get("steps") or []:
        if str(st.get("out") or "") == "финал" or re.match(r"^(финал|итог)$", str(st.get("role") or ""), re.I):
            return plan
    t = (task or "").strip()
    if len(t) <= 140 and (_SIMPLE_Q_RE.search(t) or t.endswith("?")):
        return plan  # простой вопрос: отдельный итог не нужен
    steps = plan.get("steps") or []
    first = steps[0] if steps else {}
    topic = " ".join((task or "").split())[:80]
    steps.append(
        {
            "role": "Итог",
            "out": "финал",
            "tools": "none",
            "instruction": f"Собери итоговую сводку по задаче «{topic}» из результатов предыдущих шагов; "
            "без пересказа плана и без списков путей.",
            "model": first.get("model", ""),
            "model_name": first.get("model_name", ""),
            "provider": first.get("provider", ""),
        }
    )
    plan["steps"] = steps
    return plan


def _merge_same_model_steps(plan: dict) -> dict:
    """Подряд идущие шаги одной модели с одинаковым tools-флагом сливаются в один: экран 2 не показывает
    пять одинаковых строк mistral-nemo. Инструкции — по очереди, роли сохраняются в merged_roles."""
    steps = plan.get("steps") or []
    tail = [s for s in steps if _FINAL_STEP_RE.search(str(s.get("role") or ""))]
    head = [s for s in steps if s not in tail]
    merged = []
    for s in head:
        prev = merged[-1] if merged else None
        if (
            prev is not None
            and not prev.get("mandatory")
            and not s.get("mandatory")
            and prev.get("model") == s.get("model")
            and prev.get("tools") == s.get("tools")
        ):
            prev["instruction"] = f"{prev['instruction']}\n\nЗатем: {s['instruction']}"
            prev.setdefault("merged_roles", [str(prev.get("role") or "")]).append(str(s.get("role") or ""))
            pe = prev.get("est") or {}
            for key, value in (s.get("est") or {}).items():
                if isinstance(value, (int, float)) and isinstance(pe.get(key), (int, float)):
                    pe[key] = pe[key] + value
        else:
            merged.append(dict(s))
    plan["steps"] = merged + tail
    return plan


_RECAP_LINE_RE = re.compile(
    r"^\s*(?:\d+[.)]\s*)?(?:Собраны|Выписаны|Найдены|Создана|Создан|Написан|Проверка системных ресурсов|"
    r"Проверка|Системное уведомление|Уведомление)\b.*$",
    re.M,
)
_PATH_TOKEN_RE = re.compile(r"\b\d{2}\s+[A-Za-zА-Яа-яЁё0-9_-]+/[^\s,;()]+|10 Now/[^\s,;()]+", re.I)
_PATH_ONLY_RE = re.compile(r"^[\wА-Яа-яЁё0-9 ._-]+\.(?:png|docx|xlsx|md)$", re.I)
_EMPTY_LABEL_RE = re.compile(r"^[^:\n]{2,60}:\s*[;:—-]*\s*$")


def _clean_final_text(text: str) -> str:
    """Итог — содержательный результат: пути заменяются именами файлов, вырезаются только блоки «Пути к
    файлам:», строки-пути целиком, нумерованные пересказы шагов, «Сводка по задаче» и пустые подписи."""
    lines: list[str] = []
    skip_block = False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if re.match(r"^(?:Пути к файлам|Файлы)\s*:", line, re.I):
            skip_block = True
            continue
        if skip_block:
            if not line:
                skip_block = False
            elif _PATH_ONLY_RE.match(line) or _PATH_TOKEN_RE.search(line):
                continue  # ещё одна строка-путь в блоке
            else:
                skip_block = False  # содержательная строка — блок путей кончился
        if re.match(r"^Сводка по задаче", line, re.I):
            continue
        if _RECAP_LINE_RE.match(line):
            continue
        if _PATH_ONLY_RE.match(line):
            continue  # строка целиком — путь
        line = _PATH_TOKEN_RE.sub(lambda m: Path(m.group(0)).name, raw).strip()
        if not line and not raw.strip():
            continue
        if _EMPTY_LABEL_RE.match(line):
            continue  # «Свежий файл:» без значения — не оставляем
        if line:
            lines.append(line)
    return "\n".join(lines).strip()


_FINAL_STEP_OUT_RE = re.compile(r"^(финал|итог)$", re.I)


def _is_final_doc(rel: str) -> bool:
    """Не-служебный артефакт: без «черновик»/«draft» и без служебных таблиц/тезисов/сравнений."""
    name = Path(rel).name.lower()
    if "черновик" in name or "draft" in name:
        return False
    if any(w in name for w in ("таблиц", "тезис", "сравн", "улучшен")):
        return False
    return True


def _final_docs(steps: list[dict], docs: list[str]) -> list[str]:
    """Итоговые артефакты: не-служебные документы; если их нет — файлы, названные финальным шагом."""
    non_service = [d for d in docs if _is_final_doc(d)]
    if non_service:
        return non_service
    names: set[str] = set()
    for st in steps:
        if str(st.get("out") or "") == "финал" or _FINAL_STEP_OUT_RE.search(str(st.get("role") or "")):
            text = f"{st.get('output') or ''} {st.get('instruction') or ''}"
            names.update(_CLAIMED_FILE_RE.findall(text))
    wanted = {Path(n).name for n in names}
    return [d for d in docs if Path(d).name in wanted]


def _files_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "файл"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "файла"
    return "файлов"


def _inbox_has(vault: Vault, rel: str) -> bool:
    try:
        return rel in (vault.read_raw("00 Inbox/Inbox.md") or "")
    except Exception:  # noqa: BLE001 — дедуп не должен ломать запись
        return False


def _remember_docs(vault: Vault, plan: dict, docs: list[str], task: str) -> None:
    """Созданные файлы попадают в память владельца (входящие), без дублей; падение не ломает план."""
    if not docs:
        return
    from ..agent import profile as P

    try:
        if not P.memory_on(vault):
            plan["remembered"] = False
            plan["remember_skip"] = "память выключена"
            return
        if (vault.service / "crypto.json").exists():
            plan["remembered"] = False
            plan["remember_skip"] = "память зашифрована"
            return
        from .. import memory

        topic = " ".join((task or "").split())[:60]
        added = []
        for path in docs:
            try:
                rel = str((vault.root / path.lstrip("/")).resolve().relative_to(vault.root))
            except (OSError, ValueError):
                rel = str(path)
            if _inbox_has(vault, rel):
                continue  # путь уже упомянут в Inbox.md — не дублируем
            name = Path(rel).name
            memory.remember(
                vault, f"Создан документ «{name}» по задаче «{topic}»: {rel}", where="inbox", client_id="owner"
            )
            added.append(rel)
        plan["remembered"] = bool(added)
        plan["remembered_files"] = added
        plan["remembered_count"] = len(added)
    except Exception:  # noqa: BLE001 — падение remember не ломает план
        plan["remembered"] = False


def _task_items(task: str) -> list[tuple[str, str, re.Pattern | None]]:
    """(что просили, какой инструмент должен это сделать, как это распознать в инструкциях шагов)."""
    items: list[tuple[str, str, re.Pattern | None]] = []
    for pat, label, tool in _TASK_ITEMS:
        if pat.search(task or ""):
            items.append((label, tool, pat))
    seen = {label for label, _, _ in items}
    for m in _DOC_FILE_RE.finditer(task or ""):
        name = m.group(0).strip()
        label = f"файл {name}"
        if label not in seen:
            items.append((label, f"create:{name}", None))
            seen.add(label)
    return items


def _coverage_warnings(plan: dict, task: str, vault: Vault | None = None) -> list[str]:
    """Честная сверка задачи с фактом: что владелец явно просил — то и должно быть сделано. Это warning, не падение."""
    used = set(plan.get("tools_used") or [])
    doc_names = {Path(p).name for p in (plan.get("docs") or [])}
    warnings = []
    for label, tool, pat in _task_items(task):
        if tool.startswith("create:"):
            name = tool.removeprefix("create:")
            if any(name.lower() in n.lower() for n in doc_names):
                continue  # создан/обновлён в этом прогоне
            stale = None
            if vault is not None:
                try:
                    for p in vault.root.rglob(name):
                        if p.is_file():
                            stale = p
                            break
                except OSError:
                    stale = None
            if stale is not None:
                stamp = time.strftime("%d.%m.%Y %H:%M", time.localtime(stale.stat().st_mtime))
                warnings.append(
                    f"в задаче просили {label} — не создан в этом прогоне (в памяти есть старый от {stamp}; "
                    "он не обновлён)"
                )
            else:
                warnings.append(f"в задаче просили {label} — не создан")
        elif tool not in used:
            if tool == "web_fetch" and "web_search" in used:
                # страницы просили, но модель ограничилась поиском: цифры и даты не подтверждены источниками
                warnings.append("страницы не открывались: цифры и даты не подтверждены источниками")
            else:
                warnings.append(f"в задаче просили {label} — не выполнено")
    return warnings


def _order_steps(plan: dict) -> dict:
    """«Проверка»/«Финал»/«Итог» всегда в конце: они проверяют готовые артефакты предыдущих шагов."""
    steps = plan.get("steps") or []
    tail = [s for s in steps if _FINAL_STEP_RE.search(str(s.get("role") or ""))]
    plan["steps"] = [s for s in steps if s not in tail] + tail
    return plan


def _strip_unneeded_web(plan: dict, task: str) -> dict:
    """Задача с готовыми данными не требует интернета: если LLM всё равно вписала web_search/web_fetch в шаг,
    инструменты убираются, а шаг остаётся текстовым — иначе проверка шага ждала бы несуществующий вызов."""
    if _RESEARCH_RE.search(task or ""):
        return plan
    for step in plan.get("steps") or []:
        instr = str(step.get("instruction") or "")
        if not instr:
            continue
        if not any(t in instr for t in ("web_search", "web_fetch")):
            continue
        rest = [t for t in _TOOL_MARKERS if t not in ("web_search", "web_fetch") and t in instr]
        if rest:
            step["instruction"] = (
                instr.replace("web_search", "поиск").replace("web_fetch", "чтение страниц")
                + " (данные есть в задаче — интернет не требуется)"
            )
            continue
        step["tools"] = "none"
        step["instruction"] = "Возьми исходные данные из текста задачи и выпиши их списком, без интернета."
    return plan


CHECK_ROLE_RE = re.compile(r"^(проверка|критик|ревизия|аудит|сверка)", re.I)


def _cheapen_check_step(plan: dict, task: str, rows: list[dict]) -> dict:
    """Проверка получает самый широкий контекст, поэтому дорогая модель на ней — главная статья расхода.
    Если задача не «сложная», проверочный/критический шаг без инструментов переводится на более дешёвую
    модель того же или близкого класса; финал не трогаем."""
    if _task_size(task) == "complex":
        return plan
    by_model = {r["model"]: r for r in rows}
    for step in plan.get("steps") or []:
        if str(step.get("tools") or "") not in ("none", ""):
            continue
        if not CHECK_ROLE_RE.match(str(step.get("role") or "")):
            continue
        cur = by_model.get(str(step.get("model") or ""))
        if not cur or cur.get("klass") not in ("strong", "top"):
            continue
        cheap = [
            r
            for r in rows
            if r.get("klass") in ("medium", "strong")
            and not r.get("free")
            and r["model"] != cur["model"]
            and (r["price_in"] + r["price_out"]) < (cur["price_in"] + cur["price_out"])
        ]
        if not cheap:
            continue
        # внутри класса берём самого дорогого из дешёвых: цена как прокси качества
        pick = max(cheap, key=lambda r: (MC.CLASS_RANK.get(r.get("klass"), 2), r["price_in"] + r["price_out"]))
        step["model"], step["model_name"], step["provider"] = pick["model"], pick["name"], pick["provider"]
        step["check_cheapened"] = True
    return plan


FINAL_ROLE_RE = re.compile(r"^(финал|итог)\b", re.I)


def _cap_final_simple(plan: dict, task: str, rows: list[dict]) -> dict:
    """Простые задачи не требуют top-модели на финале: Opus/Sonnet-класс там дороже остальных шагов вместе
    взятых. Оставляем сильную модель, но не самую дорогую — иначе цена схемы зависит от каприза планировщика."""
    if _task_size(task) == "complex":
        return plan
    by_model = {r["model"]: r for r in rows}
    for step in plan.get("steps") or []:
        if not FINAL_ROLE_RE.match(str(step.get("role") or "")):
            continue
        cur = by_model.get(str(step.get("model") or ""))
        if not cur or cur.get("klass") != "top":
            continue
        pool = [
            r
            for r in rows
            if r.get("klass") == "strong"
            and not r.get("free")
            and (r["price_in"] + r["price_out"]) < (cur["price_in"] + cur["price_out"])
        ]
        if not pool:
            continue
        pick = max(
            pool, key=lambda r: r["price_in"] + r["price_out"]
        )  # самый дорогой из «сильных» — как прокси качества
        step["model"], step["model_name"], step["provider"] = pick["model"], pick["name"], pick["provider"]
        step["final_capped"] = True
    return plan


def _ensure_mandatory(plan: dict, task: str, rows: list[dict] | None = None) -> dict:
    """Явные пункты задачи обязательны в любом режиме: каждый непокрытый пункт получает свой шаг — «Создать
    файлы», «Открыть источники», «Проверить систему», «Уведомление», «Буфер». Сначала файлы и источники, потом
    система и уведомления; «Проверка»/«Финал» остаются последними. У каждого нового шага свой исполнитель:
    дешёвая tool-модель под роль, а не модель первого шага — иначе пять одинаковых строк в «Схеме»."""
    items = _task_items(task)
    if not items:
        return plan
    steps = plan.get("steps") or []
    covered = set()
    # обрезка как в инструкциях fallback: цитата задачи в инструкции не считается покрытием пункта
    task_norm = " ".join((task or "").split())[:200].lower()
    dedicated = {
        "web_fetch": "Открыть источники",
        "run_command": "Проверить систему",
        "pc_notify": "Уведомление",
        "pc_clipboard_set": "Буфер",
        "find_files": "Найти файлы",
        "list_files": "Список файлов",
        "read_file": "Прочитать файл",
        "pc_screenshot": "Скриншот",
        "pc_job_start": "Фоновая задача",
        "subagent_run": "Субагент",
        "pc_clipboard_get": "Чтение буфера",
        "memory_context": "Поиск в памяти",
    }
    for s in steps:
        role = str(s.get("role") or "")
        text = f"{role} {s.get('instruction') or ''}".lower()
        text = text.replace(task_norm, " ")  # цитата задачи в инструкции — не покрытие пункта
        for i, (label, tool, pat) in enumerate(items):
            if tool.startswith("create:"):
                # файл покрыт только dedicated-шагом «Создать файлы» или обязательным шагом с именем и make_document
                if role == "Создать файлы":
                    covered.add(i)
                elif (
                    s.get("mandatory")
                    and role != "Сохранить результат"
                    and tool.removeprefix("create:").lower() in text
                    and "make_document" in text
                ):
                    covered.add(i)
            elif tool == "edit_file":
                # правка покрыта, только если шаг умеет инструменты и назвал инструмент правки вместе с файлом
                file_names = [m.lower() for m in _DOC_FILE_RE.findall(text)]
                if s.get("tools") == "all" and ("edit_file" in text or "write_file" in text) and file_names:
                    covered.add(i)
            elif tool in dedicated:
                # покрытие — только шаг с tools=all: dedicated-роль или обязательный шаг с именем инструмента
                if s.get("tools") == "all" and role == dedicated[tool]:
                    covered.add(i)
                elif s.get("mandatory") and s.get("tools") == "all" and tool in text:
                    covered.add(i)
    missing = [items[i] for i in range(len(items)) if i not in covered]
    if not missing:
        return plan
    used = {str(s.get("model") or "") for s in steps if s.get("model")}

    def mk(role: str, instruction: str, want: int = 1) -> dict:
        step = {
            "role": role,
            "out": "черновик",
            "tools": "all",
            "instruction": instruction,
            "mandatory": True,  # обязательный шаг нельзя слить с соседним — гарантия выполнения
        }
        step.update(_executor(rows, used, want, steps))
        return step

    new_steps: list[dict] = []
    file_items = [(label, tool) for label, tool, _ in missing if tool.startswith("create:")]
    if file_items:
        names = ", ".join(tool.removeprefix("create:") for _, tool in file_items)
        new_steps.append(
            mk(
                "Создать файлы",
                f"Создай заявленные файлы инструментом make_document: {names}. Сначала создай или перезапиши "
                "файлы, только потом читай что-либо; не читай существующие файлы.",
                1,
            )
        )
    if any(tool == "web_fetch" for _, tool, _ in missing):
        topic_short = " ".join((task or "").split())[:120]
        new_steps.append(
            mk(
                "Открыть источники",
                f"Открой страницы (web_fetch) по источникам задачи «{topic_short}» и выпиши тезисы с датами.",
                2,
            )
        )
    if any(tool == "run_command" for _, tool, _ in missing):
        new_steps.append(
            mk(
                "Проверить систему",
                "Проверь систему терминалом (run_command): свободное место на диске (df), объём памяти (free), "
                "версию операционной системы (uname), число ядер (nproc). Верни сводку.",
                1,
            )
        )
    if any(tool == "pc_notify" for _, tool, _ in missing):
        new_steps.append(
            mk("Уведомление", "Покажи уведомление владельцу: mcp_call pc_notify с текстом о результате.", 1)
        )
    _EXTRA_STEPS = {
        "find_files": "Найди файлы по маске {mask} в 00 Inbox (find_files).",
        "list_files": "Покажи список файлов в 00 Inbox (list_files).",
        "read_file": "Прочитай файл {file} (read_file).",
        "pc_screenshot": "Сделай скриншот в 00 Inbox/{name}.png (pc_screenshot).",
        "pc_job_start": "Запусти в фоне sleep 1; echo ok (pc_job_start), затем прочитай вывод (pc_job_output).",
        "subagent_run": "Делегируй вопрос субагенту (subagent_run).",
        "pc_clipboard_get": "Прочитай буфер (pc_clipboard_get).",
        "memory_context": "Найди проекты в памяти (memory_context).",
    }
    for tool, template in _EXTRA_STEPS.items():
        if any(t == tool for _, t, _ in missing):
            instruction = template
            if tool == "find_files":
                mask = re.search(r"\*\.\w+", task or "")
                instruction = template.format(mask=mask.group(0) if mask else "*.md")
            elif tool == "read_file":
                file = next((m for m in _DOC_FILE_RE.findall(task or "")), None)
                instruction = template.format(file=file or "указанный в задаче")
            elif tool == "pc_screenshot":
                name = (
                    re.sub(r"[^a-z0-9-]+", "-", _translit(" ".join((task or "").split())[:20])).strip("-") or "скриншот"
                )
                instruction = template.format(name=name)
            new_steps.append(mk(dedicated[tool], instruction, 1))
    if any(tool == "edit_file" for _, tool, _ in missing):
        first_md = next((m for m in _DOC_FILE_RE.findall(task or "") if m.lower().endswith(".md")), "созданный файл")
        new_steps.append(
            mk(
                "Правка черновика",
                f"Прочитай {first_md}, заполни оставшиеся разделы и заглушки, перепиши файл и добавь блок "
                "«Изменения (v2)»; используй edit_file или write_file.",
                1,
            )
        )
    if any(tool == "pc_clipboard_set" for _, tool, _ in missing):
        new_steps.append(mk("Буфер", "Запиши результат в буфер обмена: mcp_call pc_clipboard_set.", 1))
    # новые шаги — перед «Проверкой»/«Финал»: проверять надо уже созданные артефакты
    tail = [s for s in steps if _FINAL_STEP_RE.search(str(s.get("role") or ""))]
    head = [s for s in steps if s not in tail]
    plan["steps"] = head + new_steps + tail
    return plan


TOOL_NUDGE_TEXT = (
    "Ты не вызвал ни одного инструмента, а шаг требует актуальных данных. Вызови web_search с query и "
    "web_fetch с url, приведи источники с датами. Не отвечай по памяти."
)


def _needs_tools(step: dict, task: str) -> bool:
    instr = str(step.get("instruction") or "")
    if _TOOL_NEED_RE.search(instr):
        return True
    return str(step.get("out") or "") == "план" and bool(_RESEARCH_RE.search(task or ""))


def _tools_rows(rows: list[dict]) -> list[dict]:
    """Для шагов с инструментами: слабые (lite/nano/…), специальные (extract/summarize), batch-варианты (их
    отдают только пакетным API, живой шаг на них не пойдёт) и неизвестные модели исключаются, если остаётся
    нормальный выбор — они чаще всего не вызывают инструменты правильно. Сильные tool-модели не навязываются:
    какую ступень брать, решает лестница класса (want) и экономика шага."""

    def ref(r: dict) -> str:
        return str(r["model"]) + " " + str(r["name"])

    live = [r for r in rows if ":batch" not in str(r.get("model") or "")]
    out = [r for r in live if not _weak(ref(r)) and not _special(ref(r))]
    known = [r for r in out if MR.known(str(r.get("canonical") or r.get("name") or ""))]
    return (known or out) or live or rows


FREE = MC.FREE  # runs on this computer: no token price
OUT_CHARS = {"короткий": 700, "план": 1200, "черновик": 3500, "критика": 1000, "финал": 2200, "ответ": 1500}

# a quality class (model_catalog) as the numeric «tier» the picker used before the catalog existed
_TIER = {"special": 1, "cheap": 1, "medium": 2, "strong": 3, "top": 3}
# The estimates come from a table of average model metrics, not from the planner model's own guesses. The table
# holds only the numbers already measured in this codebase (owner decision 20.11.2026: «оценка по таблице средних
# показателей моделей»): local models stream 40–60 chars/s, cloud models ~220 chars/s, and a token is ~3.2 chars
# on input and output alike. No other numbers are invented for the table.
AVG_SPEED = {"local": 40.0, "ollama": 45.0, "strata": 60.0}  # chars per second on this computer
CLOUD_SPEED = 220.0  # chars per second of cloud streaming, a rough but honest order of magnitude
CHARS_PER_TOKEN = 3.2
RECOMMEND_FACTOR = 1.5  # a margin over the cheap «Качественно» estimate: a recommendation must not cut the budget
RECOMMEND_MIN = 0.01

# USD per 1M tokens: an approximate list price, only to compare the variants with each other. The exact prices and
# the name-based guide live in the model catalog (mnema/chat/model_catalog.py) — one table for the whole app.

_OR_PRICES: dict[str, tuple[float, float]] = {}  # exact OpenRouter prices, USD per 1M, loaded from the config


def _load_openrouter_prices(vault: Vault) -> None:
    """The planner takes exact OpenRouter prices when the owner refreshed the catalog; otherwise it guesses."""
    try:
        data = PR.load(vault).get("openrouter") or {}
        for mid, pair in (data.get("prices") or {}).items():
            try:
                _OR_PRICES[str(mid).lower()] = (float(pair[0]), float(pair[1]))
            except (TypeError, ValueError, IndexError):
                continue
    except Exception:  # noqa: BLE001 — a locked or missing config must not break planning
        _OR_PRICES.clear()


def _price(pid: str, name: str) -> tuple[float, float]:
    """The exact price when it is known, else the catalog's name-based guide."""
    name = (name or "").lower()
    if pid == "openrouter" and name in _OR_PRICES:
        return _OR_PRICES[name]
    return MC.guide_price(pid, name)


def _money(lo: float, hi: float | None = None) -> str:
    hi = lo if hi is None else hi

    def one(v: float) -> str:
        if v <= 0:
            return "$0"
        return f"${v:.4f}" if v < 0.01 else f"${v:.2f}"

    return one(lo) if abs(hi - lo) < 1e-9 else f"{one(lo)}–{one(hi)}"


def _tokens_text(n: int) -> str:
    return f"{int(n):,}".replace(",", " ")


def _steps_word(n: int) -> str:
    if 11 <= n % 100 <= 14:
        return "шагов"
    if n % 10 == 1:
        return "шаг"
    if 2 <= n % 10 <= 4:
        return "шага"
    return "шагов"


def available(vault: Vault) -> list[dict]:
    """Every model that can answer right now, cheapest/local first. One row per seller's offer: the same model
    (canonical id) from two aggregators is two rows, and the cheapest offer wins when a step is picked."""
    _load_openrouter_prices(vault)
    rows: list[dict] = []
    for o in MC.offers(vault):
        rows.append(
            {
                "model": o["model"],
                "name": o["name"],
                "provider": o["provider"],
                "pid": o["pid"],
                "free": o["free"],
                "tier": _TIER.get(o["klass"], 2),
                "klass": o["klass"],
                "canonical": o["canonical"],
                "tools": o["tools"],
                "ctx": o["ctx"],
                "price_in": o["price_in"],
                "price_out": o["price_out"],
            }
        )
    rows.sort(key=lambda r: (r["tier"], not r["free"], r["name"].lower()))
    return rows


def recommended_planners(rows: list[dict]) -> dict[str, dict]:
    """Один рекомендованный планировщик на режим формы: auto→авто, cheap→локальная (нет — авто),
    normal→средняя, quality→сильная."""
    out: dict[str, dict] = {}
    for mode, want in (("auto", "auto"), ("cheap", "local"), ("normal", "medium"), ("quality", "strong")):
        try:
            out[mode] = _planner(rows, want)
        except ValueError:  # нет локальной модели — дешёвый режим падает на авто
            out[mode] = _planner(rows, "auto")
    return out


def models_table(vault: Vault) -> list[dict]:
    """Every ready model with the guide prices, for the comparison table in the constructor."""
    out = []
    for row in available(vault):
        pin, pout = _price(row["pid"], row["name"])
        out.append(
            {
                "model": row["model"],
                "name": row["name"],
                "provider": row["provider"],
                "pid": row["pid"],
                "free": row["free"],
                "tier": row["tier"],
                "price_in": pin,
                "price_out": pout,
            }
        )
    return out


def _planner_ok(row: dict) -> bool:
    """A model fit to plan a scheme: not a lite/preview/free helper and not a service model. «Обычная» used to
    land on a free preview model (baidu/ernie-…-preview:free) just because it was the cheapest «medium» one, and
    a plan built by such a model is worth little. A local model is free by design and stays a good planner."""
    ref = str(row.get("model") or "") + " " + str(row.get("name") or "")
    if _special(ref) or ":free" in ref.lower():
        return False
    if str(row.get("pid") or "") in FREE:
        return not _weak(ref)  # local/ollama/strata: no token price, and private
    if _weak(ref):
        return False
    return float(row.get("price_in") or 0) + float(row.get("price_out") or 0) > 0


def _planner(rows: list[dict], wanted: str) -> dict:
    """Who chooses the executors: the cheapest ready model (auto), a strong one, a local one or an exact model."""
    wanted = (wanted or "").strip()
    if wanted and wanted not in ("auto", "strong", "medium", "local"):
        row = next((r for r in rows if r["model"] == wanted), None)
        if not row:
            raise ValueError("эта модель не подключена")
        return row
    if wanted == "local":
        row = next((r for r in rows if r["free"]), None)
        if not row:
            raise ValueError("нет локальной модели — выбери другого планировщика")
        return row
    if wanted == "strong":
        pool = [r for r in rows if r.get("klass") in ("strong", "top")]
        fit = [r for r in pool if _planner_ok(r)]
        if fit:
            pool = fit
        if not pool:
            pool = [r for r in rows if r.get("klass") == "medium"]
        if not pool:
            pool = rows
        # the best available by class, and inside one class the dearer model as the quality proxy
        return max(pool, key=lambda r: (MC.CLASS_RANK.get(r.get("klass"), 2), r["price_in"] + r["price_out"]))
    if wanted == "medium":
        pool = [r for r in rows if r.get("klass") == "medium" and not r["free"]]
        fit = [r for r in pool if _planner_ok(r)]
        if fit:
            pool = fit
        if not pool:
            pool = [r for r in rows if r.get("klass") == "medium"]
        if not pool:
            pool = rows
        return min(pool, key=lambda r: (r["price_in"] + r["price_out"], r["name"].lower()))
    order = (
        "harness",
        "harness_api",
        "local",
        "ollama",
        "strata",
        "deepseek",
        "gemini",
        "openai",
        "anthropic",
        "claude_code",
        "openrouter",
    )
    pool = [r for r in rows if not _weak(str(r["model"]) + " " + str(r["name"]))]  # auto never picks a lite planner
    fit = [r for r in pool if _planner_ok(r)]
    if fit:
        pool = fit  # no free or preview model plans a scheme, even while the brain is still waking up
    return next((r for pid in order for r in (pool or rows) if r["pid"] == pid), (pool or rows)[0])


def _memory(vault: Vault, pid: str) -> str:
    """What Mnemai knows about the owner, as this AI is allowed to see it."""
    try:
        from ..memory import context_for

        text, _ = context_for(vault, pid, log=False)
        return text or ""
    except Exception:  # noqa: BLE001 — a plan must work even if the memory is locked
        return ""


def _history(vault: Vault, cid: str, limit: int = 8, per: int = 1400) -> list[str]:
    """The last messages of this conversation, so a plan does not ask what the owner already said."""
    if not cid:
        return []
    try:
        chat = CH.load_chat(vault, cid)
    except KeyError:
        return []
    out = []
    for m in chat.get("messages") or []:
        text = str(m.get("text") or "").strip()
        if not text or m.get("kind") in ("progress", "action", "plan"):
            continue
        who = "Владелец" if m.get("role") == "user" else "Mnemai"
        out.append(f"{who}: {text[:per]}")
    return out[-limit:]


def _special(model_ref: str) -> bool:
    """The owner's specialized scaledown helpers (…/extract, …/summarize): almost free and too narrow for a
    general step. They are never chosen as a fresh executor while an ordinary model is available."""
    return "extract" in (model_ref or "").lower() or "summarize" in (model_ref or "").lower()


WEAK_MODELS = ("lite", "nano", "tiny", "mini", "preview", ":free")


def _weak(model_ref: str) -> bool:
    """Weak lite-class models: too limited for general steps. «Быстро» may take them (cheapest is the point),
    the thorough plans never choose them as executors while an ordinary model is available."""
    return any(marker in (model_ref or "").lower() for marker in WEAK_MODELS)


# roles where the quality of the step matters more than its price: such a step may stay dear even above the
# 2× cap — at most two per plan
CRITICAL_ROLES = ("крит", "провер", "финал", "итог", "стратег", "ревью")
# «Проверить систему» тоже начинается с «провер», но df/free/uname — механика: качество модели тут ничего не
# решает, и держать такой шаг в двух дорогих слотах плана незачем
_ROUTINE_CHECK_RE = re.compile(r"^провер\w*\s+систем", re.I)


def _critical_role(step: dict) -> bool:
    role = (step.get("role") or "").lower()
    if _ROUTINE_CHECK_RE.search(role):
        return False
    return any(word.startswith(stem) for word in role.split() for stem in CRITICAL_ROLES)


def _pick(rows: list[dict], want: int, used: set[str]) -> dict | None:
    """One executor for a step: the class ladder of the wanted quality (1 — cheap/medium, 2 — medium/strong,
    3 — strong/top), tool-capable offers only, the cheapest offer of the wanted class — and never a specialized
    scaledown model while an ordinary one is free, otherwise the extract/summarize helpers take every step."""
    if not rows:
        return None
    ladder = MC.LADDERS.get(want, MC.LADDERS[2])

    def ref(r: dict) -> str:
        return str(r["model"]) + " " + str(r["name"])

    def ordinary(pool: list[dict]) -> list[dict]:
        out = [r for r in pool if not _special(ref(r)) and r.get("tools", True)]
        if want >= 2:  # «Быстро» (want=1) may take the cheapest weak model; the thorough plans may not
            out = [r for r in out if not _weak(ref(r))]
            known = [r for r in out if MR.known(str(r.get("canonical") or r.get("name") or ""))]
            if known:
                # a model from an unknown vendor may mis-call the tools: only when no known model is connected
                out = known
        return out

    def ordered(pool: list[dict]) -> list[dict]:
        if want >= 3:  # criticism/final: the measured quality first, the price second
            return sorted(
                pool,
                key=lambda r: (
                    -(((r.get("aa") or {}).get("intelligence")) or 0),
                    r["price_in"] + r["price_out"],
                ),
            )
        return sorted(pool, key=lambda r: (r["price_in"] + r["price_out"], -MC.CLASS_RANK.get(r.get("klass"), 2)))

    def first_free(pool: list[dict]) -> dict | None:
        return next((row for row in ordered(pool) if row["model"] not in used), None)

    pool = ordinary([r for r in rows if r.get("klass") in ladder])
    if pool:
        hit = first_free(pool)
        return hit if hit else ordered(pool)[0]
    # the wanted class is not connected: reuse the cheapest suitable ordinary model — never drift to an
    # expensive one just because it happens to be free
    top = max((MC.CLASS_RANK.get(c, 2) for c in ladder), default=2)
    allowed = ordinary([r for r in _by_cost(rows) if MC.CLASS_RANK.get(r.get("klass"), 2) <= top])
    if allowed:
        hit = first_free(allowed)
        return hit if hit else ordered(allowed)[0]
    fallback = ordinary(rows)
    return ordered(fallback)[0] if fallback else rows[0]


def _ref(item: dict) -> str:
    """The model reference for the weak/special checks: the id plus the human name, whether it is a plan step
    («model_name») or a catalog row («name»)."""
    return str(item.get("model") or "") + " " + str(item.get("model_name") or item.get("name") or "")


def _plan_price(item: dict) -> float:
    """The price of a step's (or a catalog row's) model per 1M tokens in+out — one measure for both, so the
    «2× the cheap step» cap compares like with like."""
    pid = str(item.get("model") or "").split(":", 1)[0]
    return sum(_price(pid, str(item.get("model_name") or item.get("name") or item.get("model") or "")))


def _executor(rows: list[dict] | None, used: set[str], want: int, steps: list[dict] | None = None) -> dict:
    """An executor for a step added after the plan was written (обязательный пункт, файл-результат): its own pick
    from the connected models — tool-capable, cheap enough for the role — and never a blind copy of the first step,
    which used to put one and the same model on every mandatory row of the «Схема». When the caller has no catalog
    at hand (an old call site), the models the plan already uses are rotated instead."""
    pool = _tools_rows(rows) if rows else []
    if pool:
        row = _pick(pool, want, used)
        if row:
            used.add(row["model"])
            return {"model": row["model"], "model_name": row["name"], "provider": row["provider"]}
    known = [s for s in (steps or []) if s.get("model")]
    alt = next((s for s in known if s.get("model") not in used), known[0] if known else {})
    model = str(alt.get("model") or "")
    if model:
        used.add(model)
    return {
        "model": model,
        "model_name": alt.get("model_name", ""),
        "provider": alt.get("provider", ""),
    }


def _est_chars(text: str) -> int:
    return max(1, int(len(text or "") * 1.1))


def estimate(plan: dict, task: str, context_chars: int = 0, vault: Vault | None = None) -> dict:
    """Where the numbers come from: memory+history+task+previous answers+instruction, output by role, speed and
    token density by the table of average model metrics (AVG_SPEED / CLOUD_SPEED / CHARS_PER_TOKEN). The measured
    average seconds of a model from the profile's model_avg_seconds win over the table when they exist, and a
    tools=all step gets the expected tool time added (5 s per call, at most 2–3 calls) — never invented."""
    from ..agent import profile as P

    stats = {}
    if vault is not None:
        try:
            stats = P.load(vault).get("model_avg_seconds") or {}
        except Exception:  # noqa: BLE001 — a locked profile must not break the estimate
            stats = {}
    previous = 0
    total_tokens = total_tokens_hi = 0.0
    total_seconds = total_seconds_hi = total_seconds_lo = 0.0
    total_cost = total_cost_hi = 0.0
    for step in plan.get("steps") or []:
        instruction = str(step.get("instruction") or "")
        input_chars = 500 + context_chars + _est_chars(task) + previous + _est_chars(instruction)
        out_chars = OUT_CHARS.get(str(step.get("out") or "ответ"), 1500)
        pid = str(step.get("model") or "").split(":", 1)[0]
        measured = next(
            (
                float(stats[key])
                for key in (str(step.get("model") or ""), str(step.get("model_name") or ""), pid)
                if key in stats
            ),
            None,
        )
        if measured is not None:
            seconds = float(measured)
        else:
            speed = AVG_SPEED.get(pid, CLOUD_SPEED)
            seconds = 2.5 + out_chars / speed + 1.2
        if pid not in ("local", "ollama", "strata"):
            seconds += CLOUD_BASE_SECONDS  # облачный ответ идёт через сеть
        if _step_tools(step) == "all":
            per_call = (
                FAST_CALL_SECONDS
                if _FAST_FAMILY.search(str(step.get("model_name") or step.get("model") or ""))
                else TOOL_CALL_SECONDS_EST
            )
            seconds += per_call * min(TOOL_CALLS_EST, TOOL_CALLS_EST_MAX)
        tokens = round(input_chars / CHARS_PER_TOKEN + out_chars / CHARS_PER_TOKEN)
        tokens_hi = round(tokens * 2.0)  # a real chain came out 1.6× the point estimate
        seconds_hi = round(seconds * 2.2, 1)  # and the real time was about 2×
        seconds_lo = round(seconds * 0.5, 1)  # a short Harness answer took 5 s where the point said 11 s
        price_in, price_out = _price(pid, step.get("model_name") or step.get("model") or "")
        cost = (input_chars / CHARS_PER_TOKEN) * price_in / 1e6 + (out_chars / CHARS_PER_TOKEN) * price_out / 1e6
        step["est"] = {
            "tokens": tokens,
            "tokens_min": tokens,
            "tokens_max": tokens_hi,
            "seconds": round(seconds, 1),
            "seconds_min": seconds_lo,
            "seconds_max": seconds_hi,
            "in": round(input_chars / CHARS_PER_TOKEN),
            "out": round(out_chars / CHARS_PER_TOKEN),
            "cost": round(cost, 6),
            "cost_min": round(cost, 6),
            "cost_max": round(cost * 2.0, 6),
        }
        total_tokens += tokens
        total_tokens_hi += tokens_hi
        total_seconds += seconds
        total_seconds_hi += seconds_hi
        total_seconds_lo += seconds_lo
        total_cost += cost
        total_cost_hi += cost * 2.0
        previous += out_chars
    plan["estimate"] = {
        "tokens": round(total_tokens),
        "tokens_min": round(total_tokens),
        "tokens_max": round(total_tokens_hi),
        "seconds": round(total_seconds),
        "seconds_min": round(total_seconds_lo, 1),
        "seconds_max": round(total_seconds_hi, 1),
        "cost": round(total_cost, 6),
        "cost_min": round(total_cost, 6),
        "cost_max": round(total_cost_hi, 6),
    }
    return plan


def _justify(plans: list[dict]) -> list[dict]:
    """Every variant gets one sentence: what it costs and why next to the most economical one."""
    if not plans:
        return plans
    base = min(plans, key=lambda p: int((p.get("estimate") or {}).get("tokens_min") or 0))
    base_est = base.get("estimate") or {}
    base_steps = len(base.get("steps") or [])
    base_title = base.get("title") or "Быстро"
    for plan in plans:
        est = plan.get("estimate") or {}
        steps = len(plan.get("steps") or [])
        tokens = f"{_tokens_text(est.get('tokens_min') or 0)}–{_tokens_text(est.get('tokens_max') or 0)}"
        if plan is base:
            plan["why"] = (
                f"Самый экономный по токенам: {steps} {_steps_word(steps)}, {tokens} токенов. "
                "Чем меньше шагов, тем меньше контекста уходит модели."
            )
            continue
        extra_tokens = max(0, int(est.get("tokens_min") or 0) - int(base_est.get("tokens_min") or 0))
        plan["why"] = (
            f"Больше «{base_title}» на ~{_tokens_text(extra_tokens)} токенов: "
            f"{steps} {_steps_word(steps)} вместо {base_steps}. Каждый следующий шаг получает ответы "
            "предыдущих, поэтому вход растёт."
        )
    return plans


def _step_tools(step: dict) -> str:
    """The step's tool mode: "none" for the roles that must not call tools (критика/финал/план/ответ),
    "all" otherwise — unless the step carries an explicit "tools" field."""
    tools = str(step.get("tools") or "")
    if tools in ("none", "all"):
        return tools
    return "none" if str(step.get("out") or "") in NO_TOOLS_OUT else "all"


def _doc_rel(vault: Vault, p: str) -> str:
    """Путь документа — всегда относительный от корня памяти: абсолютный и относительный варианты не дают дублей."""
    pp = Path(p)
    try:
        path = pp.resolve() if pp.is_absolute() else (vault.root / pp).resolve()
        return path.relative_to(vault.root).as_posix()
    except (OSError, ValueError):
        return str(p)


def _norm_docs(vault: Vault, paths: list[str]) -> list[str]:
    return list(dict.fromkeys(_doc_rel(vault, p) for p in paths if p))


def _is_artifact_doc(vault: Vault, p: str) -> bool:
    """Артефактом схемы считается только документ, созданный в 00 Inbox; системные файлы памяти — никогда."""
    rel = _doc_rel(vault, p).replace("\\", "/")
    low = rel.lower()
    if low == "00 inbox/inbox.md":
        return False
    if not low.startswith("00 inbox/"):
        return False
    return Path(rel).suffix.lower() in (".xlsx", ".docx", ".md", ".pdf")


def _norm_path(raw: str) -> str:
    """Путь без кавычек, точек и скобок на конце — так же нормализуются пути в плане и в текстах шагов."""
    return raw.strip().rstrip(".,;:!)]»").strip("«\"'")


def _missing_artifacts(vault: Vault, text: str, skip: set[str] | None = None) -> list[str]:
    """Document paths the step text claims to exist but that are not in the memory folder — the model
    hallucinated a file. Only real relative paths count (a slash and a document extension).
    skip — пути, которые план собирается создать позже: упоминание будущего артефакта не ошибка."""
    missing = []
    for raw in _CLAIMED_FILE_RE.findall(text or ""):
        p = _norm_path(raw)
        if "/" not in p:
            continue
        if skip and (
            p.lower() in {x.lower() for x in skip} or Path(p).name.lower() in {Path(x).name.lower() for x in skip}
        ):
            continue
        try:
            path = (vault.root / p.lstrip("/")).resolve()
        except OSError:
            continue
        if not path.exists():
            missing.append(p)
    return sorted(set(missing))


# планировочные/финальные текстовые шаги легально упоминают будущие файлы — артефакты у них не проверяем
_PLANNING_ROLE_RE = re.compile(r"^(разбор|план|финал|критика)", re.I)


def _artifact_check(step: dict) -> bool:
    if str(step.get("out") or "") in ("план", "разбор"):
        return False
    return not _PLANNING_ROLE_RE.search(str(step.get("role") or ""))


def _doc_dupes(plan_docs: list[str]) -> list[str]:
    """Дубли документов плана: один и тот же путь создавался повторно, или рядом лежат «X.docx» и
    «X (2).docx». Только пути, реально переданные инструментам создания."""
    from collections import Counter

    uniq = list(dict.fromkeys(plan_docs))  # тот же путь второй раз — перезапись (replace), не дубль
    base: Counter = Counter()
    for p in uniq:
        path = Path(p)
        stem = _DUPE_SUFFIX.sub("", path.stem)
        base[(str(path.parent), stem, path.suffix.lower())] += 1
    return sorted(
        {p for p in uniq if base[(str(Path(p).parent), _DUPE_SUFFIX.sub("", Path(p).stem), Path(p).suffix.lower())] > 1}
    )


def _ensure_tool_models(plan: dict, rows: list[dict]) -> dict:
    """Шаги с tools="all" не сидят на слабых/неизвестных моделях, если есть нормальная альтернатива.
    Экономика не трогается: обычные дешёвые модели на таких шагах остаются."""
    good = _tools_rows(rows)
    good_models = {g["model"] for g in good}
    for s in plan.get("steps") or []:
        if str(s.get("tools") or "") != "all" or s.get("model") in good_models:
            continue
        ref = f"{s.get('model')} {s.get('model_name') or ''}"
        if not (_weak(ref) or _special(ref)):
            continue  # обычная модель остаётся — заменяем только явно слабые/специальные
        used = {x["model"] for x in plan["steps"] if x is not s}
        row = _pick(good, 2, used)
        if row:
            s["model"] = row["model"]
            s["model_name"] = row["name"]
            s["provider"] = row["provider"]
    return plan


def _ensure_fact_step(plan: dict, task: str, rows: list[dict] | None = None) -> dict:
    """Исследовательская задача обязана иметь шаг, который ищет данные в интернете: если LLM-план его не
    предложил — шаг «Разбор» превращается в «Сбор фактов», а без «Разбора» вставляется первым. Вставленному
    шагу подбирается свой исполнитель: искать в сети умеют не все, а копия модели первого шага тут не нужна."""
    if not _RESEARCH_RE.search(task or ""):
        return plan
    steps = plan.get("steps") or []
    has_web = any(
        str(s.get("tools") or "") == "all"
        and re.search(r"web_search|web_fetch|интернет", str(s.get("instruction") or ""), re.I)
        for s in steps
    )
    if has_web:
        return plan
    for s in steps:
        if str(s.get("role") or "").lower().startswith("разбор"):
            s["role"] = "Сбор фактов"
            s["out"] = "черновик"
            s["tools"] = "all"
            s["instruction"] = FACT_INSTRUCTION
            return plan
    used = {str(s.get("model") or "") for s in steps if s.get("model")}
    step = {"role": "Сбор фактов", "out": "черновик", "tools": "all", "instruction": FACT_INSTRUCTION}
    step.update(_executor(rows, used, 2, steps))
    steps.insert(0, step)
    plan["steps"] = steps
    return plan


def _by_cost(rows: list[dict]) -> list[dict]:
    """Cheapest models first: the fallback for a plan that does not fit the budget."""
    return sorted(rows, key=lambda r: sum(_price(r["pid"], r["name"])))


def provider_notice(vault: Vault) -> str:
    """When almost nothing is connected, the plans cannot use different models: say so on the card, not silently."""
    try:
        from . import providers as PR

        ready = [p for p in PR.status(vault) if p.get("ready")]
        if len(ready) >= 2:
            return ""
        broken = []
        for p in PR.status(vault):
            if p.get("ready"):
                continue
            problem = p.get("problem")
            if isinstance(problem, dict):
                problem = problem.get("text") or ""
            if problem:
                broken.append(f"{p.get('name') or p.get('id')}: {str(problem).split('.')[0].strip()}")
        tail = (
            " Подключи или пополни их в «Настройки → ИИ и модели», чтобы шаги шли на разных моделях." if broken else ""
        )
        return (
            "Модели ограничены: подключён один поставщик."
            + (" " + "; ".join(broken[:3]) + "." if broken else "")
            + tail
        ).strip()
    except Exception:  # noqa: BLE001 — a notice must never break the scheme
        return ""


def _fit_budget(
    plan: dict, rows: list[dict], budget: float, task: str, context_chars: int, vault: Vault | None = None
) -> dict:
    """Keep the scheme inside the budget: the dearest steps drop to the cheapest connected model."""
    estimate(plan, task, context_chars, vault=vault)
    downgraded = False
    cheap = _by_cost(rows)

    def step_price(step: dict) -> float:
        pid = str(step.get("model") or "").split(":", 1)[0]
        return sum(_price(pid, step.get("model_name") or step.get("model") or ""))

    for _ in range(12):
        if float((plan.get("estimate") or {}).get("cost_min") or 0) <= budget + 1e-9:
            break
        steps = plan.get("steps") or []
        order = sorted(
            range(len(steps)), key=lambda i: float((steps[i].get("est") or {}).get("cost_min") or 0), reverse=True
        )
        changed = False
        for i in order:
            step = steps[i]
            current = step_price(step)
            target = next(
                (r for r in cheap if r["model"] != step.get("model") and sum(_price(r["pid"], r["name"])) < current),
                None,
            )
            if not target:
                continue
            step["model"], step["model_name"], step["provider"] = target["model"], target["name"], target["provider"]
            step["downgraded"] = True
            downgraded = True
            changed = True
            estimate(plan, task, context_chars, vault=vault)
            break
        if not changed:
            break
    est = plan.get("estimate") or {}
    plan["budget"] = {
        "usd": round(float(budget), 4),
        "fit": float(est.get("cost_min") or 0) <= budget + 1e-9,
        "min_usd": round(float(est.get("cost_min") or 0), 4),
        "downgraded": downgraded,
    }
    return plan


def _cap_expensive_steps(
    plan: dict, rows: list[dict], task: str, context_chars: int, vault: Vault | None = None
) -> dict:
    """Owner decision 20.11.2026: a dear model «pays off» only when it is not more than 2× the price of the cheap
    step. The baseline is taken inside the plan — the cheapest paid step of this very plan (a free local model is
    not a price to double); a step above 2× drops into that cheap band. The band itself is not one model: the
    replacements go to different cheap models, cheapest still unused first, so the scheme never turns into a wall
    of one and the same executor («под любую задачу в „Схеме“ один и тот же набор ИИ»). A specialized scaledown
    model (extract/summarize) never becomes a fresh target; if there is nothing else to downgrade to, the step
    stays as it is."""
    steps = plan.get("steps") or []
    if len({s.get("model") for s in steps}) <= 1:
        return plan  # all steps are on one model: nothing to compare or downgrade to

    paid = [s for s in steps if _plan_price(s) > 0]
    if not paid:
        return plan  # only free models: no price to double
    cap = min(_plan_price(s) for s in paid) * 2.0

    # what an over-priced step may drop to: the plan's own cheap steps (their price is the baseline by definition),
    # then any connected model inside the same cap — several different ones, not a single replacement for all
    pool: list[dict] = []
    seen: set[str] = set()

    def offer(model, name, provider, tools: bool, within_cap: bool = True) -> None:
        model = str(model or "")
        if not model or model in seen or ":batch" in model:
            return  # a batch-only variant is not a live step's executor, however cheap it is
        cand = {"model": model, "model_name": str(name or model), "provider": str(provider or ""), "tools": bool(tools)}
        ref = _ref(cand)
        price = _plan_price(cand)
        if price <= 0 or _special(ref) or _weak(ref):
            return  # free or a specialized helper: never takes a dear step's place
        if within_cap and price > cap + 1e-9:
            return  # the connected catalog must fit the cheap band
        seen.add(model)
        pool.append({**cand, "price": price})

    # a step's own tools flag says what the step does, not what its model can do: the model's capability comes
    # from the catalog, so the same model may serve a tool step after a non-tool one was offered first
    tool_capable = {str(r.get("model") or ""): bool(r.get("tools", True)) for r in rows}

    for s in sorted(paid, key=_plan_price):  # the plan's own cheap steps stay available in any case
        model = str(s.get("model") or "")
        offer(
            model,
            s.get("model_name"),
            s.get("provider"),
            tool_capable.get(model, True),
            within_cap=_plan_price(s) <= cap + 1e-9,
        )
    own = [s for s in sorted(paid, key=_plan_price) if not _special(_ref(s)) and not _weak(_ref(s))]
    if own:
        # the plan's cheapest ordinary step is the last-resort replacement even when it is itself above the cap
        model = str(own[0].get("model") or "")
        offer(
            model,
            own[0].get("model_name"),
            own[0].get("provider"),
            tool_capable.get(model, True),
            within_cap=False,
        )
    for r in rows:
        offer(r.get("model"), r.get("name"), r.get("provider"), bool(r.get("tools", True)))
    if not pool:
        return plan

    usage = Counter(str(s.get("model") or "") for s in steps)
    kept = 0  # at most two dear steps may stay when their role is quality-critical
    changed = False
    for step in steps:
        pid = str(step.get("model") or "").split(":", 1)[0]
        if pid in FREE:
            continue  # free steps are never touched
        if _plan_price(step) <= cap + 1e-9:
            continue
        if _critical_role(step) and kept < 2:
            kept += 1  # критика/проверка/финал и похожие: качество важнее цены, но не больше двух
            continue
        needs_tools = _step_tools(step) == "all"
        price = _plan_price(step)
        choices = [
            c
            for c in pool
            if c["model"] != step.get("model") and c["price"] < price - 1e-9 and (c["tools"] or not needs_tools)
        ]
        if not choices:
            continue
        # the least used cheap model first: двух дорогих шагов подряд на одной дешёвой модели не будет
        pick = min(choices, key=lambda c: (usage[c["model"]], c["price"], c["model"]))
        step["model"], step["model_name"], step["provider"] = pick["model"], pick["model_name"], pick["provider"]
        step["downgraded"] = True
        usage[pick["model"]] += 1
        changed = True
    if changed:
        estimate(plan, task, context_chars, vault=vault)
    return plan


def recommend_budget(vault: Vault, task: str, context_chars: int = 0, rows: list[dict] | None = None) -> dict:
    """The recommended budget: the cheap «Качественно» estimate plus a margin, so a scheme fits without pressure."""
    task = (task or "").strip()
    if not task:
        return {"usd": 0.05, "cheap_usd": 0.0, "note": "пустая задача — запасной бюджет"}
    plans = fallback_plans(vault, task, context_chars=context_chars, economy=True)
    quality = next((p for p in plans if p.get("id") == "quality"), plans[-1])
    est = quality.get("estimate") or {}
    cheap = float(est.get("cost_min") or 0)
    usd = max(RECOMMEND_MIN, round(float(est.get("cost_max") or cheap) * RECOMMEND_FACTOR, 2))
    return {"usd": usd, "cheap_usd": round(cheap, 4), "note": "смета дешёвой схемы с запасом"}


def _slug(text: str) -> str:
    out = re.sub(r"[^\w\-]+", "-", (text or "").lower(), flags=re.UNICODE).strip("-")
    return out[:48] or "план"


def _save_plan_document(vault: Vault, task: str, plans: list[dict], context: dict, planner: dict | None = None) -> str:
    """A Markdown document with the schema, next to the other notes: the owner asked for a file, not only a card."""
    try:
        folder = vault.root / "00 Inbox" / "Схемы"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d_%H-%M")
        path = folder / f"{stamp}-{_slug(task)}.md"
        lines = [
            "# Схема задачи",
            "",
            f"**Задача:** {task}",
            f"**Создана:** {time.strftime('%d.%m.%Y %H:%M')}",
            f"**Контекст:** память {context.get('memory_chars', 0)} знаков, "
            f"история {context.get('history_msgs', 0)} сообщений",
            f"**Исполнителей подбирал:** {planner.get('name') if planner else '—'}",
            "",
            "",
            "## Варианты",
            "",
        ]
        for plan in plans:
            est = plan.get("estimate") or {}
            lines += [
                f"### {plan.get('title')} — {plan.get('note') or ''}".rstrip(),
                "",
                "| # | роль | модель | токены | время |",
                "|---|---|---|---|---|",
            ]
            for i, step in enumerate(plan.get("steps") or [], 1):
                e = step.get("est") or {}
                lines.append(
                    f"| {i} | {step.get('role') or ''} | {step.get('model_name') or step.get('model') or ''} | "
                    f"{e.get('tokens_min', 0)}–{e.get('tokens_max', 0)} | "
                    f"{e.get('seconds_min', 0)}–{e.get('seconds_max', 0)} с |"
                )
            lines += [
                "",
                f"**Прогноз:** {est.get('tokens_min', 0)}–{est.get('tokens_max', 0)} токенов · "
                f"{est.get('seconds_min', 0)}–{est.get('seconds_max', 0)} с · {_money(est.get('cost_min', 0), est.get('cost_max', 0))}",
                "",
                f"**Почему так:** {plan.get('why') or ''}",
                "",
            ]
        path.write_text("\n".join(lines), encoding="utf-8")
        return str(path)
    except OSError:
        return ""


_STOP_NAMES = {
    "empty_step": "шаг не дал результата",
    "timeout": "превышен лимит времени",
    "owner": "остановлено владельцем",
    "loop": "модель зациклилась на одном действии",
    "tool_error": "инструмент вызван с неполными параметрами",
    "restart": "приложение перезапускалось, прогон прерван",
}

# a malformed tool call: which required argument is missing, for the correction message
_TOOL_ARGS = {
    "read_file": ("path", "инструменту read_file нужен параметр path"),
    "run_command": ("command", "инструменту run_command нужна команда"),
}
# MCP-инструменты, вызванные как mcp_call name="…": обязательный аргумент каждого
_MCP_ARGS = {
    "web_search": ("query", "инструменту web_search нужен параметр query"),
    "web_fetch": ("url", "инструменту web_fetch нужен параметр url"),
    "read_file": ("path", "инструменту read_file нужен параметр path"),
    "pc_read_file": ("path", "инструменту pc_read_file нужен параметр path"),
}


def _bad_call(call: dict) -> str | None:
    """What is wrong with the call, or None: the step is not stopped on a broken call — the model gets a
    correction message and up to two attempts to call the tool right."""
    tool = str(call.get("tool") or "")
    if tool == "mcp_call":
        name = str(call.get("name") or "").strip()
        if not name:
            return "инструменту mcp_call нужно имя инструмента (name)"
        req = _MCP_ARGS.get(name)
        if req and not str((call.get("args") or {}).get(req[0]) or "").strip():
            return req[1]
        return None
    spec = _TOOL_ARGS.get(tool)
    if spec is None:
        return None
    key, message = spec
    value = call.get(key)
    if tool == "run_command":
        value = value or call.get("body")
    return None if str(value or "").strip() else message


def _actions_count(n: int) -> str:
    """How many actions a step made, in human words: «ни одного действия», «1 действие», «3 действия»."""
    if n <= 0:
        return "ни одного действия"
    if 11 <= n % 100 <= 14:
        return f"{n} действий"
    if n % 10 == 1:
        return f"{n} действие"
    if 2 <= n % 10 <= 4:
        return f"{n} действия"
    return f"{n} действий"


def _append_plan_result(vault: Vault, plan: dict) -> None:
    """Put the real step results into the schema document, so the chat can stay compact."""
    raw = str(plan.get("doc") or "")
    if not raw:
        return
    try:
        path = Path(raw).resolve()
        if not path.is_relative_to(vault.root.resolve()):
            return
        actual = plan.get("actual") or {}
        reason = str(plan.get("stop_reason") or "")
        lines = [
            "",
            "## Результат",
            "",
            f"**Задача:** {plan.get('task') or '—'}",
            f"**Статус:** {plan.get('status')} · {len(plan.get('steps') or [])} шагов · "
            f"{actual.get('seconds', '—')} с · {actual.get('tokens', '—')} токенов",
        ]
        if reason:
            lines.append(f"**Причина остановки (stop_reason):** {reason} — {_STOP_NAMES.get(reason, reason)}")
        if plan.get("warnings"):
            lines += ["", "## Предупреждения", ""]
            for w in plan["warnings"]:
                lines += [f"- {w}", ""]
        if plan.get("remembered_count"):
            lines += [
                "",
                f"**Добавлено в память:** {plan['remembered_count']} {_files_word(plan['remembered_count'])}",
                "",
            ]
        lines.append("")
        for i, step in enumerate(plan.get("steps") or [], 1):
            head = f"### Шаг {i} · {step.get('role') or ''} · {step.get('model_name') or ''}"
            if step.get("status") or "actions" in step:
                head += f" — статус: {step.get('status') or '—'}, действий: {int(step.get('actions') or 0)}"
            lines += [head, ""]
            if step.get("note"):
                lines += [f"**Что случилось:** {step['note']}", ""]
            output = str(step.get("output") or "—")
            if step.get("out") in ("финал", "критика"):
                output = _clean_final_text(output) or "—"
            lines += [output, ""]
        path.write_text(path.read_text(encoding="utf-8") + "\n".join(lines), encoding="utf-8")
    except (OSError, ValueError):
        pass


def _step(
    rows: list[dict],
    used: set[str],
    role: str,
    out: str,
    instruction: str,
    want: int = 2,
    tools: bool = False,
    mode: str = "auto",
) -> dict | None:
    pick_rows = _tools_rows(rows) if tools else rows  # шаги с инструментами — только уверенные в tools модели
    if tools:
        if mode != "quality":
            # медленные reasoning-модели не на инструментальные шаги, когда есть свободная быстрая альтернатива
            free_fast = [
                r
                for r in pick_rows
                if r["model"] not in used
                and not _SLOW_REASON_RE.search(str(r.get("name") or r.get("model") or ""))
                and _FAST_FAMILY.search(str(r.get("name") or ""))
            ]
            if free_fast:
                slowless = [
                    r for r in pick_rows if not _SLOW_REASON_RE.search(str(r.get("name") or r.get("model") or ""))
                ]
                if slowless:
                    pick_rows = slowless
        if want <= 2:
            # инструменты сами быстрые — тормозит каждый турн модели вокруг вызова: для таких шагов быстрые семейства,
            # но только свободные: занятая быстрая модель не заставляет повторяться, как и не отнимает её у разбора
            fast = [
                r
                for r in pick_rows
                if r.get("tools", True) and r["model"] not in used and _FAST_FAMILY.search(str(r.get("name") or ""))
            ]
            if fast:
                pick_rows = fast
    row = _pick(pick_rows, want, used)
    if not row:
        return None
    used.add(row["model"])
    step = {
        "role": role,
        "out": out,
        "instruction": instruction,
        "model": row["model"],
        "model_name": row["name"],
        "provider": row["provider"],
    }
    step["tools"] = _step_tools(step)
    return step


def _fallback_meta() -> list[dict]:
    """Titles and notes of the four modes — one place, used by the fallback plans and the prompt."""
    return [
        {"id": "auto", "title": "Автоматическая", "note": "Баланс качества и цены"},
        {"id": "cheap", "title": "Дешёвая", "note": "Дешёвые модели, без лишних шагов"},
        {"id": "normal", "title": "Обычная", "note": "Среднее качество: разбор → работа → проверка"},
        {"id": "quality", "title": "Качественная", "note": "Упор на качество: сильные модели для критики и финала"},
    ]


def fallback_plans(vault: Vault, task: str, context_chars: int = 0, economy: bool = True) -> list[dict]:
    """Four ready schemes: auto (quality/price balance), cheap, normal, quality. The step count follows the task
    size, not a template: a short question gets 1–2 steps, a usual task 2–4, a big one up to 5 — and only
    meaningful steps. economy is a compatibility parameter and is ignored (no economy is ever shown)."""
    del economy  # больше не показывается в карточках — параметр остаётся для прежних вызовов
    rows = available(vault)
    if not rows:
        raise ValueError("нет подключённых моделей: подключи хотя бы одну в Настройках → ИИ и модели")

    def build(mode: str) -> list[dict]:
        steps: list[dict] = []
        used: set[str] = set()

        # инструкции конкретные: тема задачи в каждой, никаких шаблонов «разбей/сделай черновик» без привязки
        topic = " ".join((task or "").split())[:200]
        research = (
            f"Собери факты по теме: {topic}. Вызови web_search, затем web_fetch по 2 ссылкам, выпиши тезисы с датами."
            if _RESEARCH_RE.search(task or "")
            else ""
        )

        def add(role: str, out: str, instruction: str, want: int) -> None:
            s = _step(rows, used, role, out, instruction, want=want, tools=out not in NO_TOOLS_OUT, mode=mode)
            if s:
                steps.append(s)

        size = _task_size(task)
        if mode == "cheap":  # дешёвые и локальные: минимум шагов и всегда want=1
            if size == "simple":
                add("Ответ", "ответ", f"Выполни задачу целиком: {topic}. Результат — готовый ответ.", 1)
            elif size == "complex":
                add("Разбор", "план", f"По задаче «{topic}» перечисли конкретные подзадачи и результат каждой.", 1)
                add("Черновик", "черновик", research or f"Выполни подзадачи задачи «{topic}» и собери результат.", 1)
                add("Проверка", "критика", f"Проверь результат задачи «{topic}»: ошибки, пропуски, факты.", 1)
            else:
                add("Разбор", "план", f"По задаче «{topic}» перечисли конкретные подзадачи и результат каждой.", 1)
                add("Ответ", "ответ", research or f"Выполни подзадачи задачи «{topic}» и собери результат.", 1)
        elif mode == "quality":  # упор на качество: сильные модели на критике и финале
            if size == "simple":
                add("Черновик", "черновик", research or f"Сделай качественный результат по задаче «{topic}».", 2)
                add("Критик", "критика", f"Проверь результат задачи «{topic}»: ошибки, пропуски, факты.", 3)
            elif size == "complex":
                add("Разбор", "план", f"По задаче «{topic}» перечисли конкретные подзадачи и результат каждой.", 2)
                add("Черновик", "черновик", research or f"Выполни подзадачи задачи «{topic}» и собери результат.", 2)
                add("Критик", "критика", f"Проверь результат задачи «{topic}»: ошибки, пропуски, факты.", 3)
                add("Правки", "черновик", f"Внеси правки в результат задачи «{topic}» и верни исправленный текст.", 2)
                add("Финал", "финал", f"Собери финальный ответ по задаче «{topic}», сохранив смысл.", 3)
            else:
                add("Разбор", "план", f"По задаче «{topic}» перечисли конкретные подзадачи и результат каждой.", 2)
                add("Черновик", "черновик", research or f"Выполни подзадачи задачи «{topic}» и собери результат.", 2)
                add("Критик", "критика", f"Проверь результат задачи «{topic}»: ошибки, пропуски, факты.", 3)
                add("Финал", "финал", f"Собери финальный ответ по задаче «{topic}».", 3)
        elif mode == "auto":  # баланс качества и цены
            if size == "simple":
                add("Ответ", "ответ", f"Выполни задачу целиком: {topic}. Результат — готовый ответ.", 2)
            elif size == "complex":
                add("Разбор", "план", f"По задаче «{topic}» перечисли конкретные подзадачи и результат каждой.", 2)
                add("Черновик", "черновик", research or f"Выполни подзадачи задачи «{topic}» и собери результат.", 2)
                add("Проверка", "критика", f"Проверь результат задачи «{topic}»: ошибки, пропуски, факты.", 3)
                add("Финал", "финал", f"Собери финальный ответ по задаче «{topic}».", 3)
            else:
                add("Разбор", "план", f"По задаче «{topic}» перечисли конкретные подзадачи и результат каждой.", 2)
                add("Черновик", "черновик", research or f"Выполни подзадачи задачи «{topic}» и собери результат.", 2)
                add("Проверка", "критика", f"Проверь результат задачи «{topic}»: ошибки, пропуски, факты.", 3)
        else:  # normal — среднее качество
            if size == "simple":
                add("Ответ", "ответ", f"Выполни задачу целиком: {topic}. Результат — готовый ответ.", 2)
                add("Проверка", "критика", f"Проверь ответ задачи «{topic}»: ошибки, факты.", 2)
            elif size == "complex":
                add("Разбор", "план", f"По задаче «{topic}» перечисли конкретные подзадачи и результат каждой.", 2)
                add("Черновик", "черновик", research or f"Выполни подзадачи задачи «{topic}» и собери результат.", 2)
                add("Проверка", "критика", f"Проверь результат задачи «{topic}»: ошибки, пропуски, факты.", 2)
                add("Финал", "финал", f"Собери финальный ответ по задаче «{topic}».", 2)
            else:
                add("Разбор", "план", f"По задаче «{topic}» перечисли конкретные подзадачи и результат каждой.", 2)
                add("Черновик", "черновик", research or f"Выполни подзадачи задачи «{topic}» и собери результат.", 2)
                add("Проверка", "критика", f"Проверь результат задачи «{topic}»: ошибки, пропуски, факты.", 2)
        return steps

    plans = [{**meta, "steps": build(meta["id"])} for meta in _fallback_meta()]
    for p in plans:
        _normalize_tools(p)  # инструкция называет инструмент — шагу tools=all
        _strip_unneeded_web(p, task)  # данные есть в задаче — шаги без интернета
        _ensure_mandatory(_order_steps(p), task, rows)  # обязательные пункты задачи — в каждом режиме
        _ensure_result_step(p, task, rows)  # файл-результат по умолчанию
        _merge_same_model_steps(p)  # одинаковые исполнители подряд — в один шаг
        _ensure_final_step(p, task)  # обязательный итог
    rows = available(vault)
    for p in plans:
        # the same owner rule as in the generated plans: a dear model pays off only within 2× of the cheap step,
        # so an ordinary step never lands on a top model just because the cheap one was already used
        _cap_expensive_steps(p, rows, task, context_chars, vault=vault)
        _ensure_tool_models(p, rows)  # шаги с инструментами возвращаются на tool-способные модели после экономики
        _cheapen_check_step(p, task, rows)  # проверка — на дешёвой модели того же класса
        _cap_final_simple(p, task, rows)  # финал простой задачи — сильный, но не самый дорогой
    result = _justify([estimate(p, task, context_chars=context_chars, vault=vault) for p in plans if p["steps"]])
    for p in result:
        p["task"] = task  # полный текст задачи: шаги получают его целиком, а не обрезанную цитату
    notice = provider_notice(vault)
    if notice:  # almost nothing is connected: say it on the card instead of using one model everywhere silently
        for p in result:
            p["notice"] = notice
    return result


PLAN_PROMPT = """Ты — планировщик цепочки ИИ. Владелец даст задачу, а ты разложи её на шаги и подбери исполнителей
строго из списка доступных моделей — выбирай исполнителей только из этого списка. Верни ТОЛЬКО JSON, без пояснений:

{"plans":[{"title":"Автоматическая","note":"...","steps":[{"role":"...","instruction":"...","model":"pid:model","out":"ответ","tools":"none"}]},
{"title":"Дешёвая",...},{"title":"Обычная",...},{"title":"Качественная",...}]}

Правила: 4 плана — «Автоматическая» (баланс качества и цены), «Дешёвая» (дешёвые и локальные модели),
«Обычная» (среднее качество), «Качественная» (упор на качество, сильные модели для критики и финала).
Число шагов — по сложности задачи, а не по шаблону: простая задача (найди, ответь, сколько) — 1–2 шага;
средняя — 2–4; сложная (большая работа, сравнение, отчёт) — 4–6. Роли придумывай под задачу, без
фиксированного набора «Разбор/Черновик/Критик/Правки/Финал»; каждый шаг должен быть осмысленным. Инструкции
короткие и конкретные, модель — точная строка вида pid:model из списка. Инструкция каждого шага — конкретная
и уникальная под задачу: что именно найти или сделать, какие источники и формат результата, что взять из памяти
владельца. Запрещены шаблоны вроде «Разбей задачу на подзадачи» или «Сделай черновик результата» без привязки к
теме. Для исследовательских шагов — «открой страницы (web_fetch), приведи 2–3 источника с датами». Если все нужные данные уже есть в тексте задачи, интернет не нужен: не добавляй шаги с
web_search/web_fetch — считай и отвечай по данным задачи. out — одно из:
короткий, план, черновик, критика, финал, ответ. У каждого шага поле "tools": "none" — шаг работает без инструментов, "all" —
шагу можно вызывать инструменты. Критик, финал, план и ответ инструменты не вызывают ("tools":"none"); разбор,
сбор фактов и черновик по файлам — могут ("tools":"all"). Для шагов с "tools":"all" выбирай модель, которая
уверенно вызывает инструменты (класс strong/top или тег tools в базе), а не самую дешёвую. Исполнители в одном плане
должны быть разными: одну модель — не больше двух шагов и никогда на двух соседних шагах; подбирай её под характер
шага, а не ставь первую подходящую строку из списка. Не повторяй поиск/чтение
без нужды: одного-двух вызовов на шаг достаточно. Если нужно сравнить
или узнать актуальные цены, версии, характеристики — обязателен отдельный шаг «Сбор фактов» с "tools":"all" и
инструкцией «вызови web_search/web_fetch и приведи источники с датами». Если нужно создать документы — отдельный
шаг с "tools":"all" и инструкцией «создай файл инструментом make_document, путь и имя укажи явно, не пиши путь,
пока файл не создан». Запрещено упоминать пути файлов, которые не созданы. Если задача явно перечисляет действия или
артефакты (уведомление, буфер обмена, проверка системы, открытие страниц, файлы .xlsx/.docx/.md) — они обязательны
в любом режиме: «Дешёвая» экономит на правках и финале, но не выбрасывает обязательные пункты. Шаги
«Проверка»/«Финал»/«Итог» ставь последними — проверять надо готовые артефакты. Никакого markdown вокруг JSON."""


def _parse_plans(text: str, rows: list[dict]) -> list[dict]:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    allowed = {r["model"]: r for r in rows}
    plans = []
    for raw in (data.get("plans") or [])[:4]:
        steps = []
        for s in (raw.get("steps") or [])[:MAX_STEPS]:
            model = str(s.get("model") or "")
            if model not in allowed:
                continue
            steps.append(
                {
                    "role": str(s.get("role") or "Шаг")[:40],
                    "instruction": str(s.get("instruction") or "")[:500],
                    "out": str(s.get("out") or "ответ"),
                    "model": model,
                    "model_name": allowed[model]["name"],
                    "provider": allowed[model]["provider"],
                    "tools": str(s.get("tools") or ""),
                }
            )
        if steps:
            plans.append(
                {"title": str(raw.get("title") or "План")[:24], "note": str(raw.get("note") or "")[:80], "steps": steps}
            )
    return plans


# the four scheme modes; the ids live in cards, documents and tests
PLAN_MODES = ("auto", "cheap", "normal", "quality")


def propose(
    vault: Vault,
    task: str,
    chat_id: str = "",
    planner: str = "auto",
    budget: float | None = None,
    economy: bool = True,
    mode: str = "auto",
) -> list[dict]:
    """Ask a cheap connected AI to choose the roles and executors; fall back to the built-in schemes.

    economy is a compatibility parameter and is ignored: nothing about economy is shown anymore. mode is the
    owner's chip («Автоматическая»/«Дешёвая»/«Обычная»/«Качественная») — its variant comes first.
    """
    mode = str(mode or "auto")
    if mode not in PLAN_MODES:
        mode = "auto"
    task = (task or "").strip()
    if not task:
        raise ValueError("напиши задачу")
    rows = available(vault)
    if not rows:
        raise ValueError("нет подключённых моделей: подключи хотя бы одну в Настройках → ИИ и модели")
    del budget  # деньги из «Схемы» убраны: параметр остаётся для совместимости и игнорируется
    plans: list[dict] = []
    chosen = _planner(rows, planner)
    memory = _memory(vault, chosen["pid"])
    history = _history(vault, chat_id)
    context_chars = min(len(memory), 8000) + sum(len(line) for line in history)
    context_info = {
        "memory_chars": len(memory),
        "history_msgs": len(history),
        "history_chars": sum(len(line) for line in history),
    }
    try:
        pid, mname = CH.split_model(chosen["model"])
        listing = MC.for_prompt(vault)
        system = PLAN_PROMPT
        system += (
            "\nРежим владельца: "
            + {m["id"]: m["title"] for m in _fallback_meta()}[mode]
            + " — сделай этот вариант первым и самым проработанным."
        )
        system += (
            "\nДроби задачу на простые самодостаточные шаги: у каждого понятные вход и выход, исполнителю не "
            "нужна история разговора, только переданные данные. Исполнителей подбирай по роли: "
            "критика/проверка/итог — модель класса strong или top; черновик/разбор/семантика — medium или "
            "strong; простая рутина — cheap, medium или локальная. Не ставь все шаги на одну дешёвую модель; "
            "дорогих (дороже 2× цены дешёвого шага) — не больше двух, и только там, где качество шага важно. "
            "Не бери классы cheap со слабыми именами (lite/nano/tiny/mini/preview) и special "
            "(extract/summarize) — для шагов они не годятся."
        )
        system += (
            "\n\nФорматы вызовов инструментов (блок ```mnema): web_search — {\"query\": \"...\"}; "
            "web_fetch — {\"url\": \"...\"}; read_file — {\"path\": \"...\"}; run_command — {\"command\": \"...\"}; "
            "mcp_call — {\"tool\": \"<имя>\", \"args\": {...}}. Не вызывай инструмент без обязательных параметров."
        )
        if memory:
            system += (
                "\n\nПамять о владельце (кто он, его правила, проекты — учитывай при выборе шагов и используй её "
                "в инструкциях шагов, где уместно: «с учётом проекта X из памяти»):\n" + memory[-8000:]
            )
        if history:
            system += "\n\nПоследние сообщения разговора:\n" + "\n".join(history)
        system += "\n\nДоступные модели:\n" + listing
        usage: dict = {}
        answer = PR.complete(
            vault,
            pid,
            mname,
            system,
            [{"role": "user", "text": "Задача владельца:\n" + task}],
            usage=usage,
            meta={"purpose": "план задачи"},
        )
        plans = _parse_plans(answer, rows)
    except Exception:  # noqa: BLE001 — a plan must always be offered, even if the planner model is down
        plans = []
    if len(plans) < 4:
        plans = (plans + fallback_plans(vault, task, context_chars=context_chars, economy=economy))[:4]
    plans = [_ensure_fact_step(p, task, rows) for p in plans]
    plans = [_normalize_tools(p) for p in plans]  # инструкция называет инструмент — шагу tools=all
    plans = [_strip_unneeded_web(p, task) for p in plans]  # данные есть в задаче — шаги без интернета
    plans = [_ensure_mandatory(_order_steps(p), task, rows) for p in plans]  # сначала обязательные пункты
    plans = [_ensure_result_step(p, task, rows) for p in plans]  # затем файл-результат, если make_document ещё нет
    plans = [_merge_same_model_steps(p) for p in plans]  # одинаковые исполнители подряд — в один шаг
    plans = [_ensure_final_step(p, task) for p in plans]  # обязательный итог
    ids = list(PLAN_MODES)
    for i, p in enumerate(plans):
        p["id"] = ids[i] if i < len(ids) else f"plan{i}"
        p.setdefault("note", "")
        # полный текст задачи едет вместе с планом: иначе шаги видят только обрезанную цитату в инструкции
        p["task"] = task
        p["context"] = context_info
        estimate(p, task, context_chars=context_chars, vault=vault)
        _cap_expensive_steps(
            p, rows, task, context_chars, vault=vault
        )  # a dear model pays off only within 2× of the cheap step
        _ensure_tool_models(p, rows)  # шаги с инструментами — на tool-способных моделях, не на слабых
        _cheapen_check_step(p, task, rows)  # проверка — на дешёвой модели того же класса
        _cap_final_simple(p, task, rows)  # финал простой задачи — сильный, но не самый дорогой
    # режим владельца — первым: его карточка видна сразу
    order = [mode] + [m for m in PLAN_MODES if m != mode]
    plans.sort(key=lambda p: order.index(p["id"]) if p["id"] in order else 99)
    result = _justify(plans)
    # a read-only MCP sweep must not leave even a scheme document in the vault
    doc = "" if _is_mcp_readonly_sweep(task) else _save_plan_document(vault, task, result, context_info, chosen)
    if doc:
        for p in result:
            p["doc"] = doc
    notice = provider_notice(vault)
    for p in result:
        p["planner"] = {"model": chosen["model"], "name": chosen["name"], "provider": chosen["provider"]}
        if notice:  # e.g. OpenRouter is out of money: the owner must see why every step is on one model
            p["notice"] = notice
    return result


_UNFINISHED = re.compile(
    r"продолж|сейчас (?:вызов|провер|запущ)|дальше|next|to be continued|осталось|ещё не|not finished",
    re.I,
)


PREV_STEP_CHARS = 1200  # сколько текста прошлого шага видит следующий: полные черновики раздувают счёт
PREV_TOTAL_CHARS = 4000  # и общий предел «что уже сделано» на шаг


def _short_prev(text: str, limit: int = PREV_STEP_CHARS) -> str:
    """Выжимка прошлого шага: голова и хвост (числа и итоги обычно в конце), середина сокращается."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    head = int(limit * 0.6)
    tail = limit - head - len("\n…\n")
    return text[:head].rstrip() + "\n…\n" + text[-tail:].lstrip()


def _prompt_for(plan: dict, index: int, task: str, previous: list[str]) -> str:
    prev = "\n\n".join(
        f"[Шаг {i + 1} — {plan['steps'][i]['role']}]\n{_short_prev(text)}" for i, text in enumerate(previous)
    )
    prev = prev[-PREV_TOTAL_CHARS:] if len(prev) > PREV_TOTAL_CHARS else prev
    step = plan["steps"][index]
    return (
        f"Задача владельца:\n{task}\n\n"
        + (f"Что уже сделано:\n{prev}\n\n" if prev else "")
        + f"Твой шаг ({index + 1} из {len(plan['steps'])}), роль «{step['role']}»:\n{step['instruction']}\n\n"
        "Верни только результат этого шага, без отчёта о процессе."
    )


# the one extra call after a tool-using step that forgot to sum up: tools are forbidden outright
SUMMARY_ASK = "Инструменты уже выполнены, не вызывай их снова; сформулируй краткий итог шага по полученным результатам."
TOOLS_FORBIDDEN = "Инструменты на этом вызове запрещены: не вызывай их, верни только текст итога шага."


def _stop_text(plan: dict, steps: list[dict], index: int, reason: str) -> str:
    """Why the chain stopped and what the owner can do — the concrete cause, never a bare «шаг не дал текста»."""
    total = len(steps)
    step = steps[index] if 0 <= index < total else {}
    role = step.get("role") or "шаг"
    where = f"шаге {index + 1} из {total} — «{role}»"
    advice = (
        "Открой документ схемы (кнопка «Документ»), чтобы увидеть, что успели сделать предыдущие шаги, "
        "или пересобери схему и выбери для этого шага другую модель."
        if plan.get("doc")
        else "Пересобери схему и выбери для этого шага другую модель."
    )
    if reason == "owner":
        return f"Остановлено владельцем на {where}. {advice}"
    if reason == "loop":
        note = str(step.get("note") or "").rstrip(".")
        return f"План остановлен на {where}: {note}. Следующие шаги не запускались. {advice}"
    if reason == "timeout":
        note = str(step.get("note") or "").rstrip(".")
        return f"План остановлен по лимиту времени на {where}: {note}. {advice}"
    if reason == "tool_error":
        note = str(step.get("note") or "").rstrip(".")
        return f"План остановлен на {where}: {note}. Следующие шаги не запускались. {advice}"
    if reason == "step_failed":
        note = str(step.get("note") or step.get("shortfall_reason") or "").rstrip(".")
        return f"Схема прервана на {where}: {note}. Следующие шаги не запускались. {advice}"
    actions = int(step.get("actions") or 0)
    what = (
        "модель не вызвала инструменты и не вернула текст"
        if actions <= 0
        else f"модель сделала {_actions_count(actions)}, но не сформулировала итог"
    )
    return f"План остановлен на {where}: {what}, поэтому следующие шаги не запускались. {advice}"


def _is_mcp_readonly_sweep(task: str) -> bool:
    """The owner asks for the whole MCP catalog with a strictly read-only vault."""
    t = (task or "").lower()
    readonly = any(
        marker in t
        for marker in ("только чита", "ничего не записывай", "не записывай в память", "read-only", "readonly")
    )
    return (
        readonly
        and "mcp" in t
        and any(marker in t for marker in ("tools/list", "все инструменты", "всех инструментов", "каждый инструмент"))
    )


def _fallback_row(vault: Vault, failed_pid: str):
    """If a paid provider refuses (402) or is down, finish the step on a connected local/harness model."""
    try:
        rows = [r for r in available(vault) if str(r.get("pid")) != failed_pid]
    except Exception:  # noqa: BLE001 — no fallback is not a reason to fail differently
        return None
    if not rows:
        return None
    rows.sort(key=lambda r: 0 if r.get("pid") == "harness" else 1 if r.get("pid") == "local" else 2)
    return rows[0]


def _retry_row(vault: Vault, failed: dict, used: set[str]) -> dict | None:
    """The model for one retry of a failed step: another connected model — never the same one, never a weak lite
    model while an ordinary one exists, preferably a different provider or a stronger tier, and not a model the
    plan already uses."""
    failed_model = str(failed.get("model") or "")
    failed_pid = failed_model.split(":", 1)[0]
    try:
        rows = [r for r in available(vault) if r["model"] != failed_model]
    except Exception:  # noqa: BLE001 — no retry is not a reason to fail differently
        return None
    if not rows:
        return None
    ordinary = [
        r
        for r in rows
        if not _weak(str(r["model"]) + " " + str(r["name"])) and not _special(str(r["model"]) + " " + str(r["name"]))
    ]
    pool = ordinary or rows
    pool.sort(
        key=lambda r: (
            0 if r["pid"] != failed_pid else 1,
            -MC.CLASS_RANK.get(r.get("klass"), 2),
            r["price_in"] + r["price_out"],
        )
    )
    return next((r for r in pool if r["model"] not in used), pool[0])


def _progress(plan: dict, steps: list[dict], current: int = -1) -> dict:
    """A small snapshot for the live plan card: statuses only, never full step outputs."""
    rows = []
    for i, step in enumerate(steps):
        status = step.get("status")
        if not status:
            status = "running" if i == current else "pending"
        rows.append(
            {
                "role": step.get("role"),
                "model_name": step.get("model_name"),
                "status": status,
                "actions": int(step.get("actions") or 0),
                "actual": step.get("actual"),
                "est": step.get("est"),
                "note": step.get("note"),
                "retried": step.get("retried"),
                "started": step.get("started"),
                "call": int(step.get("call") or 0),
                "tools": step.get("tools"),
                "tools_called": step.get("tools_called"),
            }
        )
    return {
        "id": plan.get("id"),
        "title": plan.get("title"),
        "note": plan.get("note"),
        "task": plan.get("task"),
        "doc": plan.get("doc"),
        "estimate": plan.get("estimate"),
        "context": plan.get("context"),
        "status": plan.get("status"),
        "stop_reason": plan.get("stop_reason"),
        "warnings": plan.get("warnings"),
        "tools_used": plan.get("tools_used"),
        "docs": plan.get("docs"),
        "remembered_count": plan.get("remembered_count"),
        "remember_skip": plan.get("remember_skip"),
        "final_docs": plan.get("final_docs"),
        "steps": rows,
    }


def _live_text(steps: list[dict], current: int = -1) -> str:
    """What the owner sees while the chain runs: finished steps and the current one, not a wall of answers."""
    lines = []
    for i, step in enumerate(steps):
        status = step.get("status")
        actual = step.get("actual") or {}
        if status == "ok":
            lines.append(f"✓ Шаг {i + 1} · {step.get('role') or ''} · {actual.get('seconds', '—')} с")
        elif status in ("empty", "timeout"):
            lines.append(f"✗ Шаг {i + 1} · {step.get('role') or ''} — {step.get('note') or status}")
        elif status == "stopped":
            lines.append(f"· Шаг {i + 1} · {step.get('role') or ''} — не выполнялся")
    if 0 <= current < len(steps):
        step = steps[current]
        lines.append(f"**Шаг {current + 1} из {len(steps)} · {step.get('role') or ''}**\nвыполняется…")
    return "\n\n".join(lines)


_STUB_RE = re.compile(r"заполняется на шаге|TODO|TBD|заглушка|_\([^)]*\)_", re.I)
_SHEET_RE = re.compile(r"лист[а-я]*\s*[«\"]([^»\"]+)[»\"]", re.I)


def _xlsx_sheets(path: Path) -> list[str]:
    """Реальные имена листов xlsx из xl/workbook.xml."""
    try:
        import zipfile

        with zipfile.ZipFile(path) as z:
            xml = z.read("xl/workbook.xml").decode("utf-8", "replace")
        return re.findall(r'<sheet[^>]*\bname="([^"]+)"', xml)
    except Exception:  # noqa: BLE001 — не xlsx/битый файл: листов нет
        return []


_TOOL_NAMES_RE = re.compile(
    r"\b(web_search|web_fetch|find_files|list_files|read_file|make_document|edit_file|write_file|run_command|"
    r"pc_notify|pc_clipboard_set|pc_clipboard_get|pc_screenshot|pc_job_start|subagent_run|memory_context)\b",
    re.I,
)


def _normalize_tools(plan: dict) -> dict:
    """Инструкция называет инструмент — шаг обязан уметь его вызывать: tools=all, кроме плановых/финальных ролей."""
    for st in plan.get("steps") or []:
        instr = str(st.get("instruction") or "")
        if not _TOOL_NAMES_RE.search(instr):
            continue
        out = str(st.get("out") or "")
        role = str(st.get("role") or "")
        if out not in ("план", "разбор") and not _FINAL_STEP_RE.search(role):
            st["tools"] = "all"
    return plan


_TOOL_MARKERS = (
    "pc_notify",
    "pc_clipboard_set",
    "run_command",
    "web_fetch",
    "web_search",
    "make_document",
    "write_file",
    "edit_file",
    "find_files",
    "list_files",
    "read_file",
    "pc_screenshot",
    "pc_job_start",
    "subagent_run",
    "pc_clipboard_get",
    "memory_context",
)


_CLAIMED_PATH_RE = re.compile(r"\b(00 Inbox/[\wА-Яа-яЁё0-9 ._-]+\.(?:png|docx|xlsx|md))\b", re.I)


def _step_shortfall(
    vault: Vault, plan: dict, step: dict, step_docs: list[str], task: str, plan_docs_all: list[str] | None = None
) -> list[str]:
    """Невыполненные обязательства шага: заявленные в инструкции инструменты не вызваны, файлы/листы/правка не сделаны."""
    short: list[str] = []
    instr = str(step.get("instruction") or "")
    called = set(step.get("tools_called") or [])
    for tool in _TOOL_MARKERS:
        if tool in instr and tool not in called:
            short.append(f"{tool} не вызван")
    if str(step.get("role") or "") == "Создать файлы":
        made_names = {Path(d).name.lower() for d in step_docs}
        for name in _DOC_FILE_RE.findall(instr):
            if name.lower() not in made_names:
                short.append(f"файл {name} не создан")
    if str(step.get("role") or "") == "Правка черновика":
        if not (called & {"edit_file", "write_file"}):
            short.append("правка не выполнена: edit_file/write_file не вызваны")
    wanted = {m.group(1).strip() for m in _SHEET_RE.finditer(task or "")}
    if wanted:
        for rel in step_docs:
            if not rel.lower().endswith(".xlsx"):
                continue
            path = vault.root / rel
            if path.is_file():
                missing = sorted(wanted - set(_xlsx_sheets(path)))
                if missing:
                    short.append(f"в {rel} нет листов: {', '.join(missing)}")
    for rel in step_docs:
        if not rel.lower().endswith(".md"):
            continue
        try:
            text = (vault.root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        marks = sorted({m.group(0)[:40] for m in _STUB_RE.finditer(text)})
        if marks:
            short.append(f"в {rel} остались заглушки: {', '.join(marks)}")
    # шаг заявил файл, которого нет ни на диске, ни среди созданных (кроме плановых/финальных шагов)
    if not _artifact_check(step):
        return short
    output = str(step.get("output") or "")
    all_docs = list(plan_docs_all or []) + list(step_docs)
    for m in _CLAIMED_PATH_RE.finditer(output):
        claimed = m.group(1)
        if claimed.lower() in {d.lower() for d in all_docs}:
            continue
        if (vault.root / claimed.lstrip("/")).is_file():
            continue
        short.append(f"заявлен файл, которого нет: {claimed}")
    return short


def _shortfall_model(vault: Vault, step: dict, steps: list[dict]) -> dict | None:
    """Другая модель для повтора шага: с tools, не слабая/специальная; желательно тот же класс."""
    rows = available(vault)
    used = {s["model"] for s in steps}
    good = [
        r
        for r in rows
        if r.get("tools", True)
        and r["model"] != step.get("model")
        and not _weak(f"{r.get('model')} {r.get('name') or ''}")
        and not _special(f"{r.get('model')} {r.get('name') or ''}")
    ]
    if not good:
        return None
    orig = next((r for r in rows if r["model"] == step.get("model")), None)
    same_class = [r for r in good if orig and r.get("klass") == orig.get("klass")]
    pool = same_class or good
    return _pick(pool, 2, used) or _pick(pool, 1, used)


def run(vault: Vault, cid: str, plan: dict) -> dict:
    """Start the chosen chain in a chat: each step is one AI call, the results are passed on to the next."""
    task = str(plan.get("task") or "").strip()
    if not task and cid:
        # старый план без task: берём последнюю фразу владельца из разговора, чтобы шаги видели данные целиком
        try:
            for msg in reversed(CH.load(vault, cid).get("messages") or []):
                if msg.get("role") == "user" and (msg.get("text") or "").strip():
                    task = str(msg["text"]).strip()
                    plan["task"] = task
                    break
        except Exception:  # noqa: BLE001 — без задачи шаги всё равно отработают по инструкции
            pass
    steps = plan.get("steps") or []
    if not steps:
        raise ValueError("в плане нет шагов")
    allowed = {r["model"] for r in available(vault)}
    for s in steps:
        if s.get("model") not in allowed:
            raise ValueError("модель шага больше не подключена")
    if not cid:
        raise ValueError("план запускается в разговоре")
    plan = json.loads(json.dumps(plan))
    steps = plan["steps"]  # the copy, not the request object: outputs must be saved in the plan message
    plan.pop("stop_reason", None)  # a re-run of a stopped plan starts clean
    for s in steps:
        for key in ("status", "note", "actions", "actual", "output", "empty", "started", "call"):
            s.pop(key, None)
        s["status"] = "pending"
        s["tools"] = _step_tools(s)
    plan["task"] = task
    plan["status"] = "running"
    first_pid = CH.split_model(steps[0]["model"])[0]
    memory = _memory(vault, first_pid)
    history = _history(vault, cid)
    context_chars = min(len(memory), 8000) + sum(len(line) for line in history)
    plan["context"] = {
        "memory_chars": len(memory),
        "history_msgs": len(history),
        "history_chars": sum(len(line) for line in history),
    }
    estimate(plan, task, context_chars=context_chars, vault=vault)
    mid = secrets.token_hex(4)
    CH._add_msg(
        vault,
        cid,
        {"role": "assistant", "kind": "plan", "id": mid, "ts": CH._now(), "plan": plan, "text": ""},
    )
    g = {
        "text": "",
        "done": False,
        "error": "",
        "phase": "готовлю цепочку",
        "started": time.time(),
        "stop": False,
        "pid": "plan",
        "who": "",
        "plan_step": True,  # действия шага перезаписывают свои документы (replace), а не плодят «(2)»
    }
    CH._gen[cid] = g
    g["plan_progress"] = _progress(plan, steps, 0)
    g["text"] = _live_text(steps, 0)

    def work():
        made: list[str] = []
        tokens = 0
        actions_total = 0
        plan_docs: list[str] = []  # пути документов, которые шаги реально создавали (для проверки дублей)
        planned_paths: set[str] = set()  # будущие артефакты плана: упоминание их в тексте шага — не ошибка
        for s in plan.get("steps") or []:
            instr = str(s.get("instruction") or "")
            if "make_document" in instr or "write_file" in instr:
                for raw in _CLAIMED_FILE_RE.findall(instr):
                    planned_paths.add(_norm_path(raw))
        for name in _DOC_FILE_RE.findall(task or ""):
            planned_paths.add(name)
        stop_reason = ""
        stop_at = -1  # the 0-based step the chain stopped on, for an honest report
        started = time.time()
        try:
            from . import tools as TL

            tools_enabled = TL.enabled(vault)
            retries = 2  # at most this many step retries in the whole plan
            shortfall_retries = 0  # повторы шага на другой модели из-за невыполненных обязательств
            i = 0
            while i < len(steps):
                step = steps[i]
                rerun = step.get("retry_base")  # повтор шага на другой модели после shortfall
                step.setdefault("_docs_before", len(plan_docs))  # файлы обеих попыток — обязательства шага
                step["actions"] = 0
                step_tools_on = tools_enabled and step.get("tools") == "all"
                tool_rule = TL.rule(vault) if step_tools_on else ""
                if g["stop"]:
                    stop_reason, stop_at = "owner", i
                    step["status"] = "stopped"
                    step["note"] = "не выполнялся: остановлено владельцем"
                    break
                step_started = time.time()
                step["started"] = step_started
                stop_note = ""  # лимит вызовов/времени: шаг завершается с тем, что есть, и с этой пометкой
                step_usage: dict = {}
                step["status"] = "running"
                g["plan_progress"] = _progress(plan, steps, i)
                g["text"] = _live_text(steps, i)
                g["phase"] = f"шаг {i + 1} из {len(steps)}: {step['role']}"
                pid, mname = CH.split_model(step["model"])
                client = PR.PROVIDERS[pid]["client"]
                fallback = _fallback_row(vault, pid)
                system = (
                    f"Ты — исполнитель шага {i + 1} из {len(steps)} в цепочке ИИ. Твоя роль: {step['role']}. "
                    "Работай только над своим шагом, не повторяй работу предыдущих и верни его результат."
                )
                if step_tools_on:
                    system += (
                        "\n\nЕсли для шага нужны инструменты, вызывай их действиями Mnemai. Не выдумывай "
                        "результаты инструментов: настоящий результат придёт тебе следующим сообщением. "
                        "MCP-инструменты Mnemai вызывай блоком ```mnema mcp_call name=\"имя\"``` с JSON-аргументами "
                        "в теле (например memory_context, pc_run, web_search); tools/list — это MCP-метод, "
                        "а не shell-команда. Для задачи «проверить все инструменты MCP» используй один блок "
                        "```mnema mcp_smoke```: он сам проходит весь каталог, составляет таблицу и убирает следы.\n\n"
                        "Форматы вызовов: web_search — {\"query\": \"...\"}; web_fetch — {\"url\": \"...\"}; "
                        "read_file — {\"path\": \"...\"}; run_command — {\"command\": \"...\"}; "
                        "mcp_call — {\"tool\": \"<имя>\", \"args\": {...}}. Не вызывай инструмент без обязательных "
                        "параметров. Документы .docx/.xlsx/.pdf создаёт ТОЛЬКО make_document; write_file — только "
                        "текстовые .md/.txt/.csv/.json/.html; если файл уже создан в этом шаге — не создавай второй, "
                        "правь первый. Путь файла указывай с папкой памяти (например, 00 Inbox/имя.docx). Если в "
                        "задаче просили несколько листов/вкладок — создай все. Не повторяй одинаковый вызов: "
                        "один и тот же инструмент с теми же параметрами не выполняется дважды.\n\n" + tool_rule
                    )
                else:
                    # критика/финал/план/ответ: инструменты не нужны и только растягивают шаг на минуты
                    system += "\n\nИнструменты на этом шаге недоступны: не вызывай их, верни только текст результата."
                if str(step.get("out") or "") in ("финал", "критика"):
                    # финал/критик не выдумывают: им виден фактический список созданных файлов и предупреждения
                    created = ", ".join(Path(p).name for p in plan_docs) or "—"
                    warns = "; ".join(plan.get("warnings") or []) or "—"
                    system += (
                        f"\n\nФактически созданные файлы этого прогона: {created}. Предупреждения покрытия: {warns}. "
                        "Упоминай только файлы из списка созданных; если что-то не создано — так и напиши, "
                        "не выдумывай. Напиши содержательный итог по задаче: главные выводы, данные и цифры, "
                        "рекомендация. НЕ пересказывай шаги плана, не пиши «Сводка по задаче» или «Пути к файлам», "
                        "не дублируй список файлов — он показывается отдельно."
                    )
                step_memory = _memory(vault, pid)
                user = ""
                if step_memory:
                    user += "Память о владельце (используй, если относится к делу):\n" + step_memory[:8000] + "\n\n"
                if history:
                    user += "Последние сообщения разговора:\n" + "\n".join(history) + "\n\n"
                user += _prompt_for(plan, i, task, made)
                messages = [{"role": "user", "text": user}]
                answer = ""
                step_actions = 0
                corrections = 0
                artifact_fix = False
                tool_nudge = 0  # сколько раз шаг с tools=all попросили вызвать инструменты вместо ответа по памяти
                file_nudge = 0  # сколько раз «Создать файлы» просили досоздать недостающие файлы
                edit_fails = 0  # сколько раз edit_file упал с ошибкой поиска куска
                step_tool_counts: dict = {}  # сколько раз каждый инструмент уже вызван в этом шаге
                last_sig = ""
                same_action = 0
                step_cache: dict = {}  # tool+args → результат: одинаковый вызов второй раз не выполняется
                last_progress = step_started  # вызов инструмента или новый текст сбрасывают таймер бездействия
                for attempt in range(2):
                    if g["stop"]:
                        break
                    for _round in range(12):  # many MCP calls in a row, still bounded
                        if g["stop"]:
                            break
                        if time.monotonic() - step_started > STEP_SECONDS:
                            # жёсткий максимум шага: дальше не вызываем, шаг завершается с тем, что уже есть
                            stop_note = "превышен максимум времени шага (600 с)"
                            break
                        if time.monotonic() - last_progress > STEP_IDLE_SECONDS:
                            # ни вызова инструмента, ни нового текста: модель крутится вхолостую
                            stop_note = "нет прогресса 120 с"
                            break
                        try:
                            call_started = time.monotonic()
                            raw = PR.complete(
                                vault,
                                pid,
                                mname,
                                system,
                                messages,
                                usage=step_usage,
                                meta={"purpose": f"шаг плана {i + 1}", "chat": cid},
                                stop=lambda: g["stop"] or time.monotonic() - call_started > PROVIDER_SECONDS,
                            )
                        except Exception as e:  # noqa: BLE001 — a paid provider may answer 402/500
                            if fallback is None:
                                raise
                            old = f"{pid}:{mname}"
                            pid, mname = CH.split_model(str(fallback["model"]))
                            client = PR.PROVIDERS[pid]["client"]
                            step["fallback"] = f"{old} → {pid}:{mname}: {type(e).__name__}: {str(e)[:160]}"
                            g["phase"] = f"шаг {i + 1}: провайдер не ответил, продолжаю на {mname}"
                            fallback = None
                            continue
                        clean = CH.strip_thinking(raw)
                        call = TL.parse(clean) if step_tools_on else None
                        if call:
                            bad = _bad_call(call)
                            if bad:
                                # a broken call is not executed and is not an error of the step: the model gets a
                                # correction message and up to two attempts to call the tool right
                                corrections += 1
                                said = TL.before(clean, call)
                                if said.strip():
                                    messages.append({"role": "assistant", "text": said.strip()})
                                if corrections > 2:
                                    stop_reason, stop_at = "tool_error", i
                                    step["note"] = f"модель дважды вызвала инструмент с неполными параметрами: {bad}"
                                    break
                                messages.append(
                                    {"role": "user", "text": f"[Ошибка вызова: {bad}. Повтори вызов правильно.]"}
                                )
                                continue
                            sig = json.dumps(
                                [
                                    call.get("tool"),
                                    call.get("name"),
                                    call.get("args"),
                                    call.get("command"),
                                    call.get("body"),
                                    call.get("path"),
                                    call.get("file"),
                                    call.get("filename"),
                                ],
                                ensure_ascii=False,
                                sort_keys=True,
                            )
                            if sig == last_sig:
                                same_action += 1
                            else:
                                last_sig, same_action = sig, 1
                            if same_action >= 3:
                                stop_reason, stop_at = "loop", i
                                label = call.get("name") or call.get("tool")
                                step["note"] = f"модель три раза подряд попросила «{label}» и не двигалась дальше"
                                answer = step["note"]
                                break
                            if sig in step_cache:
                                # одинаковый вызов не выполняется второй раз: модели отдаётся сохранённый результат
                                result = step_cache[sig]
                                messages.append(
                                    {
                                        "role": "user",
                                        "text": "[Результат действия Mnemai]\n"
                                        + str(result)[:3500]
                                        + "\n(уже вызывал этот инструмент с теми же параметрами — вот результат; "
                                        "не повторяй)",
                                    }
                                )
                                last_progress = time.monotonic()
                                continue
                            if step_actions >= STEP_TOOL_CALLS:
                                # не больше 10 вызовов на шаг: дальше шаг завершается с тем, что уже есть
                                stop_note = "достигнут лимит вызовов инструментов"
                                break
                            tname = str(call.get("name") or call.get("tool") or "")
                            tlimit = _TOOL_LIMITS.get(tname)
                            if tlimit is not None and step_tool_counts.get(tname, 0) >= tlimit:
                                # этот инструмент в шаге исчерпан: вызов не выполняется, модель получает пометку
                                messages.append(
                                    {
                                        "role": "user",
                                        "text": f"[Лимит: «{tname}» уже вызван {tlimit} раз — лимит на этот "
                                        "инструмент в шаге исчерпан, перейди к итогу.]",
                                    }
                                )
                                continue
                            actions_total += 1
                            step_actions += 1
                            step["call"] = step_actions
                            if actions_total > 80:  # a model stuck in a tool loop must not take the app down
                                answer = "Слишком много действий подряд — шаг остановлен. Уточни задачу."
                                break
                            said = TL.before(clean, call)
                            result = CH._act(vault, cid, g, call, client, step["model"])
                            if result is None:
                                g["stop"] = True
                                break
                            step_cache[sig] = result
                            step_tool_counts[tname] = step_tool_counts.get(tname, 0) + 1
                            last_progress = time.monotonic()  # вызов инструмента — прогресс, таймер бездействия сброшен
                            called_name = str(call.get("name") or call.get("tool") or "")
                            if called_name not in step.setdefault("tools_called", []):
                                step["tools_called"].append(called_name)
                            if call.get("tool") in ("write_file", "make_document") and call.get("path"):
                                rel = _doc_rel(vault, str(call["path"]).strip())
                                if _is_artifact_doc(vault, rel):
                                    plan_docs.append(rel)
                            if said.strip():
                                messages.append({"role": "assistant", "text": said.strip()})
                            messages.append(
                                {"role": "user", "text": "[Результат действия Mnemai]\n" + str(result)[:3500]}
                            )
                            if (
                                tname == "edit_file"
                                and result
                                and any(
                                    m in str(result)
                                    for m in (
                                        "такого куска",
                                        "такого текста",
                                        "не понятно",
                                        "нечего менять",
                                        "такого файла нет",
                                    )
                                )
                            ):
                                edit_fails += 1
                                if edit_fails >= 2:
                                    messages.append(
                                        {
                                            "role": "user",
                                            "text": "edit_file дважды не удался — перезапиши файл целиком "
                                            "через write_file.",
                                        }
                                    )
                            continue
                        answer = CH.strip_tool_markup(clean).strip()
                        if answer:
                            last_progress = time.monotonic()  # новый текст модели — прогресс, таймер сброшен
                        if (
                            answer
                            and not artifact_fix
                            and step_tools_on
                            and str(step.get("role") or "") == "Создать файлы"
                            and file_nudge < 2
                        ):
                            made_names = {Path(d).name.lower() for d in plan_docs}
                            todo = [
                                m
                                for m in _DOC_FILE_RE.findall(str(step.get("instruction") or ""))
                                if m.lower() not in made_names
                            ]
                            if todo:
                                # созданы не все файлы из задачи: корректирующий турн с полными путями
                                file_nudge += 1
                                messages.append({"role": "assistant", "text": answer})
                                messages.append(
                                    {
                                        "role": "user",
                                        "text": (
                                            "Ты создал не все файлы: "
                                            + ", ".join(todo)
                                            + " — создай их сейчас (make_document, полный путь "
                                            "00 Inbox/<имя файла>)."
                                        ),
                                    }
                                )
                                answer = ""
                                continue
                        if answer and step_actions and _round < 7 and (len(answer) < 180 or _UNFINISHED.search(answer)):
                            # a model often says «продолжаю» after one tool and calls it a finished step
                            messages.append({"role": "assistant", "text": answer})
                            messages.append(
                                {
                                    "role": "user",
                                    "text": "Это ещё не итог шага: выполни оставшиеся пункты задания, вызови нужные "
                                    "инструменты и верни только итоговый отчёт.",
                                }
                            )
                            answer = ""
                            continue
                        if answer and not artifact_fix and _artifact_check(step):
                            missing = _missing_artifacts(vault, answer, skip=planned_paths)
                            if missing:
                                # the step claims a file that does not exist: one corrective turn with the tools
                                # forced on — make_document/write_file must create it before the path is mentioned
                                artifact_fix = True
                                step_tools_on = True
                                messages.append({"role": "assistant", "text": answer})
                                messages.append(
                                    {
                                        "role": "user",
                                        "text": (
                                            f"Файл {missing[0]} не создан. Создай его инструментом make_document или "
                                            "write_file; инструменты сейчас доступны; не пиши путь, пока файл не создан."
                                        ),
                                    }
                                )
                                answer = ""
                                continue
                        if (
                            answer
                            and step_tools_on
                            and step_actions == 0
                            and tool_nudge < 2
                            and _needs_tools(step, task)
                        ):
                            # шагу нужны актуальные данные, а модель ответила по памяти: заставить вызвать инструменты
                            tool_nudge += 1
                            messages.append({"role": "assistant", "text": answer})
                            messages.append({"role": "user", "text": TOOL_NUDGE_TEXT})
                            answer = ""
                            continue
                        break
                    if answer or g["stop"] or stop_reason:
                        break
                    if step_actions:
                        break  # it already used tools: another blind round would only burn time and tokens
                    messages.append(
                        {"role": "user", "text": "Ты не вернул результат шага. Выполни его и верни текст результата."}
                    )
                if rerun:
                    # объединить обе попытки: действия/инструменты/вывод
                    step_actions += rerun["actions"]
                    step["tools_called"] = sorted(set(rerun["tools_called"] + (step.get("tools_called") or [])))
                    if not answer.strip() and rerun["output"]:
                        answer = rerun["output"]
                step["actions"] = step_actions
                if not answer.strip() and step_actions and not g["stop"]:
                    # tools were used but the model never summed up: one last call that is not allowed to act
                    g["phase"] = f"шаг {i + 1}: прошу итог без инструментов"
                    try:
                        raw = PR.complete(
                            vault,
                            pid,
                            mname,
                            system + "\n\n" + TOOLS_FORBIDDEN,
                            messages + [{"role": "user", "text": SUMMARY_ASK}],
                            usage=step_usage,
                            meta={"purpose": f"итог шага плана {i + 1}", "chat": cid},
                        )
                        answer = CH.strip_tool_markup(CH.strip_thinking(raw)).strip()
                    except Exception:  # noqa: BLE001 — the summary is a courtesy, never a reason to lose the plan
                        answer = ""
                step_seconds = round(time.time() - step_started, 1)
                step_tokens = sum(int(val) for val in step_usage.values() if isinstance(val, (int, float)))
                tokens += step_tokens
                artifact_missing = (
                    _missing_artifacts(vault, answer, skip=planned_paths)
                    if answer.strip() and _artifact_check(step)
                    else []
                )
                if artifact_missing:
                    for p in artifact_missing:
                        plan.setdefault("warnings", []).append(f"в тексте шага упомянут файл, которого пока нет: {p}")
                tool_nudged = step_tools_on and step_actions == 0 and tool_nudge > 0 and _needs_tools(step, task)
                if tool_nudged:
                    plan.setdefault("warnings", []).append(
                        f"Интернет не использовался: шаг «{step.get('role') or ''}» не вызвал инструменты — "
                        "цифры не проверены"
                    )
                step["actual"] = {
                    "tokens": step_tokens,
                    "seconds": step_seconds,
                    # вход/выход отдельно: нужны для честной цены шага (у провайдеров разные цены in/out)
                    "in": int(step_usage.get("in") or 0),
                    "out": int(step_usage.get("out") or 0),
                }
                step["output"] = answer
                if g["stop"]:
                    stop_reason, stop_at = "owner", i
                    step["status"] = "stopped"
                    step["note"] = "остановлено владельцем на этом шаге"
                elif stop_reason == "loop":
                    stop_reason, stop_at = "loop", i
                    step["status"] = "stopped"
                elif stop_reason == "tool_error":
                    stop_reason, stop_at = "tool_error", i
                    step["status"] = "stopped"
                elif not answer.strip():
                    stop_reason, stop_at = "empty_step", i
                    step["status"] = "empty"
                    step["note"] = stop_note or (
                        f"модель сделала {_actions_count(step_actions)}, но не сформулировала итог"
                        if step_actions
                        else "модель не вернула текст, хотя инструменты не вызывались"
                    )
                else:
                    step["status"] = "ok"
                    step["note"] = stop_note or (
                        f"в тексте шага упомянут файл, которого пока нет: {', '.join(artifact_missing)}"
                        if artifact_missing
                        else (
                            "инструменты не вызывались"
                            if tool_nudged
                            else (
                                f"шаг повторён на модели {step.get('model_name') or step.get('model')}"
                                if step.get("retried")
                                else ""
                            )
                        )
                    )
                made.append(answer)
                g["plan_progress"] = _progress(plan, steps)
                g["text"] = _live_text(steps)
                try:
                    CH._update_msg(vault, cid, mid, {"plan": plan})  # switching back mid-run shows the statuses
                except Exception:  # noqa: BLE001 — a progress write must never break the plan
                    pass
                if (
                    not g["stop"]
                    and stop_reason in ("loop", "empty_step", "tool_error")
                    and retries > 0
                    and not step.get("retried")
                ):
                    replacement = _retry_row(vault, step, {s["model"] for j, s in enumerate(steps) if j != i})
                    if replacement is not None:
                        old = f"{step.get('model') or ''} ({step.get('model_name') or ''})".strip()
                        step["retried"] = {"from": old, "reason": stop_reason}
                        for key in ("status", "note", "actual", "output", "est", "error"):
                            step.pop(key, None)
                        step["actions"] = 0
                        step["model"], step["model_name"], step["provider"] = (
                            replacement["model"],
                            replacement["name"],
                            replacement["provider"],
                        )
                        made.pop()  # the failed attempt's text is not the step's result
                        stop_reason, stop_at = "", -1
                        retries -= 1
                        continue  # the same step once more, on another model
                if not g["stop"] and not stop_reason and step["status"] == "ok":
                    step_docs = plan_docs[int(step.get("_docs_before") or 0) :]
                    shortfall = _step_shortfall(vault, plan, step, step_docs, task, plan_docs)
                    if shortfall:
                        if step.get("shortfall_retried") or shortfall_retries >= 2:
                            stop_reason, stop_at = "step_failed", i
                            step["status"] = "stopped"
                            step["shortfall_reason"] = "; ".join(shortfall)
                            step["note"] = (
                                "не выполнено даже после повтора: "
                                if step.get("shortfall_retried")
                                else "не выполнено: "
                            ) + step["shortfall_reason"]
                            break
                        rep = _shortfall_model(vault, step, steps)
                        if rep is None:
                            stop_reason, stop_at = "step_failed", i
                            step["status"] = "stopped"
                            step["shortfall_reason"] = "; ".join(shortfall)
                            step["note"] = (
                                "не выполнено: " + step["shortfall_reason"] + " (нет другой модели с инструментами)"
                            )
                            break
                        # повтор того же шага на другой модели — сразу, без пост-фактум доборов
                        step["shortfall_retried"] = True
                        step["retry_model"] = rep["model"]
                        step["shortfall_reason"] = "; ".join(shortfall)
                        step["retry_base"] = {
                            "actions": step_actions,
                            "tools_called": list(step.get("tools_called") or []),
                            "output": str(step.get("output") or ""),
                        }
                        step["model"], step["model_name"], step["provider"] = (
                            rep["model"],
                            rep["name"],
                            rep["provider"],
                        )
                        # warning «инструменты не вызывались» относился к неудачной попытке — повтор его снимает
                        plan["warnings"] = [w for w in (plan.get("warnings") or []) if "не вызвал инструменты" not in w]
                        step["tools"] = "all"  # повтор — про выполнение обязательств, инструменты включаем
                        step["status"] = "pending"
                        for key in ("note", "actual", "output"):
                            step.pop(key, None)
                        made.pop()  # текст неудачной попытки — не результат шага
                        shortfall_retries += 1
                        continue
                if stop_reason:
                    break
                i += 1
            g["phase"] = "собираю итог"  # the last step is done; the result card is being written
            if stop_at >= 0:
                for later in steps[stop_at + 1 :]:
                    later["status"] = "stopped"
                    later["note"] = f"не выполнялся: схема прервана на шаге {stop_at + 1}"
            plan["status"] = "stopped" if stop_reason else "done"
            if stop_reason:
                plan["stop_reason"] = stop_reason
            plan["tools_used"] = sorted({t for s in steps for t in (s.get("tools_called") or [])})
            nudged_warned = any("не вызвал инструменты" in w for w in (plan.get("warnings") or []))
            if (
                plan["status"] == "done"
                and _RESEARCH_RE.search(task)
                and not {
                    "web_search",
                    "web_fetch",
                }
                & set(plan["tools_used"])
                and not nudged_warned  # точное предупреждение с именем шага уже добавлено
            ):
                plan.setdefault("warnings", []).append(INTERNET_WARNING)
            dupes = _doc_dupes(plan_docs)
            if dupes:
                plan.setdefault("warnings", []).append("созданы дубли: " + ", ".join(dupes))
            docs: list[str] = []
            for p in plan_docs:
                try:
                    path = Path(p).expanduser()
                    if not path.is_absolute():
                        path = vault.root / path
                    path = path.resolve()
                    if path.is_file() and path.is_relative_to(vault.root.resolve()) and p not in docs:
                        docs.append(p)
                except OSError:
                    continue
            plan["docs"] = _norm_docs(vault, docs)  # относительные пути без дублей — карточка показывает их
            plan["final_docs"] = _final_docs(steps, plan["docs"])  # какие файлы — итоговый результат
            if plan["status"] != "done":
                # остановленная схема честно перечисляет, что осталось невыполненным; done — значит, всё сделано
                for w in _coverage_warnings(plan, task, vault=vault):
                    plan.setdefault("warnings", []).append(w)
            if plan["status"] == "done":
                _remember_docs(vault, plan, plan["docs"], task)  # созданные файлы — в память владельца, уже относительными путями
            plan["actual"] = {"seconds": round(time.time() - started, 1), "tokens": tokens}
            g["plan_progress"] = _progress(plan, steps)
            _append_plan_result(vault, plan)
            CH._update_msg(vault, cid, mid, {"plan": plan})
            outputs = [str(s.get("output") or "") for s in steps]
            # итог плана — ответ финального шага; корректирующие шаги («Добор…») его не перезаписывают
            final = ""
            for st in reversed(steps):
                if str(st.get("out") or "") == "финал" or re.match(r"^(финал|итог)$", str(st.get("role") or ""), re.I):
                    candidate = str(st.get("output") or "").strip()
                    if candidate:
                        final = candidate
                        break
            if not final:
                for st in reversed(steps):
                    if re.match(r"^проверка$", str(st.get("role") or ""), re.I):
                        candidate = str(st.get("output") or "").strip()
                        if candidate:
                            final = candidate
                            break
            if not final:
                for st in reversed(steps):
                    role = str(st.get("role") or "")
                    if role.startswith("Добор") or role in _SERVICE_ROLES:
                        continue
                    candidate = str(st.get("output") or "").strip()
                    if candidate:
                        final = candidate
                        break
            if not final:
                final = next((o for o in reversed(outputs) if o), "")
            if stop_reason:
                cause = _stop_text(plan, steps, stop_at, stop_reason)
                final = cause + (("\n\n" + final) if final.strip() else "")
            final = _clean_final_text(final)  # без пересказа плана и перечисления путей
            if not final.strip():
                final = "План завершён, но ни один шаг не вернул текст. Открой документ схемы, чтобы увидеть детали."
            CH._add_msg(
                vault,
                cid,
                {
                    "role": "assistant",
                    "kind": "plan_result",
                    "text": final.strip(),
                    "ts": CH._now(),
                    "model": "plan",
                    "plan": {
                        "title": plan.get("title"),
                        "task": task,
                        "steps": len(steps),
                        "doc": plan.get("doc"),
                        "status": plan.get("status"),
                        "stop_reason": plan.get("stop_reason"),
                        "warnings": plan.get("warnings"),
                        "docs": plan.get("docs"),
                    },
                },
            )
        except Exception as e:  # noqa: BLE001 — the chat always ends honestly
            g["error"] = f"План остановлен: {type(e).__name__}: {str(e)[:200]}"
            plan["status"] = "failed"
            try:
                _append_plan_result(vault, plan)
                CH._update_msg(vault, cid, mid, {"plan": plan})
            except Exception:
                pass
        finally:
            g["phase"] = ""
            g["done"] = True
            try:
                CH._drain_queue(vault, cid)  # a correction typed during the chain becomes the next turn
            except Exception:  # noqa: BLE001 — the queue is a bonus, never a reason to lose the chat
                pass

    threading.Thread(target=work, daemon=True, name="mnema-plan").start()
    return {"chat": cid, "plan": plan}
