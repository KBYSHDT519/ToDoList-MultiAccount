"""抽出したページ画像をPDFへ結合するユーティリティ。"""
from __future__ import annotations

from pathlib import Path

import img2pdf


def images_to_pdf(image_paths: list[Path], pdf_out: Path) -> None:
    if not image_paths:
        raise ValueError("ページ画像が1枚もありません")
    with open(pdf_out, "wb") as f:
        f.write(img2pdf.convert([str(p) for p in image_paths]))
