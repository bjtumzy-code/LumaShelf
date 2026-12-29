"""Small reproducible fixtures. No network or model weights required."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf
from PIL import Image

from lumashelf import content, index, models, organize


def fake(texts, *args, **kwargs):
    return np.array(
        [[1.0, 0.0] if "dog" in str(t).lower() else [0.0, 1.0] for t in texts],
        dtype="f",
    )


class System(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = index.database(self.root / "store")
        self.addCleanup(self.db.close)
        self.src = self.root / "研究 库"
        self.src.mkdir()
        self.pdf = self.src / "a.PDF"
        with pymupdf.open() as pdf:
            for t in [
                "An introduction to learning about cats",
                "Example text about a dog in the street.",
            ]:
                page = pdf.new_page()
                page.insert_text((72, 80), t, fontsize=16)
            pdf.save(self.pdf)
        for name, value in [
            ("text_vectors", fake),
            ("visual_vectors", fake),
            (
                "tokenizer",
                lambda name: (
                    lambda s, **kw: {"offset_mapping": [(i, i + 1) for i in range(len(s))]}
                ),
            ),
        ]:
            patched = patch.object(models, name, value)
            patched.start()
            self.addCleanup(patched.stop)

    def test_search_preserves_page_and_deduplicates(self):
        index.index_files(self.db, [self.pdf], "paper")
        hits = index.Search(self.db, "paper").query("dog")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["page"], 2)
        self.assertIn("dog", hits[0]["snippet"])

    def test_incremental_and_stale(self):
        self.assertEqual(index.index_files(self.db, [self.pdf], "paper")["indexed"], 1)
        self.assertEqual(index.index_files(self.db, [self.pdf], "paper")["skipped"], 1)
        self.pdf.rename(self.src / "new.pdf")
        self.assertFalse(index.inventory(self.db)[0]["active"])
        self.assertFalse(index.Search(self.db, "paper").query("cat"))

    def test_dry_run_repeat_and_undo(self):
        options = (self.db, [self.pdf], self.src, ["cat"])
        result = organize.organize(*options, dry=True)
        self.assertFalse((self.src / "cat").exists())
        self.assertFalse(result["batch"])
        result = organize.organize(*options)
        target = self.src / "cat" / self.pdf.name
        self.assertTrue(target.exists())
        self.assertEqual(index.inventory(self.db)[0]["path"], str(target))
        again = organize.organize(self.db, [target], self.src, ["cat"])
        self.assertEqual(again["files"][0]["action"], "keep")
        self.assertEqual(organize.undo(self.db, "latest")["restored"], 1)
        self.assertTrue(self.pdf.exists())
        self.assertEqual(index.inventory(self.db)[0]["path"], str(self.pdf))

    def test_duplicate_basename(self):
        nested = self.src / "nested"
        nested.mkdir()
        shutil.copy(self.pdf, nested / self.pdf.name)
        result = organize.organize(self.db, content.files(self.src, "paper"), self.src, ["CV"])
        self.assertEqual(len(content.files(self.src / "CV", "paper")), 2)
        self.assertEqual(organize.undo(self.db, result["batch"])["restored"], 2)

    def test_no_clobber_on_undo(self):
        result = organize.organize(self.db, [self.pdf], self.src, ["CV"])
        self.pdf.write_bytes(b"new data")
        self.assertEqual(organize.undo(self.db, result["batch"])["restored"], 0)
        self.assertEqual(self.pdf.read_bytes(), b"new data")

    def test_no_undo_after_modification(self):
        result = organize.organize(self.db, [self.pdf], self.src, ["CV"])
        Path(result["files"][0]["destination"]).write_bytes(b"changed")
        self.assertEqual(organize.undo(self.db, "latest")["restored"], 0)

    def test_invalid_topics(self):
        for raw in [
            "",
            "a,,b",
            "..",
            "../bad",
            "A,a",
            "bad/x",
            "C:\\temp",
            "CON",
            "a.",
        ]:
            with self.assertRaises(ValueError):
                organize.parse_topics(raw)
        self.assertEqual(organize.parse_topics("CV， 量子计算"), ["CV", "量子计算"])

    def test_symlink_escape(self):
        try:
            (self.src / "CV").symlink_to(self.root, target_is_directory=True)
        except OSError:
            self.skipTest("symlink unsupported")
        with self.assertRaises(ValueError):
            organize.organize(self.db, [self.pdf], self.src, ["CV"])
        self.assertTrue(self.pdf.exists())

    def test_bad_input_isolated(self):
        bad = self.src / "broken.pdf"
        bad.write_text("broken")
        stats = index.index_files(self.db, [bad, self.pdf], "paper")
        self.assertEqual((stats["indexed"], len(stats["errors"])), (1, 1))

    def test_images(self):
        img = self.src / "example.PNG"
        Image.new("RGBA", (8, 8)).save(img)
        self.assertEqual(content.image(img).mode, "RGB")
        index.index_files(self.db, [img], "image")
        self.assertEqual(index.Search(self.db, "image").query("猫")[0]["path"], str(img))

    def test_cli(self):
        script = Path(__file__).resolve().parents[1] / "main.py"
        cmd = [sys.executable, str(script), "--home", str(self.root / "cli")]
        for args in [
            ["status"],
            ["search_paper", "查询", "--files-only"],
            ["search_image", "cat", "--json"],
        ]:
            run = subprocess.run(cmd + args, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
        run = subprocess.run(cmd + ["search_paper", "x", "-k", "0"], capture_output=True)
        self.assertNotEqual(run.returncode, 0)

    def test_caption_compaction(self):
        with patch.object(models, "visual_vectors", side_effect=fake) as model:
            out = models.image_queries(["一张包含自行车的照片", "train"])
            self.assertEqual(model.call_args_list[-1].args[0], ["自行车"])
            np.testing.assert_allclose(np.linalg.norm(out, axis=1), 1, atol=1e-6)

    def test_evaluation_targets(self):
        import json

        root = Path(__file__).resolve().parents[1] / "tools"

        def read(name):
            return json.loads((root / name).read_text(encoding="utf8"))

        refs = read("papers.json")
        first = {k for q, k in read("queries.json")}
        second = {k for q, k in read("additional.json")}
        self.assertEqual((len(refs), len(first), len(second)), (50, 24, 12))
        self.assertTrue(first.isdisjoint(second))
        self.assertTrue((first | second).issubset(refs))

    def test_rank_bilingual(self):
        for name, title in [("x.pdf", "Residual learning"), ("y.pdf", "Translation")]:
            p = self.src / name
            p.write_bytes(b"placeholder")
            index.store(
                self.db, p, "paper", title, index.stamp(p), [(1, title)], np.array([[0.0, 1.0]])
            )
        engine = index.Search(self.db, "paper")
        self.assertEqual(engine.query("残差")[0]["title"], "Residual learning")
        self.assertEqual(engine.query("翻译")[0]["title"], "Translation")
