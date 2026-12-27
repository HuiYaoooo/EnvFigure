"""Build a private review package from open environmental research.

Example: python3 -m backend.harvest_pmc --output ./pmc-batch --start 2018 --end 2026 --per-year 14
Run in a new output directory. Only title, journal and date filters or public PMC IDs
are sent. Never changes an existing catalog, approves images, or publishes a site.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import datetime
from io import BytesIO
import json
from pathlib import Path
import re
import time
import xml.etree.ElementTree as ET

from PIL import Image
import requests

from . import papers
from .catalog import Library

link = "{http://www.w3.org/1999/xlink}href"
S3 = "https://pmc-oa-opendata.s3.amazonaws.com/"
CC = "https://creativecommons.org/licenses/by/4.0/"
api = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
main = [
    "Environ Sci Technol",
    "Environ Sci Technol Lett",
    "Environ Int",
    "Environ Health Perspect",
    "Environ Res",
    "Water Res",
    "Environ Pollut",
    "Environ Sci Process Impacts",
    "Environ Res Lett",
    "J Hazard Mater",
    "Sci Total Environ",
    "Glob Chang Biol",
    "Commun Earth Environ",
    "Nat Sustain",
    "Nat Water",
    "Nat Clim Chang",
    "Nat Geosci",
    "Nat Ecol Evol",
]
alt = [
    "Nat Commun",
    "Sci Adv",
    "Nat Commun Earth Environ",
    "PNAS Nexus",
    "Nature",
    "Proc Natl Acad Sci U S A",
    "Science",
    "Nat Energy",
    "One Earth",
    "Environ Res Commun",
    "npj Clim Atmos Sci",
]
terms = [
    "pollution",
    "carbon",
    "climate",
    "biodiversity",
    "wastewater",
    "soil",
    "drought",
    "forests",
    "environmental",
    "warming",
    "plastic",
    "microplastics",
    "emissions",
    "ocean",
    "methane",
    "rainfall",
    "wetlands",
    "river",
    "groundwater",
    "precipitation",
    "extreme heat",
    "glaciers",
    "flood",
    "atmospheric",
    "renewable energy",
    "heatwaves",
    "decarbonization",
    "air quality",
    "PFAS",
    "PM2.5",
    "global warming",
    "coral reefs",
    "recycling",
    "deforestation",
    "plastic waste",
]
avoid = re.compile(
    r"correction|corrigendum|erratum|review|retract|protocol|commentar|perspective:|editorial|addendum|errata|reply to|cancer|antibiotic|resistan|virus|COVID|SARS|bacteria|nanoparticle|doped|biosynthe|microbial|genom|epidemi|patient|[Cc]arbon (?:di|mono)xide sensor|disease|in vitro|mortality in|plastici[tz]|diabetes|allerg|pathogen|sex[ -]|suicid|asthma|pregnan|pediatric|cardio|drug|immun|neuro|molecul|plastid|carbon (?:nitride|nanotube|quantum|dots)|graphene|energy storage|cellular|cataly|endocrin|battery|electrochemical|photovoltaic cell|biochar",
    re.I,
)
omit = [
    "10.1021/acs.est.4c02149",
    "10.1038/s41467-020-20741-9",
    "10.1038/s41467-024-51923-4",
    "10.1038/s41586-024-07758-6",
]


def candidates(year, fetch):
    # Take one relevance-ranked page per pool, then balance journals.
    end = min(datetime.date(year, 12, 31), datetime.date.today())

    sources = {}
    for s in ("a", "b"):
        journals = main if s == "a" else alt
        query = (
            "("
            + " OR ".join(f'JOURNAL:"{name}"' for name in journals)
            + ") AND ("
            + " OR ".join(f'TITLE:"{word}"' for word in terms)
            + ') AND LICENSE:"cc by" AND FIRST_PDATE:['
            + str(year)
            + "-01-01 TO "
            + end.isoformat()
            + "]"
        )
        response = json.loads(fetch(api, params=dict(query=query, pageSize=200, format="json")))
        rows = response["resultList"]["result"]
        rows = [
            p
            for p in rows
            if p.get("pmcid")
            and p.get("doi")
            and p.get("doi").lower() not in omit
            and p.get("inPMC") == "Y"
            and p.get("isOpenAccess") == "Y"
            and "research-article" in (p.get("pubType") or "")
            and p.get("pubYear") == str(year)
            and p.get("title")
            and p.get("journalTitle")
            and not avoid.search(p["title"])
            and re.fullmatch("PMC[0-9]+", p["pmcid"])
        ]
        by = defaultdict(list)
        for p in sorted(rows, key=lambda p: -p.get("citedByCount", 0)):
            by[p["journalTitle"]].append(p)
        weights = {
            "Environ Sci Technol": 5,
            "Nat Commun": 6,
            "Nat Clim Chang": 2,
            "Nat Geosci": 2,
            "Commun Earth Environ": 3,
            "Glob Chang Biol": 2,
            "Nature": 5,
            "Environ Int": 2,
            "Environ Sci Technol Lett": 2,
            "Sci Adv": 2,
            "Water Res": 2,
        }
        scores = []
        for j, r in by.items():
            for i, p in enumerate(r):
                scores.append(
                    ((1 + i) / (weights.get(j, 1) * (p.get("citedByCount", 0) + 1) ** 0.23), p)
                )
        sources[s] = [p for _, p in sorted(scores, key=lambda x: x[0])]
    batches = [p for pair in zip(sources["a"], sources["b"]) for p in pair]
    batches.extend(sources["a"][len(sources["b"]) :])
    batches.extend(sources["b"][len(sources["a"]) :])
    return batches


def text(node):
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def blob(fetch, vid, filename):
    if not re.fullmatch(r"PMC[0-9]+[.][0-9]+", vid) or not re.fullmatch(
        r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{1,245}", filename
    ):
        raise ValueError("PMC 文件标识异常")
    return fetch(S3 + vid + "/" + filename, cap=9 * 1024**2, accept="*/*")


def extract(p, idx, fetch):
    pmc = p["pmcid"]
    ver = idx.get(pmc)
    doi = papers.normalize_doi(p["doi"])
    if not ver or (ver.get("doi") or "").lower() != doi:
        raise ValueError("PMC 编号与 DOI 不符")
    vid = next(
        (
            v["pmcid"]
            for v in ver["versions"]
            if v.get("current") is True and v.get("doi", "").lower() == doi
        ),
        None,
    )
    if not vid:
        raise ValueError("未找到当前版本")
    meta = json.loads(blob(fetch, vid, vid + ".json"))
    if (
        str(meta.get("doi")).lower() != doi
        or f"{meta.get('pmcid')}.{meta.get('version')}" != vid
        or meta.get("is_pmc_openaccess") is not True
        or meta.get("is_retracted") is not False
        or meta.get("is_manuscript") is not False
        or meta.get("license_code") != "CC BY"
    ):
        raise ValueError("PMC 版本、许可或撤稿状态不合要求")
    files = [u.split("?", 1)[0] for u in meta.get("media_urls", [])]
    if (
        not files
        or meta.get("xml_url", "").split("?", 1)[0]
        != "s3://pmc-oa-opendata/" + vid + "/" + vid + ".xml"
    ):
        raise ValueError("PMC 无可核验的 XML 或图像文件")
    data = blob(fetch, vid, vid + ".xml")
    if b"<!ENTITY" in data.upper() or b"\x00" in data:
        raise ValueError("XML 不支持外部实体或空字节")
    root = ET.fromstring(data)
    front = root.find("front/article-meta")
    if (
        front is None
        or root.get("article-type") != "research-article"
        or text(front.find("article-id[@pub-id-type='doi']")).lower() != doi
        or text(front.find("article-id[@pub-id-type='pmcid-ver']")) != vid
    ):
        raise ValueError("非原始论文或 DOI 与版本不一致")
    if any(
        re.search("retract|correct|errat|express|concern", el.get("related-article-type", ""), re.I)
        for el in front.iter("related-article")
    ):
        raise ValueError("原文含更正、撤稿或关注声明")
    journals = text(root.find("front/journal-meta/journal-title-group/journal-title"))
    title = text(front.find("title-group/article-title"))
    if not journals or not title:
        raise ValueError("缺少期刊或论文标题")
    d = datetime.date.fromisoformat(p["firstPublicationDate"])
    if not (
        datetime.date(2018, 1, 1) <= d <= datetime.date.today()
        and str(d.year) == p["pubYear"]
        and any(int(v.findtext("year", "0")) == d.year for v in front.findall("pub-date"))
    ):
        raise ValueError("发表年份不一致")
    published = d
    for node in front.findall("pub-date"):
        if node.get("pub-type") != "epub" and node.get("publication-format") != "electronic":
            continue
        if node.findtext("day") and node.findtext("month") and node.findtext("year") == str(d.year):
            published = datetime.date(
                d.year, int(node.findtext("month")), int(node.findtext("day"))
            )
            if published > datetime.date.today():
                raise ValueError("发表日期晚于今天")
            break
    journals = {
        "Environmental Pollution (Barking, Essex : 1987)": "Environmental Pollution",
        "The Science of the Total Environment": "Science of The Total Environment",
    }.get(journals, journals)
    licences = " ".join(
        ET.tostring(x, encoding="unicode") for x in front.findall("permissions/license")
    )
    if not re.search(
        r'https?://creativecommons\.org/licenses/by/4\.0/(?:[\s"<]|$)', licences
    ) or re.search("licenses/by-|noncommercial|no[- ]deriv", licences, re.I):
        raise ValueError("缺少明确且一致的 CC BY 4.0 许可")
    authors = []
    for el in front.findall("contrib-group/contrib[@contrib-type='author']"):
        name = el.find("name")
        if name is None:
            name = el.find(".//name")
        authors.append(
            (
                " ".join(
                    filter(
                        None,
                        [
                            text(name.find("given-names")),
                            text(name.find("surname")),
                            text(name.find("suffix")),
                        ],
                    )
                )
                if name is not None
                else text(el.find("collab"))
            )
        )
    if not all(authors) or not authors or len(", ".join(authors)) > 2950:
        raise ValueError("作者记录不完整或过长")
    figs = []
    for fig in root.iter("fig"):
        label = text(fig.find("label"))
        match = re.fullmatch(r"Fig(?:ure)?[. ]*([0-9]{1,2})[.:]?", label, re.I)
        if not match:
            continue
        graph = list(fig.iter("graphic"))
        if len(graph) != 1:
            continue
        file = graph[0].get(link, "")
        if (
            not re.fullmatch(r"[a-zA-Z0-9_-][\w.-]{1,240}\.(?:jpe?g|png)", file, re.I)
            or "s3://pmc-oa-opendata/" + vid + "/" + file not in files
        ):
            continue
        caption = text(fig.find("caption"))
        if len(caption) < 22 or len(caption) > 3500 or fig.find(".//permissions") is not None:
            continue
        if re.search(
            r"©|permission|copyright|attribution:|attribution required|stock image|shapefile from|map data from|flaticon|phylopic|noun project|adapted|modified from|reprinted|reproduced|courtesy|source:|credit|illustrat(?:ion|ed) by|artwork|biorender|google|photo(?:graph)?|arcgis|shutterstock|openstreetmap|esri|wikimedia|mapbox|third.part|creative commons|created by|derived from ref|provided by|taken from|after [A-Z][a-z]+ et al",
            text(fig),
            re.I,
        ):
            continue
        score = 5 if int(match[1]) == 1 else 3 if int(match[1]) == 2 else 1
        if re.search(
            r"scatter|line[s]?\b|histogram|plot|relationship|bar[s]?\b|trend|variati|changes|projections|time series|correlat|compar|average|mean|distribut",
            caption,
            re.I,
        ):
            score += 6
        if re.search(r"\bmaps?\b|spatial|geograph|sampling sites|location", caption, re.I):
            score -= 10
        if re.search(r"\b(?:schematic|conceptual)\b", caption, re.I):
            score -= 2
        figs.append((score, "Fig. " + match[1], file, caption, text(fig.find("caption/title"))))
    if not figs:
        raise ValueError("图注或文件未通过候选筛选")
    for _, label, file, caption, shorttitle in sorted(figs, reverse=True)[:2]:
        image = blob(fetch, vid, file)
        with Image.open(BytesIO(image), formats=("PNG", "JPEG")) as img:
            w, h = img.size
            if min(w, h) < 140 or max(w, h) < 420 or w * h > 24000000 or max(w / h, h / w) > 4:
                continue
            img.verify()
        row = dict(
            doi=doi,
            title=title,
            journal=journals,
            year=d.year,
            published=published.isoformat(),
            epmc_date=d.isoformat(),
            authors=", ".join(authors),
            license="CC BY 4.0",
            license_url=CC,
            landing="https://pmc.ncbi.nlm.nih.gov/articles/" + pmc + "/",
            xml=S3 + vid + "/" + vid + ".xml",
            screening="PMC 当前正式版、未标记撤稿，全文许可 CC BY 4.0，图注未触发第三方排除词。请复核图内署名与第三方素材。",
            label=label,
            source=S3 + vid + "/" + file,
            caption=caption,
            pmcid=vid,
            rights_text=text(front.find("permissions/license"))[:2000],
        )
        if 4 < len(shorttitle) < 130:
            row["title_en"] = shorttitle.strip(". ")
        return row, image
    raise ValueError("图像尺寸或长宽比不合要求")


# Additional keyword screens and explicit exclusions keep off-topic records out.
SKIP = re.compile(
    r"genetic|genes|enzyme|antiviral|influenza|H5N1|Ideonella|maize breeding|camera-derived|mammal-borne|virus|microbiom|gut microbi|exposure to traffic|meta-analysis|systematic|pathogen|pesticide synerg|bacterial|antimicrobial|biosynthe|forensic|arsenic poisoning|immun|microbe|toxin|covid|toxicant|tuberculos|hydrogel|pharmac|phages?|Jupiter",
    re.I,
)
PRIORITY = re.compile(
    r"microplastic|water|air quality|pm2[.]5|pollution|PFAS|perfluoro|plastics?|waste|energy|environmental health|environmental justice|recycl|renewable",
    re.I,
)


def harvest(start, end, per_year, output):
    # The package and its manifest are private. Keep public files separate.
    output.mkdir(parents=True, exist_ok=False)
    lib = Library(seed=False)
    accepted = []
    missed = []

    def persist():
        for name, content in (
            ("rows.json", json.dumps(accepted, ensure_ascii=False, indent=2).encode()),
            ("skipped.json", json.dumps(missed, ensure_ascii=False, indent=2).encode()),
            ("pmc-work.zip", lib.archive()),
        ):
            temp = output / (name + ".tmp")
            temp.write_bytes(content)
            temp.replace(output / name)

    with requests.Session() as session:

        def fetch(url, **kwargs):
            time.sleep(0.35 if url.startswith(S3) else 1.1)
            return papers._read(url, session=session, **kwargs)

        for year in range(start, end + 1):
            try:
                batch = candidates(year, fetch)[:32]
                if not batch:
                    missed.append(dict(year=year, reason="未检到候选"))
                    persist()
                    continue
                response = json.loads(
                    fetch(
                        papers._IDCONV,
                        params={
                            "ids": ",".join(p["pmcid"] for p in batch),
                            "format": "json",
                            "versions": "yes",
                            "idtype": "pmcid",
                            "tool": "EnvFigure",
                        },
                    )
                )
                idx = {rec["pmcid"]: rec for rec in response["records"] if rec.get("pmcid")}
            except (ValueError, KeyError, TypeError) as exc:
                missed.append(dict(year=year, reason=str(exc)[:200]))
                persist()
                continue
            count = 0
            while batch and count < per_year:
                if count >= 10:
                    batch.sort(key=lambda p: not PRIORITY.search(p["title"]))
                p = batch.pop(0)
                if SKIP.search(p["title"]) or p["doi"].lower() in lib.data["papers"]:
                    continue
                try:
                    r, image = extract(p, idx, fetch)
                    if r["year"] != year:
                        raise ValueError("年份不一致")
                    doi = r["doi"]
                    r["retrieved"] = datetime.date.today().isoformat()
                    if not lib.add_papers([r]):
                        continue
                    try:
                        result = lib.add(
                            doi,
                            [
                                dict(
                                    label=r["label"],
                                    caption=r["caption"],
                                    image=image,
                                    title=r.get("title_en", r["label"]),
                                    title_en=r.get("title_en", ""),
                                    source=r["source"],
                                    warning=r["screening"],
                                    changes="从开放全文获取原图，生成 WebP 预览和缩略图",
                                )
                            ],
                        )
                    except Exception:
                        lib.data["papers"].pop(doi)
                        raise
                    r["id"] = result["ids"][0]
                    accepted.append(r)
                    count += 1
                except (
                    KeyError,
                    ValueError,
                    OSError,
                    ET.ParseError,
                    TypeError,
                    AttributeError,
                    Image.DecompressionBombError,
                ) as exc:
                    missed.append(dict(doi=p["doi"], year=year, reason=str(exc)[:200]))
                    if "96 MB" in str(exc):
                        persist()
                        raise
            persist()
            print(f"{year} 年收录 {count} 篇，累计 {len(accepted)} 篇，均待审核。", flush=True)
    if not accepted:
        raise SystemExit("本轮未获得合格图像，请检查 skipped.json。")


def cli():
    parser = argparse.ArgumentParser(description="按年份从 Europe PMC 检索环境论文并生成私有工作包")
    parser.add_argument("--output", type=Path, required=True, help="新建的私有输出目录")
    parser.add_argument("--start", type=int, default=2018)
    parser.add_argument("--end", type=int, default=datetime.date.today().year)
    parser.add_argument("--per-year", type=int, default=14)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("请指定新目录以保留原始工作。")
    if (
        not 2018 <= args.start <= args.end <= datetime.date.today().year
        or not 1 <= args.per_year <= 30
    ):
        parser.error("年份须在 2018 年至今之间，每年 1 至 30 篇。")
    harvest(args.start, args.end, args.per_year, args.output)


if __name__ == "__main__":
    cli()
