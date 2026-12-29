"""Page-preserving PDF extraction, text windows and image decoding."""

import re
import unicodedata
from contextlib import contextmanager
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from . import models

EXT = {
    "paper": {".pdf"},
    "image": {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"},
}


def files(root, kind):
    root = Path(root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"不是目录 {root}")
    return sorted(
        p
        for p in root.rglob("*")
        if p.suffix.lower() in EXT[kind]
        and p.is_file()
        and not p.is_symlink()
        and not any(x.startswith(".") for x in p.relative_to(root).parts)
    )


def clean(s):
    s = re.sub(r"(?<=[a-z])-\s*\n(?=[a-z])", "", s)
    return unicodedata.normalize("NFKC", " ".join(s.split()))


@contextmanager
def document(path):
    with pymupdf.open(path) as pdf:
        if pdf.needs_pass:
            raise ValueError("PDF 已加密")
        if not pdf.is_pdf or not len(pdf):
            raise ValueError("无效 PDF")
        yield pdf


def title_of(pdf, fallback):
    # Select prominent lines on the first page. Exclude vertical arXiv stamps.
    lines = []
    for block in pdf[0].get_text(
        "dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    )["blocks"]:
        for line in block.get("lines", []):
            if line["dir"][0] < 0.9 or line["bbox"][1] > pdf[0].rect.height * 0.48:
                continue
            spans = line["spans"]
            txt = clean("".join(s["text"] for s in spans))
            if len(txt) > 2:
                lines.append((max(s["size"] for s in spans), txt))
    if lines:
        size = max(x[0] for x in lines)
        title = " ".join(t for s, t in lines if s >= size * 0.90)[:220]
        if title.endswith((":", "：")):
            title = " ".join(t for s, t in lines if s >= size * 0.82)[:220]
        if size >= 13 and len(title) >= 5:
            return re.sub(r" Abstract$", "", title)
    meta = clean(pdf.metadata.get("title") or "")
    return meta[:200] or fallback


def page_text(page):
    return clean(
        "\n".join(
            b[4]
            for b in page.get_text("blocks")
            if b[6] == 0 and not re.match(r"^arXiv:\d", b[4])
        )
    )


def summary(path):
    with document(path) as pdf:
        title = title_of(pdf, path.stem)
        text = " ".join(page_text(p) for p in pdf[: min(2, len(pdf))])
        if len(text) < 35:
            raise ValueError("首页缺少可提取文本，请先 OCR")
        abstract = re.split(r"\babstract\b|摘\s*要", text, maxsplit=1, flags=re.I)[-1]
        return title, abstract[:1450]


def passages(path):
    tok = models.tokenizer(models.TEXT)
    with document(path) as pdf:
        title = title_of(pdf, path.stem)
        for number, page in enumerate(pdf, 1):
            text = page_text(page)
            if not text:
                continue
            spans = tok(
                text,
                add_special_tokens=False,
                return_offsets_mapping=True,
                verbose=False,
            )["offset_mapping"]
            for i in range(0, len(spans), 256):
                end = min(len(spans), i + 304)
                yield title, number, text[spans[i][0] : spans[end - 1][1]]
                if end == len(spans):
                    break


def image(path):
    with Image.open(path) as img:
        return ImageOps.exif_transpose(img).convert("RGB")
