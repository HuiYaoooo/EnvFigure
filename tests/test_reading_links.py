import unittest
from backend.reader_features import reading_copy


class ReadingLinks(unittest.TestCase):
    def test_pmc_uses_registered_doi_not_imported_link(self):
        hit = reading_copy("10.1038/s41586-025-09998-6", {"landing": "https://example.org/"})
        self.assertEqual(hit, {"provider": "PMC", "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC12851922/"})

    def test_no_embargoed_or_unknown_link(self):
        for doi in ("10.1021/acs.est.6c01438", "10.1234/private"):
            self.assertIsNone(reading_copy(doi, {"landing": "https://pmc.ncbi.nlm.nih.gov/articles/PMC1234/"}))

    def test_copernicus_requires_exact_article(self):
        url = "https://esd.copernicus.org/articles/17/1889/2026/"
        doi = "10.5194/esd-17-1889-2026"
        self.assertEqual(reading_copy(doi, {"landing":url})["url"], url)
        for wrong in (url+"?track=private", url.replace("1889","1859"), "https://example.org/"):
            self.assertIsNone(reading_copy(doi, {"landing":wrong}))

    def test_acl_with_and_without_version(self):
        for prefix in ("10.18653/", "10.18653/v1/"):
            slug = "2026.findings-acl.1067"
            url = "https://aclanthology.org/" + slug + "/"
            self.assertEqual(reading_copy(prefix + slug, {"landing":url})["url"], url)
            self.assertIsNone(reading_copy(prefix + slug, {"landing":url + "x"}))
