"""Actions in the chat: the model reads and writes files and memory with the owner's word on every action."""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())

from mnema.agent import profile as P  # noqa: E402
from mnema.chat import economy as EC, engine as CH, providers as PR, tools as TL  # noqa: E402
from mnema.journal import events, undo  # noqa: E402
from mnema.memory import init_vault, remember  # noqa: E402
from mnema.vault import Vault  # noqa: E402
from hidden_topics import lock_cloud  # noqa: E402


def _vault(folder: Path | None = None) -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    PR.save(v, "openai", models=["m1"], key="sk-test-0000000000000000")
    P.save(v, {"tools_ask": True})
    if folder:
        P.save(v, {"tool_folders": [str(folder)]})
    return v


class Script:
    """A fake model: each call answers with the next reply; records what it was sent."""

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def __call__(self, vault, pid, model, system, messages, stop=None, usage=None, meta=None, **kw):
        self.seen.append((system, [dict(m) for m in messages]))
        yield self.replies.pop(0) if self.replies else "Готово."


class Owner:
    """Answers the permission card in a thread, like a click: yes | no | always."""

    def __init__(self, cid_box, choices):
        self.cid_box, self.choices, self.asked = cid_box, list(choices), []
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        end = time.time() + 20
        while time.time() < end and self.choices:
            for cid, g in list(CH._gen.items()):
                p = g.get("pending")
                if p:
                    self.asked.append(p["what"])
                    CH.answer_action(cid, p["id"], self.choices.pop(0))
            time.sleep(0.05)


class ActionsTest(unittest.TestCase):
    def setUp(self):
        self.old = PR.stream
        self.work = Path(tempfile.mkdtemp())

    def tearDown(self):
        PR.stream = self.old

    def _send(self, v, text, script, choices, cid=""):
        PR.stream = script
        owner = Owner(None, choices)
        r = CH.send(v, text, cid=cid, model="openai:m1", learn=False, sync=True)
        return r, owner

    def test_a_file_is_made_after_yes_and_the_model_goes_on(self):
        v = _vault(self.work)
        target = self.work / "план.md"
        s = Script(f'Сделаю.\n```mnema write_file path="{target}"\n# План\n- шаг один\n```', "Создала план.")
        r, owner = self._send(v, "Сделай план в файле", s, ["yes"])
        self.assertTrue(target.exists())
        self.assertIn("шаг один", target.read_text(encoding="utf-8"))
        self.assertIn("создать файл", owner.asked[0])
        self.assertIn("[Результат действия от Mnemai]", s.seen[1][1][-1]["text"])
        msgs = CH.load_chat(v, r["chat"])["messages"]
        self.assertTrue(any(m.get("kind") == "action" and "Создала файл" in m["text"] for m in msgs))
        self.assertEqual(msgs[-1]["text"], "Создала план.")
        self.assertNotIn("```mnema", "".join(m.get("text", "") for m in msgs))

    def test_the_block_is_never_shown_while_it_streams(self):
        CH._gen["aaaabbbbcccc"] = {
            "text": 'Сделаю.\n```mnema write_file path="x.md"\nтекст',
            "done": False,
            "error": "",
            "phase": "пишу",
            "stop": False,
        }
        self.assertEqual(CH.state("aaaabbbbcccc")["text"], "Сделаю.")

    def test_words_before_the_action_come_first(self):
        v = _vault(self.work)
        target = self.work / "порядок.md"
        s = Script(f'Сделаю.\n```mnema write_file path="{target}"\nтекст\n```', "Готово.")
        r, _ = self._send(v, "Сделай файл", s, ["yes"])
        kinds = [
            (m.get("kind", ""), m.get("text", "")[:7])
            for m in CH.load_chat(v, r["chat"])["messages"]
            if m["role"] == "assistant"
        ]
        self.assertEqual([k for k, _ in kinds], ["", "action", ""])
        self.assertEqual(kinds[0][1], "Сделаю.")

    def test_model_names_read_well(self):
        from mnema.chat.consortium import speaker_name

        self.assertEqual(speaker_name("anthropic:claude-sonnet-4-5"), "Claude Sonnet 4.5")
        self.assertEqual(speaker_name("anthropic:claude-opus-4-1"), "Claude Opus 4.1")

    def test_no_means_nothing_happens(self):
        v = _vault(self.work)
        target = self.work / "не надо.md"
        s = Script(f'```mnema write_file path="{target}"\nтекст\n```', "Хорошо, не делаю.")
        r, _ = self._send(v, "Сделай файл", s, ["no"])
        self.assertFalse(target.exists())
        self.assertIn("не разрешил", s.seen[1][1][-1]["text"])

    def test_yes_for_this_conversation_asks_once(self):
        v = _vault(self.work)
        a, b = self.work / "a.md", self.work / "b.md"
        s = Script(f'```mnema write_file path="{a}"\nА\n```', f'```mnema write_file path="{b}"\nБ\n```', "Оба готовы.")
        r, owner = self._send(v, "Два файла", s, ["always"])
        time.sleep(0.3)
        self.assertTrue(a.exists() and b.exists())
        self.assertEqual(len(owner.asked), 1)

    def test_outside_the_open_folders_is_refused(self):
        v = _vault(self.work)
        elsewhere = Path(tempfile.mkdtemp()) / "x.md"
        with self.assertRaises(TL.Refused):
            TL.resolve(v, str(elsewhere))
        with self.assertRaises(TL.Refused):
            TL.resolve(v, str(v.root / ".mnema" / "token"))

    def test_a_hidden_note_is_read_under_the_rules_of_the_ai(self):
        v = _vault()
        lock_cloud(v)
        remember(v, "MONEYREAD долг 900 тысяч", "card:Деньги #money")
        remember(v, "OPENREAD теннис", "card:Деньги")
        p = v.root / "70 Memory" / "Cards" / "Деньги.md"
        text, _, _ = TL.run(v, {"tool": "read_file", "path": str(p)}, "chatgpt")
        self.assertNotIn("MONEYREAD", text)
        text, _, _ = TL.run(v, {"tool": "read_file", "path": str(p)}, "local")
        self.assertIn("MONEYREAD", text)

    def test_documents_pdf_docx_xlsx(self):
        v = _vault(self.work)
        md = "# Отчёт\n\nИтоги квартала.\n\n| Статья | Сумма |\n|---|---|\n| Аренда | 100000 |\n"
        TL.run(v, {"tool": "make_document", "path": str(self.work / "r.docx"), "body": md})
        with zipfile.ZipFile(self.work / "r.docx") as z:
            self.assertIn("Аренда", z.read("word/document.xml").decode("utf-8"))
        TL.run(v, {"tool": "make_document", "path": str(self.work / "r.xlsx"), "body": md})
        from openpyxl import load_workbook

        ws = load_workbook(self.work / "r.xlsx").active
        self.assertEqual(ws["B2"].value, 100000)
        if TL.edge_exe():
            TL.run(v, {"tool": "make_document", "path": str(self.work / "r.pdf"), "body": md})
            self.assertTrue((self.work / "r.pdf").read_bytes().startswith(b"%PDF"))
        TL.run(v, {"tool": "make_document", "path": str(self.work / "r.docx"), "body": md})
        self.assertTrue((self.work / "r (2).docx").exists())  # never overwrites a document

    def test_every_write_is_undone_from_history(self):
        v = _vault(self.work)
        f = self.work / "заметка.txt"
        f.write_text("было\n", encoding="utf-8")
        TL.run(v, {"tool": "edit_file", "path": str(f), "body": "<<<\nбыло\n===\nстало\n>>>"})
        self.assertIn("стало", f.read_text(encoding="utf-8"))
        undo(v, events(v, 5)[0]["id"])
        self.assertEqual(f.read_text(encoding="utf-8"), "было\n")
        new = self.work / "новый.md"
        TL.run(v, {"tool": "write_file", "path": str(new), "body": "текст"})
        undo(v, events(v, 5)[0]["id"])
        self.assertFalse(new.exists())
        note = v.root / "40 Заметка.md"
        TL.run(v, {"tool": "write_file", "path": str(note), "body": "в памяти"})
        undo(v, events(v, 5)[0]["id"])
        self.assertFalse(note.exists())

    def test_by_default_nothing_is_asked(self):
        v = _vault(self.work)
        P.save(v, {"tools_ask": False})
        target = self.work / "сразу.md"
        s = Script(f'```mnema write_file path="{target}"\nтекст\n```', "Готово.")
        r, owner = self._send(v, "Сделай файл", s, [])
        self.assertTrue(target.exists())
        self.assertEqual(owner.asked, [])
        self.assertFalse(P.DEFAULT["tools_ask"])

    def test_switched_off_means_no_rule_and_no_action(self):
        v = _vault(self.work)
        P.save(v, {"tools": False})
        target = self.work / "x.md"
        s = Script(f'```mnema write_file path="{target}"\nтекст\n```')
        self._send(v, "Сделай файл", s, [])
        self.assertFalse(target.exists())
        self.assertNotIn("Действия на компьютере", s.seen[0][0])

    def test_prompt_tells_the_model_about_the_terminal_only_when_it_is_on(self):
        v = _vault(self.work)
        on = Script("Готово.")
        PR.stream = on
        CH.send(v, "привет", model="openai:m1", learn=False, sync=True)
        self.assertIn("run_command", on.seen[0][0])
        self.assertIn("ЕСТЬ доступ к компьютеру", on.seen[0][0])
        P.save(v, {"pc_access": False})
        off = Script("Готово.")
        PR.stream = off
        CH.send(v, "привет ещё", model="openai:m1", learn=False, sync=True)
        self.assertNotIn("run_command", off.seen[0][0])

    @unittest.skipIf(os.name == "nt", "the checked program is a POSIX shell script")
    def test_open_app_launches_a_program(self):
        v = _vault(self.work)
        marker = self.work / "opened-marker"
        app = self.work / "mnema-test-app"
        app.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
        app.chmod(0o755)
        old = os.environ["PATH"]
        os.environ["PATH"] = str(self.work) + os.pathsep + old
        try:
            text, line, _ = TL.run(v, {"tool": "open_app", "name": "mnema-test-app"})
        finally:
            os.environ["PATH"] = old
        self.assertIn("Открыла программу", text)
        self.assertIn("mnema-test-app", line)
        for _ in range(30):
            if marker.exists():
                break
            time.sleep(0.1)
        self.assertTrue(marker.exists())

    def test_open_app_says_what_is_installed(self):
        v = _vault(self.work)
        with self.assertRaises(TL.Refused):
            TL.run(v, {"tool": "open_app", "name": "definitely-not-installed-app-xyz"})

    def test_terminal_runs_and_the_model_gets_the_output(self):
        v = _vault(self.work)
        s = Script('Проверю систему.\n```mnema run_command command="echo mnema-pc-ok"\n```', 'Команда сработала.')
        r, owner = self._send(v, "Проверь терминал", s, ["yes"])
        self.assertTrue(any("терминал" in w or "команд" in w for w in owner.asked))
        # the result comes back to the model, and a chat-title call may race in after it: look at every call
        self.assertTrue(
            any("mnema-pc-ok" in str(messages) for _, messages in s.seen),
            "the command output must reach the model",
        )
        msgs = CH.load_chat(v, r["chat"])["messages"]
        action = next(m for m in msgs if m.get("kind") == "action")
        self.assertIn("mnema-pc-ok", action.get("detail") or "")  # the full command/result lives in the hover table
        self.assertEqual(action.get("text"), "Выполнила команду")  # but the chat line is short
        self.assertTrue(any(e["action"] == "exec" for e in events(v, 30)))  # and it is in the journal

    def test_a_missing_program_is_an_answer_not_a_failure(self):
        v = _vault(self.work)
        s = Script('Проверю.\n```mnema run_command command="command -v definitely-not-installed-xyz"\n```', "Готово.")
        r, _ = self._send(v, "Проверь программу", s, ["yes"])
        msgs = CH.load_chat(v, r["chat"])["messages"]
        action = next(m for m in msgs if m.get("kind") == "action")
        self.assertNotIn("failed", action)  # a diagnostic check that found nothing is not a red error
        self.assertIn("definitely-not-installed-xyz", action.get("text") or "")

    def test_a_two_letter_fragment_is_not_shown_as_an_answer(self):
        v = _vault(self.work)
        s = Script('Пр\n```mnema run_command command="echo ok"\n```', "Готово.")
        r, _ = self._send(v, "Проверь сеть", s, ["yes"])
        msgs = CH.load_chat(v, r["chat"])["messages"]
        self.assertFalse(any((m.get("text") or "").strip() == "Пр" for m in msgs))

    def test_action_results_reach_the_model_on_the_next_turn(self):
        chat = {
            "messages": [
                {"role": "user", "text": "Проверь сеть"},
                {"role": "assistant", "text": "Проверю."},
                {
                    "role": "assistant",
                    "kind": "action",
                    "text": "Проверила сеть",
                    "command": "curl -sS https://ya.ru",
                    "detail": "Выполнила команду: curl -sS https://ya.ru → HTTP 302",
                },
            ]
        }
        msgs, _, _ = EC.build_history(chat, "Проверь сеть")
        joined = "\n".join(m["text"] for m in msgs)
        self.assertIn("curl", joined)  # the next model sees what was actually run
        self.assertIn("HTTP 302", joined)  # and what came back
        self.assertEqual(msgs[0]["role"], "user")  # order is not lost

    def test_the_model_is_told_its_own_name(self):
        v = _vault(self.work)
        s = CH.system_prompt(v, "openrouter", log=False, model="openai/gpt-6-astra")
        self.assertIn("openai/gpt-6-astra", s)
        self.assertIn("OpenRouter", s)

    def test_system_probes_with_nonzero_code_are_not_failed(self):
        from mnema.chat.engine import _action_view

        for cmd in ("df -h /", "free -m", "ps aux", "nproc"):
            view = _action_view(
                {"tool": "run_command", "command": cmd},
                "Проверила компьютер",
                "",
                "[код 1 · 0.2 с · /]\n[вывод]\nполезный вывод",
            )
            self.assertNotIn("failed", view)
            self.assertEqual(view["text"], "Проверила компьютер")
        view = _action_view(
            {"tool": "run_command", "command": "uname -a"}, "Проверила систему", "", "[код 1 · 0.2 с · /]\n[вывод]\n"
        )
        self.assertNotIn("failed", view)
        self.assertEqual(view["text"], "Проверила систему")

    def test_a_real_install_failure_is_still_failed(self):
        from mnema.chat.engine import _action_view

        view = _action_view(
            {"tool": "run_command", "command": "apt install nmap"}, "apt", "", "[код 100 · 2 с · /]\n[вывод]\n"
        )
        self.assertTrue(view["failed"])  # установка с ненулевым кодом — по-прежнему ошибка

    def test_a_failed_ping_is_not_a_red_error(self):
        if not shutil.which("ping"):
            self.skipTest("ping is not installed here")
        v = _vault(self.work)
        s = Script('Проверю.\n```mnema run_command command="ping -c 1 -W 1 192.0.2.1"\n```', "Готово.")
        r, _ = self._send(v, "Проверь сеть", s, ["yes"])
        msgs = CH.load_chat(v, r["chat"])["messages"]
        action = next(m for m in msgs if m.get("kind") == "action")
        self.assertNotIn("failed", action)  # the check ran; «no reply» is an answer, not a broken action
        self.assertIn("Проверила сеть", action.get("text") or "")

    def test_a_bundle_of_checks_is_not_a_failure(self):
        v = _vault(self.work)
        s = Script(
            'Проверю.\n```mnema run_command command="( command -v arimong; ls -d /definitely-not-here 2>/dev/null )"\n```',
            "Нечего удалять.",
        )
        r, _ = self._send(v, "Удали arimong", s, ["yes"])
        msgs = CH.load_chat(v, r["chat"])["messages"]
        action = next(m for m in msgs if m.get("kind") == "action")
        self.assertNotIn("failed", action)  # the check found nothing; that is an answer, not a crash
        self.assertIn("arimong", action.get("text") or "")

    def test_mcp_tools_can_be_called_from_a_plan_action(self):
        call = TL.parse('```mnema mcp_call name="clients_list"\n{}\n```')
        self.assertEqual(call["tool"], "mcp_call")
        self.assertEqual(call["name"], "clients_list")
        direct = TL.parse('```mnema memory_context\n{"part": 0}\n```')
        self.assertEqual(direct["tool"], "mcp_call")
        self.assertEqual(direct["name"], "memory_context")
        self.assertEqual(direct["args"], {"part": 0})
        v = _vault()
        text, line, _ = TL.run(v, call)
        self.assertIn("local", text)  # the real MCP server answered
        self.assertIn("MCP", line)

    def test_mcp_smoke_is_one_deterministic_action(self):
        call = TL.parse("```mnema mcp_smoke\n```")
        self.assertEqual(call["tool"], "mcp_smoke")
        v = _vault()
        with patch("mnema.chat.mcpsmoke.run", lambda vault: "| инструмент | результат |\n| memory_context | ok |"):
            text, line, _ = TL.run(v, call)
        self.assertIn("memory_context", text)
        self.assertIn("все инструменты", line)

    def test_readonly_mcp_smoke_is_one_action(self):
        call = TL.parse("```mnema mcp_smoke_readonly\n```")
        self.assertEqual(call["tool"], "mcp_smoke_readonly")
        v = _vault()
        with patch("mnema.chat.mcpsmoke.run_readonly", lambda vault: "| memory_context | ok |"):
            text, line, _ = TL.run(v, call)
        self.assertIn("memory_context", text)
        self.assertIn("все инструменты", line)

    def test_all_write_smoke_switches_the_safe_sweep_to_writes(self):
        call = TL.parse("```mnema mcp_smoke_all\n```")
        self.assertEqual(call["tool"], "mcp_smoke_all")
        v = _vault()
        seen = {}

        def fake_sweep(vault, allow_writes=False):
            seen["w"] = allow_writes
            return "| memory_remember | ok |"

        with patch("mnema.chat.mcpsmoke.run_readonly", fake_sweep):
            text, line, _ = TL.run(v, call)
        self.assertTrue(seen.get("w"))
        self.assertIn("memory_remember", text)

    def test_credentials_are_not_available_through_mcp_paths(self):
        self.assertTrue(TL.sensitive_path("~/.ssh/id_rsa"))
        self.assertTrue(TL.sensitive_path("~/.aws/credentials"))
        self.assertFalse(TL.sensitive_path("/tmp/mnemai-mcp-smoke-test/notes.txt"))

    def test_mcp_desktop_control_still_needs_the_owner(self):
        v = _vault()
        call = TL.parse('```mnema mcp_call name="pc_click"\n{"x": 1, "y": 2}\n```')
        text, line, _ = TL.run(v, call)
        self.assertIn("разрешение", text)
        self.assertIn("разрешение", line)

    def test_a_russian_command_prefix_is_not_part_of_the_shell_command(self):
        call = TL.parse("```mnema команда: echo mnema-ru-ok\n```")
        self.assertEqual(call["command"], "echo mnema-ru-ok")
        v = _vault(self.work)
        text, _, _ = TL.run(v, {"tool": "run_command", "command": call["command"]})
        self.assertIn("mnema-ru-ok", text)

    @unittest.skipIf(os.name == "nt", "the fake sudo helper is a POSIX shell script")
    def test_sudo_gets_a_gui_askpass_without_a_terminal(self):
        v = _vault(self.work)
        bindir = self.work / "bin"
        bindir.mkdir(exist_ok=True)
        fake = bindir / "sudo"
        marker = self.work / "sudo-env.txt"
        fake.write_text(
            '#!/bin/sh\nprintf "%s|%s" "$SUDO_ASKPASS" "$SUDO_ASKPASS_REQUIRE" > "$MNEMA_SUDO_MARK"\n', encoding="utf-8"
        )
        fake.chmod(0o755)
        old_path, old_mark = os.environ["PATH"], os.environ.get("MNEMA_SUDO_MARK")
        os.environ["PATH"] = str(bindir) + os.pathsep + old_path
        os.environ["MNEMA_SUDO_MARK"] = str(marker)
        try:
            # a login shell on macOS rebuilds PATH (path_helper): the fake sudo goes back on PATH inside the command
            command = f"PATH='{bindir}':$PATH sudo -n true"
            text, _, _ = TL.run(v, {"tool": "run_command", "command": command})
        finally:
            os.environ["PATH"] = old_path
            if old_mark is None:
                os.environ.pop("MNEMA_SUDO_MARK", None)
            else:
                os.environ["MNEMA_SUDO_MARK"] = old_mark
        self.assertIn("0", text)
        self.assertIn("sudo-askpass.sh|force", marker.read_text(encoding="utf-8"))

    def test_terminal_can_be_switched_off(self):
        v = _vault(self.work)
        P.save(v, {"pc_access": False})
        s = Script('```mnema run_command command="echo nope"\n```')
        r, owner = self._send(v, "Запусти", s, ["yes"])  # tools_ask is on: answer the card, then it is refused
        msgs = CH.load_chat(v, r["chat"])["messages"]
        self.assertTrue(any("терминал выключен" in (m.get("text") or "") for m in msgs))

    def test_terminal_timeout_stops_the_command(self):
        v = _vault(self.work)
        command = f'"{sys.executable}" -c "import time; time.sleep(3)"'
        s = Script('Проверю таймаут.\n```mnema run_command timeout="1"\n' + command + '\n```', 'Остановила.')
        r, owner = self._send(v, "Запусти долгую команду", s, ["yes"])
        msgs = CH.load_chat(v, r["chat"])["messages"]
        self.assertTrue(any("таймаут" in (m.get("text") or "").lower() for m in msgs))

    @unittest.skipIf(os.name == "nt", "the fake package manager is a POSIX shell script")
    def test_installing_never_opens_a_terminal_even_when_asked(self):
        v = _vault(self.work)
        bindir = self.work / "bin-install"
        bindir.mkdir()
        fake = bindir / "dnf"
        fake.write_text('#!/bin/sh\necho "fake-install-ok"\n', encoding="utf-8")
        fake.chmod(0o755)
        old_path = os.environ["PATH"]
        os.environ["PATH"] = str(bindir) + os.pathsep + old_path
        try:
            command = f"PATH='{bindir}':$PATH dnf install -y nmap"
            with patch.object(TL, "_run_in_terminal", side_effect=AssertionError("installs run in the chat")):
                text, line, _ = TL.run(v, {"tool": "run_command", "command": command, "terminal": True})
        finally:
            os.environ["PATH"] = old_path
        self.assertIn("fake-install-ok", text)

    @unittest.skipIf(os.name == "nt", "printf is a POSIX shell command")
    def test_the_chat_sees_the_output_while_the_command_runs(self):
        v = _vault(self.work)
        got: list[str] = []
        TL.run(
            v,
            {"tool": "run_command", "command": "printf 'first-line\\nsecond-line\\n'", "progress": got.append},
        )
        blob = "".join(got)
        self.assertIn("first-line", blob)
        self.assertIn("second-line", blob)

    def test_a_file_action_accepts_file_as_the_path(self):
        v = _vault(self.work)
        target = v.root / "00 Inbox" / "alias.md"
        TL.run(v, {"tool": "write_file", "file": str(target), "body": "привет"})
        self.assertIn("привет", target.read_text(encoding="utf-8"))

    def test_a_missing_path_is_explained_with_the_shape_to_use(self):
        v = _vault(self.work)
        with self.assertRaises(TL.Refused) as ctx:
            TL.run(v, {"tool": "write_file", "body": "x"})
        self.assertIn('path="', str(ctx.exception))

    @unittest.skipIf(os.name == "nt", "sleep is a POSIX program")
    def test_stop_stops_the_command_itself(self):
        v = _vault(self.work)
        stop = {"now": False}
        timer = threading.Timer(0.5, lambda: stop.__setitem__("now", True))
        timer.start()
        started = time.time()
        try:
            text, line, _ = TL.run(v, {"tool": "run_command", "command": "sleep 20", "stop": lambda: stop["now"]})
        finally:
            timer.cancel()
        took = time.time() - started
        self.assertLess(took, 6, "the command must not keep running after «Стоп»")
        self.assertIn("остановлена", text)
        self.assertIn("Остановила команду", line)

    def test_the_window_sees_the_running_command(self):
        CH._gen["aaaabbbbcccc"] = {
            "text": "",
            "done": False,
            "error": "",
            "phase": "делаю",
            "stop": False,
            "run": {"command": "dnf install -y nmap", "tail": "downloading"},
        }
        try:
            st = CH.state("aaaabbbbcccc")
        finally:
            CH._gen.pop("aaaabbbbcccc", None)
        self.assertEqual(st["run"]["tail"], "downloading")


if __name__ == "__main__":
    unittest.main()
