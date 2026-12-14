"""動画からページ単位の静止画を抽出するユーティリティ。

スマホ/カメラで紙の書類・本を連続撮影した動画(ページをめくりながら撮影)
から、ページが安定して静止している区間を検出し、各ページにつき
最もピントの合ったフレームを1枚抽出する。

処理の流れ:
  1. 動画を一定間隔でサンプリングしながらフレーム間の変化量(動き)を見て、
     「ページがめくられている最中(動いている)」と「静止して読める状態」を判定
  2. 静止区間ごとに、最もシャープ(ピントが合っている)なフレームを採用
  3. 直前に採用したページ画像とほぼ同じ場合は重複として除外
  4. (任意)書類の四辺を検出して台形補正・トリミング
  5. (任意)コントラスト強調
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

# サンプリングするフレームレート(動画本来のfpsが高くても間引く)
SAMPLE_FPS = 6.0
# 動きスコア(隣接サンプル間の平均輝度差)がこれを超えたら「動いている」とみなす
MOTION_THRESHOLD = 10.0
# 静止区間として認める最低サンプル数(短すぎる静止は手ブレのノイズとみなす)
MIN_STABLE_SAMPLES = 3
# 直前に採用したページ画像との類似度がこれ以上なら重複ページとして除外(0-1、1.0で完全一致)
DUPLICATE_SIMILARITY = 0.985


@dataclass
class ExtractedPage:
    index: int
    image_path: Path
    sharpness: float
    timestamp_sec: float
    cropped: bool


def _sharpness_score(gray: np.ndarray) -> float:
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def _downscaled_gray(frame: np.ndarray, width: int = 320) -> np.ndarray:
    h, w = frame.shape[:2]
    scale = width / w
    small = cv2.resize(frame, (width, max(1, int(h * scale))))
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)


def _similarity(a: np.ndarray, b: np.ndarray) -> float:
    """0(全く違う)〜1(完全一致)のおおまかな類似度。"""
    if a.shape != b.shape:
        b = cv2.resize(b, (a.shape[1], a.shape[0]))
    diff = cv2.absdiff(a, b)
    return 1.0 - (float(np.mean(diff)) / 255.0)


def _order_points(pts: np.ndarray) -> np.ndarray:
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def detect_and_warp_document(frame: np.ndarray) -> tuple[np.ndarray, bool]:
    """書類の四辺を検出し、真上から見たように台形補正する。

    検出できなかった場合は元のフレームをそのまま返す(cropped=False)。
    """
    h, w = frame.shape[:2]
    frame_area = h * w

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(gray, 50, 150)
    edges = cv2.dilate(edges, np.ones((5, 5), np.uint8), iterations=1)

    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]

    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < frame_area * 0.15:
            continue
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)
        if len(approx) != 4 or not cv2.isContourConvex(approx):
            continue

        pts = approx.reshape(4, 2).astype("float32")
        rect = _order_points(pts)
        (tl, tr, br, bl) = rect

        width_a = np.linalg.norm(br - bl)
        width_b = np.linalg.norm(tr - tl)
        max_width = max(int(width_a), int(width_b))

        height_a = np.linalg.norm(tr - br)
        height_b = np.linalg.norm(tl - bl)
        max_height = max(int(height_a), int(height_b))

        if max_width < 50 or max_height < 50:
            continue

        dst = np.array(
            [[0, 0], [max_width - 1, 0], [max_width - 1, max_height - 1], [0, max_height - 1]],
            dtype="float32",
        )
        matrix = cv2.getPerspectiveTransform(rect, dst)
        warped = cv2.warpPerspective(frame, matrix, (max_width, max_height))
        return warped, True

    return frame, False


def enhance_page(frame: np.ndarray) -> np.ndarray:
    """コントラストを強調して読みやすくする(色は保持)。"""
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l = clahe.apply(l)
    lab = cv2.merge((l, a, b))
    return cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)


def extract_pages(
    video_path: Path,
    out_dir: Path,
    auto_crop: bool = True,
    enhance: bool = True,
) -> list[ExtractedPage]:
    out_dir.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise ValueError("動画を開けませんでした。対応形式か確認してください。")

    native_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, round(native_fps / SAMPLE_FPS))

    pages: list[ExtractedPage] = []
    prev_gray_small = None
    stable_buffer: list[tuple[np.ndarray, np.ndarray, float, float]] = []  # frame, gray_small, sharpness, ts
    last_saved_gray_small = None
    frame_idx = 0

    def flush_stable_buffer() -> None:
        nonlocal last_saved_gray_small
        if len(stable_buffer) < MIN_STABLE_SAMPLES:
            stable_buffer.clear()
            return
        best = max(stable_buffer, key=lambda t: t[2])
        frame, _gray_small, sharpness, ts = best

        cropped = False
        result = frame
        if auto_crop:
            result, cropped = detect_and_warp_document(frame)

        # 重複判定は「実際のページ内容(切り出し後)」で比較する。
        # 切り出し前の全体フレームで比較すると、背景部分が同じで
        # 中央の文字だけ変わるようなケースを誤って重複とみなしてしまう。
        content_gray_small = _downscaled_gray(result)

        if last_saved_gray_small is not None:
            sim = _similarity(last_saved_gray_small, content_gray_small)
            if sim >= DUPLICATE_SIMILARITY:
                stable_buffer.clear()
                return

        if enhance:
            result = enhance_page(result)

        idx = len(pages)
        path = out_dir / f"page_{idx:04d}.jpg"
        cv2.imwrite(str(path), result, [cv2.IMWRITE_JPEG_QUALITY, 92])
        pages.append(ExtractedPage(index=idx, image_path=path, sharpness=sharpness, timestamp_sec=ts, cropped=cropped))

        last_saved_gray_small = content_gray_small
        stable_buffer.clear()

    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if frame_idx % step == 0:
            gray_small = _downscaled_gray(frame)
            ts = frame_idx / native_fps

            if prev_gray_small is not None:
                motion = float(np.mean(cv2.absdiff(gray_small, prev_gray_small)))
                if motion > MOTION_THRESHOLD:
                    flush_stable_buffer()
                else:
                    gray_full = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                    stable_buffer.append((frame, gray_small, _sharpness_score(gray_full), ts))

            prev_gray_small = gray_small
        frame_idx += 1

    flush_stable_buffer()
    cap.release()
    return pages
