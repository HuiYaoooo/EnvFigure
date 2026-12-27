"""Hermetic public/private boundary and correction checks."""

import unittest
from unittest.mock import patch
import io
from zipfile import ZipFile
from backend.reader import example_image
from backend import app
from backend import papers
from backend.catalog import Library, public_data

A = "10.1234/workflow"


class Workflow(unittest.TestCase):
    def setUp(self):
        self.lib = Library(seed=False)
        self.lib.add_papers(
            [
                dict(
                    doi=A,
                    authors="Sample",
                    title="Test paper",
                    year=2024,
                    journal="Test Journal",
                    license="CC BY 4.0",
                )
            ]
        )
        self.one = {
            "label": "Fig. 1",
            "kind": "桑基图",
            "image": example_image(0),
        }

    def test_link_only_has_no_picture(self):
        self.lib.set_link_only(A, True)
        with self.assertRaises(ValueError):
            self.lib.add(A, [self.one])
        with ZipFile(io.BytesIO(self.lib.archive(True))) as z:
            self.assertEqual(set(z.namelist()), {"catalog.js", "index.html"})
            self.assertIn(A, z.read("catalog.js").decode())
        self.lib.set_link_only(A, False)
        self.assertEqual(public_data(self.lib.data)["links"], [])
        self.lib.add(A, [self.one])
        with self.assertRaises(ValueError):
            self.lib.set_link_only(A, True)

    def test_correct_crop_keeps_identity_but_clears_rights(self):
        uid = self.lib.add(A, [self.one])["ids"][0]
        initial = self.lib.data["figures"][uid]
        self.lib.replace_picture(uid, example_image(1), 9)
        after = self.lib.data["figures"][uid]
        self.assertNotEqual(after["sha256"], initial["sha256"])
        self.assertEqual((after["page"], after["license"], after["verified"]), (9, "", False))
        self.assertEqual(len(self.lib.blobs), 2)
        self.assertEqual(public_data(self.lib.data)["figures"], [])
        self.lib.review(dict(id=uid, status="link"))
        with self.assertRaises(ValueError):
            self.lib.replace_picture(uid, self.one["image"], 1)

    def test_failed_crop_change_retains_old_data(self):
        uid = self.lib.add(A, [self.one])["ids"][0]
        old = self.lib.data["figures"][uid]
        with self.assertRaises(ValueError):
            self.lib.replace_picture(uid, b"not a picture", 2)
        self.assertEqual(self.lib.data["figures"][uid], old)

    def test_denied_license_does_not_retry_via_pdf(self):
        with patch.object(
            papers, "download_figures", side_effect=ValueError("blocked")
        ), patch.object(papers, "download_pdf") as get:
            with self.assertRaises(ValueError):
                app.auto_images({})
            get.assert_not_called()

    def test_fallback_to_pdf_when_no_xml(self):
        with patch.object(papers, "download_figures", return_value=[]), patch.object(
            papers, "download_pdf", return_value=b"pdf"
        ), patch.object(app, "extract_pdf", return_value=[self.one]) as mock:
            self.assertEqual(app.auto_images({}), [self.one])
            mock.assert_called_once_with(b"pdf")

    def test_only_one_public_cover_even_if_preference_is_withdrawn(self):
        second, first = self.lib.add(
            A,
            [
                dict(self.one, label="Fig. 2", image=example_image(1)),
                self.one,
            ],
        )["ids"]

        def choose(uid, status="approved", **fields):
            self.lib.review(dict(id=uid, status=status, reviewer="Test", verified=True, **fields))

        def covers():
            return [f["id"] for f in public_data(self.lib.data)["figures"] if f["cover"]]

        choose(first)
        choose(second, status="pending", cover=True)
        self.assertEqual(covers(), [first])
        choose(second)
        self.assertEqual(covers(), [second])
        choose(second, status="withdrawn")
        self.assertEqual(covers(), [first])
        choose(second)
        self.assertEqual(covers(), [first])
        choose(first, status="link")
        self.assertEqual(covers(), [second])
        choose(second, status="pending")
        self.assertEqual(covers(), [])

    def test_doi_precedes_journal(self):
        with patch.object(papers, "get_paper", return_value={"doi": A}) as mock:
            rows = app.harvest({"query": "https://doi.org/" + A, "journal": "Nature"})
            self.assertEqual(rows, [{"doi": A}])
            mock.assert_called_once_with(A)


if __name__ == "__main__":
    unittest.main()
