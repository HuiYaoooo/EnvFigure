"""Checks specific to the public checkout and its read-only reader snapshot."""

from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from backend import app, reader


class PublicCheckoutTests(unittest.TestCase):
    def test_demo_cannot_carry_approvals_into_an_export(self):
        lib = app.load_library(empty=True)
        self.assertFalse(lib.data["papers"])
        lib.seed()
        for row in lib.data["figures"].values():
            source = reader.examples()[row["legacy"]]
            self.assertEqual(row["doi"], source["doi"])
            self.assertEqual(row["credit"], source["credit"])
            self.assertEqual(row.get("copyright_notice"), source.get("copyright_notice", ""))
            self.assertEqual(row["history"], [])
            self.assertFalse(row["verified"])
        chosen = next(iter(lib.data["figures"].values()))
        lib.review(dict(id=chosen["id"], status="approved", verified=True,
                        reviewer="Example reviewer", note="Internal example note"))
        with ZipFile(BytesIO(lib.archive(public=True))) as z:
            script = z.read("catalog.js").decode()
            gallery = json.loads(script[len("const GALLERY = "):-1])
            self.assertEqual([item["id"] for item in gallery["figures"]], [chosen["id"]])
            self.assertEqual(set(gallery["citations"]), {chosen["doi"]})
            self.assertNotIn("Example reviewer", script)
            self.assertNotIn("Internal example note", script)
            self.assertEqual(z.read("index.html"), reader.TEMPLATE.read_bytes())

    def test_empty_cloud_starts_without_examples(self):
        store = Mock()
        store.load.return_value = (0, {})
        lib = app.load_library(store)
        self.assertFalse(lib.data["papers"])
        store.save.assert_not_called()

    def test_demo_images_are_confined_to_public_assets(self):
        with patch.object(reader, "examples", return_value={0: {"image": "../private.webp"}}):
            with self.assertRaises(ValueError):
                reader.example_image(0)
