"""Offline, deterministic checks. No test needs publisher or cloud credentials."""

import json
import unittest
from unittest.mock import patch

from backend import papers


DOI = "10.1038/s41467-020-20741-9"
PDF = "https://www.nature.com/articles/s41467-020-20741-9.pdf"
VID = "PMC7813828.1"
CC = "https://creativecommons.org/licenses/by/4.0/"
S3 = "s3://pmc-oa-opendata/" + VID + "/"
META = {
    "pmcid": "PMC7813828",
    "version": 1,
    "doi": DOI,
    "is_pmc_openaccess": True,
    "is_manuscript": False,
    "is_retracted": False,
    "license_code": "CC BY",
    "xml_url": S3 + VID + ".xml",
    "pdf_url": S3 + VID + ".pdf",
    "media_urls": [S3 + "one.jpg?md5=abc", S3 + "ext.png", S3 + "../outside.jpg"],
}
ID = {"records": [{"doi": DOI, "versions": [{"pmcid": VID, "current": True}]}]}
VOR = {"content-version": "vor", "URL": CC, "start": {"date-parts": [[2021, 1, 18]]}}
ROW = {
    "DOI": DOI,
    "container-title": ["Nature Communications"],
    "title": ["<i>Plastic</i> trade"],
    "published": {"date-parts": [[2021, 1, 18]]},
    "author": [{"given": "A", "family": "Wen"}],
    "license": [VOR],
    "link": [{"content-type": "application/pdf", "URL": PDF, "content-version": "vor"}],
}
XML = f"""<article xmlns:xlink="http://www.w3.org/1999/xlink">
  <front><article-meta><article-id pub-id-type="doi">{DOI}</article-id></article-meta></front>
  <body>
    <fig><label>Figure 1</label><caption><p>Plastic trade.</p></caption><graphic xlink:href="one.jpg"/></fig>
    <fig><label>Extended Data Fig. 1</label><graphic xlink:href="ext.png"/></fig>
    <fig><label>Figure 2</label><graphic xlink:href="../outside.jpg"/></fig>
    <fig><label>Figure 3</label><graphic xlink:href="unlisted.jpg"/></fig>
    <fig><label>Figure 4</label><graphic xlink:href="one.jpg"/><graphic xlink:href="ext.png"/></fig>
    <graphic xlink:href="one.jpg"/>
  </body>
</article>""".encode()


def as_json(data):
    return json.dumps(data).encode()


class PapersTests(unittest.TestCase):
    def test_normalize_doi(self):
        for entry in ("  doi: " + DOI.upper(), "https://doi.org/" + DOI.replace("/", "%2F"), DOI):
            self.assertEqual(papers.normalize_doi(entry), DOI)
        for entry in (
            "",
            None,
            "//localhost/",
            "10.1234/../files",
            "10.1234/a?b",
            "https://untrusted/" + DOI,
        ):
            with self.assertRaises(ValueError):
                papers.normalize_doi(entry)

    def test_search_dedup_filters(self):
        rows = [
            ROW,
            dict(ROW, DOI=DOI.upper()),
            dict(ROW, DOI="10.1234/a", **{"container-title": ["Nature"]}),
            dict(ROW, DOI="10.1234/b", published={"date-parts": [[2019]]}),
            {"DOI": "bad"},
        ]
        with patch("backend.papers._json", return_value={"message": {"items": rows}}) as get:
            result = papers.search("plastic trade", "Nature Communications", 2020, 2021, 5)
        self.assertEqual([r["doi"] for r in result], [DOI])
        self.assertEqual((result[0]["title"], result[0]["authors"]), ("Plastic trade", "A Wen"))
        self.assertEqual((result[0]["license"], result[0]["pdf_url"]), ("CC BY 4.0", PDF))
        self.assertIn("issn:2041-1723", get.call_args.args[1]["filter"])
        self.assertIn("until-pub-date:2021-12-31", get.call_args.args[1]["filter"])

    def test_query_and_doi(self):
        with patch("backend.papers._json", return_value={"message": ROW}) as get:
            self.assertEqual(papers.search("doi: " + DOI, "Nature"), [])
            self.assertEqual(papers.search(DOI)[0]["doi"], DOI)
            self.assertEqual(get.call_args.args[0], "https://api.crossref.org/works/" + DOI)
            with self.assertRaises(ValueError):
                papers.get_paper("10.1234/other")
        for args in [("", ""), ("x", "", 2020, 2018), ("x", "", None, None, 51)]:
            with self.assertRaises(ValueError):
                papers.search(*args)

    def test_license_gate(self):
        for licenses in (
            [],
            [dict(VOR, **{"content-version": "tdm"})],
            [dict(VOR, start={"date-parts": [[2999, 1, 1]]})],
            [dict(VOR, URL=CC.replace("by/", "by-nc/"))],
            [VOR, dict(VOR, URL="https://other/")],
        ):
            with patch(
                "backend.papers._json", return_value={"message": dict(ROW, license=licenses)}
            ) as req:
                with self.assertRaises(ValueError):
                    papers.download_pdf({"license": "CC BY 4.0", "doi": DOI, "pdf_url": PDF})
                self.assertEqual(req.call_count, 1)

    def test_unverified_publisher_url_is_ignored(self):
        link = dict(ROW["link"][0], URL="https://www.nature.com.evil.invalid/doc.pdf")
        self.assertEqual(papers._paper(dict(ROW, link=[link]))["pdf_url"], "")

    def test_pmc_version_metadata_and_retraction(self):
        for override in [
            {"doi": "10.1234/other"},
            {"version": 2},
            {"license_code": "CC BY-NC"},
            {"is_retracted": True},
            {"is_manuscript": True},
        ]:
            with patch("backend.papers._json", side_effect=[{"message": ROW}, ID, dict(META, **override)]):
                with self.assertRaises(ValueError):
                    papers.download_pdf({"doi": DOI})

    def test_fetch_verified_pdf(self):
        pdf = b"%PDF-1.4\n%%EOF"
        with patch(
            "backend.papers._read", side_effect=[as_json({"message": ROW}), as_json(ID), as_json(META), pdf]
        ) as req:
            self.assertEqual(papers.download_pdf({"doi": DOI, "pdf_url": "http://localhost/"}), pdf)
            self.assertEqual(
                req.call_args.args[0], f"https://pmc-oa-opendata.s3.amazonaws.com/{VID}/{VID}.pdf"
            )
        with patch(
            "backend.papers._read", side_effect=[as_json({"message": ROW}), as_json({}), b"<html></html>"]
        ):
            with self.assertRaises(ValueError):
                papers.download_pdf({"doi": DOI})

    def test_jats_only_referenced_figures(self):
        rows = papers._jats(XML, DOI, VID, META["media_urls"])
        self.assertEqual([row[0] for row in rows], ["Fig. 1", "Extended Data Fig. 1"])
        self.assertEqual(rows[0][1], "Plastic trade.")
        with self.assertRaises(ValueError):
            papers._jats(XML, "10.1234/mismatch", VID, META["media_urls"])

    def test_main_only_and_partial_failure(self):
        responses = [
            as_json({"message": ROW}),
            as_json(ID),
            as_json(META),
            XML,
            b"\xff\xd8\xffimage",
        ]
        with patch("backend.papers._read", side_effect=responses):
            result = papers.download_figures({"doi": DOI}, main_only=True)
            self.assertEqual([row["label"] for row in result], ["Fig. 1"])
        with patch("backend.papers._read", side_effect=responses + [papers.SourceUnavailable("network")]):
            result = papers.download_figures({"doi": DOI})
            self.assertIn("1/2", result[0]["warning"])

    @patch("backend.papers.requests.Session")
    def test_requests_are_bounded_and_never_redirect(self, session):
        client = session.return_value.__enter__.return_value
        response = client.get.return_value.__enter__.return_value
        response.status_code = 302
        with self.assertRaises(ValueError):
            papers._read(PDF)
        self.assertFalse(client.trust_env)
        self.assertIs(client.get.call_args.kwargs["allow_redirects"], False)
        response.status_code = 200
        response.headers = {}
        response.iter_content.return_value = [b"12", b"34"]
        with self.assertRaises(ValueError):
            papers._read(PDF, cap=3)
        response.headers = {"Content-Length": "234"}
        with self.assertRaises(ValueError):
            papers._read(PDF, cap=3)

    @patch("backend.papers.time.sleep")
    def test_throttle_honors_retry_after(self, sleep):
        with patch("backend.papers._request", side_effect=[papers._Throttled("2"), b"ok"]) as call:
            self.assertEqual(papers._read(PDF), b"ok")
            sleep.assert_called_once_with(2)
            self.assertEqual(call.call_count, 2)
        with patch("backend.papers._request", side_effect=papers._Throttled("60")) as call:
            with self.assertRaises(ValueError):
                papers._read(PDF)
            self.assertEqual(call.call_count, 1)


if __name__ == "__main__":
    unittest.main()
