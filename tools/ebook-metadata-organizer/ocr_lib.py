"""OCR (ocrmypdf) 呼び出しラッパー。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


class OcrError(RuntimeError):
    pass


def run_ocr(src: Path, dst: Path, languages: str = "jpn+eng") -> None:
    """画像のみのPDFにテキスト層を追加する。既にテキストがあるページはスキップする。

    `sys.executable -m ocrmypdf` を使い、現在実行中のPython(venv)に
    インストールされたocrmypdfを確実に使う(PATH上の別環境のocrmypdfとの
    依存関係衝突を避けるため)。
    """
    cmd = [
        sys.executable,
        "-m",
        "ocrmypdf",
        "--skip-text",
        "--language",
        languages,
        "--optimize",
        "1",
        str(src),
        str(dst),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise OcrError(result.stderr.strip() or result.stdout.strip() or "ocrmypdf failed")
