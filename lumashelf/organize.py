"""Topic matching, collision-free filing, and a reversible move journal."""

import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path

import numpy as np

from . import content, models
from .index import index_files

# Concepts, not document IDs. Unknown labels are encoded verbatim.
GROUPS = [
    (
        ("cv", "computer vision", "计算机视觉", "视觉"),
        "computer vision, image recognition, visual features, object detection, semantic segmentation, self-supervised visual representation, video understanding",
    ),
    (
        ("nlp", "自然语言处理", "语言模型", "natural language processing"),
        "natural language processing, text and sentence embeddings, language models, question answering, translation, language understanding, reasoning, information retrieval",
    ),
    (
        ("rl", "reinforcement learning", "强化学习"),
        "reinforcement learning, learning policies from rewards, decision making, agent interacts with environment, policy gradient, actor critic, control",
    ),
    (
        ("multimodal", "多模态", "多模态学习", "vlm", "vision-language"),
        "multimodal learning, vision language model, image text pairs, visual question answering, image captioning, vision-language pretraining",
    ),
    (
        ("generative", "生成模型", "生成式模型", "generative models", "生成式建模"),
        "generative modeling, image synthesis, diffusion models, image generation, video generation, generative adversarial networks, variational inference, flow matching",
    ),
    (
        ("robotics", "embodied ai", "具身智能", "机器人"),
        "robotics, robot manipulation, robotic control, embodied intelligence, vision language action, robot policy",
    ),
]


def parse_topics(raw):
    topics = [t.strip() for t in re.split("[,，]", raw)]
    reserved = {"con", "prn", "aux", "nul"} | {
        f"{p}{i}" for p in ("com", "lpt") for i in range(1, 10)
    }
    for t in topics:
        if (
            not t
            or t.startswith(".")
            or t.endswith(".")
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', t)
            or t.split(".")[0].lower() in reserved
            or len(t.encode()) > 160
        ):
            raise ValueError(f"无效的主题目录名 {t!r}")
    if len({t.casefold() for t in topics}) != len(topics):
        raise ValueError("主题重复")
    return topics


def describe(t):
    return next((description for labels, description in GROUPS if t.casefold() in labels), t)


# Short generic evidence phrases disambiguate closely related domain names.
CUES = {
    "cv": (
        "image recognition",
        "object detection",
        "segmentation",
        "visual features",
        "image classification",
        "visual representation",
        "vision backbone",
        "image patches",
        "图像分类",
        "目标检测",
        "图像分割",
    ),
    "nlp": (
        "language model",
        "llm",
        "machine translation",
        "language understanding",
        "sequence transduction",
        "question answering",
        "sentence embeddings",
        "text generation",
        "语言模型",
        "机器翻译",
    ),
    "rl": (
        "reinforcement learning",
        "policy gradient",
        "actor-critic",
        "cumulative reward",
        "agent's policy",
        "policy optimization",
        "强化学习",
        "策略梯度",
    ),
    "multimodal": (
        "vision-language",
        "image-text",
        "vision and language",
        "visual question answering",
        "multimodal",
        "image captioning",
        "多模态",
        "图文对",
    ),
    "generative": (
        "image generation",
        "generative model",
        "diffusion model",
        "image synthesis",
        "video generation",
        "variational inference",
        "图像合成",
        "生成模型",
    ),
    "robotics": (
        "robot",
        "manipulation",
        "embodied",
        "vision-language-action",
        "robotic control",
        "机器人",
        "具身智能",
    ),
}


def evidence(topic, text):
    name = next((labels[0] for labels, _ in GROUPS if topic.casefold() in labels), None)
    cues = CUES.get(name, (topic.casefold(),))
    return [phrase for phrase in cues if phrase in text.casefold()][:3]


def classify(paths, topics):
    valid, errors = [], []
    for p in paths:
        try:
            title, abstract = content.summary(p)
            valid.append((p, title, abstract))
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append(dict(path=str(p), error=str(exc)))
    if not valid:
        return [], errors
    labels = models.text_vectors([describe(t) for t in topics])
    titles = models.text_vectors([r[1] for r in valid], "passage")
    summaries = models.text_vectors([f"{t}. {a}" for _, t, a in valid], "passage")
    scores = (0.35 * titles + 0.65 * summaries) @ labels.T
    rows = []
    for (p, title, abstract), raw in zip(valid, scores, strict=True):
        cues = [evidence(t, title + " " + abstract) for t in topics]
        s = raw + 0.015 * np.array([len(words) for words in cues])
        order = np.argsort(-s, kind="stable")
        rows.append(
            dict(
                path=str(p),
                title=title,
                topic=topics[order[0]],
                semantic_topic=topics[int(raw.argmax())],
                evidence=cues[order[0]],
                score=float(s[order[0]]),
                alternative=topics[order[1]] if len(topics) > 1 else None,
                margin=float(s[order[0]] - s[order[1]]) if len(topics) > 1 else None,
            )
        )
    return rows, errors


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def transfer(src, dest, checksum):
    # Exclusive creation works across filesystems and refuses existing targets.
    if src.is_symlink() or digest(src) != checksum:
        raise ValueError(f"文件发生变化 {src}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with src.open("rb") as a, dest.open("xb") as b:
        try:
            shutil.copyfileobj(a, b)
            b.flush()
            os.fsync(b.fileno())
            shutil.copystat(src, dest)
            if digest(dest) != checksum or digest(src) != checksum:
                raise OSError("文件校验失败")
        except BaseException:
            b.close()
            dest.unlink(missing_ok=True)
            raise
    src.unlink()


def relocate(db, src, dest, checksum, seq, state):
    transfer(src, dest, checksum)
    with db:
        db.execute("DELETE FROM items WHERE path=?", (str(dest),))
        db.execute("UPDATE items SET path=? WHERE path=?", (str(dest), str(src)))
        db.execute("UPDATE moves SET state=? WHERE seq=?", (state, seq))


def organize(db, paths, root, topics, dry=False):
    rows, errors = classify(paths, topics)
    batch = uuid.uuid4().hex[:12]
    planned = set()
    for r in rows:
        p = Path(r["path"])
        folder = root / r["topic"]
        if folder.is_symlink() or folder.resolve().parent != root:
            raise ValueError(f"拒绝通过软链接归档 {folder}")
        dest = folder / p.name
        r["action"] = "keep" if p == dest else "move"
        i = 1
        while p != dest and (os.path.lexists(dest) or str(dest).casefold() in planned):
            dest = folder / f"{p.stem} ({i}){p.suffix}"
            i += 1
        r["destination"] = str(dest)
        planned.add(str(dest).casefold())
    result = dict(batch=None, files=rows, errors=errors, dry_run=dry)
    if dry:
        return result
    targets = []
    for r in rows:
        src, dest = Path(r["path"]), Path(r["destination"])
        try:
            if r["action"] == "move":
                checksum = digest(src)
                with db:
                    seq = db.execute(
                        "INSERT INTO moves(batch,src,dest,digest,state,category) VALUES(?,?,?,?,?,?)",
                        (batch, str(src), str(dest), checksum, "pending", r["topic"]),
                    ).lastrowid
                result["batch"] = batch
                relocate(db, src, dest, checksum, seq, "done")
            targets.append(dest)
        except (OSError, ValueError) as exc:
            r["action"] = "failed"
            errors.append(dict(path=str(src), error=str(exc)))
    result["index"] = index_files(db, targets, "paper")
    errors.extend(result["index"]["errors"])
    return result


def undo(db, batch):
    if batch == "latest":
        row = db.execute(
            "SELECT batch FROM moves WHERE state='done' ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        if not row:
            raise ValueError("没有可撤销的归档")
        batch = row[0]
    rows = db.execute(
        "SELECT * FROM moves WHERE batch=? AND state='done' ORDER BY seq DESC", (batch,)
    ).fetchall()
    if not rows:
        raise ValueError("批次不存在或已撤销")
    errors = []
    for r in rows:
        p, dest = Path(r["dest"]), Path(r["src"])
        try:
            if dest.parent.resolve() != dest.parent or p.parent.resolve() != p.parent:
                raise ValueError("目录已变为软链接")
            relocate(db, p, dest, r["digest"], r["seq"], "undone")
        except (OSError, ValueError) as exc:
            errors.append(dict(path=str(p), error=str(exc)))
    return dict(batch=batch, restored=len(rows) - len(errors), errors=errors)
