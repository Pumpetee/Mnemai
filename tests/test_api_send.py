"""Окно закрыли, пока ответ шёл: это не ошибка приложения и не должно печатать трейсбек."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mnema import api as A  # noqa: E402


class BrokenPipe(unittest.TestCase):
    def test_write_after_the_window_closed_is_silent(self):
        stream = mock.Mock()
        stream.write.side_effect = BrokenPipeError(32, "Broken pipe")
        A.safe_write(stream, b"{}")  # не должно бросить

    def test_normal_write_reaches_the_stream(self):
        stream = mock.Mock()
        A.safe_write(stream, b'{"ok": true}')
        stream.write.assert_called_once_with(b'{"ok": true}')


if __name__ == "__main__":
    unittest.main()
