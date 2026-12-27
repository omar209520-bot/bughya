"""من مشروع «ورقة» (Waraqa 0.1.2، https://github.com/ieasybooks/waraqa)، رخصة Apache-2.0: انظر LICENSE وNOTICE في هذا المجلّد.
مُعدَّل: أُخذ منه ما يلزم «بُغية» وحده (تهيئةُ قصاصة السطر)، بلا تنزيلٍ ولا اتّصال، ولم يُغيَّر ما أُخذ.

This file is a modified (reduced) copy of code from Waraqa, Copyright 2026 iEasyBooks / Waraqa Contributors, Apache-2.0."""
from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort



def session(model_path: str | Path, threads: int | None = None) -> ort.InferenceSession:
    options = ort.SessionOptions()
    options.log_severity_level = 3  # errors only (some exported graphs carry harmless unused initializers)
    if threads:
        options.intra_op_num_threads = threads
    return ort.InferenceSession(str(model_path), options, providers=["CPUExecutionProvider"])
Box = tuple[float, float, float, float]


def line_height(boxes: Sequence[Sequence[float]]) -> float:
    """Typical text height: median height of line-shaped boxes (at least 3x wider than tall), else all boxes."""
    if not boxes:
        return 0.0
    long = [b[3] - b[1] for b in boxes if b[2] - b[0] > 3 * (b[3] - b[1])]
    return float(np.median(long or [b[3] - b[1] for b in boxes]))
LINE_HEIGHT = 64  # used when a model does not declare its trained line height
MAX_WIDTH = 2048  # allows 512 CTC steps for long, heavily vocalized classical Arabic lines
PAD_RIGHT = 16  # blank columns after each line, matching training
FLATTEN = os.environ.get("WARAQA_FLATTEN", "1") == "1"
UNEVEN = float(os.environ.get("WARAQA_UNEVEN", 40))  # paper brightness range that counts as uneven lighting
FAINT = float(os.environ.get("WARAQA_FAINT", 100))


def scale_to_height(gray: np.ndarray, line_height: int = LINE_HEIGHT, max_width: int = MAX_WIDTH) -> np.ndarray:
    h, w = gray.shape
    new_width = max(8, min(max_width, round(w * line_height / h)))
    interp = cv2.INTER_CUBIC if h < line_height else cv2.INTER_AREA
    resized = cv2.resize(gray, (new_width, line_height), interpolation=interp)
    return 1.0 - resized.astype(np.float32) / 255.0


def _paper(gray: np.ndarray) -> np.ndarray:
    """The paper without text: wide morphological closing and blur."""
    k = max(3, (min(gray.shape) // 3) | 1)
    paper = cv2.morphologyEx(gray, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    return cv2.blur(paper, (k, k))


def _stretch(gray: np.ndarray) -> np.ndarray:
    lo, hi = (float(v) for v in np.percentile(gray, (1, 99)))
    if hi - lo < 25:
        return gray
    return np.clip((gray.astype(np.float32) - lo) * (255.0 / (hi - lo)), 0, 255).astype(np.uint8)


def _is_dark(gray: np.ndarray) -> bool:
    lo, hi = (float(v) for v in np.percentile(gray, (1, 99)))
    return hi - lo >= 25 and (gray > (lo + hi) / 2).mean() < 0.5


def normalize_contrast(gray: np.ndarray, gentle: bool = False) -> np.ndarray:
    """Dark text on light paper: invert dark mode, flatten uneven paper, stretch faint print."""
    if min(gray.shape) < 4:
        return gray
    if _is_dark(gray):
        gray = 255 - gray
    if min(gray.shape) >= 8:
        paper = _paper(gray)
        p_lo, p_hi = (float(v) for v in np.percentile(paper, (5, 95)))
        if FLATTEN and (not gentle or p_hi - p_lo > UNEVEN):
            flat = gray.astype(np.float32) / np.maximum(paper.astype(np.float32), 1) * 255
            gray = np.clip(flat, 0, 255).astype(np.uint8)
    lo, hi = (float(v) for v in np.percentile(gray, (1, 99)))
    if not gentle or hi - lo < FAINT:
        gray = _stretch(gray)
    return gray


def line_crop(gray: np.ndarray, b: Box, neighbors: list[Box] | None = None) -> np.ndarray:
    """Line crop with training-matched margins, clamped vertically against overlapping neighbor lines."""
    height, width = gray.shape
    x0, y0, x1, y1 = b
    h = max(4.0, y1 - y0)

    top_limit, bot_limit = 0.0, float(height)
    if neighbors:
        cy_b = 0.5 * (y0 + y1)
        for nb in neighbors:
            if nb == b or min(x1, nb[2]) - max(x0, nb[0]) <= 0:
                continue
            cy_n = 0.5 * (nb[1] + nb[3])
            if cy_n < cy_b:
                top_limit = max(top_limit, min(0.5 * (nb[3] + y0), y0 + 0.12 * h))
            elif cy_n > cy_b:
                bot_limit = min(bot_limit, max(0.5 * (y1 + nb[1]), y1 - 0.12 * h))

    sx0, sx1 = max(0, round(x0 - 0.25 * h)), min(width, round(x1 + 0.25 * h))
    sy0, sy1 = max(0, round(max(top_limit, y0 - 0.14 * h))), min(height, round(min(bot_limit, y1 + 0.14 * h)))
    if sy1 <= sy0:
        sy0, sy1 = max(0, round(y0)), min(height, round(y1))
    if sx1 <= sx0:
        sx0, sx1 = max(0, round(x0)), min(width, round(x1))
    crop = gray[sy0:sy1, sx0:sx1]
    if not crop.size:
        return crop

    pad_t = max(0, sy0 - round(y0 - 0.18 * h))
    pad_b = max(0, round(y1 + 0.18 * h) - sy1)
    pad_l = max(0, sx0 - round(x0 - 0.35 * h))
    pad_r = max(0, round(x1 + 0.35 * h) - sx1)
    if pad_t or pad_b or pad_l or pad_r:
        paper = int(np.percentile(crop, 90))
        crop = cv2.copyMakeBorder(crop, pad_t, pad_b, pad_l, pad_r, cv2.BORDER_CONSTANT, value=paper)
    return crop
