"""Paper topics, bilingual titles and compatibility with schema-1 catalogs."""

from copy import deepcopy
from io import BytesIO
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

from backend.reader import example_image
from backend import catalog


class TopicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sample = catalog.Library()

    def setUp(self):
        self.lib = deepcopy(self.sample)
        self.paper = next(iter(self.lib.data["papers"].values()))
        figures = self.lib.data["figures"].values()
        self.ids = [f["id"] for f in figures if f["doi"] == self.paper["doi"]]

    def review(self, index, **fields):
        self.lib.review(
            dict(id=self.ids[index], status="approved", reviewer="Test", verified=True, **fields)
        )

    def test_topics_apply_to_paper_titles_to_individual_figures(self):
        self.assertEqual(self.lib.snapshot()["topics"], catalog.TOPICS)
        self.assertEqual(
            catalog.TOPICS[:8],
            [
                "废塑料贸易",
                "环境影响评估",
                "贸易流向",
                "回收经济性",
                "污染排放",
                "系统边界",
                "情景比较",
                "不确定性",
            ],
        )
        self.assertEqual(len(set(catalog.TOPICS)), 28)
        self.assertEqual(catalog.TOPICS[-2:], ["环境教育", "可持续发展"])
        self.assertEqual(len(catalog.TOPICS), len(set(catalog.TOPICS)))
        self.assertTrue(all(f["title_en"] for f in self.lib.data["figures"].values()))
        self.assertTrue(all(p["topics"] for p in self.lib.data["papers"].values()))
        tags = ["废塑料贸易", "环境影响评估"]
        self.review(0, topics=tags + tags, title_en="  Trade  ", description="Private text")
        self.review(1)
        self.assertEqual(self.paper["topics"], tags)
        figures = catalog.public_data(self.lib.data)["figures"]
        self.assertEqual([f["topics"] for f in figures], [tags, tags])
        self.assertEqual(figures[0]["title_en"], "Trade")
        self.assertNotEqual(figures[1]["title_en"], "Trade")
        self.assertEqual(sum(f["cover"] for f in figures), 1)
        with ZipFile(BytesIO(self.lib.archive(public=True))) as z:
            script = z.read("catalog.js").decode()
            for text in ("Private text", '"description"', '"caption"'):
                self.assertNotIn(text, script)
        self.review(0)
        self.assertEqual(self.lib.data["figures"][self.ids[0]]["title_en"], "Trade")
        self.review(0, topics=[], title_en="")
        restored = catalog.Library(seed=False)
        restored.restore(self.lib.archive())
        self.assertEqual(restored.data["papers"][self.paper["doi"]]["topics"], [])
        self.assertEqual(restored.data["figures"][self.ids[0]]["title_en"], "")

    def test_invalid_metadata_or_failed_approval_is_atomic(self):
        before = deepcopy(self.lib.snapshot())
        for bad in [
            dict(topics="系统边界"),
            dict(topics=None),
            dict(topics=["系统边界", "未知标签"]),
            dict(topics=[{}]),
            dict(title_en=[]),
            dict(title_en=None),
            dict(title_en="x" * 501),
            dict(topics=["系统边界"], title_en="Test", license=""),
        ]:
            with self.subTest(fields=bad), self.assertRaises(ValueError):
                self.review(0, **bad)
            self.assertEqual(self.lib.snapshot(), before)

    def test_old_private_and_cloud_catalogs_keep_edits_and_status(self):
        self.review(0)
        expected = deepcopy(self.lib.data)
        for p in self.lib.data["papers"].values():
            del p["topics"]
        for f in self.lib.data["figures"].values():
            del f["title_en"]
        # A renamed or replaced figure must not inherit an obsolete translation.
        for i, change in [(1, dict(title="新图名")), (2, dict(source=""))]:
            self.lib.data["figures"][self.ids[i]].update(change)
            expected["figures"][self.ids[i]].update(change, title_en="")
        restored = catalog.Library(seed=False)
        restored.restore(self.lib.archive())
        self.assertEqual(restored.data, expected)
        store = Mock()
        store.load.return_value = (5, deepcopy(self.lib.data))
        self.assertEqual(catalog.Library(store=store).data, expected)
        store.save.assert_not_called()

    def test_no_inferred_labels_for_new_or_unrelated_legacy_records(self):
        doi = "10.1234/another-paper"
        self.lib.add_papers([dict(doi=doi, title="Trade", journal="Nature", authors="Test")])
        candidate = dict(self.lib.data["figures"][self.ids[0]])
        candidate["image"] = example_image(0)
        del candidate["title_en"]
        uid = self.lib.add(doi, [candidate])["ids"][0]
        self.assertEqual(self.lib.data["papers"][doi].pop("topics"), [])
        self.assertEqual(self.lib.data["figures"][uid].pop("title_en"), "")
        restored = catalog.Library(seed=False)
        restored.restore(self.lib.archive())
        self.assertEqual(restored.data["papers"][doi]["topics"], [])
        self.assertEqual(restored.data["figures"][uid]["title_en"], "")


if __name__ == "__main__":
    unittest.main()
