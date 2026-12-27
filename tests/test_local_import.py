"""Local membership is private. Readers see only bibliographic fields and approved media."""

import unittest
from backend.catalog import Library, review_data, public_data
from backend.reader import TEMPLATE
from backend.app import review_page


class LocalImportTests(unittest.TestCase):
    def test_gallery_and_index_share_the_automatic_loader(self):
        reader = TEMPLATE.read_text(encoding="utf-8")
        self.assertNotIn('id="more"', reader)
        self.assertNotIn("加载更多", reader)
        self.assertIn("observer.observe(sentinel)", reader)
        self.assertIn("window.addEventListener('scroll', queueBatch", reader)
        self.assertIn("sentinel.hidden = shown >= matches.length", reader)
        self.assertIn("indexView ? $('records') : $('grid')", reader)

    def test_copyright_and_review_flags_have_separate_visibility(self):
        lib = Library()
        uid = next(iter(lib.data["figures"]))
        pending = next(f for f in review_data(lib.data)["figures"] if f["id"] == uid)
        self.assertTrue(pending["reviewPending"])
        lib.review(
            dict(
                id=uid,
                reviewer="Test reviewer",
                verified=True,
                status="approved",
                copyright_notice="© Authors",
                note="Private review reason",
            )
        )
        local = next(f for f in review_data(lib.data)["figures"] if f["id"] == uid)
        self.assertFalse(local["reviewPending"])
        (item,) = public_data(lib.data)["figures"]
        self.assertEqual(item["copyright_notice"], "© Authors")
        self.assertNotIn("reviewPending", item)
        self.assertNotIn("note", item)
        self.assertNotIn("reviewer", item)
        self.assertEqual(lib.data["figures"][uid]["history"][-1]["copyright_notice"], "© Authors")
        lib.review(dict(id=uid, status="pending"))
        self.assertFalse(public_data(lib.data)["figures"])

    def test_local_sources_stay_out_of_export(self):
        lib = Library(seed=False)
        doi = "10.1234/sample"
        lib.add_papers(
            [
                dict(
                    doi=doi,
                    title="Local record",
                    year=2014,
                    journal="Sample",
                    authors="A. User",
                    topics=["环境教育", "可持续发展"],
                )
            ]
        )
        lib.data["papers"][doi].update(
            localSelection=True,
            localCheckDate="2026-12-26",
            localLicenseCheck="internal notes",
            index_public=True,
            link_only=True,
        )
        self.assertTrue(review_data(lib.data)["papers"][0]["localSelection"])
        self.assertEqual(
            set(public_data(lib.data)["papers"][0]),
            {"doi", "title", "authors", "year", "journal", "topics", "url"},
        )
        self.assertFalse(public_data(lib.data)["figures"])
        lib2 = Library(seed=False)
        lib2.restore(lib.archive())
        self.assertEqual(lib.data, lib2.data)
        self.assertNotIn("internal notes", review_page(lib2.data, "abc").decode())
        lib2.set_index_public(doi, False)
        self.assertNotIn("papers", public_data(lib2.data))

    def test_reader_card_order_and_count_removal(self):
        reader = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("a.append(thumb, body)", reader)
        self.assertIn("body.append(byline(f), heading, fav)", reader)
        self.assertNotIn('id="counts"', reader)
        self.assertNotIn("$('counts')", reader)
        self.assertNotIn("hitCount", reader)
