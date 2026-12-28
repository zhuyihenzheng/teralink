"""Decode complete lines of task output. Keep command and authentication bytes separate."""
from __future__ import annotations

import codecs
import locale
import re
from typing import BinaryIO, Callable, Dict


ENCODING_LABELS = {
    "auto": "自动识别",
    "utf-8": "UTF-8",
    "cp932": "CP932（Windows 日文）",
    "shift_jis": "Shift_JIS（SJIS）",
    "euc_jp": "EUC-JP",
    "system": "本机默认",
}

_KANA = re.compile(r"[ぁ-ゖァ-ヺー]")
_HALFWIDTH = re.compile(r"[｡-ﾟ]")
_KANA_RUN = re.compile(r"[ｦ-ﾟ]{3,}")
_PRIVATE = re.compile(r"[\ue000-\uf8ff]")


def _choose_legacy(candidates: Dict[str, str], previous: str, system: str) -> str:
    """Resolve overlapping byte ranges. A short line can legitimately have several interpretations."""
    if len(candidates) == 1:
        return next(iter(candidates))
    # EUC-JP often looks like runs of half-width symbols under CP932. Full-width kana
    # are a better signal than the number of bytes accepted by a single-byte code page.
    for key in ("cp932", "euc_jp"):
        text = candidates.get(key, "")
        if _KANA.search(text) and not _PRIVATE.search(text):
            return key
    if _KANA_RUN.search(candidates.get("euc_jp", "")):
        return "euc_jp"
    if previous in candidates:
        return previous
    windows = candidates.get("cp932", "")
    if windows and not _PRIVATE.search(windows) and (not _HALFWIDTH.search(windows) or _KANA_RUN.search(windows)):
        return "cp932"
    # Preserve non-Japanese Windows command output when ambiguous, e.g. Chinese GBK.
    if system in ("gbk", "gb18030", "big5", "cp950", "cp949") and system in candidates:
        return system
    if "euc_jp" in candidates:
        return "euc_jp"
    if system in candidates and _PRIVATE.search(candidates.get("cp932", "")):
        return system
    return next(iter(candidates))


class LogDecoder:
    """One per command, including when an SSH session is reused across several steps."""

    def __init__(self, log: Callable[[str], None], encoding: str = "auto", *, local: bool = False):
        if encoding not in ENCODING_LABELS:
            raise ValueError("不支持的日志编码：%s" % encoding)
        self.log = log
        self.system = codecs.lookup(locale.getpreferredencoding(False) or "utf-8").name
        self.encoding = self.system if encoding == "system" else encoding
        self.legacy = ["cp932", "euc_jp"]
        if local and self.system not in ("utf-8", "shift_jis", *self.legacy):
            self.legacy.append(self.system)
        self.previous = ""
        self.reported = set()
        self.warned = False

    def _auto(self, raw: bytes) -> str:
        try:
            text = raw.decode("utf-8-sig")
            key = "utf-8"
        except UnicodeDecodeError:
            candidates = {}
            for key in self.legacy:
                try:
                    candidates[key] = raw.decode(key)
                except UnicodeDecodeError:
                    continue
            if not candidates:
                raise
            key = _choose_legacy(candidates, self.previous, self.system)
            self.previous = key
            text = candidates[key]
        if key not in self.reported:
            self.log("  日志解码（自动）  " + ENCODING_LABELS.get(key, key))
            self.reported.add(key)
        return text

    def line(self, raw: bytes) -> None:
        raw = raw.rstrip(b"\r\n")
        try:
            if raw.isascii():
                text = raw.decode("ascii")
            elif self.encoding == "auto":
                text = self._auto(raw)
            else:
                text = raw.decode("utf-8-sig" if self.encoding == "utf-8" else self.encoding)
        except UnicodeDecodeError:
            if not self.warned:
                self.log(r"  日志中有无法解码的字节，已用 \xNN 标出。请检查步骤的日志编码。")
                self.warned = True
            codec = self.encoding if self.encoding != "auto" else self.previous or "utf-8"
            text = raw.decode(codec, "backslashreplace")
        self.log("  " + text)

    def pump(self, stream: BinaryIO) -> None:
        for raw in iter(stream.readline, b""):
            self.line(raw)
