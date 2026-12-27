"""Offline Copernicus JATS and Crossref-to-figure integration tests."""

import unittest
from unittest.mock import patch

from backend import copernicus
from backend import papers


DOI = "10.5194/acp-22-14455-2022"
LANDING = "https://acp.copernicus.org/articles/22/14455/2022/"
BASE = LANDING + "acp-22-14455-2022"
BY = "https://creativecommons.org/licenses/by/4.0/"
NC = BY.replace("/by/", "/by-nc/")
VOR = {"content-version": "vor", "URL": BY, "start": {"date-parts": [[2022, 10, 10]]}}
ROW = {
    "DOI": DOI,
    "container-title": ["Atmospheric Chemistry and Physics"],
    "title": ["Example time series"],
    "published": {"date-parts": [[2022, 10, 10]]},
    "license": [VOR],
}
LICENSE = f'<license><license-p><ext-link xlink:href="{BY}">{BY}</ext-link></license-p></license>'
FIGURE = """<fig id="Ch1.F2"><label>Figure 2</label>
  <caption><p>O<sub>3</sub> observations.</p></caption>
  <graphic xlink:href="acp-22-14455-2022-f02.png"/></fig>"""
XML = f"""<article article-type="research-article" xmlns:xlink="http://www.w3.org/1999/xlink">
  <front><journal-meta><journal-title-group>
    <journal-title>Atmospheric Chemistry and Physics</journal-title>
  </journal-title-group></journal-meta><article-meta>
    <article-id pub-id-type="doi">{DOI}</article-id>
    <title-group><article-title>Example time series</article-title></title-group>
    <contrib-group><contrib contrib-type="author"><name>
      <surname>Chen</surname><given-names>A</given-names>
    </name></contrib></contrib-group>
    <pub-date><day>10</day><month>October</month><year>2022</year></pub-date>
    <permissions>{LICENSE}</permissions><abstract><p>Example.</p></abstract>
  </article-meta></front>
  <body><sec/><sec>{FIGURE}</sec><sec/></body>
</article>"""


class CopernicusTests(unittest.TestCase):
    def test_publisher_path_from_normalized_doi(self):
        self.assertEqual(copernicus.locations("https://doi.org/" + DOI.upper()), (LANDING, BASE))
        for invalid in (
            "10.5194/unknown-22-14455-2022",
            "10.5194/acp-22-14455-2022-extra",
            "10.1234/acp-22-14455-2022",
        ):
            with self.subTest(doi=invalid), self.assertRaises(ValueError):
                copernicus.locations(invalid)

    def test_older_article_without_explicit_type_or_label(self):
        old = XML.replace(' article-type="research-article"', "")
        old = old.replace("<label>Figure 2</label>", "")
        info, rows = copernicus.parse(old.encode(), DOI)
        self.assertEqual(info["published"], "2022-10-10")
        self.assertEqual(info["authors"], "A Chen")
        self.assertEqual(info["license_url"], BY)
        self.assertEqual(info["xml"], BASE + ".xml")
        self.assertEqual([r["label"] for r in rows], ["Fig. 2"])
        self.assertEqual(rows[0]["caption"], "O3 observations.")
        self.assertEqual(rows[0]["source"], BASE + "-f02.png")
        for invalid in (old.replace("<sec/>", ""), old.replace("Ch1.F2", "Ch2.F2")):
            with self.assertRaises(ValueError):
                copernicus.parse(invalid.encode(), DOI)

    def test_article_identity_and_structure(self):
        for invalid in (
            XML.replace(DOI, "10.5194/acp-22-123-2022"),
            XML.replace("<year>2022", "<year>2021"),
            XML.replace("research-article", "editorial"),
            XML.replace("Example time series", "Correction to: Example time series"),
            XML.replace(
                "<abstract>", '<related-article related-article-type="retraction"/><abstract>'
            ),
            '<!DOCTYPE article [<!ENTITY t "example">]>' + XML,
            XML[:-7],
        ):
            with self.subTest(xml=invalid[:45]), self.assertRaises(ValueError):
                copernicus.parse(invalid.encode(), DOI)

    def test_missing_restricted_or_conflicting_article_license(self):
        for license_xml in (
            "",
            LICENSE.replace(BY, NC),
            LICENSE.replace(BY, NC, 1),
            LICENSE + LICENSE.replace(BY, NC),
            LICENSE.replace("</license-p>", f" {NC}</license-p>"),
            LICENSE.replace("</license-p>", " CC BY-NC 4.0</license-p>"),
        ):
            with self.subTest(license=license_xml), self.assertRaises(ValueError):
                copernicus.parse(XML.replace(LICENSE, license_xml).encode(), DOI)

    def test_caption_blocks_are_separated_while_inline_units_stay_together(self):
        xml = XML.replace("<caption>", "<caption><title>Time series.</title>")
        _, rows = copernicus.parse(xml.encode(), DOI)
        self.assertEqual(rows[0]["caption"], "Time series. O3 observations.")

    def test_third_party_figures_excluded_without_losing_eligible_sibling(self):
        first = FIGURE.replace("Ch1.F2", "Ch1.F1").replace("Figure 2", "Figure 1")
        first = first.replace("f02", "f01")
        for restricted in (
            first.replace("observations.", "observations. Map © OpenStreetMap contributors."),
            first.replace("observations.", "observations. Adapted from a third party."),
            first.replace("</fig>", "<permissions/></fig>"),
            first.replace("<caption><p>O<sub>3</sub> observations.</p></caption>", ""),
        ):
            info, rows = copernicus.parse(XML.replace(FIGURE, restricted + FIGURE).encode(), DOI)
            self.assertEqual(info["excluded"], [1])
            self.assertEqual([r["label"] for r in rows], ["Fig. 2"])

    def test_figure_must_be_complete_and_match_publisher_path(self):
        for invalid in (
            XML.replace("acp-22-14455-2022-f02.png", "https://example.invalid/f02.png"),
            XML.replace("-f02.png", "-f03.png"),
            XML.replace("</fig>", '<graphic xlink:href="panel-b.png"/></fig>'),
            XML.replace("Figure 2", "Supplementary Figure 2"),
        ):
            with self.assertRaises(ValueError):
                copernicus.parse(invalid.encode(), DOI)

    def test_download_uses_fresh_metadata_and_only_canonical_https(self):
        png = b"\x89PNG\r\n\x1a\nexample"
        uri = BASE + "-f02.png"
        for src in (uri, uri.replace("https:", "http:"), uri.split("/")[-1]):
            xml = XML.replace("acp-22-14455-2022-f02.png", src).encode()
            with patch("backend.papers._json", return_value={"message": ROW}), patch(
                "backend.papers._read", side_effect=[xml, png]
            ) as read:
                rows = papers.download_figures({"doi": DOI, "xml": "https://example.invalid/"})
            self.assertEqual([c.args[0] for c in read.call_args_list], [BASE + ".xml", uri])
            self.assertEqual(rows[0]["image"], png)
            self.assertEqual(rows[0]["source_url"], uri)
            self.assertFalse(rows[0].get("verified"))

    def test_metadata_gates_precede_image_request(self):
        for row, xml, expected_reads in (
            (dict(ROW, license=[]), XML, 0),
            (dict(ROW, license=[dict(VOR, URL=NC)]), XML, 0),
            (dict(ROW, published={"date-parts": [[2021]]}), XML, 1),
            (ROW, XML.replace(BY, NC), 1),
        ):
            with patch("backend.papers._json", return_value={"message": row}), patch(
                "backend.papers._read", return_value=xml.encode()
            ) as read:
                with self.assertRaises(ValueError):
                    papers.download_figures({"doi": DOI, "license": "CC BY 4.0", "year": 2022})
                self.assertEqual(read.call_count, expected_reads)

    def test_non_png_response_is_not_a_figure(self):
        with patch("backend.papers._json", return_value={"message": ROW}), patch(
            "backend.papers._read", side_effect=[XML.encode(), b"<html>not a figure</html>"]
        ):
            self.assertEqual(papers.download_figures({"doi": DOI}), [])
