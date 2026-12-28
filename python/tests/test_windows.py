"""Windows-only checks: real DPAPI, the secure named pipe, RDP profile writing, Tera Term detection and real Tk.

Run on a Windows machine or the windows-latest CI runner. Skipped elsewhere.
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

WINDOWS = os.name == "nt"


@unittest.skipUnless(WINDOWS, "Windows only")
class DpapiTests(unittest.TestCase):
    def test_roundtrip_and_rdp_format(self):
        from teralink import vault
        protected = vault.protect("pässwörd 密码")
        self.assertEqual(vault.unprotect(protected), "pässwörd 密码")
        hex_value = vault.to_rdp_password(protected)
        self.assertRegex(hex_value, r"^[0-9A-F]+$")
        self.assertEqual(len(hex_value) % 2, 0)
        with self.assertRaises(ValueError):
            vault.unprotect("not base64!")
        with self.assertRaises(OSError):
            vault.unprotect("QUJD")  # valid base64, not a DPAPI blob


@unittest.skipUnless(WINDOWS, "Windows only")
class PipeTests(unittest.TestCase):
    def test_payload_reaches_child_and_pid_matches(self):
        from teralink import winpipe
        self.assertRegex(winpipe.current_user_sid(), r"^S-1-5-")
        name = "TeraLink-" + os.urandom(16).hex()
        pipe = winpipe.SecureOutboundPipe(name)
        try:
            pipe.start_accept()
            reader = ("import sys\nwith open(r'\\\\.\\pipe\\%s', 'rb') as h:\n"
                      "    sys.stdout.write(h.readline().decode())\n" % name)
            child = subprocess.Popen([sys.executable, "-c", reader], stdout=subprocess.PIPE)
            self.assertTrue(pipe.connected.wait(15), "child never connected")
            self.assertIsNone(pipe.error)
            self.assertEqual(pipe.client_pid(), child.pid)
            pipe.write(bytearray(b"hello pipe\r\n"))
            out, _ = child.communicate(timeout=15)
            self.assertEqual(out.decode().strip(), "hello pipe")
        finally:
            pipe.close()

    def test_close_without_client_does_not_hang(self):
        from teralink import winpipe
        pipe = winpipe.SecureOutboundPipe("TeraLink-" + os.urandom(16).hex())
        pipe.start_accept()
        started = time.monotonic()
        pipe.close()
        self.assertLess(time.monotonic() - started, 5)

    def test_second_instance_with_same_name_is_refused(self):
        from teralink import winpipe
        name = "TeraLink-" + os.urandom(16).hex()
        first = winpipe.SecureOutboundPipe(name)
        try:
            with self.assertRaises(OSError):
                winpipe.SecureOutboundPipe(name)
        finally:
            first.start_accept()
            first.close()


@unittest.skipUnless(WINDOWS, "Windows only")
class RdpLaunchTests(unittest.TestCase):
    def test_launch_writes_utf16_profile_with_encrypted_password(self):
        from teralink import rdp, vault
        from teralink.model import Connection
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"TERALINK_DATA_DIR": folder}), \
                mock.patch("subprocess.Popen") as popen:
            c = Connection(name="d", kind="rdp", host="pc.example.com", port=3389, username="CORP\\me",
                           protected_password=vault.protect("secret"))
            rdp.launch(c)
            args = popen.call_args[0][0]
            self.assertTrue(args[0].lower().endswith("mstsc.exe"))
            with open(args[1], "rb") as handle:
                raw = handle.read()
            self.assertTrue(raw.startswith(b"\xff\xfe"), "mstsc expects UTF-16LE with BOM")
            text = raw.decode("utf-16")
            self.assertIn("full address:s:pc.example.com:3389", text)
            self.assertRegex(text, r"password 51:b:[0-9A-F]{100,}")
            self.assertNotIn("secret", text)
            rdp.forget(c.id)
            self.assertFalse(os.path.exists(args[1]))


def _screenshot(name):
    """Best effort: keep a picture of the desktop (e.g. a Tera Term error dialog) for the CI artifact."""
    try:
        from PIL import ImageGrab
        folder = os.path.join(os.path.dirname(__file__), "..", "screenshots")
        os.makedirs(folder, exist_ok=True)
        ImageGrab.grab(all_screens=True).save(os.path.join(folder, "fail-%s.png" % name))
    except Exception:
        pass


def _teraterm_path():
    from teralink import teraterm
    return os.environ.get("TERALINK_TEST_TERATERM") or teraterm.find_executable()


@unittest.skipUnless(WINDOWS, "Windows only")
class TeraTermDetectionTests(unittest.TestCase):
    def test_find_and_validate_if_installed(self):
        from teralink import teraterm
        path = _teraterm_path()
        if not path:
            self.skipTest("Tera Term not installed")
        major = teraterm._file_major_version(path)
        if major is not None and major < 5:
            with self.assertRaisesRegex(ValueError, "5.x"):
                teraterm.validate_executable(path)
            self.skipTest("Tera Term %d.x installed; 5.x is required" % major)
        teraterm.validate_executable(path)

    def test_rejects_other_programs(self):
        from teralink import teraterm
        with self.assertRaises(ValueError):
            teraterm.validate_executable(sys.executable)


@unittest.skipUnless(WINDOWS, "Windows only")
class TeraTermMacroTests(unittest.TestCase):
    """Real ttpmacro + ttermpro: the macro attaches over DDE and reads the connect command from our pipe.

    The target port is closed, so the login itself fails; what is verified is the secret hand-over.
    """

    def test_macro_receives_command_through_pipe(self):
        self._run_macro(tempfile.mkdtemp())

    def test_macro_works_from_a_non_ascii_folder_with_spaces(self):
        # Company PCs often have Japanese/Chinese user names: %LOCALAPPDATA% then contains non-ASCII text.
        self._run_macro(os.path.join(tempfile.mkdtemp(), "ユーザー 用户 data"))

    def _run_macro(self, folder):
        from teralink import teraterm, vault, winpipe
        from teralink.model import Connection
        path = _teraterm_path()
        if not path or (teraterm._file_major_version(path) or 0) < 5:
            self.skipTest("Tera Term 5.x not installed")
        delivered = []
        original_write = winpipe.SecureOutboundPipe.write

        def recording_write(pipe, payload):
            delivered.append((pipe.client_pid(), len(payload)))
            original_write(pipe, payload)

        connection = Connection(name="ci", host="127.0.0.1", port=1, username="deploy",
                                protected_password=vault.protect("Ci-Pass-123"))
        lines = []
        with mock.patch.dict(os.environ, {"TERALINK_DATA_DIR": folder}), \
                mock.patch.object(teraterm, "TIMEOUT_SECONDS", 45), \
                mock.patch.object(winpipe.SecureOutboundPipe, "write", recording_write):
            started = time.monotonic()
            try:
                teraterm.launch(path, connection, threading.Event(), lines.append)
            except (TimeoutError, OSError) as error:
                outcome = error  # closed port: login cannot succeed
            else:
                outcome = None
            finally:
                subprocess.call(["taskkill", "/IM", "ttermpro.exe", "/F"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            report = "\n".join(lines) + "\noutcome: %s" % outcome
            print(report.encode("ascii", "backslashreplace").decode("ascii"))  # CI console is cp1252
            self.assertEqual(len(delivered), 1, "macro never read the connect command (outcome: %r)" % outcome)
            self.assertGreater(delivered[0][1], 40)
            self.assertLess(time.monotonic() - started, 60)
            self.assertIn("宏进度", str(outcome), "a failed login must say where the macro stopped")
            self.assertIn("connect", str(outcome))


@unittest.skipUnless(WINDOWS, "Windows only")
class TeraTermLoginTests(unittest.TestCase):
    """End to end: real Tera Term 5 logs in to a scripted SSH server, runs after-login commands and
    answers sudo's password prompt. Needs Tera Term 5 and paramiko."""

    def test_login_after_login_commands_and_sudo(self):
        try:
            from fake_ssh_server import FakeSshServer
        except ImportError:
            self.skipTest("paramiko not installed")
        from teralink import teraterm, vault
        from teralink.model import Connection
        path = _teraterm_path()
        if not path or (teraterm._file_major_version(path) or 0) < 5:
            self.skipTest("Tera Term 5.x not installed")
        server = FakeSshServer()
        # Trust the server's key up front so Tera Term shows no fingerprint dialog.
        folders = [os.path.dirname(path), os.path.join(os.environ.get("APPDATA", ""), "teraterm5")]
        for folder in folders:
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "ssh_known_hosts"), "a") as handle:
                handle.write(server.known_hosts_line() + "\n")
        connection = Connection(name="ci", host="127.0.0.1", port=server.port, username="deploy",
                                protected_password=vault.protect("Ci-Pass-123"),
                                after_login="sudo su -\nwhoami\ncd /opt", sudo_auto_password=True)
        lines = []
        error = None
        try:
            with mock.patch.dict(os.environ, {"TERALINK_DATA_DIR": tempfile.mkdtemp()}), \
                    mock.patch.object(teraterm, "TIMEOUT_SECONDS", 90):
                teraterm.launch(path, connection, threading.Event(), lines.append)
        except Exception as caught:
            error = caught
            _screenshot("login")
        finally:
            subprocess.call(["taskkill", "/IM", "ttermpro.exe", "/F"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            server.close()
        report = "\n".join(lines) + "\nerror: %r\nserver events: %r" % (error, server.events)
        print(report.encode("ascii", "backslashreplace").decode("ascii"))
        self.assertIsNone(error)
        self.assertIn(("auth", "deploy", True), server.events)
        self.assertEqual(server.commands(), ["sudo su -", "whoami", "cd /opt"])
        self.assertIn(("password", True), server.events, "sudo prompt must be answered")
        prompts = [event[2] for event in server.events if event[0] == "cmd"]
        self.assertEqual(prompts, ["$ ", "# ", "# "], "commands after sudo run as root")
        self.assertNotIn("Ci-Pass-123", server.commands(), "password never typed as a command")

    def test_password_not_sent_without_a_prompt(self):
        try:
            from fake_ssh_server import FakeSshServer
        except ImportError:
            self.skipTest("paramiko not installed")
        from teralink import teraterm, vault
        from teralink.model import Connection
        path = _teraterm_path()
        if not path or (teraterm._file_major_version(path) or 0) < 5:
            self.skipTest("Tera Term 5.x not installed")
        server = FakeSshServer()
        with open(os.path.join(os.path.dirname(path), "ssh_known_hosts"), "a") as handle:
            handle.write(server.known_hosts_line() + "\n")
        # "sudoedit-like" command that never prompts: the password must not be typed.
        connection = Connection(name="ci", host="127.0.0.1", port=server.port, username="deploy",
                                protected_password=vault.protect("Ci-Pass-123"),
                                after_login="echo sudo is mentioned here", sudo_auto_password=True)
        try:
            with mock.patch.dict(os.environ, {"TERALINK_DATA_DIR": tempfile.mkdtemp()}), \
                    mock.patch.object(teraterm, "TIMEOUT_SECONDS", 90):
                teraterm.launch(path, connection, threading.Event())
        finally:
            subprocess.call(["taskkill", "/IM", "ttermpro.exe", "/F"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            server.close()
        self.assertEqual(server.commands(), ["echo sudo is mentioned here"])
        self.assertNotIn(("password", True), server.events)
        self.assertFalse(any("Ci-Pass-123" in str(event) for event in server.events
                             if event[0] != "auth"), server.events)


@unittest.skipUnless(WINDOWS, "Windows only")
class VisibilityCheckTests(unittest.TestCase):
    def test_cmd_sees_real_files_only(self):
        from teralink import teraterm
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a b 文件.ttl")
            open(path, "w").close()
            self.assertTrue(teraterm.visible_to_other_programs(path))
            self.assertFalse(teraterm.visible_to_other_programs(path + ".missing"))


@unittest.skipUnless(WINDOWS, "Windows only")
class LocalCommandTests(unittest.TestCase):
    def test_japanese_stdout_and_unterminated_stderr(self):
        from teralink import tasks
        # Write bytes to the real pipes without relying on the CI runner's console code page.
        for codec in ("cp932", "shift_jis", "utf-8", "euc_jp"):
            for mode in ("auto", codec):
                with self.subTest(codec=codec, mode=mode):
                    stdout = "処理が正常に完了しました。"
                    if codec == "cp932":
                        stdout += "髙①㈱"
                    stderr = "警告：日本語のログを確認してください。"
                    # Both codecs encode these different characters as 81 60.
                    if mode == "shift_jis":
                        stderr += "\u301c"
                    elif mode == "cp932":
                        stderr += "\uff5e"
                    script = ("import sys; sys.stdout.buffer.write(bytes.fromhex('%s')); "
                              "sys.stdout.buffer.flush(); sys.stderr.buffer.write(bytes.fromhex('%s'))"
                              % ((stdout + "\r\n").encode(codec).hex(), stderr.encode(codec).hex()))
                    command = subprocess.list2cmdline([sys.executable, "-c", script])
                    lines = []
                    code = tasks.run_local(command, "", lines.append, threading.Event(), log_encoding=mode)
                    self.assertEqual(code, 0, lines)
                    output = [line.strip() for line in lines]
                    self.assertIn(stdout, output)
                    self.assertIn(stderr, output)

    def test_cmd_multiline_and_chinese_output(self):
        from teralink import tasks
        lines = []
        code = tasks.run_local("echo first\necho 中文输出\nexit /b 4\necho never", "", lines.append, threading.Event())
        self.assertEqual(code, 4)
        text = "\n".join(lines)
        self.assertIn("first", text)
        self.assertIn("中文输出", text)
        self.assertNotIn("  never", text)


@unittest.skipUnless(WINDOWS or os.environ.get("TERALINK_TEST_TK") == "1", "requires a desktop with Tk")
class RealTkTests(unittest.TestCase):
    """Builds the real window and every dialog; catches Tcl errors the fake tkinter cannot."""

    def test_all_windows_build(self):
        import tkinter as tk
        from teralink import tasks, ui
        from teralink.model import AppData, Connection, Step, Store
        self.assertIs(ui.tk, tk)
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"TERALINK_DATA_DIR": folder,
                                                                                    "LOCALAPPDATA": folder}):
            store = Store(folder)
            try:
                ssh = Connection(name="服务器", host="10.0.0.5", username="deploy", protected_password="QUJD")
                rdp_c = Connection(name="桌面", kind="rdp", host="pc", port=3389, username="me",
                                   protected_password="QUJD")
                data = AppData(connections=[ssh, rdp_c], tasks=list(tasks.templates(ssh.id).values()))
                store.save(data)
                root = tk.Tk()
                errors = []
                root.report_callback_exception = lambda *a: errors.append(a)
                app = ui.App(root, store, data)
                root.update()
                app.notebook.select(1)
                root.update()

                def show(dialog):
                    if isinstance(dialog, ui.ConnectionDialog):
                        dialog.geometry("540x360")
                    dialog.deiconify()
                    dialog.update()
                    if isinstance(dialog, ui.ConnectionDialog):
                        canvas = dialog.body.master
                        self.assertLess(canvas.yview()[1], 1.0)
                        canvas.yview_moveto(1)
                        dialog.update()
                        self.assertGreater(canvas.yview()[0], 0.0)
                        self.assertAlmostEqual(canvas.yview()[1], 1.0, places=2)
                    if hasattr(dialog, "on_ok"):
                        dialog.on_ok()
                    if dialog.winfo_exists():
                        dialog.destroy()

                with mock.patch.object(ui._Dialog, "show", show):
                    self.assertIsNotNone(ui.ConnectionDialog(root, ssh).result)
                    self.assertIsNotNone(ui.ConnectionDialog(root, rdp_c).result)
                    for task in data.tasks:
                        self.assertIsNotNone(ui.TaskDialog(root, app, task).result)
                    for step in data.tasks[0].steps + data.tasks[1].steps:
                        self.assertIsNotNone(ui.StepDialog(root, app, step).result)
                    ui.StepDialog(root, app, Step(type="local", command="echo"))
                    long_task = ui.Task(name="长任务" * 20, description="多行说明\n" * 50,
                                        steps=[Step(command="echo step") for _ in range(100)])
                    root.geometry("1000x640")
                    app.commit(AppData(tasks=[long_task]))
                    root.update()
                    self.assertTrue(app.tasks_tab.run_button.winfo_ismapped())
                    self.assertTrue(app.tasks_tab.stop_button.winfo_ismapped())
                    self.assertTrue(ui._RunDialog(root, long_task, app.data).result)
                sample = "日志：日本語の処理が完了しました。髙①㈱"
                app.log(sample)
                app._drain_events()
                root.update()
                self.assertIn(sample, app.log_text.get("1.0", "end"))
                with open(app.log_path, encoding="utf-8") as handle:
                    self.assertIn(sample, handle.read())
                self.assertEqual(errors, [])
                app.closing = True
                root.destroy()
            finally:
                store.close()


if __name__ == "__main__":
    unittest.main()
