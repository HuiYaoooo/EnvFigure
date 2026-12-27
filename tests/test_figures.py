"""In-memory regression fixtures. Run from EnvFigure with python3 -m unittest discover -s tests."""

from io import BytesIO
import unittest

from PIL import Image, ImageDraw
import pymupdf as pdf

from backend.figures import distance, extract_pdf, process_image


def encode(image, fmt, **kwargs):
    buf = BytesIO()
    image.save(buf, fmt, **kwargs)
    return buf.getvalue()


class FigureTests(unittest.TestCase):
    def test_transcodes_and_thumbnails(self):
        source = Image.new("RGB", (2100, 1400), "white")
        ink = ImageDraw.Draw(source)
        ink.ellipse((100, 80, 1200, 1100), fill="#3378cc")
        ink.rectangle((1400, 400, 1900, 900), fill="#94ba5d")
        png = process_image(encode(source, "PNG"))
        lossless = process_image(encode(source, "WEBP", lossless=True))
        jpeg = process_image(encode(source, "JPEG", quality=93))
        self.assertEqual(png["sha256"], lossless["sha256"])
        self.assertNotEqual(png["sha256"], jpeg["sha256"])
        self.assertLessEqual(distance(png["dhash"], jpeg["dhash"]), 4)
        self.assertEqual(distance("ffffffffffffffff", "0"), 64)
        for key, width in (("preview", 2000), ("thumb", 540)):
            with Image.open(BytesIO(png[key])) as im:
                self.assertEqual((im.format, im.width), ("WEBP", width))
                self.assertAlmostEqual(im.width / im.height, 1.5, places=2)

    def test_multi_panel_vector_and_stacked_figures(self):
        with pdf.open() as doc:
            p = doc.new_page(width=600, height=800)
            p.insert_text((40, 40), "Journal running header")
            p.insert_text((40, 119), "a. Trade")
            p.draw_rect((50, 135, 275, 300), fill=(1, 0, 0))
            p.draw_rect((320, 135, 560, 300), fill=(0, 1, 0))
            p.insert_text((220, 320), "Mass (kg per year)")
            p.insert_text((40, 340), "Fig. 1 | Trade by country.")
            p.draw_rect((60, 430, 540, 605), fill=(0, 0, 1))
            p.insert_text((40, 630), "Extended Data Fig. 1. Other countries.")
            p = doc.new_page(width=600, height=800)
            p.draw_rect((70, 140, 420, 345), fill=(0.2, 0.8, 0.6))
            p.insert_text((60, 380), "Figure S1: Supplemental information.")
            rows = extract_pdf(doc.tobytes())
        self.assertEqual(
            [(r["label"], r["page"]) for r in rows],
            [("Fig. 1", 1), ("Extended Data Fig. 1", 1), ("Fig. S1", 2)],
        )
        left, top, right, bottom = rows[0]["bbox"]
        self.assertLess(left, 40)
        self.assertTrue(40 < top < 110)
        self.assertGreater(right, 560)
        self.assertTrue(320 < bottom < 330)
        self.assertGreater(rows[1]["bbox"][1], 340)
        self.assertIn("Trade by country.", rows[0]["caption"])
        with Image.open(BytesIO(rows[0]["image"])) as im:
            self.assertEqual(im.getpixel((im.width // 4, im.height // 2)), (255, 0, 0))
            self.assertEqual(im.getpixel((im.width * 3 // 4, im.height // 2)), (0, 255, 0))

    def test_two_columns_preserve_separate_figures(self):
        with pdf.open() as doc:
            p = doc.new_page(width=600, height=800)
            p.draw_rect((30, 100, 275, 300), fill=(1, 0, 0))
            p.insert_text((30, 324), "Figure 1. West.")
            p.draw_rect((330, 105, 570, 306), fill=(0, 1, 0))
            p.insert_text((330, 328), "Figure 2. East.")
            rows = extract_pdf(doc.tobytes())
        self.assertEqual(len(rows), 2)
        self.assertLess(rows[0]["bbox"][2], 300)
        self.assertGreater(rows[1]["bbox"][0], 300)
        self.assertNotIn("East", rows[0]["caption"])

    def test_wide_panel_two_column_caption_and_header_rule(self):
        with pdf.open() as doc:
            p = doc.new_page(width=600, height=800)
            p.insert_text((40, 32), "Article")
            p.draw_line((40, 39), (560, 39))
            p.insert_text((50, 55), "a. Emissions (tonnes)")
            p.draw_rect((50, 60, 550, 360), color=(0.1, 0.2, 0.4))
            for i in range(4):
                p.insert_text(
                    (325, 215 + 10 * i), "Regional waste management indicators", fontsize=8
                )
            p.insert_text((40, 380), "Fig. 3 | Trade and emissions.", fontsize=9)
            p.insert_text((306, 380), "Data cover 22 countries.", fontsize=9)
            rows = extract_pdf(doc.tobytes())
        self.assertEqual(len(rows), 1)
        left, top, right, bottom = rows[0]["bbox"]
        self.assertTrue(39 < top < 46)
        self.assertLess(left, 50)
        self.assertGreater(right, 550)
        self.assertEqual(
            rows[0]["caption"], "Fig. 3 | Trade and emissions. Data cover 22 countries."
        )

    def test_embedded_raster_and_no_upscaling(self):
        source = encode(Image.new("RGB", (120, 90), "blue"), "PNG")
        with pdf.open() as doc:
            p = doc.new_page()
            p.insert_image((80, 100, 480, 400), stream=source)
            p.insert_text((70, 432), "Fig. 5: Embedded raster.")
            rows = extract_pdf(doc.tobytes())
        self.assertEqual([r["label"] for r in rows], ["Fig. 5"])
        self.assertEqual(Image.open(BytesIO(process_image(source)["thumb"])).size, (120, 90))

    def test_alpha_and_extreme_aspect_ratio(self):
        clear = process_image(encode(Image.new("RGBA", (1, 16000), (1, 2, 3, 0)), "PNG"))
        opaque = process_image(encode(Image.new("RGB", (1, 16000), "white"), "PNG"))
        self.assertEqual(clear["sha256"], opaque["sha256"])
        self.assertEqual(Image.open(BytesIO(clear["thumb"])).size, (1, 540))

    def test_page_margins_only_affect_exact_hash(self):
        chart = Image.new("RGB", (280, 220), "white")
        draw = ImageDraw.Draw(chart)
        draw.rectangle((40, 10, 100, 190), fill="blue")
        draw.rectangle((140, 100, 190, 190), fill="red")
        paper = Image.new("RGB", (540, 320), "white")
        paper.paste(chart, (140, 45))
        draw = ImageDraw.Draw(paper)
        draw.line((0, 0, 539, 0), fill="black")
        draw.line((4, 0, 4, 319), fill="black")
        a, b = (process_image(encode(im, "PNG")) for im in (chart, paper))
        self.assertNotEqual(a["sha256"], b["sha256"])
        self.assertEqual(distance(a["dhash"], b["dhash"]), 0)

    def test_no_full_page_fallback(self):
        with pdf.open() as doc:
            p = doc.new_page()
            p.insert_text((50, 300), "Figure 3. No graphic, only a caption.")
            p = doc.new_page()
            p.draw_rect((80, 90, 270, 250), fill=(0.4, 0.2, 0.1))
            p.insert_text((50, 300), "Fig. 2 shows regional distribution.")
            self.assertEqual(extract_pdf(doc.tobytes()), [])

    def test_invalid_and_oversized(self):
        for raw in (b"", b"%PDF-1.7 broken", b"bad"):
            with self.assertRaises(ValueError):
                extract_pdf(raw)
        for raw in (b"", b"bad", encode(Image.new("L", (16001, 1)), "PNG")):
            with self.assertRaises(ValueError):
                process_image(raw)
        with pdf.open() as doc:
            doc.new_page()
            locked = doc.tobytes(encryption=pdf.PDF_ENCRYPT_AES_256, user_pw="fixture")
            with self.assertRaisesRegex(ValueError, "加密"):
                extract_pdf(locked)


if __name__ == "__main__":
    unittest.main()
