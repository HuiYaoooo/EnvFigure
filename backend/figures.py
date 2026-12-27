"""Extract review candidates from captioned PDFs. Never publish or persist input files."""

from hashlib import sha256
from io import BytesIO
import re
from typing import NamedTuple
import unicodedata

import pymupdf as pdf
from PIL import Image, ImageOps


MB = 1024 * 1024
MAX_PIXELS = 25_000_000
MAX_FIGURES = 60


def _webp(im, edge, quality):
    ratio = min(1, edge / max(im.size))
    size = tuple(max(1, round(n * ratio)) for n in im.size)
    scaled = im.resize(size, Image.Resampling.LANCZOS) if ratio < 1 else im
    buf = BytesIO()
    scaled.save(buf, "WEBP", quality=quality, method=4)
    return buf.getvalue()


def _dhash(rgb):
    """Ignore white margins and stray journal rules for matching only."""
    gray = rgb.convert("L")
    gray.thumbnail((600, 600), Image.Resampling.LANCZOS)
    mask = gray.point(lambda x: 255 if x < 225 else 0)
    w, h = mask.size
    for horizontal in (True, False):
        n = h if horizontal else w
        projection = mask.resize((1, h) if horizontal else (w, 1), Image.Resampling.BOX)
        for i, coverage in enumerate(projection.tobytes()):
            if coverage > 210 and min(i, n - 1 - i) < n * 0.018:
                mask.paste(0, (0, i, w, i + 1) if horizontal else (i, 0, i + 1, h))
    tiny = gray.crop(mask.getbbox()).resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    bits = 0
    for y in range(8):
        for x in range(8):
            i = 9 * y + x
            bits = (bits << 1) | (tiny[i] > tiny[i + 1])
    return f"{bits:016x}"


def process_image(data: bytes) -> dict:
    """White-backed RGB for the gallery. Hash decoded pixels, never the file metadata."""
    if not data or len(data) > 32 * MB:
        raise ValueError("图片为空或超过 32 MiB。")
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "WEBP", "TIFF")) as src:
            if max(src.size) > 16000 or src.width * src.height > MAX_PIXELS:
                raise ValueError("单图限 2500 万像素，长边不超过 16000 像素。")
            if getattr(src, "n_frames", 1) != 1:
                raise ValueError("请导入单帧静态图片。")
            ImageOps.exif_transpose(src, in_place=True)
            if "A" in src.getbands() or "transparency" in src.info:
                rgba = src.convert("RGBA")
                rgb = Image.new("RGB", src.size, "white")
                rgb.paste(rgba, mask=rgba.getchannel("A"))
            else:
                rgb = src.convert("RGB")
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("图片过大、损坏或格式不支持，请使用 PNG、JPEG、WebP 或 TIFF。") from exc

    digest = sha256(f"{rgb.width}x{rgb.height}:RGB:".encode())
    for y in range(0, rgb.height, 512):
        digest.update(rgb.crop((0, y, rgb.width, min(y + 512, rgb.height))).tobytes())
    return {
        "width": rgb.width,
        "height": rgb.height,
        "sha256": digest.hexdigest(),
        "dhash": _dhash(rgb),
        "preview": _webp(rgb, 2000, 91),
        "thumb": _webp(rgb, 540, 85),
    }


def distance(a: str, b: str) -> int:
    """Hamming distance of two dHashes. Similarity is for review, never auto-removal."""
    return (int(a, 16) ^ int(b, 16)).bit_count()


class _Line(NamedTuple):
    box: pdf.Rect
    text: str
    block: int
    label: str


_CAPTION = re.compile(
    r"^(?:(extended\s*data|supplementary|suppl\.?)\s*)?"
    r"(?:fig(?:ure)?\.?|图)\s*(S?\s*\d{1,4})(?=$|[\s|.:。—–·(\-])",
    re.I,
)


def _label(text):
    text = unicodedata.normalize("NFKC", text)
    match = _CAPTION.match(text)
    if not match or re.match(
        r"\s+(?:is|shows?|and|of|in|was|for|to|or)\b", text[match.end() :], re.I
    ):
        return ""
    group, number = match.groups()
    prefix = ""
    if group:
        prefix = "Extended Data " if group.lower().startswith("ext") else "Supplementary "
    return prefix + "Fig. " + number.replace(" ", "").upper()


def _lines(page):
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    lines = []
    for block in page.get_text("dict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"])
            text = " ".join(text.split())
            if text:
                label = _label(text) if line["dir"][0] > 0.98 else ""
                lines.append(_Line(pdf.Rect(line["bbox"]), text, block["number"], label))
    return lines


def _continuation(first, lines, w):
    """A single full-width Nature figure can have a two-column caption underneath."""
    c = first.box
    if c.x0 > 0.2 * w or c.x1 > 0.52 * w:
        return None
    return next(
        (
            t
            for t in lines
            if not t.label
            and 0.49 * w < t.box.x0 < 0.56 * w
            and t.box.width > 0.12 * w
            and abs(t.box.y0 - c.y0) < 1.5
            and abs(t.box.height - c.height) < 1.5
        ),
        None,
    )


def _caption(first, lines):
    """Keep the legible part of this caption block, without running into a sibling figure."""
    parts = [first.text]
    previous = first.box
    for other in lines:
        if other.block != first.block or other.box.y0 <= previous.y0 + 1:
            continue
        if other.label or other.box.y0 - previous.y1 > 6 or abs(other.box.x0 - first.box.x0) > 32:
            break
        parts.append(other.text)
        previous = other.box
    return " ".join(parts)[:2500]


def _graphics(page, lines):
    """Include vector paint operations so a chart need not contain a single embedded image."""
    area = page.rect
    ops = page.get_bboxlog()
    if len(ops) > 200_000:
        raise ValueError(f"第 {page.number + 1} 页图元过多，请单独导入配图。")
    marks, rules = [], []
    for kind, coords in ops:
        if kind not in ("fill-image", "fill-shade", "fill-path", "stroke-path"):
            continue
        rect = pdf.Rect(coords) & area
        if rect.is_empty or rect.get_area() > 0.85 * area.get_area() or rect.width < 0.25:
            continue
        if rect.y1 < 0.08 * area.height and rect.width > area.width * 0.72 and rect.height < 3.5:
            preceded = any(
                t.box.x0 < area.width * 0.15 and -2 <= rect.y1 - t.box.y1 < 14 for t in lines
            )
            if preceded or rect.x0 <= 1 or rect.x1 >= area.width - 1:
                rules.append(rect.y1)
        if (rect.height < 2 and rect.width > area.width * 0.4) or rect.y1 < area.height * 0.035:
            continue  # publisher rules, running header
        marks.append(rect)
    # Only the uppermost cluster of rules separates the header. Lower lines can be axes.
    header = 0
    if rules:
        first = min(rules)
        header = max(y for y in rules if y < first + 4) + 1
        marks = [r for r in marks if r.y1 > header]
    return sorted(marks, key=lambda r: r.y1, reverse=True), header


def _lane(anchor, labels, lines, w, h, continuation):
    """Decide whether a caption belongs to one column or spans the page."""
    c = anchor.box
    if c.x0 >= w * 0.49:
        return w * 0.5, w
    if c.x1 > w * 0.54 or c.x0 > w * 0.30 or continuation:
        return 0, w
    paired = any(t.box.x0 >= 0.49 * w and abs(c.y0 - t.box.y0) < 0.085 * h for t in labels)
    right_text = sum(
        len(t.text) >= 32 and t.box.x0 >= 0.49 * w and 0 < c.y0 - t.box.y1 < 0.24 * h for t in lines
    )
    return (0, w * 0.5) if paired or right_text >= 3 else (0, w)


def _crop(anchor, labels, lines, marks, w, h, continuation, header):
    """Look upward from a figure caption for a continuous region of graphics and labels."""
    x0, x1 = _lane(anchor, labels, lines, w, h, continuation)
    bottom = anchor.box.y0
    # A preceding caption or a paragraph is a stronger boundary than white space.
    top = header
    text = [t for t in lines if x0 <= t.box.x0 < x1 and t.box.y1 <= bottom + 1]
    # Several lines of legend text may sit inside a plot. Do not cut at those lines.
    panels = [
        m
        for m in marks
        if m.width > 0.24 * w
        and m.height > 20
        and bottom - 120 < m.y1 < bottom + 3
        and m.x1 > x0
        and m.x0 < x1
    ]
    long_lines = sorted(
        (t.box for t in text if len(t.text) >= 36 and t.box.width >= w * 0.22), key=lambda r: r.y0
    )
    for a, b in zip(long_lines, long_lines[1:]):
        if abs(a.x0 - b.x0) < 18 and 0 < b.y0 - a.y0 <= max(18, a.height * 1.5):
            if any(rect.contains(b) for rect in panels):
                continue
            top = max(top, b.y1)
    for line in text:
        if line.label and line.box.y1 < bottom - 8:
            top = max(top, line.box.y1)

    box = pdf.Rect()
    for mark in marks:
        if mark.y1 > bottom + 3 or mark.y0 < top - 3 or mark.x0 >= x1 or mark.x1 <= x0:
            continue
        if not x0 <= (mark.x0 + mark.x1) / 2 < x1:
            continue
        if box.is_empty:
            if bottom - mark.y1 > min(120, 0.19 * h):
                break
        elif box.y0 - mark.y1 > min(72, 0.095 * h):
            break
        box |= mark
    if box.width < 42 or box.height < 26 or box.get_area() < w * h * 0.004:
        return None

    # Expand into nearby panel headings, axes, ticks, legends and units before rendering.
    min_y = max(top, box.y0 - 35)
    for line in text:
        r = line.box
        if r.y1 >= min_y and r.y0 >= top - 1 and r.x1 <= x1 + 3 and len(line.text) <= 140:
            box |= r
    clip = (box + (-6, -5, 6, 5)) & pdf.Rect(x0, top, x1, bottom - 0.5)
    return clip if not clip.is_empty else None


def extract_pdf(data: bytes) -> list[dict]:
    """In-memory, 1-based page numbers, unrotated PDF point coordinates, PNG candidate crops."""
    if not data or len(data) > 48 * MB:
        raise ValueError("PDF 为空或超过 48 MiB。")
    if b"%PDF-" not in data[:1024]:
        raise ValueError("文件不是有效的 PDF。")
    result, total = [], 0
    try:
        with pdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                raise ValueError("无法读取加密的 PDF。")
            if not 1 <= len(doc) <= 100:
                raise ValueError("请导入 1 到 100 页的论文。")
            for page in doc:
                if page.rotation:
                    page.set_rotation(0)
                w, h = page.rect.width, page.rect.height
                if max(w, h) > 3000:
                    raise ValueError(f"第 {page.number + 1} 页尺寸过大，请单独导入配图。")
                lines = _lines(page)
                labels = [t for t in lines if t.label]
                if not labels:
                    continue
                if len(labels) > 40 or len(lines) > 5000:
                    raise ValueError(f"第 {page.number + 1} 页版式过于复杂，请单独导入配图。")
                if any(im["width"] * im["height"] > 40_000_000 for im in page.get_image_info()):
                    raise ValueError(f"第 {page.number + 1} 页含超大位图，请单独导入配图。")
                marks, header = _graphics(page, lines)
                for anchor in labels:
                    extra = _continuation(anchor, lines, w)
                    clip = _crop(anchor, labels, lines, marks, w, h, extra, header)
                    if clip is None:
                        continue
                    scale = min(4.0, 2400 / max(clip.width, clip.height))
                    pix = page.get_pixmap(
                        matrix=pdf.Matrix(scale, scale),
                        clip=clip,
                        colorspace=pdf.csRGB,
                        alpha=False,
                        annots=False,
                    )
                    image = pix.tobytes("png")
                    total += len(image)
                    if total > 64 * MB or len(result) >= MAX_FIGURES:
                        raise ValueError("候选图超过 60 张或 64 MiB，请拆分 PDF。")
                    caption = _caption(anchor, lines)
                    if extra:
                        caption += " " + _caption(extra, lines)
                    result.append(
                        {
                            "page": page.number + 1,
                            "label": anchor.label,
                            "caption": caption.strip()[:2500],
                            "image": image,
                            "bbox": [round(x, 2) for x in clip],
                            "warning": "请对照原文检查组图、图例、坐标单位、图注与第三方署名。",
                        }
                    )
    except (RuntimeError, OSError, pdf.FileDataError) as exc:
        raise ValueError("PDF 解析失败，请检查文件是否完整。") from exc
    return result
