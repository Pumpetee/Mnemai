"""«Авторемонт»: собрать снимок экрана, логи и системную сводку в 00 Inbox/Ремонт и запустить мастера-ИИ
(сильную coding-модель из подключённых) чинить Mnemai. Мастер работает в отдельном чате; каждое его действие
спрашивается у владельца, даже если глобально включён полный доступ MCP."""

import platform
import re
import shutil
import sys
import time
from pathlib import Path

from .chat import engine as CH
from .chat import model_catalog as MC
from .chat import model_rank as MR
from .journal import events as journal_events
from .vault import Vault

MNEMA_PKG = str(Path(__file__).resolve().parent)  # абсолютный путь к пакету mnema — мастеру для правки кода

DIAGNOSE_SYSTEM = (
    "Ты — мастер ремонта Mnemai. Этап: диагностика. Тебе дали снимок экрана и логи в папке {folder}. Объясни "
    "ОБЫЧНЫМ языком, БЕЗ кода и технических терминов: что произошло, почему так вышло и что ты предлагаешь "
    "сделать. Закончи коротким планом из 2–4 пунктов. Ничего не исправляй, команд не запускай, файлы не меняй. "
    "Не трогай память владельца, заметки, ключи и секреты. Репозиторий (пакет mnema): {repo}."
)

FIX_SYSTEM = (
    "Владелец нажал «Исправить». Теперь выполни ремонт по своему плану: минимальные правки в коде Mnemai, "
    "прогони проверки, отчитайся обычным языком (что изменено, что проверено). Не трогай память владельца, "
    "заметки, ключи и секреты. Действия на компьютере выполняй только с явного разрешения владельца."
)

REPAIR_OFFER_TEXT = "Мастер разобрался и объяснил, что случилось. Исправить?"


class RepairState(Exception):
    """Ремонт не в том состоянии для этого шага (диагностика не готова / уже отклонён) — 409."""


_SECRET_RE = re.compile(r"(?:sk|api|key|token|bearer)[-_][A-Za-z0-9]{6,}|Bearer\s+\S+", re.I)
_ERROR_RE = re.compile(r"Не получилось|Не сделано|ошибка|отказано|failed|refused|error|traceback", re.I)


def masters(vault: Vault) -> list[dict]:
    """Мастера ремонта: подключённые модели с coding+tools из базы, сортировка — coding IQ, затем интеллект.
    Если таких нет — сильнейшие top/strong с tools; если и их нет — понятная ошибка."""
    rows = MC.offers(vault)

    def row(r: dict) -> dict:
        aa = r.get("aa") or {}
        return {
            "model": r["model"],
            "provider": r.get("provider") or r["pid"],
            "name": r.get("name") or r["model"],
            "class": r.get("klass") or "",
            # OpenRouter's AA block has no coding index; engineering is the closest public coding proxy
            "engineering": float(aa.get("engineering") or 0),
            "intelligence": float(aa.get("intelligence") or 0),
            "price_in": float(r.get("price_in") or 0),
            "price_out": float(r.get("price_out") or 0),
        }

    def sees_images(r: dict) -> bool:
        strengths = set(r.get("strengths") or [])
        card = MR.card(r["model"])
        return "vision" in strengths or "image" in (card.get("input_modalities") or [])

    def sort_key(m: dict) -> tuple:
        # the best coding-adjacent measurement first; unknown engineering falls back to the general intelligence
        return (-(m["engineering"] or m["intelligence"]), -m["intelligence"])

    if not rows:
        raise ValueError(
            "Нет подключённых ИИ. Подключи любой в «Настройки → ИИ и модели»: мастеру нужен ИИ, который и "
            "программирует, и смотрит скриншот — подойдут Gemini, Claude, GPT, DeepSeek или модели OpenRouter."
        )
    # 1) всё как надо: пишет код, вызывает инструменты и видит картинки
    best = [row(r) for r in rows if {"coding", "tools"} <= set(r.get("strengths") or []) and sees_images(r)]
    if best:
        best.sort(key=sort_key)
        return {"masters": best, "note": "", "tier": "vision"}
    # 2) зрячие, но без метки coding: картинку увидят, код напишут по общей силе модели
    seeing = [row(r) for r in rows if "tools" in set(r.get("strengths") or []) and sees_images(r)]
    if seeing:
        seeing.sort(key=sort_key)
        return {
            "masters": seeing,
            "tier": "vision-no-code-tag",
            "note": "Моделей с подтверждённым coding нет: показываю зрячие модели — скриншот мастер увидит, "
            "а код напишет по своей общей силе.",
        }
    # 3) зрячих нет вовсе: мастер по логам, скриншот к нему не пойдёт
    coding = [row(r) for r in rows if "tools" in set(r.get("strengths") or [])]
    if coding:
        coding.sort(key=sort_key)
        return {
            "masters": coding,
            "tier": "no-vision",
            "note": "Зрячих моделей не подключено: мастер разберётся по логам, скриншот к нему не приложится. "
            "Подключи модель с картинками (Gemini, Claude, GPT, OpenRouter), чтобы мастер видел экран.",
        }
    raise ValueError("Нет ИИ с поддержкой инструментов. Подключи любой современный ИИ в «Настройки → ИИ и модели».")


def _app_log_tail() -> str:
    """Хвост app.log (~400 строк) — следы падений рендерера и Python-ошибок."""
    from .cli import HOME

    path = HOME / "app.log"
    if not path.exists():
        return ""
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-400:]) + "\n"


def _journal_today(vault: Vault) -> str:
    today = time.strftime("%Y-%m-%d")
    lines = []
    for ev in journal_events(vault, limit=500):
        ts = str(ev.get("ts") or "")
        if not ts.startswith(today):
            continue
        line = f"- {ts} · {ev.get('action') or ''} · {ev.get('summary') or ''} · {', '.join(ev.get('paths') or [])}"
        lines.append(line.strip())
    return "\n".join(lines)


def _system_probe(vault: Vault) -> str:
    """ОС, Python, диск, память и процессы Mnemai — лучшая попытка, без обязательных зависимостей."""
    lines = [
        f"ОС: {platform.platform()}",
        f"Python: {sys.version.split()[0]}",
        f"Каталог памяти: {vault.root}",
        f"Пакет mnema: {MNEMA_PKG}",
    ]
    try:
        du = shutil.disk_usage(vault.root)
        lines.append(f"Диск: свободно {du.free / 2**30:.1f} ГБ из {du.total / 2**30:.1f} ГБ")
    except OSError:
        pass
    try:
        import psutil  # не обязательная зависимость

        vm = psutil.virtual_memory()
        lines.append(f"Память: свободно {vm.available / 2**30:.1f} ГБ из {vm.total / 2**30:.1f} ГБ")
        procs = []
        for p in psutil.process_iter(["pid", "name", "cmdline"]):
            cmd = " ".join((p.info.get("cmdline") or []) or [])
            if "mnema" in cmd.lower() or "mnema" in str(p.info.get("name") or "").lower():
                procs.append(f"  {p.info.get('pid')} · {p.info.get('name')} · {cmd[:140]}")
        lines.append("Процессы Mnemai:" + ("\n" + "\n".join(procs) if procs else " не найдены"))
    except Exception:  # noqa: BLE001 — сводка не должна ломать запуск ремонта
        try:
            mem = Path("/proc/meminfo").read_text(encoding="utf-8").splitlines()
            lines += ["Память: " + mem[0].strip() + " · " + mem[1].strip()] if len(mem) > 1 else []
        except OSError:
            pass
    return "\n".join(lines)


def _errors_report(vault: Vault) -> str:
    """Ошибки и отказы из последних чатов, без ключей и токенов."""
    lines: list[str] = []
    for c in CH.list_chats(vault, limit=5):
        try:
            chat = CH.load_chat(vault, c["id"])
        except Exception:  # noqa: BLE001 — повреждённый чат не должен ломать сбор
            continue
        for m in chat.get("messages") or []:
            if m.get("kind") == "plan_result" and (m.get("plan") or {}).get("stop_reason"):
                lines.append(f"[{chat['id']}] схема остановлена: {(m.get('plan') or {}).get('stop_reason')}")
            text = str(m.get("text") or "")
            if (m.get("failed") or m.get("refused")) or _ERROR_RE.search(text):
                clean = _SECRET_RE.sub("<секрет>", " ".join(text.split())[:400])
                lines.append(f"[{chat['id']}] {clean}")
    return "\n".join(lines)


def _report_text(folder: Path, notes: list[str]) -> str:
    lines = [
        "# Ремонт Mnemai",
        "",
        f"**Запущен:** {time.strftime('%d.%m.%Y %H:%M')}",
        f"**Папка артефактов:** {folder}",
        "",
        "## Что случилось",
        "",
        "Владелец запустил авторемонт из приложения: что-то в Mnemai работает не так.",
        "",
        "## Артефакты",
        "",
        "- app.log.txt — хвост лога приложения (падения рендерера, ошибки Python)",
        "- journal.md — журнал действий за сегодня",
        "- system.txt — ОС, Python, диск, память, процессы Mnemai",
        "- errors.md — последние ошибки и отказы из чатов",
        "- screen.png — снимок экрана в момент запуска"
        + (" (снимок НЕ получен)" if any("снимок" in n for n in notes) else ""),
    ]
    if notes:
        lines += ["", "## Примечания сборщика", ""] + [f"- {n}" for n in notes]
    lines += [
        "",
        "## Инструкция мастеру",
        "",
        DIAGNOSE_SYSTEM.format(folder=folder, repo=MNEMA_PKG),
        "",
    ]
    return "\n".join(lines)


def start(vault: Vault, model: str, collect: dict | None = None, ask_each: bool = True) -> dict:
    """Собрать артефакты в 00 Inbox/Ремонт/<дата_время>/ и запустить мастера в новом чате (асинхронно)."""
    model = (model or "").strip()
    if not model:
        raise ValueError("выбери мастера")
    if model not in {r["model"] for r in MC.offers(vault)}:
        raise ValueError("эта модель не подключена")
    collect = collect or {}
    stamp = time.strftime("%Y-%m-%d_%H-%M")
    folder = vault.root / "00 Inbox" / "Ремонт" / stamp
    folder.mkdir(parents=True, exist_ok=True)
    files: list[str] = []
    notes: list[str] = []
    if collect.get("logs", True):
        tail = _app_log_tail()
        if tail:
            (folder / "app.log.txt").write_text(tail, encoding="utf-8")
            files.append(str(folder / "app.log.txt"))
    if collect.get("journal", True):
        text = _journal_today(vault)
        if text:
            (folder / "journal.md").write_text(text + "\n", encoding="utf-8")
            files.append(str(folder / "journal.md"))
    if collect.get("processes", True):
        (folder / "system.txt").write_text(_system_probe(vault) + "\n", encoding="utf-8")
        files.append(str(folder / "system.txt"))
    if collect.get("errors", True):
        text = _errors_report(vault)
        (folder / "errors.md").write_text((text or "(в последних чатах ошибок не нашлось)") + "\n", encoding="utf-8")
        files.append(str(folder / "errors.md"))
    # скриншот имеет смысл только если мастер видит картинки: иначе он его не прочитает
    master_rows = [r for r in MC.offers(vault) if r["model"] == model]
    master_sees = bool(master_rows) and (
        "vision" in set(master_rows[0].get("strengths") or [])
        or "image" in (MR.card(master_rows[0]["model"]).get("input_modalities") or [])
    )
    screen = ""
    if collect.get("screenshot", True) and not master_sees:
        notes.append(
            "скриншот не приложен: выбранный мастер не распознаёт картинки — разбор идёт по логам "
            "(подключи зрячую модель, чтобы мастер видел экран)"
        )
    elif collect.get("screenshot", True):
        try:
            from .mcp_server import Server

            out = Server(vault, "owner").call("pc_screenshot", {"path": str(folder / "screen.png")})
            if (folder / "screen.png").is_file():
                screen = str(folder / "screen.png")
                files.append(screen)
            else:
                notes.append(f"снимок экрана не получен: {str(out)[:120]}")
        except Exception as e:  # noqa: BLE001 — снимок не должен ломать запуск ремонта
            notes.append(f"снимок экрана не получен: {type(e).__name__}: {str(e)[:120]}")
    (folder / "report.md").write_text(_report_text(folder, notes), encoding="utf-8")
    files.append(str(folder / "report.md"))
    chat = {
        "id": CH.secrets.token_hex(6),
        "title": "Ремонт Mnemai",
        "created": CH._now(),
        "session": CH.current_session(vault)["id"],
        "messages": [],
        "model": model,
        "ask_each": bool(ask_each),  # каждое действие мастера — с явного «да» владельца
        "repair": True,
        "repair_phase": "diagnose",  # сначала только объяснение, чинить — по кнопке владельца
    }
    CH.save_chat(vault, chat)
    attach = [p for p in (screen, str(folder / "app.log.txt")) if p and Path(p).is_file()]
    text = (
        f"Запусти диагностику и почини Mnemai. Артефакты лежат в папке {folder}: прочитай report.md, "
        "app.log.txt, errors.md, system.txt и снимок screen.png, найди причину и исправь."
    )
    CH.send(
        vault,
        text,
        cid=chat["id"],
        model=model,
        files=attach,
        learn=False,
        system_extra=DIAGNOSE_SYSTEM.format(folder=folder, repo=MNEMA_PKG),
    )
    return {"chat": chat["id"], "folder": str(folder), "files": files}


def fix(vault: Vault, chat_id: str) -> dict:
    """Владелец нажал «Исправить» на карточке repair_offer: запустить этап починки в том же чате."""
    chat_id = (chat_id or "").strip()
    chat = CH.load_chat(vault, chat_id)
    if chat.get("repair_phase") != "ready":
        raise RepairState("ремонт можно начать только после готовности мастера (карточка «Исправить»)")

    def to_fix(c: dict) -> None:
        c["repair_phase"] = "fix"
        for m in c["messages"]:
            if m.get("kind") == "repair_offer":
                m["fixed"] = True

    CH.modify_chat(vault, chat_id, to_fix)
    model = chat.get("model") or CH.default_model(vault)
    r = CH.send(vault, "Исправить", cid=chat_id, model=model, learn=False, system_extra=FIX_SYSTEM)
    return {"chat": chat_id, "phase": "fix", **r}


def decline(vault: Vault, chat_id: str) -> dict:
    """«Отмена» на карточке repair_offer: ремонт откладывается, генерация не запускается."""
    chat_id = (chat_id or "").strip()
    chat = CH.load_chat(vault, chat_id)
    if chat.get("repair_phase") != "ready":
        raise RepairState("ремонт уже не ждёт решения")

    def mark(c: dict) -> None:
        c["repair_phase"] = "declined"
        for m in c["messages"]:
            if m.get("kind") == "repair_offer":
                m["declined"] = True
        c["messages"].append(
            {
                "role": "assistant",
                "ts": CH._now(),
                "text": "Ремонт отложен. Напиши мастеру в этом чате, когда захочешь продолжить.",
            }
        )

    CH.modify_chat(vault, chat_id, mark)
    return {"chat": chat_id, "phase": "declined"}
