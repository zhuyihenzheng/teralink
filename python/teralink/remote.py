"""SSH / SFTP to Linux servers for task steps.

Preferred backend: paramiko (password login, host-key confirmation, SFTP with progress).
Fallback when paramiko is not installed: Windows' built-in OpenSSH (ssh.exe / scp.exe), key login only.
"""
from __future__ import annotations

import base64
import hashlib
import os
import posixpath
import re
import shlex
import shutil
import stat
import subprocess
import threading
from datetime import datetime
from typing import Callable, Optional

from . import vault
from .logcodec import LogDecoder
from .model import Connection, validate_remote_dir, validate_remote_name
from .paths import known_hosts_file

Log = Callable[[str], None]
# (host, port, key_type, sha256_fingerprint) -> accept?
ConfirmHostKey = Callable[[str, int, str, str], bool]

try:  # pragma: no cover - depends on the machine
    import paramiko  # type: ignore
except Exception:  # ImportError, or a broken cryptography install
    paramiko = None


def backend_name() -> str:
    if paramiko is not None:
        return "paramiko %s" % getattr(paramiko, "__version__", "")
    if openssh_available():
        return "Windows OpenSSH（仅密钥登录）"
    return "无（请运行 install-deps.bat 安装 paramiko）"


def openssh_available() -> bool:
    return bool(shutil.which("ssh") and shutil.which("scp"))


def sha256_fingerprint(key_bytes: bytes) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key_bytes).digest()).decode("ascii").rstrip("=")


def backup_name(name: str, when: Optional[datetime] = None) -> str:
    return "%s.bak-%s" % (name, (when or datetime.now()).strftime("%Y%m%d-%H%M%S"))


class RemoteError(Exception):
    pass


SUDO_PROMPT = "[teralink-sudo-password]"
_OWNER_RE = r"^[A-Za-z0-9._-]+(:[A-Za-z0-9._-]+)?$"


def sudo_wrap(command: str) -> str:
    """sudo reads the password from stdin (-S) and prints a recognisable prompt, so the password is only
    sent after sudo really asks for it -- never into the command's own stdin."""
    return "sudo -S -p %s sh -c %s" % (shlex.quote(SUDO_PROMPT), shlex.quote(command))


def _partial_path(directory: str) -> str:
    return posixpath.join(directory, ".teralink-%s.part" % os.urandom(8).hex())


def _backup_path(target: str) -> str:
    # Two deployments in the same second must not replace each other's backups.
    return backup_name(target) + "-" + os.urandom(4).hex()


def _install_script(partial: str, target: str, backup: bool, staged: str = "", owner: str = "") -> str:
    """Publish on Linux after scp, or copy a staged upload under sudo before publishing."""
    q = shlex.quote
    lines = ["set -e", "partial=" + q(partial), """trap 'rm -f -- "$partial"' EXIT"""]
    if staged:
        lines.extend(["mkdir -p -- " + q(posixpath.dirname(target)), 'cp -- %s "$partial"' % q(staged)])
        if owner:
            lines.append('chown -- %s "$partial"' % q(owner))
        lines.append('chmod 644 "$partial"')
    if backup:
        saved = _backup_path(target)
        # A same-directory hard link preserves the old version until the atomic replacement.
        # -T prevents accidentally publishing inside a directory of the same name.
        lines.append("if [ -e %s ] || [ -L %s ]; then ln -T -- %s %s; echo %s; fi" % (
            q(target), q(target), q(target), q(saved), q("backup:" + saved)))
    lines.append('mv -fT -- "$partial" %s' % q(target))
    return "; ".join(lines)


def _publish_sftp(sftp, partial: str, target: str, backup: bool, log: Log) -> None:
    if not backup:
        try:
            sftp.posix_rename(partial, target)
        except IOError:
            # Plain SFTP rename works for new files. Never delete a live file to force a retry.
            sftp.rename(partial, target)
        return
    try:
        attributes = sftp.lstat(target)
    except FileNotFoundError:
        sftp.rename(partial, target)
        return
    if stat.S_ISDIR(attributes.st_mode):
        raise RemoteError("上传目标是目录：%s" % target)
    saved = _backup_path(target)
    try:
        sftp.rename(target, saved)
    except IOError as error:
        raise RemoteError("无法备份 %s，已取消覆盖：%s" % (target, error)) from error
    try:
        sftp.rename(partial, target)
    except Exception as error:
        try:
            sftp.rename(saved, target)
        except Exception as recovery_error:
            raise RemoteError("发布失败，无法自动恢复 %s。请检查备份 %s：%s" %
                              (target, saved, recovery_error)) from error
        raise RemoteError("发布失败，已恢复原文件 %s：%s" % (target, error)) from error
    log("  已备份原文件为 %s" % saved)


class Session:
    def upload(self, local: str, remote_dir: str, remote_name: str, backup: bool, log: Log,
               cancel: threading.Event, sudo_password: Optional[str] = None, owner: str = "") -> str:
        raise NotImplementedError

    def run(self, command: str, log: Log, cancel: threading.Event, sudo_password: Optional[str] = None,
            *, log_encoding: str = "") -> int:
        raise NotImplementedError

    def close(self) -> None:
        pass


def open_session(connection: Connection, confirm: ConfirmHostKey, log: Log) -> Session:
    connection.validate()
    if paramiko is not None:
        return ParamikoSession(connection, confirm, log)
    if openssh_available():
        log("未安装 paramiko，改用 Windows OpenSSH（需要已配置 SSH 密钥，不能用密码）。")
        return OpenSshSession(connection)
    raise RemoteError("没有可用的 SSH 组件。请运行 install-deps.bat 安装 paramiko，或启用 Windows 的 OpenSSH 客户端。")


if paramiko is not None:  # pragma: no cover - exercised on Windows with paramiko installed
    class _ConfirmPolicy(paramiko.MissingHostKeyPolicy):
        def __init__(self, confirm: ConfirmHostKey, host: str, port: int, path: str):
            self.confirm, self.host, self.port, self.path = confirm, host, port, path

        def missing_host_key(self, client, hostname, key):
            # paramiko passes "[host]:port" for non-22 ports; that is also the right known_hosts key.
            fingerprint = sha256_fingerprint(key.asbytes())
            if not self.confirm(self.host, self.port, key.get_name(), fingerprint):
                raise RemoteError("未信任服务器指纹，已取消连接。")
            client.get_host_keys().add(hostname, key.get_name(), key)
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            client.save_host_keys(self.path)


class ParamikoSession(Session):
    def __init__(self, connection: Connection, confirm: ConfirmHostKey, log: Log):
        self.connection = connection
        path = known_hosts_file()
        client = paramiko.SSHClient()
        if os.path.exists(path):
            client.load_host_keys(path)
        client.set_missing_host_key_policy(_ConfirmPolicy(confirm, connection.host, connection.port, path))
        log("连接 %s@%s:%d …" % (connection.username, connection.host, connection.port))
        password = vault.unprotect(connection.protected_password)
        try:
            client.connect(connection.host, port=connection.port, username=connection.username,
                           password=password, look_for_keys=False, allow_agent=False,
                           timeout=15, banner_timeout=30, auth_timeout=30)
        except paramiko.BadHostKeyException:
            client.close()
            raise RemoteError("服务器指纹与已保存的不一致！可能是服务器重装，也可能是中间人攻击。"
                              "确认无误后，从 %s 删除该主机的记录再重试。" % path)
        except paramiko.AuthenticationException:
            client.close()
            raise RemoteError("登录失败：用户名或密码错误，或服务器不允许密码登录。")
        except RemoteError:
            client.close()
            raise
        except Exception as error:  # socket errors, timeouts, SSHException ...
            client.close()
            raise RemoteError("无法连接 %s:%d：%s" % (connection.host, connection.port,
                                                     str(error) or type(error).__name__))
        finally:
            password = ""
        self.client = client
        self._sftp = None

    def _sftp_client(self):
        if self._sftp is None:
            self._sftp = self.client.open_sftp()
        return self._sftp

    def _mkdirs(self, sftp, remote_dir: str) -> None:
        current = "/"
        for part in [p for p in remote_dir.split("/") if p]:
            current = posixpath.join(current, part)
            try:
                sftp.stat(current)
            except FileNotFoundError:
                sftp.mkdir(current)

    def upload(self, local, remote_dir, remote_name, backup, log, cancel, sudo_password=None, owner=""):
        validate_remote_dir(remote_dir)
        name = validate_remote_name(remote_name or os.path.basename(local))
        if owner and not re.fullmatch(_OWNER_RE, owner):
            raise RemoteError("所有者格式应为 用户 或 用户:组，例如 tomcat:tomcat。")
        if cancel.is_set():
            raise RemoteError("已停止。")
        total = os.path.getsize(local)
        target = posixpath.join(remote_dir, name)
        sftp = self._sftp_client()
        next_percent = 10

        def progress(sent, _size):
            nonlocal next_percent
            if cancel.is_set():
                raise RemoteError("已停止。")
            percent = int(sent * 100 / total) if total else 100
            if percent >= next_percent:
                log("  上传 %d%%（%s / %s）" % (percent, _human(sent), _human(total)))
                next_percent = (percent // 10 + 1) * 10

        partial = _partial_path(remote_dir)
        staging = ""
        if sudo_password is None:
            self._mkdirs(sftp, remote_dir)
            upload_path = partial
        else:
            staging = "/tmp/teralink-%s" % os.urandom(8).hex()
            sftp.mkdir(staging, 0o700)
            upload_path = posixpath.join(staging, name)
        try:
            log("上传 %s → %s:%s（%s%s）" % (local, self.connection.host, target, _human(total),
                                             "，用 sudo 放入" if staging else ""))
            sftp.put(local, upload_path, callback=progress, confirm=True)
            if cancel.is_set():  # also covers empty files and cancellation on the final progress callback
                raise RemoteError("已停止。")
            if staging:
                script = _install_script(partial, target, backup, upload_path, owner)
                if self.run(script, log, cancel, sudo_password, quiet=True) != 0:
                    raise RemoteError("sudo 放入 %s 失败，请检查目录、所有者及备份权限。" % remote_dir)
            else:
                _publish_sftp(sftp, partial, target, backup, log)
                upload_path = ""  # the rename consumed the temporary file
        finally:
            if upload_path:
                try:
                    sftp.remove(upload_path)
                except IOError:
                    pass
            if staging:
                try:
                    sftp.rmdir(staging)
                except IOError:
                    pass
        log("  上传完成：%s%s" % (target, "（所有者 %s）" % owner if owner else ""))
        return target

    def run(self, command, log, cancel, sudo_password=None, quiet=False, *, log_encoding=""):
        decoder = LogDecoder(log, log_encoding or self.connection.log_encoding)
        if not quiet:
            log("$ " + ("sudo " if sudo_password is not None else "") + command)
        channel = self.client.get_transport().open_session()
        asked = 0
        try:
            channel.set_combine_stderr(True)
            channel.exec_command(sudo_wrap(command) if sudo_password is not None else command)
            if sudo_password is None:
                channel.shutdown_write()  # commands that read stdin get EOF instead of hanging
            pending = b""
            marker = SUDO_PROMPT.encode()
            while True:
                if cancel.is_set():
                    channel.close()
                    raise RemoteError("已停止。")
                if channel.recv_ready():
                    pending += channel.recv(65536)
                    if sudo_password is not None and marker in pending:
                        pending = pending.replace(marker, b"")
                        asked += 1
                        if asked > 1:  # sudo asks again: wrong password; never retry automatically
                            channel.close()
                            raise RemoteError("sudo 拒绝了登录密码（密码不对，或该用户没有 sudo 权限）。")
                        channel.sendall((sudo_password + "\n").encode("utf-8"))
                        channel.shutdown_write()
                    *lines, pending = pending.split(b"\n")
                    for line in lines:
                        decoder.line(line)
                elif channel.exit_status_ready():
                    while channel.recv_ready():
                        pending += channel.recv(65536)
                    break
                else:
                    channel.status_event.wait(0.1)
            for line in pending.split(b"\n"):
                if line:
                    decoder.line(line)
            return channel.recv_exit_status()
        finally:
            channel.close()

    def close(self):
        if self._sftp is not None:
            self._sftp.close()
        self.client.close()


class OpenSshSession(Session):
    """Uses ssh.exe / scp.exe with BatchMode: key-based login only, never prompts for a password."""

    def __init__(self, connection: Connection):
        self.connection = connection
        self.known_hosts = known_hosts_file()
        os.makedirs(os.path.dirname(self.known_hosts), exist_ok=True)

    def _options(self, port_flag: str):
        return [port_flag, str(self.connection.port), "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new", "-o", "UserKnownHostsFile=" + self.known_hosts,
                "-o", "ConnectTimeout=15"]

    def _target(self) -> str:
        return "%s@%s" % (self.connection.username, self.connection.host)

    def _exec(self, args, log, cancel, log_encoding="") -> int:
        decoder = LogDecoder(log, log_encoding or self.connection.log_encoding)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   stdin=subprocess.DEVNULL, creationflags=flags)
        reader = threading.Thread(target=decoder.pump, args=(process.stdout,), daemon=True)
        reader.start()
        try:
            while process.poll() is None:
                if cancel.is_set():
                    process.kill()
                    process.wait()
                    raise RemoteError("已停止。")
                reader.join(0.1)
        finally:
            reader.join(2)
            if not reader.is_alive():
                process.stdout.close()
        return process.returncode

    def upload(self, local, remote_dir, remote_name, backup, log, cancel, sudo_password=None, owner=""):
        if sudo_password is not None:
            raise RemoteError("sudo 步骤需要 paramiko，请先运行 install-deps.bat。")
        validate_remote_dir(remote_dir)
        name = validate_remote_name(remote_name or os.path.basename(local))
        target = posixpath.join(remote_dir, name)
        partial = _partial_path(remote_dir)
        ssh = ["ssh"] + self._options("-p") + [self._target()]
        if cancel.is_set():
            raise RemoteError("已停止。")
        if self._exec(ssh + ["mkdir -p -- " + shlex.quote(remote_dir)], log, cancel):
            raise RemoteError("无法在服务器创建目录 %s（OpenSSH 只支持密钥登录）。" % remote_dir)
        log("上传 %s → %s:%s" % (local, self.connection.host, target))
        try:
            scp = ["scp"] + self._options("-P") + [local, "%s:%s" % (self._target(), partial)]
            if self._exec(scp, log, cancel):
                raise RemoteError("scp 上传失败。")
            if cancel.is_set():
                raise RemoteError("已停止。")
            if self._exec(ssh + [_install_script(partial, target, backup)], log, cancel):
                raise RemoteError("上传后备份或重命名失败。")
        except Exception:
            try:
                self._exec(ssh + ["rm -f -- " + shlex.quote(partial)], log, threading.Event())
            except (OSError, RemoteError):
                pass
            raise
        log("  上传完成：%s" % target)
        return target

    def run(self, command, log, cancel, sudo_password=None, *, log_encoding=""):
        if sudo_password is not None:
            raise RemoteError("sudo 步骤需要 paramiko，请先运行 install-deps.bat。")
        log("$ " + command)
        return self._exec(["ssh"] + self._options("-p") + [self._target(), command], log, cancel, log_encoding)


def _human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return ("%d %s" if unit == "B" else "%.1f %s") % (size, unit)
        size /= 1024.0
    return "%d B" % size
