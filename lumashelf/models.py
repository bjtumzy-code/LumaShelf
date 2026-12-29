"""Lazy encoders. A local mirror may be supplied without contacting the Hub."""

import os
from functools import lru_cache
from pathlib import Path

import numpy as np

TEXT = os.getenv("LUMA_TEXT", "intfloat/multilingual-e5-small")
VISION = os.getenv("LUMA_VISION", "google/siglip2-base-patch16-224")


def source(name):
    root = os.getenv("LUMA_MODELS")
    return str(Path(root) / name) if root else name


def device():
    import torch

    preferred = os.getenv("LUMA_DEVICE")
    if preferred:
        return preferred
    if torch.cuda.is_available():
        return "cuda"
    if torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def normalize(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-12)


@lru_cache
def tokenizer(name):
    from transformers import AutoTokenizer

    return AutoTokenizer.from_pretrained(source(name), use_fast=True)


@lru_cache
def load(name):
    from transformers import AutoModel

    return AutoModel.from_pretrained(source(name), use_safetensors=True).eval().to(device())


def text_vectors(texts, prefix="query"):
    import torch

    model, tok = load(TEXT), tokenizer(TEXT)
    batch = int(os.getenv("LUMA_BATCH", "16"))
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    vectors = []
    with torch.inference_mode():
        for i in range(0, len(order), batch):
            inputs = [f"{prefix}: {texts[k]}" for k in order[i : i + batch]]
            x = tok(
                inputs,
                padding=True,
                pad_to_multiple_of=8,
                truncation=True,
                max_length=512,
                return_tensors="pt",
            ).to(model.device)
            h = model(**x).last_hidden_state
            mask = x.attention_mask.unsqueeze(-1)
            vectors.append(((h * mask).sum(1) / mask.sum(1)).float().cpu().numpy())
    return normalize(np.concatenate(vectors)[np.argsort(order)])


@lru_cache
def processor():
    from transformers import AutoImageProcessor

    return AutoImageProcessor.from_pretrained(source(VISION), use_fast=False)


def visual_vectors(values, *, images=False):
    import torch

    model = load(VISION)
    with torch.inference_mode():
        if images:
            x = processor()(images=values, return_tensors="pt").to(model.device)
            features = model.get_image_features(**x)
        else:
            x = tokenizer(VISION)(
                [q.lower() for q in values],
                padding="max_length",
                max_length=64,
                truncation=True,
                return_tensors="pt",
            )
            features = model.get_text_features(input_ids=x.input_ids.to(model.device))
    return normalize(features.float().cpu().numpy())


def image_queries(queries):
    """Average two formulations of a Chinese caption, without translating it."""
    import re

    result = visual_vectors(queries)
    variants, positions = [], []
    for i, query in enumerate(queries):
        if not re.search(r"[\u4e00-\u9fff]", query):
            continue
        short = re.sub(
            r"^(?:请)?(?:帮我)?(?:查找|搜索|找出|找|给我)?(?:一张|一幅|一些)?(?:含有|包含|拍有|有)?",
            "",
            query.strip(),
        )
        short = re.sub(r"(?:的)?(?:图片|照片|图像|相片)[。！]?$", "", short)
        if short:
            variants.append(short if short != query else f"一张包含{short}的照片")
            positions.append(i)
    if positions:
        result[positions] += visual_vectors(variants)
    return normalize(result)
