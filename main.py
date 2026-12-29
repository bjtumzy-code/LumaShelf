"""Unified CLI for the local multimodal library."""

import argparse
import json
import sys
from pathlib import Path

from lumashelf import content, index, organize


def arguments():
    parser = argparse.ArgumentParser(description="LumaShelf · 本地文献与图像助手")
    parser.add_argument("--home", help="独立索引目录，默认为 ~/.lumashelf")
    sub = parser.add_subparsers(dest="command", required=True)
    for command, desc in [
        ("index_papers", "递归索引 PDF"),
        ("index_images", "递归索引图片"),
        ("search_paper", "检索论文与原文"),
        ("search_image", "以文搜图"),
        ("add_paper", "单篇分类、归档并索引"),
        ("organize_papers", "批量分类、归档并索引"),
        ("undo", "按批次撤销移动"),
        ("status", "查看索引与归档情况"),
        ("serve", "只读本地图书馆"),
    ]:
        p = sub.add_parser(command, help=desc)
        if command != "serve":
            p.add_argument("--json", action="store_true", help="输出结构化 JSON")
        if command.startswith("search"):
            p.add_argument("query")
            p.add_argument("-k", "--top-k", type=int, default=5)
            p.add_argument("--files-only", action="store_true")
            if command == "search_paper":
                p.add_argument(
                    "--mode", choices=["dense", "lexical", "hybrid"], default="hybrid"
                )
        elif command in ("add_paper", "organize_papers"):
            p.add_argument("path", type=Path)
            p.add_argument("--topics", required=True)
            p.add_argument("--output", type=Path, help="另选归档根目录")
            p.add_argument("--dry-run", action="store_true", help="仅预览，不移动文件")
        elif command.startswith("index"):
            p.add_argument("path", type=Path)
        elif command == "undo":
            p.add_argument("batch", nargs="?", default="latest")
        elif command == "serve":
            p.add_argument("--port", type=int, default=8765)
    return parser.parse_args()


def run(a, db):
    cmd = a.command
    if cmd.startswith("index"):
        kind = "paper" if cmd == "index_papers" else "image"
        return index.index_files(db, content.files(a.path, kind), kind)
    if cmd.startswith("search"):
        kind = cmd.split("_")[1]
        rows = index.Search(db, kind).query(a.query, a.top_k, getattr(a, "mode", "hybrid"))
        return [r["path"] for r in rows] if a.files_only else rows
    if cmd in ("add_paper", "organize_papers"):
        topics = organize.parse_topics(a.topics)
        p = a.path.expanduser()
        if p.is_symlink():
            raise ValueError("不能移动软链接")
        p = p.resolve(strict=True)
        if cmd == "add_paper":
            if not p.is_file() or p.suffix.lower() != ".pdf":
                raise ValueError("请指定 PDF 文件")
            paths, root = [p], p.parent
        else:
            paths, root = content.files(p, "paper"), p
        if a.output:
            root = a.output.expanduser().resolve()
        return organize.organize(db, paths, root, topics, a.dry_run)
    if cmd == "undo":
        return organize.undo(db, a.batch)
    if cmd == "status":
        rows = index.inventory(db)
        return dict(
            papers=sum(r["active"] and r["kind"] == "paper" for r in rows),
            images=sum(r["active"] and r["kind"] == "image" for r in rows),
            passages=sum(r["chunks"] for r in rows if r["active"] and r["kind"] == "paper"),
            stale=sum(not r["active"] for r in rows),
            batches=[
                dict(r)
                for r in db.execute(
                    "SELECT batch,state,count(*) as files FROM moves GROUP BY batch,state ORDER BY max(seq) DESC LIMIT 15"
                )
            ],
        )
    from lumashelf.web import serve

    serve(db, a.port)


def main():
    a = arguments()
    db = index.database(a.home)
    try:
        result = run(a, db)
        if result is None:
            return 0
        if a.json or isinstance(result, dict):
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif a.files_only:
            for path in result:
                print(path)
        elif not result:
            print("没有可检索的文件，请先建立或更新索引。", file=sys.stderr)
        else:
            for rank, r in enumerate(result, 1):
                print(f"{rank}. {r['title']}  [{r['score']:.4f}]")
                if "page" in r:
                    print(f"   PDF 第 {r['page']} 页 · {r['snippet']}")
                print("   " + r["path"])
        return 1 if isinstance(result, dict) and result.get("errors") else 0
    finally:
        db.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
