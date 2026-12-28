"""Cross-platform checks for byte streams, including hosts without SSH or Tk."""
import io
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from teralink import remote, tasks  # noqa: E402
from teralink.logcodec import LogDecoder  # noqa: E402
from teralink.model import AppData, Connection, Step, Task  # noqa: E402


class LogCodecTests(unittest.TestCase):
    def test_automatic_recognition_does_not_require_a_japanese_locale(self):
        for system in ("cp1252", "gbk", "utf-8", "cp932"):
            with mock.patch("locale.getpreferredencoding", return_value=system):
                for codec, text in (("cp932", "①㈱髙﨑"), ("cp932", "ｶﾀｶﾅ"),
                                    ("shift_jis", "正常終了"), ("shift_jis", "エラー"),
                                    ("euc_jp", "ﾃｽﾄ"), ("euc_jp", "ユーザー登録"),
                                    ("utf-8-sig", "日文と中文🎉")):
                    with self.subTest(system=system, codec=codec, text=text):
                        lines = []
                        LogDecoder(lines.append, local=True).line(text.encode(codec))
                        self.assertEqual(lines[-1], "  " + text)

    def test_system_mode_and_chinese_local_fallback(self):
        with mock.patch("locale.getpreferredencoding", return_value="cp936"):
            for mode in ("auto", "system"):
                lines = []
                LogDecoder(lines.append, mode, local=True).line("中文输出".encode("gbk"))
                self.assertEqual(lines[-1], "  中文输出")

    def test_manual_mode_does_not_guess_and_preserves_invalid_bytes(self):
        with self.assertRaises(ValueError):
            LogDecoder(self.fail, "not-an-encoding")
        lines = []
        decoder = LogDecoder(lines.append, "shift_jis")
        decoder.line(b"\x81\x60")
        decoder.line(b"prefix \x82")
        decoder.line(b"\x82")
        self.assertEqual(lines[0], "  \u301c")
        self.assertEqual(lines[-2:], [r"  prefix \x82", r"  \x82"])
        self.assertEqual(sum("无法解码" in line for line in lines), 1)

    def test_decode_complete_lines_and_report_each_codec_once(self):
        lines = []
        raw = ("開始\r\n終了\n".encode("cp932") + b"\n" +
               "日本語のテストです。\n".encode("euc_jp") + "終了".encode("utf-8"))
        LogDecoder(lines.append).pump(io.BytesIO(raw))
        self.assertEqual([line for line in lines if "日志解码" not in line],
                         ["  開始", "  終了", "  ", "  日本語のテストです。", "  終了"])
        self.assertEqual(sum("日志解码" in line for line in lines), 3)

    def test_runner_passes_local_override_to_a_real_subprocess(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "sample.py"), "w", encoding="ascii") as handle:
                handle.write("import sys; sys.stdout.buffer.write(bytes.fromhex('8160'))")
            command = '"%s" sample.py' % sys.executable
            task = Task(name="local", steps=[Step(command=command, cwd=folder, log_encoding=codec)
                                             for codec in ("shift_jis", "cp932")])
            lines = []
            runner = tasks.Runner(AppData(), lines.append, self.fail)
            self.assertTrue(runner.run(task), lines)
            self.assertEqual([line for line in lines if line in ("  \u301c", "  \uff5e")], ["  \u301c", "  \uff5e"])

    def test_paramiko_split_multibyte_character_and_sudo_marker(self):
        session = object.__new__(remote.ParamikoSession)
        session.connection = Connection(log_encoding="cp932")
        session.client = mock.Mock()
        channel = session.client.get_transport().open_session.return_value
        marker = remote.SUDO_PROMPT.encode()
        data = "正常終了\n髙橋".encode("cp932")
        pieces = [marker[:5], marker[5:] + data[:1], data[1:-1], data[-1:]]
        channel.recv_ready.side_effect = [True] * len(pieces) + [False, False]
        channel.recv.side_effect = pieces
        channel.exit_status_ready.return_value = True
        channel.recv_exit_status.return_value = 0
        lines = []
        self.assertEqual(session.run("whoami", lines.append, threading.Event(), "test-only"), 0)
        self.assertEqual(lines, ["$ sudo whoami", "  正常終了", "  髙橋"])
        channel.sendall.assert_called_once_with(b"test-only\n")

    def test_openssh_inherits_connection_unless_overridden(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"TERALINK_DATA_DIR": folder}):
            session = remote.OpenSshSession(Connection(log_encoding="shift_jis"))
            for mode, expected in (("", "\u301c"), ("cp932", "\uff5e"), ("auto", "\uff5e")):
                lines = []
                process = mock.Mock(stdout=io.BytesIO(b"\x81\x60"), returncode=0)
                process.poll.return_value = 0
                with mock.patch.object(subprocess, "Popen", return_value=process):
                    self.assertEqual(session.run("cat app.log", lines.append, threading.Event(), log_encoding=mode), 0)
                self.assertEqual(lines[-1], "  " + expected)
