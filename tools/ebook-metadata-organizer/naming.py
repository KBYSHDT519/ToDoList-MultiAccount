"""メタデータからファイル名を組み立てるユーティリティ。"""
from __future__ import annotations

import re

_INVALID_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]')


def sanitize_component(value: str) -> str:
    value = _INVALID_CHARS.sub("", value or "").strip()
    value = re.sub(r"\s+", " ", value)
    return value


def build_filename(title: str, author: str, publisher: str, pub_date: str, edition: str, ext: str) -> str:
    parts = [sanitize_component(p) for p in [title, author, publisher, pub_date, edition] if sanitize_component(p)]
    if not parts:
        parts = ["untitled"]
    name = "_".join(parts)
    max_len = 180
    if len(name) > max_len:
        name = name[:max_len]
    return f"{name}.{ext}"
