"""書籍・書類整理ツール。

ローカルのみで動作するWebアプリ。2つの機能を持つ:

1. 電子書籍メタデータ整理: DRMフリーのPDF/EPUBファイルをアップロードし、
   タイトル・著者・出版社・出版日・版(第◯版/第◯刷)をファイル自体の
   メタデータとして埋め込み、わかりやすいファイル名で指定フォルダへ保存する。
   画像のみのPDF(テキスト層なし)は必要に応じてOCRでテキスト化する。
2. 動画から書類PDF作成: 紙の本・書類をページをめくりながら撮影した動画から、
   ページが静止した瞬間を検出して1ページずつの画像に分割し、台形補正・OCRを
   行って1つのPDFにまとめる。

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

from flask import Flask, jsonify, render_template, request, send_file

import assemble_lib
import metadata_lib
import ocr_lib
import video_lib
from metadata_lib import BookMetadata
from naming import build_filename

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024 * 1024  # 4GB (動画対応)

UPLOAD_ROOT = Path(tempfile.gettempdir()) / "ebook-metadata-organizer-uploads"
UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)

ALLOWED_EXT = {"pdf", "epub"}
ALLOWED_VIDEO_EXT = {"mp4", "mov", "m4v", "avi", "webm", "mkv"}

# file_id -> {"path": Path, "original_name": str, "ext": str}
JOBS: dict[str, dict] = {}

# job_id -> {"video_path": Path, "pages_dir": Path, "pages": list[video_lib.ExtractedPage]}
VIDEO_JOBS: dict[str, dict] = {}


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


@app.route("/api/video/upload", methods=["POST"])
def api_video_upload():
    f = request.files.get("video")
    if f is None or not f.filename:
        return jsonify({"error": "動画ファイルが送信されていません"}), 400

    ext = _ext_of(f.filename)
    if ext not in ALLOWED_VIDEO_EXT:
        return jsonify({"error": f"対応していない動画形式です(.{ext})"}), 400

    auto_crop = request.form.get("auto_crop", "true") == "true"
    enhance = request.form.get("enhance", "true") == "true"

    job_id = uuid.uuid4().hex
    video_path = UPLOAD_ROOT / f"{job_id}_video.{ext}"
    f.save(video_path)

    pages_dir = UPLOAD_ROOT / f"{job_id}_pages"

    try:
        pages = video_lib.extract_pages(video_path, pages_dir, auto_crop=auto_crop, enhance=enhance)
    except Exception as exc:  # noqa: BLE001
        video_path.unlink(missing_ok=True)
        shutil.rmtree(pages_dir, ignore_errors=True)
        return jsonify({"error": f"動画の解析に失敗しました: {exc}"}), 500

    if not pages:
        video_path.unlink(missing_ok=True)
        shutil.rmtree(pages_dir, ignore_errors=True)
        return jsonify(
            {"error": "ページを検出できませんでした。撮影時にページがはっきり静止する瞬間を作ってみてください。"}
        ), 400

    VIDEO_JOBS[job_id] = {"video_path": video_path, "pages_dir": pages_dir, "pages": pages}

    return jsonify(
        {
            "job_id": job_id,
            "pages": [
                {
                    "index": p.index,
                    "cropped": p.cropped,
                    "timestamp_sec": round(p.timestamp_sec, 2),
                }
                for p in pages
            ],
        }
    )


@app.route("/api/video/frame/<job_id>/<int:index>")
def api_video_frame(job_id: str, index: int):
    job = VIDEO_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "対象のジョブが見つかりません"}), 404
    path = job["pages_dir"] / f"page_{index:04d}.jpg"
    if not path.exists():
        return jsonify({"error": "画像が見つかりません"}), 404
    return send_file(path, mimetype="image/jpeg")


@app.route("/api/video/process", methods=["POST"])
def api_video_process():
    data = request.get_json(force=True)
    job_id = data.get("job_id")
    included = data.get("included_indices")
    output_dir = (data.get("output_dir") or "").strip()
    run_ocr = bool(data.get("run_ocr"))

    job = VIDEO_JOBS.get(job_id)
    if not job:
        return jsonify({"error": "対象のジョブが見つかりません(再アップロードしてください)"}), 404

    if not output_dir:
        return jsonify({"error": "保存先フォルダを指定してください"}), 400
    if not included:
        return jsonify({"error": "PDFに含めるページがありません"}), 400

    out_path_dir = Path(output_dir).expanduser()
    try:
        out_path_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return jsonify({"error": f"保存先フォルダを作成できません: {exc}"}), 400

    meta = BookMetadata(
        title=(data.get("title") or "").strip(),
        author=(data.get("author") or "").strip(),
        publisher=(data.get("publisher") or "").strip(),
        pub_date=(data.get("pub_date") or "").strip(),
        edition=(data.get("edition") or "").strip(),
    )

    pages_by_index = {p.index: p for p in job["pages"]}
    try:
        image_paths = [pages_by_index[i].image_path for i in included]
    except KeyError:
        return jsonify({"error": "存在しないページが指定されました"}), 400

    assembled_path = job["pages_dir"] / "_assembled.pdf"
    ocr_path = job["pages_dir"] / "_assembled_ocr.pdf"

    try:
        assemble_lib.images_to_pdf(image_paths, assembled_path)
        work_path = assembled_path

        if run_ocr:
            ocr_lib.run_ocr(assembled_path, ocr_path)
            work_path = ocr_path

        filename = build_filename(meta.title, meta.author, meta.publisher, meta.pub_date, meta.edition, "pdf")
        final_path = out_path_dir / filename
        counter = 1
        stem = final_path.stem
        while final_path.exists():
            final_path = out_path_dir / f"{stem} ({counter}).pdf"
            counter += 1

        if meta.is_empty():
            shutil.copyfile(work_path, final_path)
        else:
            metadata_lib.embed_pdf_metadata(work_path, final_path, meta)

    except ocr_lib.OcrError as exc:
        return jsonify({"error": f"OCRに失敗しました: {exc}"}), 500
    except Exception as exc:  # noqa: BLE001
        return jsonify({"error": f"処理に失敗しました: {exc}"}), 500
    finally:
        assembled_path.unlink(missing_ok=True)
        ocr_path.unlink(missing_ok=True)

    return jsonify({"status": "ok", "output_path": str(final_path), "filename": final_path.name})


@app.route("/api/video/cleanup", methods=["POST"])
def api_video_cleanup():
    data = request.get_json(force=True) or {}
    job_id = data.get("job_id")
    job = VIDEO_JOBS.pop(job_id, None) if job_id else None
    if job:
        job["video_path"].unlink(missing_ok=True)
        shutil.rmtree(job["pages_dir"], ignore_errors=True)
    return jsonify({"status": "ok"})


if __name__ == "__main__":
    print(f"一時アップロード先: {UPLOAD_ROOT}")
    app.run(host="127.0.0.1", port=5000, debug=False)
