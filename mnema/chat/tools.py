"""Actions in the chat: the model reads and writes files and memory — with the owner's word on every action.

Any model (Claude by subscription, a key, the built-in one) asks for an action with one block in its answer:

    ```mnema write_file path="C:\\Users\\me\\Documents\\plan.md"
    # План
    - первый шаг
    ```

Mnemai stops the answer there, shows the owner what is asked («Создать файл …» — Да / Нет / Да для этого разговора),
does it, gives the model the result and lets it go on. Files are read and written only in the memory folder and in the
work folders the owner added (Настройки → Программа → «Действия на компьютере»). The owner may also allow the terminal
(«pc_access», on by default): then the model can run one shell command at a time with a timeout and get its output.

Every write is in the journal and is undone from «История»: inside the memory folder like any memory write, outside
it with a snapshot of the file as it was. A document that would overwrite an existing one gets a new name instead.
A note of the memory folder is read under the rules of the AI that asks: hidden topics stay hidden.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import shutil
import signal
import threading
import subprocess
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from ..vault import Vault
from .. import osapi as OS

TOOLS = (
    "read_file",
    "list_files",
    "find_files",
    "write_file",
    "edit_file",
    "make_document",
    "edit_pdf",
    "remember",
    "run_command",
    "open_app",
    "open_link",
    "mcp_call",
    "mcp_smoke",
    "mcp_smoke_readonly",
    "mcp_smoke_all",
)
WRITES = {
    "write_file",
    "edit_file",
    "make_document",
    "edit_pdf",
    "remember",
    "run_command",
    "open_app",
    "open_link",
    "mcp_call",
    "mcp_smoke",
    "mcp_smoke_readonly",
    "mcp_smoke_all",
}
# even when «не спрашивать» is on, these must get one explicit owner confirmation: they can touch the whole machine
FORCE_ASK = {"mcp_smoke", "mcp_smoke_readonly", "mcp_smoke_all"}
# an MCP tool call asks one «да» each time, but «Да для этого разговора» allows it for the conversation
ASK_EACH_CALL = {"mcp_call"}
TEXT_EXT = {".md", ".txt", ".csv", ".json", ".html", ".htm", ".xml", ".yml", ".yaml", ".log", ".ini", ".tsv"}
DOC_EXT = {".pdf", ".docx", ".xlsx", ".html", ".md", ".txt", ".csv"}
MAX_READ = 60_000
MAX_STEPS = 12
MAX_OUTPUT = 24_000
MAX_COMMAND_SECONDS = 900
DEFAULT_COMMAND_SECONDS = 120
BLOCK_RE = re.compile(r"```mnema\s+(\w+)([^\n]*)\n?(.*?)(?:```|\Z)", re.S)
ARG_RE = re.compile(r'(\w+)\s*=\s*"([^"]*)"')

RULE = """=== Действия на компьютере ===
У тебя ЕСТЬ доступ к компьютеру владельца: файлы и документы, а также терминал, если владелец не выключил его.
Чтобы сделать действие, напиши в ответе ОДИН блок и остановись — Mnemai спросит владельца (если он включил вопросы),
сделает и пришлёт результат, после чего ты продолжишь. Это настоящий доступ, а не описание: не говори «я не могу
запускать программы» — запусти и покажи результат. Если владелец просит сделать что-то на компьютере — сделай.

```mnema read_file path="полный путь"
```
(читает и PDF, Word, Excel, PowerPoint; сканы и картинки распознаются на компьютере)
```mnema list_files path="полный путь к папке"
```
```mnema find_files query="слова для поиска"
```
```mnema write_file path="полный путь к файлу .md, .txt, .csv, .json или .html"
весь текст файла
```
```mnema edit_file path="полный путь к текстовому файлу, .docx или .xlsx"
<<<
точный кусок, который заменить
===
чем заменить
>>>
```
(в Word заменяется текст с сохранением оформления; блоков <<< … >>> может быть несколько. В Excel можно и так —
по строке на ячейку: Лист1!B3 = 1500 или B3 = текст, формула начинается с =)
```mnema edit_pdf do="merge" files="путь1.pdf; путь2.pdf" path="полный путь к новому .pdf"
```
```mnema edit_pdf do="pages" from="исходный.pdf" pages="1-3, 7" path="новый .pdf"
```
(do="pages" — оставить эти страницы в этом порядке: так вырезают, удаляют и переставляют страницы;
do="rotate" — повернуть pages на angle="90", "180" или "270"; do="split" — разрезать: pages="1-3; 4-9", без pages —
по странице, path — папка. Исходные файлы не меняются, новый файл не затирает существующий)
```mnema make_document path="полный путь к .pdf, .docx или .xlsx"
содержимое в Markdown: заголовки #, списки -, таблицы |…|
```
(если нужно несколько листов/вкладок в .xlsx — создай все)
```mnema remember where="card:Тема"
одна строка, которую записать в память
```
{terminal}
Где можно работать с файлами через read_file/write_file (только тут):
{folders}
Правила: одно действие за раз; путь — полностью, как в списке выше; не выводи в ответ пароли, ключи и токены; не делай
разрушительных действий без прямой просьбы (rm -rf, форматирование диска); не делай действий, о которых владелец не
просил; если владелец отказал — не повторяй то же самое. Когда всё сделано, ответь обычным текстом без блоков."""

TERMINAL_RULE = """```mnema run_command command="одна команда терминала" cwd="полный путь к папке" timeout="120"
```
(выполняет команду в терминале этого компьютера и возвращает вывод и код возврата; cwd — где выполнять, по умолчанию
домашняя папка; timeout — секунды, по умолчанию 120, максимум 900. Вывод виден в чате по ходу выполнения.
Ставя пакеты, сначала проверь пакетный менеджер (`command -v dnf apt-get pacman zypper apk`) — не угадывай apt/dpkg.
Удаляя программу, сначала проверь, установлена ли она (`rpm -q`, `command -v`, `flatpak list`); если нет — скажи,
что удалять нечего, и ничего не удаляй. Не отвечай вместо действия блоком кода с командой.
Так можно смотреть процессы, железо, сеть, git,
запускать программы, ставить пакеты, работать с файлами вне рабочих папок — всё, что делает терминал.
Если команда сложная, пиши её в теле блока: ```mnema run_command cwd="…"``` и следующей строкой саму команду.
Терминал работает по всему компьютеру, а не только в папках памяти и рабочих папках. sudo разрешён: пароль
администратора Mnemai сама спросит прямо в чате — не открывай для этого терминал и не пиши пароль в команде.
Видимое окно терминала нужно только интерактивным программам, которым нужен экран; для sudo, установки пакетов и
скриптов terminal не указывай — Mnemai выполнит команду без окна и покажет вывод в чате. Ставить пакеты можно,
когда владелец об этом просит.

```mnema open_app name="chrome"
```
(открывает программу или ссылку на этом компьютере: "chrome", "firefox", "telegram", "code", или https://… — Mnemai
сама найдёт установленную программу. Для «открой хром» используй это, а не догадки про имя команды в терминале.)
```mnema open_link url="https://…"
```
(открывает ссылку в системном браузере владельца.)"""

SMALL_RULE = """Файлы: чтобы прочитать файл, напиши блок ```mnema read_file path="путь"``` и остановись.
Чтобы создать файл: ```mnema write_file path="путь"``` с текстом внутри блока. Папки: {folders}
{terminal}"""


# ---------------------------------------------------------------- settings


def pc_enabled(vault: Vault) -> bool:
    """The owner allows commands on this computer (on by default)."""
    from ..agent import profile as P

    return bool(P.load(vault).get("tools", True)) and bool(P.load(vault).get("pc_access", True))


def enabled(vault: Vault) -> bool:
    """Actions are on and there is a place to act in (with memory off, only the work folders the owner added —
    and the terminal, if it is allowed, works everywhere)."""
    from ..agent import profile as P

    return bool(P.load(vault).get("tools", True)) and (bool(roots(vault)) or bool(P.load(vault).get("pc_access", True)))


def roots(vault: Vault) -> list[tuple[str, Path]]:
    """The memory folder first, then the work folders the owner added."""
    from ..agent import profile as P

    prof = P.load(vault)
    out = [("память", vault.root.resolve())] if prof.get("memory_on", True) else []
    for f in prof.get("tool_folders") or []:
        p = Path(str(f)).expanduser()
        if p.is_dir():
            out.append(("рабочая папка", p.resolve()))
    return out


def _system_note() -> str:
    """Tell every model which package manager this computer really has, so it doesn't try apt-get on Fedora."""
    if os.name == "nt":
        return "Система: Windows. Программы ставятся через winget."
    if sys.platform == "darwin":
        return "Система: macOS. Программы ставятся через brew."
    pretty = ""
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("PRETTY_NAME="):
                pretty = line.split("=", 1)[1].strip().strip('"')
                break
    except OSError:
        pass
    manager = next((m for m in ("dnf", "apt-get", "zypper", "pacman", "apk") if shutil.which(m)), "")
    return f"Система: {pretty or 'Linux'}. Пакетный менеджер: {manager or 'неизвестен'}; ставь пакеты через него."


MCP_RULE = """

=== MCP-инструменты Mnemai ===
У Mnemai есть собственный MCP-сервер: память (memory_*), файлы ПК (pc_*), команды и фоновые задачи,
интернет (web_*), задачи и дела (task_*, todo_*), служебные (clients_list, journal_tail, pc_notify,
pc_screenshot, pc_clipboard_*, subagent_run). Если шаг просит проверить или вызвать MCP-инструмент,
вызывай его действием mcp_call, а не через терминал:

```mnema mcp_call name="memory_context"
{}
```

Имя инструмента можно писать сразу маркером (аргументы — JSON в теле):
```mnema memory_context
{}
```

tools/list — это MCP-метод, а не shell-команда. Управление рабочим столом (pc_click, pc_type, pc_key,
pc_scroll, pc_open_app, open_app) без отдельного разрешения владельца не вызывается.

Если задача просит проверить ВСЕ инструменты MCP-сервера (или весь tools/list), не вызывай их по одному
вручную: вызови ```mnema mcp_smoke``` — Mnemai сама пройдёт каждый инструмент, соберёт таблицу
«инструмент | вызван | результат | замечание», уберёт тестовую папку, память и вернёт буфер обмена.
Если владелец требует режим «хранилище только читаем», вызови ```mnema mcp_smoke_readonly```:
он ничего не пишет в память, списки и задачи, файлы проверяет только в /tmp, а управление
рабочим столом пропускает. Если владелец разрешил проверять и запись, вызови
```mnema mcp_smoke_all```: тестовые записи памяти, дел и задач создаются с пометкой и удаляются,
файлы остаются в /tmp, рабочий стол не трогается.
"""


def rule(vault: Vault, small: bool = False) -> str:
    folders = "\n".join(f"- {name}: {path}" for name, path in roots(vault))
    if pc_enabled(vault):
        terminal = (
            "Терминал: ```mnema run_command command=\"команда\"``` — выполнит её на этом компьютере и вернёт вывод. "
            "Это настоящий доступ."
            if small
            else TERMINAL_RULE
        )
    else:
        terminal = ""
    if terminal:
        terminal += "\n" + _system_note()
    return (SMALL_RULE if small else RULE).format(folders=folders, terminal=terminal) + MCP_RULE


# ---------------------------------------------------------------- the block in the answer


ALIASES = {
    "read": "read_file",
    "list": "list_files",
    "find": "find_files",
    "write": "write_file",
    "edit": "edit_file",
    "document": "make_document",
    "pdf": "edit_pdf",
    "run": "run_command",
    "cmd": "run_command",
    "bash": "run_command",
    "open": "open_app",
    "launch": "open_app",
    "remember": "remember",
}
POSITIONAL = {
    "read_file": "path",
    "list_files": "path",
    "find_files": "query",
    "open_app": "name",
    "open_link": "url",
    "run_command": "command",
}


DSML_INVOKE = re.compile(r'invoke\s+name=["\'](?:exec_command|command|bash|shell|run)["\'][^>]*>(.*?)(?:</|$)', re.S)
DSML_ARG = re.compile(r'parameter\s+name=["\'](?:cmd|command)["\'][^>]*>(.*?)(?:</|$)', re.S)
COMMAND_LINE = re.compile(r"(?m)^\s*command:\s*(.+?)\s*$")
BARE_RE = re.compile(r"```mnema\s+(.*?)(?:```|\Z)", re.S)


_MCP_NAMES: set[str] | None = None


def mcp_tool_names() -> set[str]:
    """Names from the one tools/list of the local MCP server; cached, never imported at module load."""
    global _MCP_NAMES
    if _MCP_NAMES is None:
        try:
            from ..mcp_server import TOOLS as MCP_TOOLS

            _MCP_NAMES = {str(t["name"]) for t in MCP_TOOLS}
        except Exception:  # noqa: BLE001 — chat works even if the MCP module is unavailable
            _MCP_NAMES = set()
    return _MCP_NAMES


def _mcp_args(rest: str, body: str) -> dict:
    args = {k: v for k, v in ARG_RE.findall(rest or "") if k not in ("name", "tool")}
    raw = (body or "").strip()
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                args.update({str(k): v for k, v in data.items()})
        except json.JSONDecodeError:
            args.setdefault("text", raw)
    elif raw:
        args.setdefault("text", raw)
    return args


def _mcp_block(raw_tool: str, rest: str, body: str, start: int, end: int) -> dict | None:
    """A direct MCP tool block (```mnema memory_context …) or a bare mcp_call block."""
    if raw_tool == "mcp_call":
        d = dict(ARG_RE.findall(rest or ""))
        name = (d.get("name") or d.get("tool") or "").strip()  # tool=… — то же имя в другом написании
    elif raw_tool in mcp_tool_names():
        name = raw_tool
    else:
        return None
    if not name:
        return None
    return {
        "tool": "mcp_call",
        "name": name,
        "args": _mcp_args(rest, body),
        "body": "",
        "start": start,
        "end": end,
    }


def _foreign_action(text: str) -> dict | None:
    """Some models still write their old tool syntaxes instead of ```mnema. Understand them as run_command."""
    raw = text or ""
    m = DSML_INVOKE.search(raw)
    if m:
        arg = DSML_ARG.search(m.group(1))
        command = (arg.group(1) if arg else "").strip()
        if command:
            import html

            return {
                "tool": "run_command",
                "command": html.unescape(command).strip(),
                "body": "",
                "start": m.start(),
                "end": m.end(),
            }
    m = COMMAND_LINE.search(raw)
    if m:
        command = m.group(1).strip().strip("`").strip()
        if command:
            return {"tool": "run_command", "command": command, "body": "", "start": m.start(), "end": m.end()}
    return None


def parse(text: str) -> dict | None:
    """The first action block in a model's answer: {"tool", args…, "body", "start"} or None."""
    m = BLOCK_RE.search(text or "")
    if m:
        raw_tool = m.group(1)
        tool = ALIASES.get(raw_tool, raw_tool)
        rest = m.group(2) or ""
        if tool not in TOOLS:
            mcp = _mcp_block(raw_tool, rest, m.group(3) or "", m.start(), m.end())
            if mcp:
                return mcp
            # «```mnema cat /etc/os-release```» — a bare command after the marker
            command = " ".join((raw_tool + rest).split())
            command = re.sub(
                r"^(?:command|cmd|shell|bash|sh|run|exec|команда|команду|выполни|выполнить)\s*:\s*",
                "",
                command,
                flags=re.I,
            )
            command = re.sub(r"^:\s*", "", command)
            body = (m.group(3) or "").strip()
            if body:
                command += "\n" + body
            if command:
                return {
                    "tool": "run_command",
                    "command": command,
                    "body": "",
                    "start": m.start(),
                    "end": m.end(),
                }
            return None
        call = {k: v for k, v in ARG_RE.findall(rest)}
        if not call:  # «read "путь"» — the model may pass the only argument without key=value
            value = rest.strip().strip().strip('"').strip("«»").strip()
            key = POSITIONAL.get(tool)
            if value and key:
                call[key] = value
        if tool == "mcp_call":
            # имя инструмента — аргумент: name="…" или tool="…" (до call.update, пока «tool» ещё аргумент)
            name = str(call.get("name") or call.get("tool") or "").strip()
            body = (m.group(3) or "").rstrip("\n")
            call.update(tool=tool, body=body, start=m.start(), end=m.end())
            call["args"] = _mcp_args(rest, body)
            call["name"] = name
            return call
        call.update(tool=tool, body=(m.group(3) or "").rstrip("\n"), start=m.start(), end=m.end())
        return call
    m = BARE_RE.search(text or "")
    if m:
        command = m.group(1).strip()
        command = re.sub(r"^(?:command|cmd|shell|bash)\s*:\s*", "", command, flags=re.I)
        command = re.sub(r"^:\s*", "", command)
        if command:
            return {"tool": "run_command", "command": command, "body": "", "start": m.start(), "end": m.end()}
    return _foreign_action(text)


def before(text: str, call: dict) -> str:
    """What the model said outside its action — shown to the owner, the action itself is not."""
    end = call.get("end")
    rest = text[end:] if isinstance(end, int) else ""
    return (text[: call["start"]] + rest).strip()


# ---------------------------------------------------------------- where it may act


_MEMORY_SYSTEM_PATHS = (
    re.compile(r"^00[ /\\]?Inbox[ /\\]Inbox\.md$", re.I),
    re.compile(r"^10[ /\\]Now\.md$", re.I),
    re.compile(r"^70[ /\\]Memory[ /\\]Index\.md$", re.I),
    re.compile(r"^Profile\.md$", re.I),
    re.compile(r"^Rules\.md$", re.I),
    re.compile(r"^90[ /\\]System[ /\\]Journal[ /\\]", re.I),
    re.compile(r"^70[ /\\]Memory[ /\\]Cards[ /\\]", re.I),
)


def _is_memory_system(rel: str) -> bool:
    """Системные файлы памяти нельзя перезаписывать инструментами — только remember."""
    return any(pat.search(rel) for pat in _MEMORY_SYSTEM_PATHS)


class Refused(ValueError):
    pass


# documents «Открыть» may hand to their program; nothing that runs code
OPENABLE = {
    ".pdf",
    ".docx",
    ".doc",
    ".xlsx",
    ".xls",
    ".pptx",
    ".csv",
    ".md",
    ".txt",
    ".png",
    ".jpg",
    ".jpeg",
    ".odt",
    ".rtf",
}


def resolve(vault: Vault, path: str) -> Path:
    if not (path or "").strip():
        raise Refused('не указан путь: укажи path="~/…" или полный путь в блоке действия')
    p = Path(path.strip().strip('"')).expanduser()
    if not p.is_absolute():
        p = vault.root / p
    p = p.resolve()
    for _, root in roots(vault):
        if p == root or root in p.parents:
            rel = p.relative_to(root).parts
            if root == vault.root.resolve() and rel and rel[0].startswith("."):
                raise Refused("служебная папка памяти закрыта")
            return p
    raise Refused(
        "эта папка не открыта для действий. Добавить её можно в Настройки → Программа → «Действия на компьютере»"
    )


def in_vault(vault: Vault, p: Path) -> str | None:
    root = vault.root.resolve()
    return p.relative_to(root).as_posix() if root in p.parents else None


def what(vault: Vault, call: dict) -> str:
    """The action in the owner's words, for the permission card."""
    t, path, q = call["tool"], call.get("path", ""), call.get("query", "")
    try:
        exists = resolve(vault, path).exists() if path else False
    except Refused:
        exists = False
    if t == "mcp_call":
        name = str(call.get("name") or "")
        args = call.get("args") or {}
        try:
            shown = json.dumps(args, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            shown = str(args)
        return f"вызвать MCP-инструмент {name} {shown[:300]}"
    if t in ("mcp_smoke", "mcp_smoke_readonly", "mcp_smoke_all"):
        return "пройти все инструменты локального MCP-сервера (проверка может создавать и удалять тестовые записи)"
    return {
        "read_file": f"прочитать файл {path}",
        "list_files": f"посмотреть, что лежит в папке {path}",
        "find_files": f"поискать «{q}» в файлах",
        "write_file": f"{'переписать' if exists else 'создать'} файл {path}",
        "edit_file": f"изменить файл {path}",
        "make_document": f"создать документ {path}",
        "edit_pdf": {
            "merge": f"склеить PDF ({call.get('files', '')}) в {path}",
            "pages": f"взять страницы {call.get('pages', '')} из {call.get('from', '')} в {path}",
            "rotate": f"повернуть страницы {call.get('pages') or 'все'} из {call.get('from', '')} в {path}",
            "split": f"разрезать {call.get('from', '')} на части в папку {path}",
        }.get(call.get("do", ""), f"изменить PDF {call.get('from', '')} → {path}"),
        "remember": f"записать в память ({call.get('where', 'inbox')}): «{call.get('body', '')[:200]}»",
        "run_command": (
            "выполнить в терминале: "
            if call.get("terminal") and not needs_sudo(_command(call))
            else "выполнить команду: "
        )
        + _command(call)[:200],
        "open_app": f"открыть программу: {call.get('name', '')}",
        "open_link": f"открыть ссылку: {call.get('url', '')}",
    }[t]


# ---------------------------------------------------------------- doing it


def _read_any(p: Path, lang: str = "ru") -> str:
    from .. import docs
    from ..vault import read_text

    ext = p.suffix.lower()
    if ext in docs.IMAGES:
        text, _ = docs.extract(p, lang)
        return text or "(на картинке не нашлось текста)"
    if ext in docs.SUPPORTED and ext not in TEXT_EXT:
        text, _ = docs.extract(p, lang)
        return text
    return read_text(p)


def _read_note(vault: Vault, rel: str, client: str) -> str:
    """A note of the memory folder as this AI may see it."""
    from ..clients import get_client

    c = get_client(vault, client)
    n = vault.read(rel)
    if not c.allows(n.scope) and n.scope not in ("notes", "meetings"):
        raise Refused(f"эта часть памяти скрыта от этого ИИ ({n.scope})")
    return n.visible_text(set(c.deny_tags))


def _snapshot(
    vault: Vault, client: str, path: Path, before_bytes: bytes | None, after_bytes: bytes, summary: str
) -> dict:
    """A write outside the memory folder: in the journal with what was there before, so «История» can undo it."""
    from ..journal import _sdir, journal_line, log_event

    ev = log_event(
        vault,
        client,
        "write",
        summary,
        [str(path)],
        {"after": hashlib.sha256(after_bytes).hexdigest()[:16], "abs": True},
    )
    sd = _sdir(vault)
    sd.mkdir(parents=True, exist_ok=True)
    (sd / f"{ev['id']}.json").write_text(
        json.dumps(
            {
                "rel": str(path),
                "abs": True,
                "before_b64": base64.b64encode(before_bytes).decode() if before_bytes is not None else None,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    try:
        journal_line(vault, client, str(path), summary)
    except OSError:
        pass
    return ev


def read_only(vault: Vault, p: Path) -> bool:
    """A place Mnemai never writes to, whatever the folders for actions say: an Obsidian vault (a folder with
    .obsidian in it or above it) and the extra memory folders — Mnemai reads them and writes only into its own memory."""
    p = p.resolve()
    own = vault.root.resolve()
    if p == own or own in p.parents:
        return False
    from .. import extra
    from ..agent import profile as P

    for f in extra.folders(P.load(vault)):
        r = Path(f).expanduser().resolve()
        if p == r or r in p.parents:
            return True
    return any((d / ".obsidian").is_dir() for d in [p, *p.parents] if d != p or p.is_dir())


def _write_bytes(vault: Vault, client: str, p: Path, data: bytes, summary: str) -> None:
    if read_only(vault, p):
        raise Refused(
            "это хранилище Obsidian или дополнительная папка памяти — Mnemai их только читает и ничего в них не пишет"
        )
    rel = in_vault(vault, p)
    if rel and p.suffix.lower() == ".md":
        from ..journal import write_with_journal

        write_with_journal(vault, client, rel, data.decode("utf-8"), summary)
        return
    prev = p.read_bytes() if p.exists() else None
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f".{uuid.uuid4().hex[:6]}.tmp")  # the bytes exactly as given, swapped in whole
    try:
        tmp.write_bytes(data)
        os.replace(tmp, p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    _snapshot(vault, client, p, prev, data, summary)


def _free_name(p: Path) -> Path:
    """A document never overwrites one that is already there: «отчёт (2).pdf»."""
    if not p.exists():
        return p
    k = 2
    while True:
        q = p.with_name(f"{p.stem} ({k}){p.suffix}")
        if not q.exists():
            return q
        k += 1


def _command(call: dict) -> str:
    """The command as written: an argument, or the body of the block for multi-line scripts."""
    return " ".join(str(call.get("command") or call.get("body") or "").split())


SECRET_ACCESS = re.compile(
    r"secret-tool\b|secrets\.json|gnome-keyring|kwallet|keyring\.(?:get|list)|"
    r"security\s+find-generic-password|\.ssh\b|\.gnupg\b|\.aws\b|\.netrc\b|"
    r"id_(?:rsa|ed25519|ecdsa)|\.config/(?:gcloud|gh|google-chrome|chromium|BraveSoftware)|"
    r"Login Data|key4\.db|logins\.json",
    re.I,
)
SENSITIVE_DIRS = {
    ".ssh",
    ".gnupg",
    ".aws",
    ".mozilla",
    ".thunderbird",
    ".pki",
    "keyrings",
    "gcloud",
    "gh",
    "google-chrome",
    "chromium",
    "BraveSoftware",
}
SENSITIVE_NAMES = {".netrc", "id_rsa", "id_ed25519", "id_ecdsa", "secrets.json", "credentials", "login data"}


def sensitive_path(text: str) -> bool:
    """Never hand an MCP client the owner's credentials, SSH/GPG keys or browser secret stores."""
    try:
        p = Path(str(text or "")).expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    if p.name.lower() in SENSITIVE_NAMES:
        return True
    return any(part in SENSITIVE_DIRS for part in p.parts)


INSTALL_COMMAND = re.compile(
    r"\b(?:apt(?:-get)?|dnf|yum|zypper|pacman|apk|snap|flatpak)\b[^\n]*\b(?:install|add|-S)\b", re.I
)


def needs_sudo(command: str) -> bool:
    """The command asks for root. The password is asked once, in the chat — never in a terminal window.
    Windows has no sudo: a «sudo» in a model's command is just a wrong command to run and report."""
    if os.name == "nt":
        return False
    return bool(re.search(r"(?<![\w./-])sudo(?![\w.-])", str(command or "")))


# ---------------------------------------------------------------- installing a package, without the model
PACKAGE_MANAGERS: tuple[tuple[str, str, str], ...] = (  # (program, search command, install command)
    ("dnf", "dnf search {term}", "sudo dnf install -y {names}"),
    (
        "apt-get",
        "apt-cache search --names-only {term}",
        "sudo DEBIAN_FRONTEND=noninteractive apt-get install -y {names}",
    ),
    ("pacman", "pacman -Ss {term}", "sudo pacman -S --noconfirm --needed {names}"),
    ("zypper", "zypper --quiet search {term}", "sudo zypper --non-interactive install {names}"),
    ("apk", "apk search {term}", "sudo apk add {names}"),
)
ARCH_SUFFIX = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9+._-]*)\.(?:x86_64|i[3-6]86|aarch64|armv7hl|noarch|ppc64le|s390x)$"
)
BORING_SUFFIX = re.compile(r"-(?:devel|doc|docs|debug\w*|static|libs?|firmware|headers|tools?|examples?)$", re.I)
PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{1,60}$")


def package_manager() -> str | None:
    """The package manager of this system, or None where installing is not our business (Windows, macOS)."""
    if os.name == "nt" or sys.platform == "darwin":
        return None
    for program, _, _ in PACKAGE_MANAGERS:
        if shutil.which(program):
            return program
    return None


def install_command(pm: str, names: list[str]) -> str:
    for program, _, template in PACKAGE_MANAGERS:
        if program == pm:
            return template.format(names=" ".join(names))
    raise ValueError(pm)


def _probe(command: str, seconds: float = 10.0) -> str:
    """A short read-only command whose output only helps us choose a package name."""
    shell = "/bin/bash" if Path("/bin/bash").exists() else "/bin/sh"
    try:
        done = subprocess.run(
            [shell, "-lc", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=seconds,
            env=os.environ.copy(),
            start_new_session=True,
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return (done.stdout or "") + (done.stderr or "")


def _package_candidates(pm: str, term: str, out: str) -> list[str]:
    names: list[str] = []
    if pm == "dnf":
        for line in out.splitlines():
            for word in line.split():
                m = ARCH_SUFFIX.match(word)
                if m:
                    names.append(m.group("name"))
    elif pm == "apt-get":
        for line in out.splitlines():
            word = line.split(" ", 1)[0].strip()
            if PACKAGE_NAME.match(word):
                names.append(word)
    elif pm == "pacman":
        for line in out.splitlines():
            if "/" in line:
                word = line.split("/", 1)[1].split(" ", 1)[0].strip()
                if PACKAGE_NAME.match(word):
                    names.append(word)
    elif pm in ("zypper", "apk"):
        for line in out.splitlines():
            parts = [x.strip() for x in line.split("|")] if "|" in line else line.split()
            for word in parts:
                if PACKAGE_NAME.match(word):
                    names.append(word)
                    break
    seen: set[str] = set()
    return [n for n in names if not (n.lower() in seen or seen.add(n.lower()))]


def _best_package(term: str, names: list[str]) -> str | None:
    """The one package this word means: an exact name, or the only short «term-something» match."""
    low = term.lower()
    exact = [n for n in names if n.lower() == low]
    if exact:
        return exact[0]
    starts = [
        n
        for n in names
        if n.lower().startswith(low) and len(n) > len(low) and not n[len(low)].isalnum() and not BORING_SUFFIX.search(n)
    ]
    bases = {n.split("-", 1)[0].lower() for n in starts}
    if starts and len(bases) == 1:
        return min(starts, key=len)
    return None


def resolve_package(pm: str, term: str) -> str | None:
    """A package name to install for what the owner typed («aircrack» → «aircrack-ng»), or None to ask the model."""
    if not PACKAGE_NAME.match(term or ""):
        return None
    for program, search, _ in PACKAGE_MANAGERS:
        if program == pm:
            return _best_package(term, _package_candidates(pm, term, _probe(search.format(term=term))))
    return None


ASKPASS = """#!/bin/sh
# sudo has no terminal here: ask for the administrator password in a small desktop window, never store it.
if command -v kdialog >/dev/null 2>&1; then
  exec kdialog --title "Mnemai" --password "Пароль администратора, чтобы выполнить команду на компьютере"
fi
if command -v zenity >/dev/null 2>&1; then
  exec zenity --password --title="Mnemai"
fi
if command -v ssh-askpass >/dev/null 2>&1; then
  exec ssh-askpass "Mnemai: пароль администратора"
fi
exit 1
"""


def _sudo_askpass() -> Path | None:
    """A small GUI askpass helper so `sudo` works without a terminal and without storing the password."""
    if os.name == "nt":
        return None
    home = Path(os.environ.get("MNEMA_HOME") or (Path.home() / ".mnema"))
    p = home / "sudo-askpass.sh"
    try:
        if not p.exists() or p.read_text(encoding="utf-8") != ASKPASS:
            home.mkdir(parents=True, exist_ok=True)
            p.write_text(ASKPASS, encoding="utf-8")
        p.chmod(0o700)
    except OSError:
        return None
    return p


SUDO_SLOT = "host.sudo"


def _stored_sudo(vault: Vault) -> str:
    try:
        from ..learn import secrets_store

        return secrets_store.get(secrets_store.vault_id(vault), SUDO_SLOT)
    except Exception:  # noqa: BLE001 — a missing keyring must not break the command
        return ""


_sudo_memory: dict[str, str] = {}


def sudo_cached(vault: Vault) -> str:
    """The administrator password for this memory: this process first, then the system secret store."""
    key = str(vault.root)
    pw = _sudo_memory.get(key) or _stored_sudo(vault)
    if pw:
        _sudo_memory[key] = pw
    return pw


def sudo_check(pw: str) -> bool:
    """Is this the administrator password? sudo itself says yes or no; no command runs."""
    if not pw or os.name == "nt":
        return False
    try:
        r = subprocess.run(["sudo", "-S", "-k", "-v"], input=pw + "\n", text=True, capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def sudo_blocked() -> str:
    """Why sudo cannot work in this environment (a container without privileges), or "" when it can be asked."""
    if os.name == "nt":
        return "здесь нет sudo"
    try:
        r = subprocess.run(["sudo", "-n", "true"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return "sudo не запускается"
    blob = (r.stderr or "") + (r.stdout or "")
    if re.search(r"новых привилег|no new privileges|new privileges", blob, re.I):
        return "контейнер без новых привилегий"
    if re.search(r"not in the sudoers|не входит в файл sudoers", blob, re.I):
        return "у пользователя нет прав sudo"
    return ""


def sudo_needs_password() -> bool:
    """False when sudo is configured with NOPASSWD: no card is needed, the command just runs."""
    if os.name == "nt":
        return False
    try:
        r = subprocess.run(["sudo", "-n", "true"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return True
    return r.returncode != 0


def sudo_remember(vault: Vault, pw: str) -> None:
    """Keep a password the owner typed in the chat: this process and the system secret store, never a chat file."""
    if not pw:
        return
    _sudo_memory[str(vault.root)] = pw
    try:
        from ..learn import secrets_store

        secrets_store.put(secrets_store.vault_id(vault), SUDO_SLOT, pw)
    except Exception:  # noqa: BLE001 — still usable for this run
        pass


def sudo_forget(vault: Vault) -> None:
    """The password is wrong or stale: ask again instead of failing every command in silence."""
    _sudo_memory.pop(str(vault.root), None)
    try:
        from ..learn import secrets_store

        secrets_store.put(secrets_store.vault_id(vault), SUDO_SLOT, "")
    except Exception:  # noqa: BLE001
        pass


def _password_askpass(pw: str) -> tuple[Path, Path] | None:
    """A 0700 helper that prints the stored password; deleted as soon as the command is over."""
    import shlex

    home = Path(os.environ.get("MNEMA_HOME") or (Path.home() / ".mnema"))
    run_dir = home / "run"
    try:
        run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        slot = Path(tempfile.mkdtemp(prefix="sudo-", dir=run_dir))
        script = slot / "askpass.sh"
        script.write_text("#!/bin/sh\nprintf '%s\\n' " + shlex.quote(pw) + "\n", encoding="utf-8")
        script.chmod(0o700)
        return slot, script
    except OSError:
        return None


def _terminal_argv(script: Path) -> list[str] | None:
    """A visible terminal that stays open after the command, so the owner sees the password prompt and the output."""
    if shutil.which("konsole"):
        return ["konsole", "--hold", "-e", "bash", str(script)]
    if shutil.which("gnome-terminal"):
        return ["gnome-terminal", "--", "bash", str(script)]
    if shutil.which("xterm"):
        return ["xterm", "-hold", "-e", "bash", str(script)]
    if shutil.which("xfce4-terminal"):
        return ["xfce4-terminal", "--hold", "-x", "bash", str(script)]
    if shutil.which("kgx"):
        return ["kgx", "--", "bash", str(script)]
    if shutil.which("x-terminal-emulator"):
        return ["x-terminal-emulator", "-e", "bash", str(script)]
    return None


def _run_in_terminal(
    vault: Vault, command: str, work: Path, timeout: int, client: str, pw: str = ""
) -> tuple[str, str, str]:
    """Run a command in a real terminal window, but still wait for its exit code and capture its output."""
    import shlex

    from ..journal import log_event

    home = Path(os.environ.get("MNEMA_HOME") or (Path.home() / ".mnema"))
    run_dir = home / "run"
    try:
        run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as e:
        raise Refused(f"не смогла создать папку для терминала: {e}") from e
    slot = Path(tempfile.mkdtemp(prefix="term-", dir=run_dir))
    log, code_file, script = slot / "output.log", slot / "exit-code", slot / "run.sh"
    ask_dir: Path | None = None
    ask_env = ""
    if pw:
        made = _password_askpass(pw)
        if made:
            ask_dir, ask = made
            ask_env = f"export SUDO_ASKPASS={shlex.quote(str(ask))}\nexport SUDO_ASKPASS_REQUIRE=force\n"
    script.write_text(
        "#!/bin/bash\n" + ask_env + f"exec > >(tee -a {shlex.quote(str(log))}) 2>&1\n"
        "(\n" + command + "\n)\n"
        "status=$?\n"
        "printf '%s\\n' \"$status\" > " + shlex.quote(str(code_file)) + "\n"
        "echo\n"
        "echo \"[Mnemai] команда завершена, код $status\"\n"
        "read -r -p \"Mnemai: нажми Enter, чтобы закрыть окно… \" _\n",
        encoding="utf-8",
    )
    script.chmod(0o700)
    argv = _terminal_argv(script)
    if not argv:
        shutil.rmtree(slot, ignore_errors=True)
        if ask_dir:
            shutil.rmtree(ask_dir, ignore_errors=True)
        raise Refused("не нашла терминальное окно (konsole/gnome-terminal/xterm), запускаю без окна")
    try:
        subprocess.Popen(
            argv, cwd=str(work), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
        )
    except OSError as e:
        shutil.rmtree(slot, ignore_errors=True)
        if ask_dir:
            shutil.rmtree(ask_dir, ignore_errors=True)
        raise Refused(f"не получилось открыть терминал: {e}") from e
    started = time.time()
    code: int | None = None
    while time.time() - started < timeout + 10:
        try:
            code = int(code_file.read_text(encoding="utf-8").strip())
            break
        except (OSError, ValueError):
            time.sleep(0.2)
    seconds = time.time() - started
    try:
        out = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        out = ""
    shutil.rmtree(slot, ignore_errors=True)  # the terminal keeps the text on screen; the temp log is not needed
    if ask_dir:
        shutil.rmtree(ask_dir, ignore_errors=True)
    log_event(vault, client, "exec", f"терминал с окном: {command[:160]}")
    if code is None:
        text = f"[терминал открыт · ждёт завершения · {work}]\n[вывод]\n{out.strip()[:MAX_OUTPUT]}"
        return text, f"Открыла терминал: {command[:120]} (команда ещё выполняется)", str(work)
    text = f"[код {code} · {seconds:.1f} с · {work}]\n[вывод]\n{out.strip() or '(пусто)'}"
    if pw:
        text = text.replace(pw, "•••")
        out = out.replace(pw, "•••")
    if len(text) > MAX_OUTPUT:
        text = text[: MAX_OUTPUT - 200].rstrip() + "\n…[вывод обрезан]"
    snippet = (" · ".join(out.strip().splitlines()[:3]) or f"код {code}")[:300]
    return text, f"Выполнила в терминале: {command[:120]} → {snippet}", str(work)


def _run_command(vault: Vault, call: dict, client: str = "owner") -> tuple[str, str, str]:
    """Run one command in the owner's shell and turn its stdout/stderr/exit code into a short answer for the model.

    The terminal is a real PC access, so: a hard timeout (1–900 s), a process group killed on timeout, a bounded
    output, and every run in the journal («История»)."""
    from ..journal import log_event

    command = str(call.get("command") or call.get("body") or "").strip()
    if not command:
        raise Refused("пустая команда: нужен command=\"…\"")
    # a model sometimes appends its action options to a bare-command block: «sudo dnf install -y nmap terminal: true»
    command = re.sub(r"\s+(?:terminal|visible)\s*:\s*(?:true|false)\s*$", "", command, flags=re.I)
    command = re.sub(r"\s+(?:cwd|timeout)\s*:\s*(?:\"[^\"]*\"|'[^']*'|\S+)\s*$", "", command, flags=re.I)
    if SECRET_ACCESS.search(command):
        raise Refused("пароли и ключи не читаю — они лежат вне памяти и не отдаются ни одной модели")
    where = str(call.get("cwd") or "").strip()
    work = Path(where).expanduser().resolve() if where else Path.home()
    if not work.is_dir():
        raise Refused(f"нет такой папки для cwd: {work}")
    try:
        timeout = int(float(str(call.get("timeout") or DEFAULT_COMMAND_SECONDS).strip()))
    except ValueError:
        timeout = DEFAULT_COMMAND_SECONDS
    if not call.get("timeout") and INSTALL_COMMAND.search(command):
        timeout = MAX_COMMAND_SECONDS  # a package manager must not be killed mid-transaction by the 2-minute default
    timeout = max(1, min(MAX_COMMAND_SECONDS, timeout))
    root = needs_sudo(command)
    visible = bool(call.get("terminal") or call.get("visible"))
    if root:
        # the password is asked in the chat; a visible terminal would ask it a second time, so sudo never opens one
        visible = False
    if INSTALL_COMMAND.search(command):
        visible = False  # installing runs in the chat too: the output streams there, the owner watches nothing
    pw = ""
    if root:
        pw = str(call.get("sudo_password") or "") or sudo_cached(vault)
    if os.name != "nt" and visible:
        return _run_in_terminal(vault, command, work, timeout, client, pw)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "NO_COLOR": "1", "TERM": "dumb"}
    ask_dir: Path | None = None
    if root:
        made = _password_askpass(pw) if pw else None
        if made:
            ask_dir, askpass = made
        else:
            askpass = _sudo_askpass()
        if askpass:
            env["SUDO_ASKPASS"] = str(askpass)
            env["SUDO_ASKPASS_REQUIRE"] = "force"  # also for sudo versions that need it without -A
    started = time.time()
    if os.name == "nt":
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=work,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    else:
        shell = "/bin/bash" if Path("/bin/bash").exists() else "/bin/sh"
        proc = subprocess.Popen(
            [shell, "-lc", command],
            cwd=work,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            start_new_session=True,
        )
    out_parts: list[str] = []
    err_parts: list[str] = []
    on_line = call.get("progress") if callable(call.get("progress")) else None
    if pw and on_line:
        raw_line = on_line
        on_line = lambda text: raw_line(text.replace(pw, "•••"))  # the live view never shows the password
    stop = call.get("stop") if callable(call.get("stop")) else None

    def pump(stream, sink: list[str]) -> None:
        try:
            while True:
                line = stream.readline()
                if not line:
                    return
                sink.append(line)
                if on_line:  # the chat shows the tail of the command while it runs
                    try:
                        on_line(line)
                    except Exception:  # noqa: BLE001 — the live view must never break the command itself
                        pass
        except (OSError, ValueError, AttributeError):
            return

    readers = [
        threading.Thread(target=pump, args=(proc.stdout, out_parts), daemon=True, name="mnema-out"),
        threading.Thread(target=pump, args=(proc.stderr, err_parts), daemon=True, name="mnema-err"),
    ]
    for reader in readers:
        reader.start()
    timed_out = stopped = False
    deadline = started + timeout

    def kill() -> None:
        if os.name == "nt":
            # a Windows shell is killed alone, its child (python, dnf…) would keep the pipes open: kill the tree
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    timeout=5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass
        else:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (OSError, ProcessLookupError):
                pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "nt":
                    proc.kill()
                else:
                    os.killpg(proc.pid, signal.SIGKILL)  # a command that ignores SIGTERM still stops
            except (OSError, ProcessLookupError):
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    while True:
        try:
            proc.wait(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            if stop and stop():  # «Стоп» stops the command itself, not only the answer
                stopped = True
                kill()
                break
            if time.time() >= deadline:
                timed_out = True
                kill()
                break
    for reader in readers:
        reader.join(timeout=3)
    for stream in (proc.stdout, proc.stderr):
        try:
            stream.close()
        except (OSError, AttributeError):
            pass
    out, err = "".join(out_parts), "".join(err_parts)
    if ask_dir:
        shutil.rmtree(ask_dir, ignore_errors=True)
    seconds = time.time() - started
    log_event(vault, client, "exec", f"терминал ({timeout} с): {command[:160]}")
    code = proc.returncode
    if root and code != 0 and pw:
        blob = f"{out}\n{err}".lower()
        if re.search(r"incorrect password|try again|попробуйте (?:ещ[её] )?раз|неверн\w* парол", blob):
            sudo_forget(vault)  # stale or mistyped: the next sudo asks again, in the chat
    head = f"[код {code} · {seconds:.1f} с · {work}]"
    if stopped:
        head = f"[остановлена кнопкой «Стоп» · {seconds:.1f} с · {work}]"
    elif timed_out:
        head = f"[остановлена по таймауту {timeout} с · {work}]"
    parts = [head]
    if out.strip():
        parts.append("[вывод]\n" + out.strip())
    if err.strip():
        parts.append("[ошибки]\n" + err.strip())
    text = "\n".join(parts)
    if len(text) > MAX_OUTPUT:
        keep = MAX_OUTPUT - 200
        text = text[:keep].rstrip() + f"\n…[вывод обрезан: всего {len(text)} знаков]"
    if not out.strip() and not err.strip():
        text += "\n(команда ничего не вывела)"
    if pw:
        text = text.replace(pw, "•••")
    # the owner sees a short result right in the conversation, the model gets the whole (bounded) output
    shown = (out.strip() or err.strip()).splitlines()[:3]
    snippet = " · ".join(x.strip() for x in shown)[:300] if shown else ("код " + str(code))
    line = f"Выполнила команду: {command[:120]} → {snippet}"
    if stopped:
        line = f"Остановила команду: {command[:120]}"
    if pw:
        line = line.replace(pw, "•••")
    return text, line, str(work)


APP_ALIASES = {
    "chrome": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
    "хром": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"],
    "firefox": ["firefox", "firefox-esr"],
    "файрфокс": ["firefox", "firefox-esr"],
    "telegram": ["telegram-desktop", "telegram"],
    "телеграм": ["telegram-desktop", "telegram"],
    "телега": ["telegram-desktop", "telegram"],
    "телегу": ["telegram-desktop", "telegram"],
    "телеге": ["telegram-desktop", "telegram"],
    "тг": ["telegram-desktop", "telegram"],
    "tg": ["telegram-desktop", "telegram"],
    "code": ["code", "codium"],
    "vscode": ["code", "codium"],
    "terminal": ["konsole", "gnome-terminal", "xterm"],
    "терминал": ["konsole", "gnome-terminal", "xterm"],
    "text_editor": ["kwrite", "kate", "gedit", "mousepad"],
    "редактор": ["kwrite", "kate", "gedit", "mousepad"],
    "текстовый редактор": ["kwrite", "kate", "gedit", "mousepad"],
    "блокнот": ["kwrite", "kate", "gedit", "mousepad"],
    "calculator": ["kcalc", "gnome-calculator", "galculator"],
    "калькулятор": ["kcalc", "gnome-calculator", "galculator"],
    "drawing": ["kolourpaint", "krita", "gimp"],
    "рисовалка": ["kolourpaint", "krita", "gimp"],
    "рисовалку": ["kolourpaint", "krita", "gimp"],
}


WIN_APPS = {
    "chrome": ["chrome.exe", "google-chrome.exe"],
    "firefox": ["firefox.exe"],
    "telegram": ["Telegram.exe", "telegram.exe"],
    "code": ["Code.exe", "code.exe"],
    "terminal": ["wt.exe", "powershell.exe", "cmd.exe"],
    "steam": ["steam.exe"],
    "discord": ["Discord.exe"],
}
MAC_APPS = {
    "chrome": "Google Chrome",
    "firefox": "Firefox",
    "telegram": "Telegram",
    "code": "Visual Studio Code",
    "terminal": "Terminal",
    "steam": "Steam",
    "discord": "Discord",
}


def _win_app_path(name: str) -> str | None:
    """A program registered in Windows «App Paths» (Chrome, Telegram, VS Code are there, not on PATH)."""
    try:
        import winreg
    except ImportError:
        return None
    for exe in WIN_APPS.get(name, [name, f"{name}.exe"]):
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, "Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe) as key:
                    path, _ = winreg.QueryValueEx(key, "")
                    if path and Path(path).exists():
                        return path
            except OSError:
                continue
    return None


def _start_detached(args: list[str]) -> None:
    if os.name == "nt":
        subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-a", args[0]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(
            args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True
        )


def _desktop_dirs() -> list[Path]:
    home = Path.home()
    return [
        home / ".local" / "share" / "applications",
        home / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
        Path("/var/lib/flatpak/exports/share/applications"),
        Path("/usr/local/share/applications"),
        Path("/usr/share/applications"),
    ]


def _desktop_match(target: str) -> tuple[str, list[str]] | None:
    """A .desktop entry for an app that is not on PATH (Telegram from Downloads, flatpaks, …)."""
    want = target.strip().lower()
    if not want:
        return None
    for d in _desktop_dirs():
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.desktop")):
            try:
                raw = f.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if want not in f.name.lower() and want not in raw.lower():
                continue
            exec_line = next((ln.split("=", 1)[1].strip() for ln in raw.splitlines() if ln.startswith("Exec=")), "")
            if not exec_line:
                continue
            import shlex

            args = [a for a in shlex.split(exec_line) if not a.startswith("%")]
            if args:
                name = next((ln.split("=", 1)[1].strip() for ln in raw.splitlines() if ln.startswith("Name=")), f.stem)
                return name, args
    return None


def _open_app(vault: Vault, call: dict, client: str = "owner") -> tuple[str, str, str]:
    """Open a program or a link on this computer, detached from Mnemai."""
    import shutil

    from ..journal import log_event

    name = " ".join(str(call.get("name") or call.get("body") or "").split()).strip().strip('"')
    if not name:
        raise Refused("не указано, что открыть: name=\"chrome\" или name=\"https://…\"")
    log_event(vault, client, "exec", f"открыть: {name[:160]}")
    candidate = Path(name).expanduser()
    if candidate.exists():  # a file or a folder the owner asked to open, not a program
        try:
            if os.name == "nt":
                os.startfile(str(candidate))  # noqa: S606 — opening the owner's file is the point
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(candidate)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(
                    ["xdg-open", str(candidate)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
        except OSError as e:
            raise Refused(f"не получилось открыть {candidate}: {e}") from e
        shown = candidate.name or str(candidate)
        return f"Открыла: {shown}", f"Открыла: {shown}", str(candidate.parent)
    if name.startswith(("http://", "https://", "mailto:")):
        try:
            if os.name == "nt":
                os.startfile(name)  # noqa: S606 — opening a link is the point
            elif sys.platform == "darwin":
                subprocess.Popen(["open", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.Popen(
                    ["xdg-open", name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
        except OSError as e:
            raise Refused(f"не получилось открыть ссылку: {e}") from e
        return f"Открыла ссылку: {name}", f"Открыла ссылку: {name[:120]}", ""
    candidates = APP_ALIASES.get(name.lower(), [name])
    exe = next((shutil.which(c) for c in candidates if shutil.which(c)), None)
    if not exe and os.name == "nt":
        exe = _win_app_path(name) or next((_win_app_path(c) for c in candidates if _win_app_path(c)), None)
    if not exe and sys.platform == "darwin":
        app = MAC_APPS.get(name.lower())
        if app:
            try:
                _start_detached([app])
            except OSError as e:
                raise Refused(f"не получилось открыть «{name}»: {e}") from e
            return f"Открыла программу: {app}", f"Открыла: {app}", ""
    if not exe:
        entry = _desktop_match(name) or next((_desktop_match(c) for c in candidates if _desktop_match(c)), None)
        if entry:
            shown, args = entry
            try:
                if os.name == "nt":
                    subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    subprocess.Popen(
                        args,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        stdin=subprocess.DEVNULL,
                        start_new_session=True,
                    )
            except OSError as e:
                raise Refused(f"не получилось открыть «{name}»: {e}") from e
            return f"Открыла программу: {shown}", f"Открыла: {shown}", ""
        installed = [c for c in ("google-chrome", "chromium", "firefox", "code", "telegram-desktop") if shutil.which(c)]
        raise Refused(
            f"программа «{name}» не найдена. Установлены: {', '.join(installed) or 'не вижу известных программ'}"
        )
    try:
        if os.name == "nt":
            subprocess.Popen(
                [exe],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(
                [exe],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
    except OSError as e:
        raise Refused(f"не получилось открыть «{name}»: {e}") from e
    shown = Path(exe).name
    return f"Открыла программу: {shown} ({exe})", f"Открыла: {shown}", str(Path(exe).parent)


MCP_DESKTOP = {"pc_click", "pc_type", "pc_key", "pc_scroll", "pc_open_app", "open_app"}


def _mcp_run(vault: Vault, call: dict, client: str = "owner") -> tuple[str, str, str]:
    """Call one tool of the local MCP server from a chat/plan action as the assistant that asked for it."""
    name = str(call.get("name") or "").strip()
    if not name:
        raise Refused("не указан MCP-инструмент")
    if name in ("tools/list", "tools_list"):
        from ..mcp_server import TOOLS as MCP_TOOLS

        catalog = [
            {
                "name": t.get("name"),
                "description": t.get("description", ""),
                "args": list((t.get("inputSchema") or {}).get("properties", {})),
            }
            for t in MCP_TOOLS
        ]
        text = json.dumps(catalog, ensure_ascii=False, indent=1)
        shown = text if len(text) <= MAX_OUTPUT else text[:MAX_OUTPUT] + "\n…[каталог длиннее, показано начало]"
        return shown, "Показала MCP tools/list", ""
    if name not in mcp_tool_names():
        raise Refused(f"такого MCP-инструмента нет: {name}")
    if name in MCP_DESKTOP:
        text = f"Нужно отдельное разрешение владельца: {name} управляет рабочим столом и пропущен."
        return text, "Пропустила: нужно разрешение владельца", ""
    args = dict(call.get("args") or {})
    if not args:
        args = _mcp_args("", call.get("body") or "")
    for key, value in call.items():
        if key not in ("tool", "name", "args", "body", "start", "end"):
            args.setdefault(key, value)
    try:
        from ..mcp_server import Server

        out = Server(vault, client).call(name, args, strict=True)
    except Exception as e:  # noqa: BLE001 — the model gets the MCP error and can react
        raise Refused(f"{name}: {e}") from e
    text = str(out)
    shown = text if len(text) <= MAX_OUTPUT else text[:MAX_OUTPUT] + "\n…[вывод длиннее, показано начало]"
    return shown, f"Вызвала MCP {name}", ""


def _find_span(text: str, old: str) -> tuple[int, int] | None:
    """Позиция старого куска в тексте: сначала точное совпадение, затем — совпадение без пробелов
    (отступы модели часто отличаются). Применяется, только если нормализованное совпадение единственное."""
    idx = text.find(old)
    if idx >= 0:
        return idx, idx + len(old)
    compact_old = re.sub(r"\s+", "", old)
    compact_text = re.sub(r"\s+", "", text)
    start = compact_text.find(compact_old)
    if start < 0 or not compact_old or compact_text.find(compact_old, start + 1) >= 0:
        return None  # нет или несколько совпадений — без уникальности не применяем
    begin = end = None
    pos = 0
    for i, ch in enumerate(text):
        if ch.isspace():
            continue
        if pos == start:
            begin = i
        pos += 1
        if pos == start + len(compact_old):
            end = i + 1
            break
    if begin is None or end is None:
        return None
    return begin, end


def run(vault: Vault, call: dict, client: str = "owner") -> tuple[str, str, str]:
    """Do an approved action: (result for the model, line for the owner, path or "")."""
    t = call["tool"]
    if t == "mcp_call":
        return _mcp_run(vault, call, client)
    if t in ("mcp_smoke", "mcp_smoke_readonly", "mcp_smoke_all"):
        from . import mcpsmoke

        if t == "mcp_smoke_all":
            text = mcpsmoke.run_readonly(vault, allow_writes=True)
        elif t == "mcp_smoke_readonly":
            text = mcpsmoke.run_readonly(vault)
        else:
            text = mcpsmoke.run(vault)
        return text, "Проверила все инструменты MCP", ""
    if t == "remember":
        from ..agent import profile as P
        from ..memory import remember

        if not P.memory_on(vault):
            raise Refused(P.MEMORY_OFF)

        fact = " ".join(call.get("body", "").split())
        ev = remember(vault, fact, call.get("where") or "inbox", "owner")
        return f"Записано в память: {ev['paths'][0]}", f"Записала в память: «{fact[:120]}»", ""
    if t == "find_files":
        return _find(vault, call.get("query", "")), f"Поискала «{call.get('query', '')}» в файлах", ""
    if t == "run_command":
        if not pc_enabled(vault):
            raise Refused("терминал выключен владельцем: включить — Настройки → Программа → «Действия на компьютере»")
        return _run_command(vault, call, client)
    if t == "open_app":
        if not pc_enabled(vault):
            raise Refused(
                "доступ к компьютеру выключен владельцем: включить — Настройки → Программа → «Действия на компьютере»"
            )
        return _open_app(vault, call, client)
    if t == "open_link":
        if not pc_enabled(vault):
            raise Refused(
                "доступ к компьютеру выключен владельцем: включить — Настройки → Программа → «Действия на компьютере»"
            )
        return _open_app(vault, {"name": " ".join(str(call.get("url") or "").split()).strip()}, client)
    raw_path = call.get("path") or call.get("file") or call.get("filename") or call.get("target") or ""
    p = resolve(vault, raw_path)
    if t == "list_files":
        if not p.is_dir():
            raise Refused("это не папка")
        items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]
        lines = [
            f"{'[папка] ' if x.is_dir() else ''}{x.name}{'' if x.is_dir() else f' · {x.stat().st_size} байт'}"
            for x in items
            if not x.name.startswith(".")
        ]
        return "\n".join(lines) or "(пусто)", f"Посмотрела папку {p}", str(p)
    if t == "read_file":
        if not p.is_file():
            raise Refused("такого файла нет")
        rel = in_vault(vault, p)
        from ..agent import profile as P

        lang = P.load(vault).get("lang") or "en"
        text = _read_note(vault, rel, client) if rel and p.suffix.lower() == ".md" else _read_any(p, lang)
        cut = len(text) > MAX_READ
        return (text[:MAX_READ] + ("\n…[файл длиннее, показано начало]" if cut else "")), f"Прочитала файл {p}", str(p)
    if t == "write_file":
        if p.suffix.lower() not in TEXT_EXT:
            raise Refused(
                "так пишутся только текстовые файлы (.md, .txt, .csv, .json, .html); документы — make_document"
            )
        if _is_memory_system(in_vault(vault, p) or ""):
            raise Refused("это системный файл памяти: используй инструмент remember")
        existed = p.exists()
        _write_bytes(
            vault,
            client,
            p,
            call.get("body", "").encode("utf-8") + b"\n",
            f"{'переписан' if existed else 'создан'} файл {p.name}",
        )
        return f"Готово: {p}", f"{'Переписала' if existed else 'Создала'} файл {p}", str(p)
    if t == "edit_pdf":
        return _edit_pdf(vault, client, call, p)
    if t == "edit_file":
        if _is_memory_system(in_vault(vault, p) or ""):
            raise Refused("это системный файл памяти: используй инструмент remember")
        if not p.is_file():
            raise Refused("такого файла нет")
        pairs = re.findall(r"<<<\n?(.*?)\n?===\n?(.*?)\n?>>>", call.get("body", ""), re.S)
        ext = p.suffix.lower()
        if ext == ".docx":
            if not pairs:
                raise Refused(
                    "не понятно, что на что заменить: нужен блок <<< … === … >>>; либо используй write_file "
                    "для полной перезаписи"
                )
            data, n = docx_replace(p.read_bytes(), pairs)
            if not n:
                raise Refused(
                    "такого текста в документе нет — прочитай файл заново и возьми текст точно, либо используй "
                    "write_file для полной перезаписи"
                )
            _write_bytes(vault, client, p, data, f"изменён документ {p.name}")
            return f"Готово: {p} (замен: {n})", f"Изменила документ {p}", str(p)
        if ext in (".xlsx", ".xlsm"):
            data, n = xlsx_edit(p, call.get("body", ""), pairs)
            if not n:
                raise Refused(
                    "нечего менять: нужны строки вида Лист1!B3 = 1500 или блок <<< … === … >>>; либо используй "
                    "write_file для полной перезаписи"
                )
            _write_bytes(vault, client, p, data, f"изменена таблица {p.name}")
            return f"Готово: {p} (изменено ячеек: {n})", f"Изменила таблицу {p}", str(p)
        if not pairs:
            raise Refused(
                "не понятно, что на что заменить: нужен блок <<< … === … >>>; либо используй write_file "
                "для полной перезаписи"
            )
        old, new = pairs[0]
        from ..vault import read_text

        cur = read_text(p)
        span = _find_span(cur, old)
        if span is None:
            raise Refused(
                "такого куска в файле нет — прочитай файл заново и возьми текст точно, либо используй write_file "
                "для полной перезаписи"
            )
        begin, end = span
        _write_bytes(vault, client, p, (cur[:begin] + new + cur[end:]).encode("utf-8"), f"изменён файл {p.name}")
        return f"Готово: {p}", f"Изменила файл {p}", str(p)
    if t == "make_document":
        ext = p.suffix.lower()
        if ext not in DOC_EXT:
            raise Refused("документ может быть .pdf, .docx, .xlsx, .html, .md, .txt или .csv")
        # replace=True — шаг схемы перезаписывает свой же документ, а не плодит «отчёт (2).pdf»
        if not call.get("replace"):
            p = _free_name(p)
        body = call.get("body", "")
        if ext == ".docx":
            data = docx_bytes(body)
        elif ext == ".xlsx":
            data = xlsx_bytes(body)
        elif ext == ".pdf":
            data = pdf_bytes(body)
        elif ext in (".html",):
            data = page_html(body).encode("utf-8")
        else:
            data = body.encode("utf-8")
        _write_bytes(vault, client, p, data, f"создан документ {p.name}")
        return f"Готово: {p}", f"Создала документ {p}", str(p)
    raise Refused("такого действия нет")


SEARCH_SKIP = {".git", "node_modules", ".venv", "venv", "target", "dist", "build", "__pycache__", ".cache", ".mnema"}


def find_text(path: str, query: str, limit: int = 40, seconds: float = 10.0) -> str:
    """Find lines in a folder without a model round-trip and without an unbounded `grep -r`: capped and quick."""
    root = Path(str(path or "")).expanduser()
    if not root.is_dir():
        raise Refused(f"нет такой папки: {root}")
    needle = str(query or "").strip().lower()
    if not needle:
        raise Refused("не указан текст для поиска")
    home = Path(os.environ.get("MNEMA_HOME") or (Path.home() / ".mnema")).resolve()
    started = time.time()
    found: list[str] = []
    truncated = False
    for item in root.rglob("*"):
        if len(found) >= limit or time.time() - started > seconds:
            truncated = True
            break
        try:
            if not item.is_file() or any(part in SEARCH_SKIP for part in item.parts):
                continue
            if item.resolve().is_relative_to(home):
                continue  # service files of Mnemai are never searched
            if item.stat().st_size > 1_500_000:
                continue
            text = item.read_text(encoding="utf-8", errors="ignore")
        except (OSError, ValueError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if needle in line.lower():
                found.append(f"{item}:{number}: {line.strip()[:200]}")
                if len(found) >= limit:
                    truncated = True
                    break
    if not found:
        return f"В папке {root} ничего не нашлось по «{query}»."
    head = f"Нашла в {root}: {len(found)} совпадений"
    if truncated:
        head += " (поиск остановлен по лимиту)"
    return head + "\n" + "\n".join(found)


def _find(vault: Vault, query: str) -> str:
    words = [w.lower() for w in re.findall(r"\w{3,}", query or "")]
    if not words:
        raise Refused("нужны слова для поиска")
    hits, t0 = [], time.time()
    for _, root in roots(vault):
        for p in root.rglob("*"):
            if time.time() - t0 > 8 or len(hits) >= 40:
                break
            if any(part.startswith(".") for part in p.relative_to(root).parts) or not p.is_file():
                continue
            name = p.name.lower()
            score = sum(w in name for w in words)
            if p.suffix.lower() in (".md", ".txt") and p.stat().st_size < 2_000_000:
                try:
                    body = p.read_text(encoding="utf-8", errors="ignore").lower()
                    score += sum(w in body for w in words)
                except OSError:
                    pass
            if score:
                hits.append((score, str(p)))
    hits.sort(key=lambda h: -h[0])
    return "\n".join(path for _, path in hits[:40]) or "Ничего не нашлось."


# ---------------------------------------------------------------- documents from Markdown


def _inline(s: str) -> str:
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    return re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<i>\1</i>", s)


def _blocks(md: str) -> list[tuple[str, object]]:
    """Markdown → [("h1".."h3"|"p"|"li"|"table", content)]."""
    out, lines, i = [], (md or "").replace("\r\n", "\n").split("\n"), 0
    while i < len(lines):
        line = lines[i].rstrip()
        if line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                    rows.append(cells)
                i += 1
            out.append(("table", rows))
            continue
        h = re.match(r"^(#{1,3})\s+(.*)", line)
        if h:
            out.append((f"h{len(h.group(1))}", h.group(2)))
        elif re.match(r"^\s*[-*•]\s+", line) or re.match(r"^\s*\d+[.)]\s+", line):
            out.append(("li", re.sub(r"^\s*([-*•]|\d+[.)])\s+", "", line)))
        elif line.strip():
            out.append(("p", line.strip()))
        i += 1
    return out


def page_html(md: str) -> str:
    parts = []
    for kind, c in _blocks(md):
        if kind == "table":
            rows = "".join(
                "<tr>"
                + "".join(f"<{'th' if k == 0 else 'td'}>{_inline(x)}</{'th' if k == 0 else 'td'}>" for x in r)
                + "</tr>"
                for k, r in enumerate(c)
            )
            parts.append(f"<table>{rows}</table>")
        elif kind == "li":
            parts.append(f"<ul><li>{_inline(c)}</li></ul>")
        else:
            parts.append(f"<{kind}>{_inline(c)}</{kind}>")
    body = "\n".join(parts).replace("</ul>\n<ul>", "")
    return (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8"><style>'
        "body{font:11pt/1.5 'Segoe UI',Arial,sans-serif;color:#1d1d1f;margin:18mm}h1{font-size:20pt;margin:0 0 10pt}"
        "h2{font-size:15pt;margin:14pt 0 6pt}h3{font-size:12.5pt;margin:12pt 0 4pt}p{margin:0 0 6pt}ul{margin:0 0 6pt;padding-left:18pt}"
        "table{border-collapse:collapse;margin:6pt 0 10pt;width:100%}th,td{border:1px solid #c9c6bd;padding:4pt 6pt;text-align:left;vertical-align:top}"
        "th{background:#f1efe9}</style></head><body>" + body + "</body></html>"
    )


def edge_exe() -> str | None:
    return OS.chromium()


def pdf_bytes(md: str) -> bytes:
    """A PDF through a Chromium browser without its window: Edge, which every Windows 10 and 11 has, or Chrome."""
    exe = edge_exe()
    if not exe:
        raise Refused(
            "PDF делается через браузер Edge, Chrome или Chromium, а его на компьютере нет. Могу сделать .docx или .html"
        )
    d = Path(tempfile.mkdtemp(prefix="mnema-pdf-"))
    try:
        src, out = d / "doc.html", d / "doc.pdf"
        src.write_text(page_html(md), encoding="utf-8")
        subprocess.run(
            [
                exe,
                "--headless=new",
                "--disable-gpu",
                "--no-pdf-header-footer",
                f"--user-data-dir={d / 'profile'}",
                f"--print-to-pdf={out}",
                src.as_uri(),
            ],
            capture_output=True,
            timeout=90,
            **OS.quiet(),
        )
        if not out.exists() or out.stat().st_size < 200:
            raise Refused("PDF не собрался. Могу сделать .docx или .html")
        return out.read_bytes()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _w(text: str, bold: bool = False, size: int = 0) -> str:
    rpr = ("<w:b/>" if bold else "") + (f'<w:sz w:val="{size}"/>' if size else "")
    runs = []
    for k, part in enumerate(re.split(r"(\*\*.+?\*\*)", text)):
        if not part:
            continue
        b = bold or (part.startswith("**") and part.endswith("**"))
        part = part.strip("*") if part.startswith("**") else part
        props = ("<w:b/>" if b else "") + (f'<w:sz w:val="{size}"/>' if size else "")
        runs.append(
            f'<w:r>{"<w:rPr>" + props + "</w:rPr>" if props else ""}<w:t xml:space="preserve">{html.escape(part)}</w:t></w:r>'
        )
    return f"<w:p>{''.join(runs) or f'<w:r><w:rPr>{rpr}</w:rPr><w:t></w:t></w:r>'}</w:p>"


def docx_bytes(md: str) -> bytes:
    body = []
    for kind, c in _blocks(md):
        if kind in ("h1", "h2", "h3"):
            body.append(_w(c, True, {"h1": 36, "h2": 30, "h3": 26}[kind]))
        elif kind == "li":
            body.append(_w("• " + c))
        elif kind == "table":
            border = (
                '<w:tblBorders>'
                + "".join(
                    f'<w:{s} w:val="single" w:sz="4" w:color="BFBFBF"/>'
                    for s in ("top", "left", "bottom", "right", "insideH", "insideV")
                )
                + "</w:tblBorders>"
            )
            rows = "".join(
                "<w:tr>" + "".join(f"<w:tc>{_w(x, k == 0)}</w:tc>" for x in r) + "</w:tr>" for k, r in enumerate(c)
            )
            body.append(f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>{border}</w:tblPr>{rows}</w:tbl>')
        else:
            body.append(_w(c))
    doc = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        + "".join(body)
        + "<w:sectPr/></w:body></w:document>"
    )
    buf = __import__("io").BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        )
        z.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        )
        z.writestr("word/document.xml", doc)
    return buf.getvalue()


def xlsx_bytes(md: str) -> bytes:
    """A table in Markdown (|…|) or CSV lines → a sheet."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    rows = next((c for k, c in _blocks(md) if k == "table"), None)
    if rows is None:
        rows = [[x.strip() for x in re.split(r"[;,\t]", line)] for line in (md or "").splitlines() if line.strip()]
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append([_num(x) for x in r])
    for cell in ws[1] if rows else []:
        cell.font = Font(bold=True)
    for col in ws.columns:
        ws.column_dimensions[col[0].column_letter].width = min(
            60, max(10, max(len(str(c.value or "")) for c in col) + 2)
        )
    buf = __import__("io").BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _num(x: str):
    s = x.replace("\u00a0", "").replace(" ", "")
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+[.,]\d+", s):
        return float(s.replace(",", "."))
    return x


# ---------------------------------------------------------------- PDF: merge, pages, rotate, split (pypdf)


def page_list(spec: str, total: int) -> list[int]:
    """«1-3, 7, 10-» → 0-based indexes in the order given. Empty or «все» → every page."""
    spec = (spec or "").strip().lower()
    if spec in ("", "все", "all"):
        return list(range(total))
    out = []
    for part in re.split(r"[,\s]+", spec):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)?\s*[-–]\s*(\d+)?", part)
        if m:
            a = int(m.group(1) or 1)
            b = int(m.group(2) or total)
            step = 1 if a <= b else -1
            idx = range(a, b + step, step)
        elif part.isdigit():
            idx = [int(part)]
        else:
            raise Refused(f"не понятно, какие страницы: «{part}» — пиши так: 1-3, 7")
        for i in idx:
            if not 1 <= i <= total:
                raise Refused(f"в файле {total} стр., страницы {i} нет")
            out.append(i - 1)
    return out


def _pdf_reader(p: Path):
    from pypdf import PdfReader

    if p.suffix.lower() != ".pdf" or not p.is_file():
        raise Refused(f"нет такого PDF: {p}")
    r = PdfReader(str(p))
    if r.is_encrypted:
        try:
            ok = r.decrypt("")
        except Exception:
            ok = 0
        if not ok:
            raise Refused(f"PDF «{p.name}» защищён паролем")
    return r


def _pdf_bytes(writer) -> bytes:
    import io

    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _edit_pdf(vault: Vault, client: str, call: dict, out: Path) -> tuple[str, str, str]:
    from pypdf import PdfWriter

    do = (call.get("do") or "").strip().lower()
    if do == "merge":
        files = [resolve(vault, f) for f in re.split(r"[;\n]+", call.get("files", "")) if f.strip()]
        if len(files) < 2:
            raise Refused("для склейки нужно два PDF или больше: files=\"путь1.pdf; путь2.pdf\"")
        w = PdfWriter()
        for f in files:
            w.append(_pdf_reader(f))
        made = [(out, _pdf_bytes(w))]
    elif do in ("pages", "rotate", "split"):
        src = resolve(vault, call.get("from", ""))
        r = _pdf_reader(src)
        total = len(r.pages)
        if do == "split":
            groups = [g for g in (call.get("pages") or "").split(";") if g.strip()]
            parts = [page_list(g, total) for g in groups] if groups else [[i] for i in range(total)]
            folder = out if not out.suffix else out.parent
            made = []
            for idx in parts:
                w = PdfWriter()
                for i in idx:
                    w.add_page(r.pages[i])
                label = f"{idx[0] + 1}" if len(idx) == 1 else f"{idx[0] + 1}-{idx[-1] + 1}"
                made.append((folder / f"{src.stem} — стр. {label}.pdf", _pdf_bytes(w)))
        else:
            w = PdfWriter()
            if do == "pages":
                for i in page_list(call.get("pages", ""), total):
                    w.add_page(r.pages[i])
            else:
                angle = int(re.sub(r"\D", "", call.get("angle") or "90") or 90)
                if angle % 90:
                    raise Refused("повернуть можно на 90, 180 или 270")
                turn = set(page_list(call.get("pages", ""), total))
                for i, pg in enumerate(r.pages):
                    w.add_page(pg)
                    if i in turn:
                        w.pages[-1].rotate(angle)
            made = [(out, _pdf_bytes(w))]
    else:
        raise Refused("edit_pdf умеет do=\"merge\", \"pages\", \"rotate\" или \"split\"")
    names = []
    for target, data in made:
        if target.suffix.lower() != ".pdf":
            raise Refused("новый файл должен быть .pdf")
        resolve(vault, str(target))  # inside the open folders
        target = _free_name(target)
        _write_bytes(vault, client, target, data, f"создан PDF {target.name}")
        names.append(str(target))
    line = f"Сделала PDF {names[0]}" if len(names) == 1 else f"Сделала {len(names)} PDF в папке {Path(names[0]).parent}"
    return "Готово:\n" + "\n".join(names), line, names[0]


# ---------------------------------------------------------------- Word and Excel: change what is there


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
DOCX_PARTS = re.compile(r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml$")


def _rezip(data: bytes, changed: dict[str, bytes]) -> bytes:
    """The same package with some parts replaced; everything else byte for byte."""
    import io

    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info, changed.get(info.filename, src.read(info.filename)))
    return buf.getvalue()


def docx_replace(data: bytes, pairs: list[tuple[str, str]]) -> tuple[bytes, int]:
    """Replace text in a Word document keeping its formatting: a phrase split over several runs (bold word inside,
    spell-check marks) is found too; the new text takes the format of where the old one began."""
    import io

    from lxml import etree

    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise Refused("файл .docx повреждён или это не документ Word") from None
    w = "{%s}" % W_NS
    path = "./w:r/w:t | ./w:hyperlink/w:r/w:t | ./w:ins/w:r/w:t | ./w:smartTag/w:r/w:t | ./w:sdt/w:sdtContent/w:r/w:t"
    changed, count = {}, 0
    for name in z.namelist():
        if not DOCX_PARTS.match(name):
            continue
        root = etree.fromstring(z.read(name))
        n_here = 0
        for para in root.iter(w + "p"):
            ts = para.xpath(path, namespaces={"w": W_NS})
            if not ts:
                continue
            for old, new in pairs:
                if not old:
                    continue
                start = 0
                while True:
                    full = "".join(t.text or "" for t in ts)
                    i = full.find(old, start)
                    if i < 0:
                        break
                    j, pos, first = i + len(old), 0, True
                    for t in ts:
                        s = t.text or ""
                        a, b = pos, pos + len(s)
                        pos = b
                        if b <= i or a >= j or (a == b):
                            continue
                        lo, hi = max(i, a) - a, min(j, b) - a
                        t.text = s[:lo] + (new if first else "") + s[hi:]
                        t.set(XML_SPACE, "preserve")
                        first = False
                    start = i + len(new)
                    n_here += 1
        if n_here:
            changed[name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
            count += n_here
    return (_rezip(data, changed) if changed else data), count


CELL_RE = re.compile(r"^\s*(?:(?:'([^']+)'|([^!=\s][^!=]*?))!)?\$?([A-Za-z]{1,3})\$?(\d{1,7})\s*=\s?(.*)$")


def xlsx_edit(p: Path, body: str, pairs: list[tuple[str, str]]) -> tuple[bytes, int]:
    """Set cells («Лист1!B3 = 1500», «B3 = текст», «C7 = =SUM(C1:C6)») and/or replace text in text cells. Formulas,
    formats and the other sheets stay. A book with charts or pictures is refused: they would be lost on saving."""
    import io

    from openpyxl import load_workbook

    with zipfile.ZipFile(p) as z:
        if any(n.startswith(("xl/charts/", "xl/drawings/", "xl/pivotTables/")) for n in z.namelist()):
            raise Refused(
                "в этой книге есть графики, картинки или сводные таблицы — при правке они пропадут. "
                "Попроси владельца поправить её в Excel или сделай новую таблицу через make_document"
            )
    wb = load_workbook(p, keep_vba=p.suffix.lower() == ".xlsm")
    n = 0
    text_part = re.sub(r"<<<.*?>>>", "", body or "", flags=re.S)
    for line in text_part.splitlines():
        if not line.strip():
            continue
        m = CELL_RE.match(line)
        if not m:
            raise Refused(f"не понятна строка «{line.strip()[:80]}» — пиши так: Лист1!B3 = 1500")
        sheet = m.group(1) or m.group(2)
        if sheet and sheet not in wb.sheetnames:
            raise Refused(f"листа «{sheet}» нет. Листы: {', '.join(wb.sheetnames)}")
        ws = wb[sheet] if sheet else wb.active
        raw = m.group(5).rstrip()
        ws[f"{m.group(3).upper()}{m.group(4)}"] = raw if raw.startswith("=") else _num(raw) if raw else None
        n += 1
    for old, new in pairs:
        if not old:
            continue
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str) and not c.value.startswith("=") and old in c.value:
                        c.value = c.value.replace(old, new)
                        n += 1
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), n
