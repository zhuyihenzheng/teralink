"""CI helper: render the real UI on Windows and save screenshots (needs Pillow). Not a unit test.

Usage: python tests/screenshot_windows.py <output-folder>
"""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def main(out: str) -> None:
    import tkinter as tk
    from PIL import ImageGrab
    from teralink import tasks, ui, vault
    from teralink.app import _enable_dpi_awareness
    from teralink.model import AppData, Connection, Step, Store, Task

    _enable_dpi_awareness()
    os.makedirs(out, exist_ok=True)
    folder = tempfile.mkdtemp()
    os.environ["TERALINK_DATA_DIR"] = folder
    os.environ["LOCALAPPDATA"] = folder
    store = Store(folder)
    ssh = Connection(name="测试服务器", host="10.0.0.5", username="deploy", group="开发",
                     notes="Tomcat 9 / JDK 17", protected_password=vault.protect("x"))
    desk = Connection(name="远程桌面", kind="rdp", host="pc.example.com", port=3389, username="CORP\\me",
                      protected_password=vault.protect("x"), favorite=True)
    # Use real binary subprocess output so the screenshot exercises the same path as a task.
    samples = [("cp932", "処理開始　担当者：髙橋　㈱テスト①"),
               ("shift_jis", "ファイルの読み込みが完了しました。"),
               ("euc_jp", "警告：設定ファイルを確認してください。"),
               ("utf-8", "処理終了　すべてのテストが完了しました。")]
    with open(os.path.join(folder, "sample_output.py"), "w", encoding="ascii") as script:
        script.write("import sys\n")
        for codec, sample in samples:
            script.write("sys.stdout.buffer.write(%r)\n" % ((sample + "\r\n").encode(codec),))
    demo = Task(name="日文日志检查", steps=[Step(command="python sample_output.py", cwd=folder)])
    data = AppData(connections=[ssh, desk], tasks=list(tasks.templates(ssh.id).values()) + [demo])
    store.save(data)
    root = tk.Tk()
    app = ui.App(root, store, data)

    def grab(widget, name):
        widget.update()
        widget.after(300)
        widget.update()
        x, y = widget.winfo_rootx(), widget.winfo_rooty()
        box = (x - 8, y - 32, x + widget.winfo_width() + 8, y + widget.winfo_height() + 8)
        ImageGrab.grab(bbox=box, all_screens=True).save(os.path.join(out, name + ".png"))

    root.deiconify()
    root.lift()
    root.attributes("-topmost", True)
    grab(root, "1-connections")
    app.notebook.select(1)
    app.tasks_tab.refresh(select=demo.id)
    app.clear_log()
    if not tasks.Runner(data, app.log, app.confirm_host_key).run(demo):
        raise AssertionError("Sample subprocess failed")
    app._drain_events()
    for _, sample in samples:
        if sample not in app.log_text.get("1.0", "end"):
            raise AssertionError("Japanese output missing from actual Tk log")
    grab(root, "2-tasks")

    def show(dialog):
        dialog.deiconify()
        dialog.lift()
        dialog.attributes("-topmost", True)
        grab(dialog, "3-" + type(dialog).__name__ + "-" + show.name)
        dialog.destroy()

    with mock.patch.object(ui._Dialog, "show", show):
        show.name = "ssh"
        ui.ConnectionDialog(root, ssh)
        show.name = "task"
        ui.TaskDialog(root, app, data.tasks[0])
        show.name = "confirm"
        ui._RunDialog(root, data.tasks[0], data)
        for step in ("local", "war", "upload", "remote"):
            show.name = step
            ui.StepDialog(root, app, Step(type=step, connection_id=ssh.id))
    app.closing = True
    root.destroy()
    store.close()


if __name__ == "__main__":
    main(sys.argv[1])
