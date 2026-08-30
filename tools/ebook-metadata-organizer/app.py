"""電子書籍(DRMフリーPDF/EPUB)メタデータ整理ツール。

ローカルのみで動作するWebアプリ。ブラウザからファイルをアップロードし、
タイトル・著者・出版社・出版日・版(第◯版/第◯刷)をファイル自体の
メタデータとして埋め込み、わかりやすいファイル名で指定フォルダへ保存する。
画像のみのPDF(テキスト層なし)は必要に応じてOCRでテキスト化する。

起動方法:
    ./.venv/bin/python app.py
    ブラウザで http://127.0.0.1:5000 を開く

このアプリはネットワーク越しの他人のファイルを処理する用途を想定していない。
必ず自分の端末(localhost)でのみ利用すること。
"""
from __future__ import annotations

import shutil
import tempfile
import uuid
from pathlib import Path

from flask import Flask, jsonify, render_template, request

import metadata_lib
import ocr_lib
from metadata_lib import BookMetadata
from naming import build_filename

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024 * 1024  # 1GB

UPLOAD_ROOT = Path(tempfile.gettempdir()) / "ebook-metadata-organizer-uploads"
UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)

ALLOWED_EXT = {"pdf", "epub"}

# file_id -> {"path": Path, "original_name": str, "ext": str}
JOBS: dict[str, dict] = {}


def _ext_of(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/upload", methods=["POST"])
def api_upload():
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "ファイルが送信されていません"}), 400

    results = []
    for f in files:
        ext = _ext_of(f.filename)
        if ext not in ALLOWED_EXT:
            results.append({"original_name": f.filename, "error": "PDFまたはEPUBのみ対応しています"})
            continue

        file_id = uuid.uuid4().hex
        dest = UPLOAD_ROOT / f"{file_id}.{ext}"
        f.save(dest)
        JOBS[file_id] = {"path": dest, "original_name": f.filename, "ext": ext}

        try:
            if ext == "pdf":
                inspect = metadata_lib.inspect_pdf(dest)
            else:
                inspect = metadata_lib.inspect_epub(dest)
        except Exception as exc:  # noqa: BLE001
            results.append({"original_name": f.filename, "error": f"読み込み失敗: {exc}"})
            continue

        results.append(
            {
                "file_id": file_id,
                "original_name": f.filename,
                "ext": ext,
                "metadata": {
                    "title": inspect.metadata.title,
                    "author": inspect.metadata.author,
                    "publisher": inspect.metadata.publisher,
                    "pub_date": inspect.metadata.pub_date,
                    "edition": inspect.metadata.edition,
                },
                "needs_ocr": inspect.needs_ocr,
                "page_count": inspect.page_count,
                "warnings": inspect.warnings,
            }
        )

    return jsonify({"results": results})


@app.route("/api/process", methods=["POST"])
def api_process():
    data = request.get_json(force=True)
    file_id = data.get("file_id")
    output_dir = data.get("output_dir", "").strip()
    run_ocr = bool(data.get("run_ocr"))

    job = JOBS.get(file_id)
    if not job:
        return jsonify({"error": "対象ファイルが見つかりません(再アップロードしてください)"}), 404

    if not output_dir:
        return jsonify({"error": "保存先フォルダを指定してください"}), 400

    out_path_dir = Path(output_dir).expanduser()
    try:
        out_path_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return jsonify({"error": f"保存先フォルダを作成できません: {exc}"}), 400

    meta = BookMetadata(
        title=data.get("title", "").strip(),
        author=data.get("author", "").strip(),
        publisher=data.get("publisher", "").strip(),
        pub_date=data.get("pub_date", "").strip(),
        edition=data.get("edition", "").strip(),
    )
    if meta.is_empty():
        return jsonify({"error": "タイトル・著者・出版社のいずれかは入力してください"}), 400

    src_path: Path = job["path"]
    ext = job["ext"]
    work_path = src_path
    ocr_out: Path | None = None

    try:
        if ext == "pdf" and run_ocr:
            ocr_out = src_path.with_name(src_path.stem + "_ocr.pdf")
            ocr_lib.run_ocr(src_path, ocr_out)
            work_path = ocr_out

        filename = build_filename(meta.title, meta.author, meta.publisher, meta.pub_date, meta.edition, ext)
        final_path = out_path_dir / filename

        # 同名ファイルがある場合は連番を付与
        counter = 1
        stem = final_path.stem
        while final_path.exists():
            final_path = out_path_dir / f"{stem} ({counter}).{ext}"
            counter += 1

        if ext == "pdf":
            metadata_lib.embed_pdf_metadata(work_path, final_path, meta)
        else:
            metadata_lib.embed_epub_metadata(work_path, final_path, meta)

    except ocr_lib.OcrError as exc:
        return jsonify({"error": f"OCRに失敗しました: {exc}"}), 500
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"処理に失敗しました: {exc}"}), 500
    finally:
        if ocr_out is not None and ocr_out.exists():
            ocr_out.unlink(missing_ok=True)

    return jsonify({"status": "ok", "output_path": str(final_path), "filename": final_path.name})


@app.route("/api/cleanup", methods=["POST"])
def api_cleanup():
    """アップロード済みの一時ファイルを削除する(ブラウザを閉じる前などに呼ぶ)。"""
    data = request.get_json(force=True) or {}
    file_id = data.get("file_id")
    job = JOBS.pop(file_id, None) if file_id else None
    if job:
        for p in [job["path"], job["path"].with_name(job["path"].stem + "_ocr.pdf")]:
            if p.exists():
                p.unlink(missing_ok=True)
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    print(f"一時アップロード先: {UPLOAD_ROOT}")
    app.run(host="127.0.0.1", port=5000, debug=False)
