"""Fetch the course list on demand. Leave user files intact."""

import argparse
import json
import shutil
import time
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile


def fetch(url, path):
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".part")
    for attempt in range(3):
        try:
            request = Request(
                url, headers={"User-Agent": "LumaShelf/1.0 (course data downloader)"}
            )
            with urlopen(request, timeout=90) as src, temp.open("wb") as dst:
                shutil.copyfileobj(src, dst)
                size = src.headers.get("Content-Length")
                if size and dst.tell() != int(size):
                    raise OSError("文件不完整")
            with temp.open("rb") as f:
                if not f.read(8).startswith(b"%PDF" if path.suffix == ".pdf" else b"PK"):
                    raise OSError("没有收到预期的 PDF 或 ZIP")
            temp.replace(path)
            return
        except OSError:
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def prepare(root, kind):
    if kind in ("images", "all"):
        archive = root / "coco128.zip"
        fetch(
            "https://github.com/ultralytics/assets/releases/download/v0.0.0/coco128.zip",
            archive,
        )
        with ZipFile(archive) as z:
            for info in z.infolist():
                if info.is_dir() or not info.filename.startswith("coco128/"):
                    continue
                dst = (root / info.filename).resolve()
                if root.resolve() not in dst.parents:
                    raise ValueError("非法压缩包路径")
                if not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(info) as src, dst.open("xb") as f:
                        shutil.copyfileobj(src, f)
        print("COCO128", len(list((root / "coco128/images/train2017").glob("*.jpg"))))
    if kind in ("papers", "all"):
        refs = json.loads(Path(__file__).with_name("papers.json").read_text(encoding="utf8"))
        failed = []
        for key, title in refs.items():
            path = root / "papers" / (key + ".pdf")
            if path.exists():
                continue
            print(key, title, flush=True)
            try:
                fetch("https://arxiv.org/pdf/" + key, path)
            except OSError as exc:
                print(key, exc)
                failed.append(key)
            time.sleep(3.2)
        if failed:
            raise SystemExit("下载失败，可重试 " + ", ".join(failed))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("kind", choices=["papers", "images", "all"])
    p.add_argument("--root", type=Path, default=Path("data"))
    args = p.parse_args()
    prepare(args.root, args.kind)
