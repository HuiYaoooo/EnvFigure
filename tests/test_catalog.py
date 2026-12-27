"""Exercise the complete in-memory catalog and ZIP boundaries, without network access."""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image, ImageDraw

from backend import catalog
from backend.cloud_store import Conflict


A, B = "10.1234/example-a", "10.1234/example-b"


def article(doi):
    return dict(
        doi=doi,
        journal="Nature",
        authors="Test Author",
        year=2024,
        title="Example " + doi,
        license="CC BY 4.0",
        license_url=catalog.CC,
    )


def candidate(label="Fig. 1", variant=0):
    # Changing a single pixel makes a separate exact hash while preserving the bar chart.
    canvas = Image.new("RGB", (260, 180), "white")
    draw = ImageDraw.Draw(canvas)
    for i in range(4):
        draw.rectangle((40 + i * 50, 100 - 20 * i, 72 + i * 50, 150), fill="#167c68")
    draw.point((60, 120), fill=(22 + variant, 124, 104))
    buf = BytesIO()
    canvas.save(buf, "PNG")
    return dict(
        image=buf.getvalue(),
        label=label,
        kind="柱状图",
        page=3,
        title="科研图例",
        caption="Private caption",
        warning="Private warning",
    )


def decision(uid, **extra):
    return dict(
        dict(
            id=uid,
            status="approved",
            reviewer="Private Reviewer",
            note="Private note",
            verified=True,
        ),
        **extra
    )


def read_public(lib):
    with ZipFile(BytesIO(lib.archive(public=True))) as z:
        script = z.read("catalog.js").decode()
        assert script.startswith("const GALLERY = ") and script.endswith(";")
        data = json.loads(script.removeprefix("const GALLERY = ")[:-1])
        return data, set(z.namelist()), script


def work_zip(data, blobs, *, digests=None):
    parts = {"private.json": json.dumps(data, ensure_ascii=False).encode(), **blobs}
    if digests is None:
        digests = {k: sha256(v).hexdigest() for k, v in parts.items()}
    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        for name, content in parts.items():
            z.writestr(name, content)
        z.writestr("sha256.json", json.dumps(digests))
    return buf.getvalue()


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.lib = catalog.Library(seed=False)
        self.lib.add_papers([article(A), article(B)])

    def test_sample_and_private_roundtrip(self):
        lib = catalog.Library()
        snap = lib.snapshot()
        self.assertEqual((len(snap["papers"]), len(snap["figures"])), (4, 15))
        self.assertEqual(len({p["journal"] for p in snap["papers"].values()}), 3)
        self.assertEqual(snap["links"], [catalog.RCR])
        self.assertEqual({f["legacy"] for f in snap["figures"].values()}, set(range(15)))
        self.assertTrue(all(f["status"] == "pending" for f in snap["figures"].values()))
        self.assertEqual(len(lib.blobs), 30)
        self.assertEqual(lib.add_papers(list(snap["papers"].values())), 0)
        self.assertEqual(
            read_public(lib)[:2],
            ({"figures": [], "links": [catalog.RCR]}, {"index.html", "catalog.js"}),
        )
        uid = next(iter(snap["figures"]))
        lib.review(decision(uid))
        private = lib.archive()
        with ZipFile(BytesIO(private)) as z:
            self.assertEqual(set(z.namelist()), {"sha256.json", "private.json", *lib.blobs})
            self.assertEqual(json.loads(z.read("private.json")), lib.data)
            self.assertEqual(
                json.loads(z.read("sha256.json")),
                {k: sha256(z.read(k)).hexdigest() for k in z.namelist() if k != "sha256.json"},
            )
        self.lib.restore(private)
        self.assertEqual(self.lib.data, lib.data)
        self.assertEqual(self.lib.blobs, lib.blobs)
        self.assertFalse(self.lib.dirty)
        self.assertEqual(read_public(self.lib), read_public(lib))

    def test_public_source_preserves_journal_when_year_is_missing(self):
        uid = self.lib.add(A, [candidate()])["ids"][0]
        self.lib.review(decision(uid))
        paper = self.lib.data["papers"][A]
        for year in (2024, None):
            if year is None:
                paper.pop("year")
            record = read_public(self.lib)[0]["figures"][0]
            self.assertEqual((record["journal"], record["year"]), ("Nature", year))
            self.assertNotIn("description", record)

    def test_public_archive_only_contains_approved_media(self):
        first, other = self.lib.add(A, [candidate(), candidate("Fig. 2", 1)])["ids"]
        self.lib.review(decision(first, title="A <script> B"))
        public, names, script = read_public(self.lib)
        self.assertEqual(len(public["figures"]), 1)
        f = public["figures"][0]
        self.assertEqual(f["id"], first)
        self.assertEqual(f["title"], "A <script> B")
        self.assertEqual(f["license_url"], catalog.CC)
        self.assertEqual(f["url"], "https://doi.org/" + A)
        self.assertEqual(names, {"index.html", "catalog.js", f["thumb"], f["image"]})
        for item in (
            "<script>",
            "Private",
            other,
            "history",
            "reviewer",
            "evidence",
            "caption",
            "warning",
        ):
            self.assertNotIn(item, script)
        self.lib.review(decision(first, status="withdrawn"))
        data, names, _ = read_public(self.lib)
        self.assertEqual(data, {"figures": [], "links": []})
        self.assertEqual(names, {"index.html", "catalog.js"})
        for uid in (first, other):
            self.lib.review(decision(uid, status="link"))
        data, names, _ = read_public(self.lib)
        self.assertEqual(
            data,
            {
                "figures": [],
                "links": [{"title": article(A)["title"], "url": "https://doi.org/" + A}],
            },
        )
        self.assertEqual(names, {"index.html", "catalog.js"})
        history = self.lib.data["figures"][first]["history"]
        self.assertEqual([h["status"] for h in history], ["approved", "withdrawn", "link"])

    def test_incomplete_or_unrecognized_approval_never_changes_catalog(self):
        uid = self.lib.add(A, [candidate()])["ids"][0]
        before = deepcopy(self.lib.snapshot())
        for change in [
            dict(license="CC BY-ND 4.0"),
            dict(evidence="http://example.org"),
            dict(evidence=""),
            dict(verified=False),
            dict(verified="true"),
            dict(reviewer=" "),
            dict(credit=""),
            dict(changes=""),
            dict(kind="超出图型"),
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.lib.review(decision(uid, **change))
            self.assertEqual(self.lib.snapshot(), before)
        self.assertEqual(read_public(self.lib)[0]["figures"], [])

    def test_correctly_separates_numbered_figures_and_similar_images(self):
        out = self.lib.add(
            A,
            [
                candidate(),
                candidate("Figure 1", 1),
                candidate("Fig. 2"),
                candidate("Extended Data Fig. 1", 1),
                candidate("Fig. S1", 2),
                candidate("Fig. 1a", 3),
                candidate("Fig. 1b", 4),
            ],
        )
        self.assertEqual(len(out["skipped"]), 2)
        self.assertEqual(out["added"], 5)
        self.assertEqual(out["similar"], 4)
        self.assertEqual(len(set(out["ids"])), 5)
        for uid in out["ids"][1:]:
            row = self.lib.data["figures"][uid]
            self.assertIn(out["ids"][0], row["similar"])
            self.assertEqual(row["status"], "pending")

    def test_shared_images_keep_distinct_paper_rights(self):
        first = self.lib.add(A, [candidate()])["ids"][0]
        second = self.lib.add(B, [candidate()])["ids"][0]
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.lib.blobs), 2)
        self.assertEqual(self.lib.add(B, [candidate("Fig. 3")])["added"], 0)
        self.lib.review(decision(second))
        self.assertEqual([r["doi"] for r in read_public(self.lib)[0]["figures"]], [B])
        self.lib.review(decision(first))
        data, names, _ = read_public(self.lib)
        self.assertEqual(len(data["figures"]), 2)
        self.assertEqual(len(names), 4)

    def test_batch_error_does_not_leave_partial_papers(self):
        before = deepcopy(self.lib.snapshot())
        with self.assertRaises(ValueError):
            self.lib.add_papers([article("10.1234/example-c"), article("bad DOI")])
        self.assertEqual(self.lib.snapshot(), before)

    def test_invalid_image_or_size_limit_does_not_leave_partial_batch(self):
        before = deepcopy(self.lib.snapshot())
        with self.assertRaises(ValueError):
            self.lib.add(A, [candidate(), dict(label="Fig. 2", image=b"not an image")])
        with patch.object(catalog, "MAX_MEDIA", 1), self.assertRaises(ValueError):
            self.lib.add(A, [candidate()])
        self.assertEqual(self.lib.snapshot(), before)
        self.assertFalse(self.lib.blobs)

    def test_rejects_corrupt_or_public_work_package_without_overwriting(self):
        uid = self.lib.add(A, [candidate()])["ids"][0]
        self.lib.review(decision(uid))
        before = deepcopy(self.lib.snapshot())
        blobs = dict(self.lib.blobs)
        mismatched = deepcopy(self.lib.data)
        mismatched["figures"][uid]["verified"] = False
        for raw in (
            b"bad zip",
            work_zip(self.lib.data, {}),
            self.lib.archive(public=True),
            work_zip(mismatched, blobs),
        ):
            with self.assertRaises(ValueError):
                self.lib.restore(raw)
            self.assertEqual(self.lib.snapshot(), before)
            self.assertEqual(self.lib.blobs, blobs)

    def test_webp_must_match_path_digest_and_decode_within_bounds(self):
        uid = self.lib.add(A, [candidate()])["ids"][0]
        row = self.lib.data["figures"][uid]
        asset, thumb = catalog.key(row), catalog.key(row, True)
        before = deepcopy(self.lib.snapshot())
        original = dict(self.lib.blobs)
        with ZipFile(BytesIO(self.lib.archive())) as z:
            digests = json.loads(z.read("sha256.json"))
        valid_webp = BytesIO()
        Image.new("RGB", (100, 100), "red").save(valid_webp, "WEBP")
        oversized = BytesIO()
        Image.new("RGB", (541, 350), "blue").save(oversized, "WEBP")
        # A change to a valid image with a stale digest must fail. The remaining
        # cases use matching digests to exercise actual decoding and size checks.
        for name, invalid, manifest in [
            (asset, valid_webp.getvalue(), digests),
            (asset, b"RIFF0000WEBPbad", None),
            (asset, candidate()["image"], None),
            (thumb, oversized.getvalue(), None),
        ]:
            raw = work_zip(self.lib.data, {**original, name: invalid}, digests=manifest)
            with self.assertRaises(ValueError):
                self.lib.restore(raw)
            self.assertEqual(self.lib.snapshot(), before)
            self.assertEqual(self.lib.blobs, original)

    def test_explicit_cloud_save_and_reopen(self):
        store = Mock()
        store.load.return_value = (0, {})
        store.save.return_value = 1
        lib = catalog.Library(store=store, seed=False)
        lib.add_papers([article(A)])
        uid = lib.add(A, [candidate()])["ids"][0]
        lib.review(decision(uid))
        before = read_public(lib)
        store.put.assert_not_called()
        store.save.assert_not_called()
        media = dict(lib.blobs)
        lib.save()
        self.assertEqual(store.put.call_count, 2)
        for name, image in media.items():
            store.put.assert_any_call(name, image)
        store.save.assert_called_once_with(0, lib.data)
        self.assertEqual(lib.version, 1)
        self.assertFalse(lib.blobs or lib.dirty)
        store.load.return_value = (1, deepcopy(lib.data))
        store.get.side_effect = media.__getitem__
        reopened = catalog.Library(store=store)
        self.assertEqual(read_public(reopened), before)
        self.assertEqual(store.get.call_count, 2)
        with self.assertRaises(ValueError):
            reopened.restore(self.lib.archive())

    def test_cloud_conflict_keeps_work_recoverable(self):
        store = Mock()
        store.load.return_value = (8, deepcopy(self.lib.data))
        store.save.side_effect = Conflict("更新冲突")
        lib = catalog.Library(store=store)
        lib.add(A, [candidate()])
        before = deepcopy(lib.snapshot())
        with self.assertRaises(Conflict):
            lib.save()
        self.assertEqual(lib.snapshot(), before)
        self.assertTrue(lib.dirty)
        self.lib.restore(lib.archive())
        self.assertEqual(self.lib.data, lib.data)
        self.assertEqual(self.lib.blobs, lib.blobs)

    def test_upload_failure_never_commits_catalog_references(self):
        store = Mock()
        store.load.return_value = (3, deepcopy(self.lib.data))
        store.put.side_effect = [None, RuntimeError("模拟上传中断")]
        lib = catalog.Library(store=store)
        lib.add(A, [candidate()])
        before = deepcopy(lib.snapshot())
        with self.assertRaises(RuntimeError):
            lib.save()
        store.save.assert_not_called()
        self.assertEqual(lib.snapshot(), before)
        self.assertEqual(len(lib.blobs), 2)


if __name__ == "__main__":
    unittest.main()
