"""Train the optional adapter against synthetic glyphs; no GPU, downloads or personal samples."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "personal-handwriting" / "scripts"
sys.path.insert(0, str(SCRIPTS))
HAS_TORCH = importlib.util.find_spec("torch") is not None
if HAS_TORCH:
    import numpy as np
    import torch
    import fit_han
    import sdt
    import stroke


@unittest.skipUnless(HAS_TORCH, "Optional PyTorch training dependency")
class HanTrainingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(torch.set_num_threads, torch.get_num_threads())
        torch.set_num_threads(min(torch.get_num_threads(), 2))

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.keys = [chr(i) for i in (0x4e00, 0x4e8c, 0x5341)]
        self.traces = dict(zip(self.keys, [
            sdt.decode([[32, 256, 480, 256]]),
            sdt.decode([[92, 128, 420, 128], [32, 384, 480, 384]]),
            sdt.decode([[32, 256, 480, 256], [256, 32, 256, 480]]),
        ]))
        self.refs = {}
        for key in self.keys:
            image = Image.new("L", (64, 64), 255)
            for line in self.traces[key]:
                ImageDraw.Draw(image).line([(x / 8, y / 8 - 2) for x, y in line], fill=0, width=4)
            path = self.root / f"{ord(key)}.png"
            image.save(path)
            self.refs[key] = path

    def test_one_example_is_enough_and_changes_unseen_paths(self):
        key = self.keys[0]
        subset = {key: self.refs[key]}
        random_state = torch.random.get_rng_state()
        result = fit_han.fit(subset, self.traces, "cpu")
        self.assertTrue(torch.equal(random_state, torch.random.get_rng_state()))
        fixed, variable, report = result
        self.assertEqual(report["train_count"], 1)
        self.assertEqual(report["validation_count"], 0)
        self.assertEqual(report["test_count"], 0)
        self.assertEqual(report["selection"], "last_epoch_no_validation")
        self.assertIsNone(report["val_after"])
        self.assertIsNone(report["test"])
        self.assertEqual(report["best_epoch"], 40)
        self.assertEqual(report["steps"], 40)
        self.assertLess(report["loss_after"], report["loss_before"])
        self.assertEqual(set(fixed), set(self.keys))
        self.assertEqual(set(variable), set(self.keys))
        self.assertNotEqual(variable[self.keys[2]][0], [[64, 512, 25], [960, 512, 25]])
        self.assertEqual(result, fit_han.fit(subset, self.traces, "cpu"))

    def test_all_selected_and_decodable(self):
        fixed, variable, report = fit_han.fit(self.refs, self.traces, "cpu")
        self.assertEqual(report["train_count"], len(self.refs))
        self.assertEqual(report["steps"], report["epochs"])
        self.assertFalse(any(c in str(report) for c in self.keys))
        for key in self.keys:
            self.assertIsNotNone(sdt.raster(fixed[key]).getbbox())
            self.assertEqual(len(fixed[key]), len(variable[key]))
            for line in variable[key]:
                for x, y, radius in line:
                    self.assertTrue(8 <= radius <= 42)
                    self.assertTrue(radius <= min(x, y) <= max(x, y) <= 1023 - radius)

    def test_held_out_metrics_and_checkpoint(self):
        train, val, test = ({key: self.refs[key]} for key in self.keys)
        fixed, rich, report = fit_han.fit(train, self.traces, "cpu", validation=val, test=test)
        self.assertEqual((report["train_count"], report["validation_count"], report["test_count"]), (1,1,1))
        self.assertEqual((report["epochs"], report["batch"], report["seed"], report["params"]),
                         (40, 12, 1300, 6711))
        self.assertGreater(report["delta_l2"], 0)
        self.assertEqual(report["selection"], "validation_mean_dice")
        self.assertEqual(len(report["history"]), 40)
        chosen = max(report["history"], key=lambda record: record["score"])
        self.assertEqual(report["best_epoch"], chosen["epoch"])
        self.assertEqual(report["val_after"], chosen["val"])
        self.assertEqual(len(report["val_before"]), 3)
        self.assertTrue(all(row["seen"] == 1 and row["grad"] > 0 for row in report["history"]))
        self.assertEqual(len(report["test"]["frozen"]), 3)
        self.assertEqual(len(report["test"]["adapted"]), 3)
        self.assertIn(report["test"]["wins_vs_frozen"], [0, 1])
        self.assertFalse(any(c in json.dumps(report, ensure_ascii=False, allow_nan=False) for c in self.keys))
        other = fit_han.fit(train, self.traces, "cpu", validation=val)
        self.assertEqual((fixed, rich), other[:2])
        self.assertEqual(other[2]["history"], report["history"])

    def test_exact_128px_supervision(self):
        image = Image.new("L", (128, 128), 255)
        ImageDraw.Draw(image).line([(10, 19), (81, 111)], fill=47, width=6)
        path = self.root / "target.png"
        image.save(path)
        expected = np.asarray(image.resize((64, 64), Image.Resampling.LANCZOS), dtype=np.float32)
        self.assertTrue(np.array_equal(fit_han._target(path), (255. - expected) / 255.))

    def test_disjoint_characters_and_images(self):
        train, val, test = ({key: self.refs[key]} for key in self.keys)
        copied = self.root / "duplicate.png"
        copied.write_bytes(next(iter(train.values())).read_bytes())
        for invalid_val, invalid_test in [(train, {}), (val, val), (val, train),
                                          ({self.keys[1]: copied}, {}), (val, {"x": copied})]:
            with self.assertRaises(ValueError):
                fit_han.fit(train, self.traces, "cpu", validation=invalid_val, test=invalid_test)

    def test_full_limits_are_independent(self):
        # Exercise real batches at all three limits using one epoch for speed.
        refs, traces = {}, {}
        for i in range(364):
            key = bytes([0xb0 + i // 94, 0xa1 + i % 94]).decode("gb2312")
            a, b = 16 + i // 20, 20 + i % 20
            traces[key] = sdt.decode([[32, 8*a, 480, 8*b]])
            path = self.root / f"test-{i}.png"
            sample = Image.new("L", (64, 64), 255)
            ImageDraw.Draw(sample).line([(4, a - 2), (60, b - 2)], fill=0, width=4)
            sample.save(path)
            refs[key] = path
        items = list(refs.items())
        train, val, test = dict(items[:300]), dict(items[300:324]), dict(items[324:])
        with patch.object(fit_han, "EPOCHS", 1):
            fixed, variable, report = fit_han.fit(train, traces, "cpu", validation=val, test=test)
        self.assertEqual(report["train_count"], 300)
        self.assertEqual(report["validation_count"], 24)
        self.assertEqual(report["test_count"], 40)
        self.assertEqual(set(fixed), set(refs))
        self.assertEqual(set(variable), set(refs))
        self.assertEqual(report["steps"], report["epochs"] * 25)
        self.assertLess(report["loss_after"], report["loss_before"])
        for invalid_val, invalid_test in [(dict(items[300:325]), {}), ({}, dict(items[300:341]))]:
            with self.assertRaises(ValueError):
                fit_han.fit(train, traces, "cpu", validation=invalid_val, test=invalid_test)

    def test_reject_inconsistent_data(self):
        excess = {chr(0x4e00 + i): self.root / "a.png" for i in range(301)}
        for refs in [{}, excess, {"x": self.root}, {self.keys[0]: self.root / "missing.png"}]:
            with self.assertRaises(ValueError):
                fit_han.fit(refs, self.traces, "cpu")
        with self.assertRaises(ValueError):
            fit_han.fit(self.refs, self.traces, "other")
        with self.assertRaises(ValueError):
            fit_han.fit(self.refs, self.traces | {self.keys[0]: (((10, 80),),)}, "cpu")
        with self.assertRaises(ValueError):
            fit_han.fit(self.refs, {}, "cpu")
        with self.assertRaises(ValueError):
            fit_han.fit(self.refs, self.traces | {0: ()}, "cpu")
        with self.assertRaises(ValueError):
            fit_han.fit(self.refs, self.traces | {self.keys[1]: None}, "cpu")

    def test_empty_and_invalid_points(self):
        for invalid in [[], [[]], [[32, 34, 36]], [[float("nan"), 80]], [[-1, 15]]]:
            with self.assertRaises(ValueError):
                stroke.features(invalid)

    def test_isolated_dot_and_no_cross_stroke_links(self):
        vectors = [[[40, 80], [480, 80, 480, 480]], [[32, 200, 480, 200]]]
        data = stroke.pack(vectors, "cpu")
        points, pen = stroke.Pen()(data)
        im = stroke.ink(points, pen, data[1], 64, data[3])
        self.assertLess(float(im[0, 0, 10, 32].detach()), 0.01)
        self.assertGreater(float(im[0, 0, 10, 5].detach()), .9)
        self.assertTrue(torch.all(stroke.compare(im, im) > .999))


if __name__ == "__main__":
    unittest.main()
