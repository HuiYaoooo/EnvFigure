"""Bounded Copernicus JATS adapter, limited to environmental research journals.

Only publisher-registered DOIs and fixed HTTPS paths can select remote resources.
No automatic approval. Keep the original URLs for revisiting each licence.
"""

from __future__ import annotations

import calendar
import datetime as dt
import re
from xml.etree import ElementTree as ET

from . import papers

ISSN = {
    "acp": "1680-7324",
    "hess": "1607-7938",
    "bg": "1726-4189",
    "soil": "2199-398X",
    "tc": "1994-0424",
    "esd": "2190-4987",
    "os": "1812-0792",
    "nhess": "1684-9981",
    "essd": "1866-3516",
}
BY = "https://creativecommons.org/licenses/by/4.0/"
HREF = "{http://www.w3.org/1999/xlink}href"
EXCLUSION = re.compile(
    r"©|copyright|reprinted|permission|adapted (?:from|after)|modified (?:from|after)|"
    r"reproduced|courtesy|licen[cs]e|credit[s:]?|all rights reserved|provided by|"
    r"Google (?:Earth|Maps|Satellite)|OpenStreetMap|Mapbox|Esri|ArcGIS|Bing Maps|"
    r"basemap|base map|photograph|photo by|copied from|taken from|after .{1,24}et al\b|"
    r"originally published|third[- ]party|\bCC[ -]BY|datawrapper|BioRender|world imagery",
    re.I,
)
BAD_TITLE = re.compile(
    r"corrigendum|addendum|correction to|retract|editorial|comment on|reply to|preface|erratum|withdrawn|obituary|foreword|expression of concern",
    re.I,
)


def locations(doi):
    doi = papers.normalize_doi(doi)
    m = re.fullmatch(r"10\.5194/([a-z]+)-(\d+)-(\d+)-(\d{4})", doi)
    if not m or m[1] not in ISSN:
        raise ValueError("不支持该期刊或 DOI 格式。")
    landing = f"https://{m[1]}.copernicus.org/articles/{m[2]}/{m[3]}/{m[4]}/"
    return landing, landing + doi.split("/")[1]


def plain(node):
    if node is None:
        return ""
    return " ".join("".join(node.itertext()).split())


def parse(xml, doi):
    doi = papers.normalize_doi(doi)
    landing, base = locations(doi)
    if b"<!ENTITY" in xml.upper() or b"\x00" in xml:
        raise ValueError("不支持带自定义实体的文献。")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError("期刊 XML 格式不完整。") from exc
    meta = root.find("./front/article-meta")
    if meta is None or plain(meta.find("article-id[@pub-id-type='doi']")).lower() != doi:
        raise ValueError("原文与 DOI 不一致。")
    # Older publisher JATS omits article-type. In that case require an
    # abstract and a structured research body instead of inferring a subtype.
    subtype = root.get("article-type")
    if subtype is None:
        if meta.find("abstract") is None or len(root.findall("body/sec")) < 3:
            raise ValueError("无文章类型，正文结构不足。")
    elif subtype not in ("research-article", "data-paper"):
        raise ValueError("非研究论文或数据论文。")
    title = plain(meta.find("title-group/article-title"))
    journal = plain(root.find("./front/journal-meta/journal-title-group/journal-title"))
    if not title or not journal or BAD_TITLE.search(title):
        raise ValueError("题名、期刊或发文类型不符。")
    if any(
        re.search(r"corrig|retract|errat|correct|concern", a.get("related-article-type", ""), re.I)
        for a in meta.iter("related-article")
    ):
        raise ValueError("相关更正或撤稿需核验。")
    date = meta.find("pub-date")
    if date is None:
        raise ValueError("缺少发表日期。")
    month = plain(date.find("month")).lower()
    months = [m.lower() for m in calendar.month_name]
    month = months.index(month) if month in months else int(month)
    published = dt.date(int(plain(date.find("year"))), month, int(plain(date.find("day"))))
    if published > dt.date.today() or published.year != int(doi[-4:]):
        raise ValueError("日期超前或年份不一致。")
    licenses = meta.findall("permissions/license")
    if len(licenses) != 1:
        raise ValueError("缺少或存在多个期刊许可，请核验。")
    rights = licenses[0]
    declaration = plain(rights)
    urls = re.findall(r"https?://[^\s<>]+", declaration, flags=re.I)
    urls += [v for node in rights.iter() for v in (node.get(HREF), node.get("href")) if v]
    if (
        not urls
        or any(url.rstrip(".,").replace("http://", "https://", 1) != BY for url in urls)
        or re.search(
            r"non[- ]?commercial|no[- ]?deriv|share[- ]?alike|by[- ](?:nc|nd|sa)\b|all rights reserved",
            declaration,
            re.I,
        )
    ):
        raise ValueError("未核实期刊标注的 CC BY 4.0。")
    authors = []
    for person in meta.findall("contrib-group/contrib[@contrib-type='author']"):
        name = " ".join(
            filter(
                None,
                (plain(person.find("name/" + s)) for s in ["given-names", "surname", "suffix"]),
            )
        )
        name = name or plain(person.find("collab"))
        if name:
            authors.append(name)
    if not authors:
        raise ValueError("作者缺失。")
    entries, excluded = [], []
    for fig in root.findall("./body//fig"):
        match = re.fullmatch(r"Fig(?:ure)?\.?\s*(\d{1,3})[.:]?", plain(fig.find("label")), re.I)
        if fig.find("label") is None:
            # Early articles only label figures in the body ID and filename.
            match = re.fullmatch(r"Ch1\.F([1-9]\d{0,2})", fig.get("id", ""))
        graphics = list(fig.iter("graphic"))
        if not match or len(graphics) != 1:
            continue
        n = int(match[1])
        expected = f"{base}-f{n:02d}.png"
        src = graphics[0].get(HREF, "")
        if src not in (expected, expected.replace("https://", "http://"), expected.split("/")[-1]):
            continue
        caption_node = fig.find("caption")
        caption = plain(caption_node)
        if (
            caption_node is not None
            and all(n.tag in ("p", "title") for n in caption_node)
            and not (caption_node.text or "").strip()
        ):
            caption = " ".join(plain(n) for n in caption_node) or caption
        if not caption or fig.find(".//permissions") is not None or EXCLUSION.search(plain(fig)):
            excluded.append(n)
            continue
        entries.append(
            dict(
                label=f"Fig. {n}",
                source=expected,
                caption=caption,
                page=None,
                changes="从开放全文获取原图，生成 WebP 预览和缩略图",
                warning="期刊原图。请核图例完整性、分图来源、地图底图和第三方素材。",
            )
        )
    if not entries:
        raise ValueError("无符合单幅原图和图注许可初筛要求的配图。")
    info = dict(
        doi=doi,
        journal=journal,
        title=title,
        authors=", ".join(authors),
        year=published.year,
        published=published.isoformat(),
        landing=landing,
        xml=base + ".xml",
        license="CC BY 4.0",
        license_url=BY,
        license_text=plain(rights)[:500],
        copyright=plain(meta.find("permissions/copyright-statement")),
        subtype=subtype or "journal-article",
        excluded=excluded,
        figure_candidates=len(entries),
    )
    return info, entries


def candidates(doi):
    _, base = locations(doi)
    return parse(papers._read(base + ".xml", cap=8 * 1024**2, accept="*/*"), doi)


def download(fresh, limit=8):
    if fresh.get("license") != "CC BY 4.0":
        raise ValueError("正式发表版本许可待核验。")
    info, rows = candidates(fresh["doi"])
    if fresh.get("year") != info["year"]:
        raise ValueError("发表年份需核验。")
    budget = 32 * 1024**2
    output = []
    import time

    deadline = time.monotonic() + 75
    for row in rows[:limit]:
        if budget <= 0 or time.monotonic() >= deadline:
            break
        try:
            raw = papers._read(
                row["source"], cap=min(budget, 8 * 1024**2), accept="*/*", deadline=deadline
            )
        except papers.SourceUnavailable:
            if output:
                break
            raise
        budget -= len(raw)
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            output.append(dict(row, image=raw, source_url=row["source"]))
    return output
