"""Облачные ИИ читают inbox и notes по умолчанию (запись не расширяется); мягкая миграция клиентов:
если владелец ничего не правил вручную, старые дефолты дополняются inbox/notes."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("MNEMA_HOME", tempfile.mkdtemp())  # never touch the real home
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mnema.chat.tools import Refused, _read_note  # noqa: E402
from mnema.clients import get_client, load_clients, save_clients  # noqa: E402
from mnema.memory import init_vault  # noqa: E402
from mnema.vault import INBOX, RULES, Vault  # noqa: E402

CLOUD = ("chatgpt", "opencode", "gemini", "openrouter", "deepseek", "yandex")


def _vault() -> Vault:
    v = Vault(Path(tempfile.mkdtemp()))
    init_vault(v)
    return v


class CloudScopes(unittest.TestCase):
    def test_cloud_clients_read_inbox_and_notes_by_default(self):
        v = _vault()
        cl = load_clients(v)
        for cid in CLOUD:
            self.assertIn("inbox", cl[cid].scopes, cid)
            self.assertIn("notes", cl[cid].scopes, cid)
        # запись не расширяется: по-прежнему только inbox
        self.assertEqual(cl["chatgpt"].write_scopes, ["inbox"])
        self.assertEqual(cl["openrouter"].write_scopes, ["inbox"])

    def test_reading_the_inbox_note_is_allowed_by_default(self):
        v = _vault()
        v.write_raw(INBOX, "---\ntitle: Inbox\n---\nфакты из входящих")
        text = _read_note(v, INBOX, "openrouter")
        self.assertIn("факты из входящих", text)

    def test_an_explicitly_denied_scope_stays_denied(self):
        v = _vault()
        cl = load_clients(v)
        cl["chatgpt"].scopes = ["profile"]  # владелец убрал rules вручную
        save_clients(v, cl)
        v.write_raw(RULES, "---\ntitle: Rules\n---\nправило для ИИ")
        with self.assertRaises(Refused):
            _read_note(v, RULES, "chatgpt")

    def test_old_file_with_untouched_cloud_scopes_migrates(self):
        v = _vault()
        f = v.service / "clients.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(
            json.dumps(
                [
                    {
                        "id": "chatgpt",
                        "name": "ChatGPT",
                        "scopes": ["profile", "rules", "projects", "cards", "decisions"],
                        "layout": 2,
                    },
                    {"id": "openrouter", "name": "OpenRouter", "scopes": ["profile", "projects"], "layout": 2},
                ]
            ),
            encoding="utf-8",
        )
        cl = load_clients(v)
        self.assertIn("inbox", cl["chatgpt"].scopes)  # старый дефолт → мягкая миграция добавила inbox/notes
        self.assertIn("notes", cl["chatgpt"].scopes)
        self.assertNotIn("inbox", cl["openrouter"].scopes)  # владелец правил вручную — не трогаем
        self.assertTrue(get_client(v, "openrouter").allows("profile"))


if __name__ == "__main__":
    unittest.main()
