"""Batch administration with fake paper sources and in-memory request bodies."""

from datetime import date
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from backend.reader import example_image
from backend import app
from backend.catalog import Library, public_data


def sample(index):
    return dict(
        doi=f"10.2345/test.{index}",
        title=f"Paper {index}",
        journal="Example",
        authors="A. Author",
        year=2018,
        license="CC BY 4.0",
    )


class AdminBatchTests(TestCase):
    def setUp(self):
        self.lib = Library(seed=False)
        self.server = SimpleNamespace(lib=self.lib, matches={})

    def action(self, path, body, revision=None):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        handler = object.__new__(app.Handler)
        handler.path = path
        handler.rfile = BytesIO(raw)
        handler.server = self.server
        handler.headers = {
            "Content-Length": str(len(raw)),
            "X-Revision": str(self.lib.revision if revision is None else revision),
        }
        handler.respond = lambda body: body
        return handler.action(path)

    @patch("backend.app.papers.search")
    def test_search_by_year_range_and_collect_fifty(self, search):
        search.return_value = [sample(i) for i in range(50)]
        form = dict(
            query="climate", journal="Example", year_from="2018", year_to="2025", limit="50"
        )
        resp = self.action("/search", form)
        search.assert_called_once_with(
            query="climate", journal="Example", year_from=2018, year_to=2025, limit=50
        )
        ids = [p["doi"] for p in resp["result"]["rows"]]
        self.assertEqual(self.action("/collect", dict(ids=ids))["result"]["added"], 50)
        self.assertEqual(self.action("/collect", dict(ids=ids))["result"]["added"], 0)
        for invalid in (ids + [ids[-1]], ["10.2345/unseen"], [{}], []):
            with self.assertRaises(ValueError):
                self.action("/collect", dict(ids=invalid))
        self.assertEqual(len(self.lib.data["papers"]), 50)

    @patch("backend.app.papers.search")
    def test_search_validates_range_before_remote_calls(self, search):
        for invalid in (
            {"limit": "51"},
            {"limit": 0},
            {"limit": True},
            {"year_to": date.today().year + 1},
            {"year_from": 2024, "year_to": 2022},
            {"year_from": "error"},
        ):
            with self.subTest(invalid), self.assertRaises(ValueError):
                app.harvest(dict(query="water", **invalid))
        search.assert_not_called()
        app.harvest(dict(journal="Example", year_from="", year_to=""))
        search.assert_called_once_with(
            query="", journal="Example", year_from=None, year_to=None, limit=10
        )

    @patch("backend.app.auto_images")
    def test_compact_requests_keep_review_gate_and_revision_guard(self, images):
        self.lib.add_papers([sample(1), sample(2)])
        doi, other = self.lib.data["papers"]
        self.lib.set_link_only(other, True)
        with self.assertRaises(ValueError):
            self.action("/auto", dict(doi=other, compact=True))
        images.assert_not_called()
        images.return_value = [
            dict(label="Fig. 1", image=example_image(0))
        ]
        old = self.lib.revision
        reply = self.action("/auto", dict(doi=doi, compact=True))
        self.assertEqual(set(reply), {"result", "revision", "dirty"})
        self.assertEqual(reply["revision"], old + 1)
        self.assertEqual(reply["result"]["added"], 1)
        self.assertEqual(public_data(self.lib.data)["figures"], [])
        with self.assertRaises(ValueError):
            self.action("/auto", dict(doi=doi, compact=True), revision=old)
        retry = self.action("/auto", dict(doi=doi))
        self.assertIn("state", retry)
        self.assertEqual(retry["result"]["added"], 0)
        self.assertEqual(next(iter(retry["state"]["figures"].values()))["status"], "pending")

    @patch("backend.app.auto_images")
    def test_automated_reimport_respects_excluded_sources_and_flags_maps(self, images):
        self.lib.add_papers([sample(1)])
        doi = next(iter(self.lib.data["papers"]))
        self.lib.data["papers"][doi]["excluded_labels"] = ["Fig. 1"]
        images.return_value = [dict(label="Figure 1", image=b"excluded")]
        with self.assertRaisesRegex(ValueError, "排除"):
            self.action("/auto", dict(doi=doi))
        self.assertFalse(self.lib.data["figures"])
        images.return_value.append(
            dict(
                label="Fig. 2",
                caption="Map of field sites.",
                image=example_image(0),
            )
        )
        self.action("/auto", dict(doi=doi))
        (record,) = self.lib.data["figures"].values()
        self.assertTrue(record["priority"])
        self.assertEqual(record["label"], "Fig. 2")
        self.assertEqual(record["status"], "pending")
        self.assertEqual(public_data(self.lib.data)["figures"], [])

    def test_session_preview_shows_current_pending_edits_only_locally(self):
        self.lib.add_papers([sample(1)])
        doi = next(iter(self.lib.data["papers"]))
        self.lib.add(
            doi, [dict(label="Fig. 1", image=example_image(0))]
        )
        (uid,) = self.lib.data["figures"]
        self.lib.review(
            dict(id=uid, status="pending", title="Test</script><script>", note="internal only")
        )
        view = app.review_page(self.lib.data, "abc123").decode()
        self.assertEqual(view.count('<script nonce="abc123">'), 2)
        self.assertIn("'/thumb/' + f.id", view)
        self.assertIn("'/image/' + f.id", view)
        self.assertIn(uid, view)
        self.assertIn(r"Test\u003c/script>", view)
        self.assertNotIn("internal only", view)
        self.assertNotIn("Test</script>", view)
        self.assertFalse(public_data(self.lib.data)["figures"])
        self.lib.review(dict(id=uid, status="withdrawn"))
        self.assertNotIn(uid, app.review_page(self.lib.data, "abc123").decode())

    def test_batch_startup_does_not_overwrite_or_replace_cloud(self):
        self.lib.add_papers([sample(i) for i in range(240)])
        raw = self.lib.archive()
        root = MagicMock()
        bundle = root.__truediv__.return_value
        bundle.is_file.return_value = True
        bundle.stat.return_value.st_size = len(raw)
        bundle.read_bytes.return_value = raw
        with patch.object(app, "ROOT", root):
            result = app.load_library()
            self.assertEqual(result.data, self.lib.data)
            self.assertFalse(result.dirty)
            self.assertTrue(app.snapshot(result)["startup_bundle"])
            self.assertFalse(app.load_library(empty=True).data["papers"])
            store = Mock()
            empty = Library(seed=False).data
            store.load.return_value = (1, empty)
            self.assertEqual(app.load_library(store).data, empty)
            bundle.read_bytes.assert_called_once()
            bundle.write_bytes.assert_not_called()
            bundle.stat.return_value.st_size = app.MAX_IMPORT + 1
            with self.assertRaises(ValueError):
                app.load_library()
            bundle.read_bytes.assert_called_once()

    def test_index_link_and_picture_approval_are_independent(self):
        record = sample(7)
        self.lib.add_papers([record])
        doi = record["doi"]
        self.lib.add(
            doi, [dict(label="Fig. 1", image=example_image(0))]
        )
        with self.assertRaises(ValueError):
            self.action("/index", dict(doi=doi, enabled="false"))
        enabled = self.action("/index", dict(doi=doi, enabled=True))
        self.assertTrue(enabled["state"]["papers"][doi]["index_public"])
        index = public_data(self.lib.data)
        self.assertEqual([item["doi"] for item in index["papers"]], [doi])
        self.assertEqual(index["figures"], [])
        self.assertEqual(index["links"], [])
        self.action("/index", dict(doi=doi, enabled=False))
        self.assertFalse(public_data(self.lib.data).get("papers"))
        self.assertEqual(next(iter(self.lib.data["figures"].values()))["status"], "pending")

    def test_offline_merge_preserves_existing_and_requires_review(self):
        first, second = sample(1), sample(2)
        self.lib.add_papers([first])
        self.lib.set_index_public(first["doi"], True)
        prior = self.lib.archive()
        batch = Library(seed=False)
        batch.add_papers([dict(first, title="Replacement"), second])
        batch.set_index_public(second["doi"], True)
        batch.add(
            second["doi"],
            [dict(label="Fig. 1", image=example_image(0))],
        )
        raw = batch.archive()
        revision = self.lib.revision
        with self.assertRaisesRegex(ValueError, "刷新"):
            self.action("/merge", raw, revision=revision - 1)
        with patch.object(self.lib, "store", Mock()), self.assertRaisesRegex(ValueError, "云端"):
            self.action("/merge", raw)
        with self.assertRaises(ValueError):
            self.action("/merge", b"invalid")
        self.assertEqual(self.lib.revision, revision)
        merged = self.action("/merge", raw)
        self.assertEqual(merged["result"], dict(added_papers=1, added_figures=1, skipped_papers=1))
        state = merged["state"]
        self.assertEqual(state["revision"], revision + 1)
        self.assertTrue(state["dirty"])
        self.assertEqual(state["papers"][first["doi"]]["title"], first["title"])
        self.assertTrue(state["papers"][first["doi"]]["index_public"])
        self.assertFalse(state["papers"][second["doi"]]["index_public"])
        self.assertEqual(next(iter(state["figures"].values()))["status"], "pending")
        self.assertEqual(self.action("/merge", raw)["result"]["skipped_papers"], 2)
        self.assertEqual(self.lib.revision, revision + 1)
        restored = self.action("/restore", prior)["state"]
        self.assertEqual(list(restored["papers"]), [first["doi"]])
        self.assertFalse(restored["figures"])

    @patch("backend.app.papers.download_figures")
    def test_preserve_specific_source_and_notes(self, download):
        download.return_value = [
            dict(source="https://example.org/chart.png", changes="Source note"),
            dict(source_url="https://example.org/jats.png"),
        ]
        a, b = app.auto_images(sample(1))
        self.assertEqual(a["source"], "https://example.org/chart.png")
        self.assertEqual(a["changes"], "Source note")
        self.assertEqual(b["source"], "https://example.org/jats.png")
