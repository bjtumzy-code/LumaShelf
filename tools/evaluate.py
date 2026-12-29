"""Run from repository root with python -m tools.evaluate. Labels are read only here."""

import argparse
import json
from pathlib import Path

import numpy as np

from lumashelf import content, index, models, organize

HERE = Path(__file__).parent
EN = "person|bicycle|car|motorcycle|airplane|bus|train|truck|boat|traffic light|fire hydrant|stop sign|parking meter|bench|bird|cat|dog|horse|sheep|cow|elephant|bear|zebra|giraffe|backpack|umbrella|handbag|tie|suitcase|frisbee|skis|snowboard|sports ball|kite|baseball bat|baseball glove|skateboard|surfboard|tennis racket|bottle|wine glass|cup|fork|knife|spoon|bowl|banana|apple|sandwich|orange|broccoli|carrot|hot dog|pizza|donut|cake|chair|couch|potted plant|bed|dining table|toilet|TV|laptop|mouse|remote control|keyboard|cell phone|microwave|oven|toaster|sink|refrigerator|book|clock|vase|scissors|teddy bear|hair dryer|toothbrush".split(
    "|"
)
ZH = "人|自行车|汽车|摩托车|飞机|公交车|火车|卡车|船|红绿灯|消防栓|停车标志|停车计时器|长椅|鸟|猫|狗|马|绵羊|牛|大象|熊|斑马|长颈鹿|双肩背包|雨伞|手提包|领带|行李箱|飞盘|双板滑雪板|单板滑雪板|运动用球|风筝|棒球棒|棒球手套|滑板|冲浪板|网球拍|瓶子|葡萄酒杯|杯子|餐叉|餐刀|勺子|碗|香蕉|苹果|三明治|橙子|西兰花|胡萝卜|热狗|披萨|甜甜圈|蛋糕|椅子|沙发|盆栽|床|餐桌|马桶|电视|笔记本电脑|鼠标|遥控器|键盘|手机|微波炉|烤箱|烤面包机|水槽|冰箱|书|时钟|花瓶|剪刀|泰迪熊玩具|吹风机|牙刷".split(
    "|"
)
TOPICS = ["CV", "NLP", "多模态", "生成模型", "RL", "具身智能"]


def report_paper(db, papers, additional=False):
    refs = json.loads((HERE / "papers.json").read_text(encoding="utf8"))
    query_file = "additional.json" if additional else "queries.json"
    qs = json.loads((HERE / query_file).read_text(encoding="utf8"))
    if not {k for _, k in qs}.issubset(refs):
        raise ValueError("查询集中的目标文献不在课程清单中")
    engine = index.Search(db, "paper")
    paths = content.files(papers, "paper")
    assert len(paths) == 50 and set(refs) == {p.stem for p in paths}
    assert {r[0]["path"] for r in engine.rows} == set(map(str, paths))
    vectors = models.text_vectors([q for q, _ in qs])
    output = {}
    for mode in ["lexical", "dense", "hybrid_base", "hybrid"]:
        rows = []
        for (q, key), vec in zip(qs, vectors, strict=True):
            hits = engine.query(q, 50, mode, vec)
            order = [Path(r["path"]).stem for r in hits]
            pos = order.index(key)
            rows.append(
                dict(
                    query=q,
                    target=key,
                    rank=pos + 1,
                    first=order[0],
                    first_page=hits[0]["page"],
                )
            )
        output[mode] = dict(
            top1=sum(r["rank"] == 1 for r in rows),
            top3=sum(r["rank"] <= 3 for r in rows),
            mrr=sum(1 / r["rank"] for r in rows) / len(rows),
            n=len(rows),
            queries=rows,
        )
    if additional:
        return output
    labels = dict(
        zip(
            refs,
            [t for t, n in zip(TOPICS, [10, 10, 10, 10, 4, 6], strict=True) for _ in range(n)],
            strict=True,
        )
    )
    rows, errors = organize.classify(paths, TOPICS)
    assert not errors
    decisions = [
        dict(
            id=Path(r["path"]).stem,
            reference=labels[Path(r["path"]).stem],
            prediction=r["topic"],
            semantic=r["semantic_topic"],
            margin=r["margin"],
        )
        for r in rows
    ]
    output["topics"] = dict(
        correct=sum(r["reference"] == r["prediction"] for r in decisions),
        semantic_correct=sum(r["reference"] == r["semantic"] for r in decisions),
        n=len(rows),
        files=decisions,
    )
    return output


def report_images(db, labels):
    engine = index.Search(db, "image")
    stems = [Path(r[0]["path"]).stem for r in engine.rows]
    assert len(set(stems)) == len(stems) == 128 and len(ZH) == len(EN) == 80
    positives = [set() for _ in EN]
    for stem in stems:
        p = labels / (stem + ".txt")
        if p.exists():
            for line in p.read_text(encoding="utf8").splitlines():
                if line.strip():
                    positives[int(line.split()[0])].add(stem)
    ids = [i for i, b in enumerate(positives) if b]
    if not ids:
        raise ValueError("没有找到对应的 COCO128 标注")
    output = {}
    for lang, queries in [
        ("zh_single", [f"一张包含{ZH[i]}的照片" for i in ids]),
        ("zh", [f"一张包含{ZH[i]}的照片" for i in ids]),
        ("en", [f"a photo of {'an' if EN[i][0] in 'aeiou' else 'a'} {EN[i]}" for i in ids]),
    ]:
        encode = models.visual_vectors if lang == "zh_single" else models.image_queries
        vectors = np.vstack([encode(queries[i : i + 16]) for i in range(0, len(ids), 16)])
        rows = []
        for idx, q, v in zip(ids, queries, vectors, strict=True):
            order = [Path(r["path"]).stem for r in engine.query(q, len(stems), vector=v)]
            ranks = [i + 1 for i, k in enumerate(order) if k in positives[idx]]
            ap = sum(j / r for j, r in enumerate(ranks, 1)) / len(ranks)
            rows.append(
                dict(
                    query=q,
                    category=idx,
                    positives=len(ranks),
                    rank=ranks[0],
                    ap=ap,
                    top5=order[:5],
                )
            )
        output[lang] = dict(
            n=len(rows),
            hit1=sum(r["rank"] == 1 for r in rows),
            hit5=sum(r["rank"] <= 5 for r in rows),
            mAP=sum(r["ap"] for r in rows) / len(rows),
            queries=rows,
        )
    return output


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--home", type=Path)
    p.add_argument("--additional", action="store_true", help="改用额外的12条检索问题")
    p.add_argument("--papers", type=Path)
    p.add_argument("--labels", type=Path)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    db = index.database(args.home)
    result = {}
    if args.papers:
        result.update(report_paper(db, args.papers, args.additional))
    if args.labels:
        result.update(report_images(db, args.labels))
    if not result:
        p.error("指定 --papers 或 --labels")
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    print(
        {
            k: {m: v for m, v in row.items() if not isinstance(v, list)}
            for k, row in result.items()
        }
    )
