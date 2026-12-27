"""Sample one candidate per article using Crossref and Copernicus JATS.

Creates a new private pending package. Does not edit an existing collection.
"""

import argparse
from datetime import date
from pathlib import Path
import re
import json
import time
from io import BytesIO

from PIL import Image
from . import copernicus as cop
from . import papers
from .catalog import Library

QUOTAS = {
    "acp": 4,
    "hess": 3,
    "bg": 3,
    "soil": 2,
    "tc": 1,
    "esd": 2,
    "os": 1,
    "nhess": 1,
    "essd": 1,
}
WORDS = r"pollut|contamin|\bemissions?|air quality|ozone|particulate|climate change|warming|anthropogenic|deforest|carbon|extreme|\bdrought|\bflood|waste|\bplastic|water quality|fertili|\bforests?|nitrogen|urban|\bpm[ .0-9]|health|land use|agricultur|crop|groundwater|drinking|heatwave|aerosol|black carbon|nitrate|acidification|acid rain|melt|climate risk|land cover|methane|particulates|biodiversity|greenhouse|water security|sea level|phosphor|sequestr|pesticide|\brunoff|river|marine|air pollution|hypoxia|\bCO2|sustainable|wildfires?|eutroph|nutrient|water scarcity|land-use|erosion|catchment"


def rank(t):
    return (
        -3 * len(set(re.findall(WORDS, t, re.I)))
        - bool(re.search(r"global|decadal|multiyear|China|worldwide|201[89]|202\d", t, re.I))
        + len(t) / 350
    )


def weight(fig):
    c = fig["caption"]
    return (
        5
        * bool(
            re.search(
                r"schematic|mechanism|conceptual|diagram|workflow|flow ?chart|time series|scatter|relationship|box ?plot|trend|spatial distribution|variation|monthly|annual|comparison|seasonal",
                c,
                re.I,
            )
        )
        + 2
        * bool(
            re.search(
                r"climate|concentration|temperature|emission|pollution|effect|chang|carbon|flux|distribution|response|land use",
                c,
                re.I,
            )
        )
        - 5
        * bool(
            re.search(
                "sampling site|study area|study site|study region|location of|study domain|overview of|measurement site|photo|model grid|domain used|study location|field site|satellite image",
                c,
                re.I,
            )
        )
        - len(c) / 580
        - 0.09 * int(fig["label"].split()[-1])
    )


def queries(code, year):
    end = min(date.today(), date(year, 12, 31))
    params = {
        "filter": f"issn:{cop.ISSN[code]},type:journal-article,from-pub-date:{year}-01-01,until-pub-date:{end}",
        "rows": 60,
        "select": "DOI,title,container-title,published,license,update-to",
    }
    return papers._json(papers._WORKS, params)["message"]["items"]


def shortlist(items, code):
    candidates = []
    for row in items:
        try:
            doi = papers.normalize_doi(row.get("DOI"))
            title = papers._plain((row.get("title") or [""])[0])
            if (
                not title
                or cop.BAD_TITLE.search(title)
                or row.get("update-to")
                or not doi.startswith("10.5194/" + code + "-")
                or papers._license(row.get("license", []))[0] != "CC BY 4.0"
            ):
                continue
            candidates.append((rank(title), doi, row))
        except (ValueError, TypeError, AttributeError, IndexError):
            continue
    return sorted(candidates, key=lambda item: (item[0], item[1]))


def collect_one(lib, doi, record, year):
    meta, entries = cop.candidates(doi)
    registered = date(*record["published"]["date-parts"][0])
    if meta["year"] != year or meta["published"] != registered.isoformat():
        raise ValueError("Crossref 与原文日期不一致")
    meta.update(
        retrieved=date.today().isoformat(),
        screening="Crossref 正式版、期刊 XML、DOI 及日期匹配，所选图注未触发排除词。仍须核对图内来源。",
    )
    reasons = []
    for entry in sorted(entries, key=weight, reverse=True)[:2]:
        try:
            raw = papers._read(entry["source"], cap=8 * 1024**2, accept="*/*")
            with Image.open(BytesIO(raw), formats=("PNG",)) as im:
                if (
                    max(im.size) < 470
                    or min(im.size) < 150
                    or max(im.size) / min(im.size) > 5
                    or im.width * im.height > 16000000
                ):
                    raise ValueError("图片分辨率或长宽比不宜使用")
                im.verify()
        except (ValueError, OSError, Image.DecompressionBombError) as exc:
            reasons.append(str(exc)[:120])
            continue
        if not lib.add_papers([meta]):
            raise ValueError("已收录相同 DOI")
        try:
            result = lib.add(doi, [dict(entry, image=raw)])
        except Exception:
            lib.data["papers"].pop(doi)
            raise
        lib.data["papers"][doi]["excluded_labels"] = [f"Fig. {n}" for n in meta["excluded"]]
        figure = lib.data["figures"][result["ids"][0]]
        figure["evidence"] = meta["landing"]
        return dict(meta, **entry)
    raise ValueError("无可用候选图。" + " / ".join(reasons))


def harvest(start, end, output):
    output.mkdir(parents=True, exist_ok=False)
    lib = Library(seed=False)
    accepted, missed = [], []

    def save():
        for name, body in [
            ("rows.json", json.dumps(accepted, ensure_ascii=False, indent=2).encode()),
            ("skipped.json", json.dumps(missed, ensure_ascii=False, indent=2).encode()),
            ("copernicus-work.zip", lib.archive()),
        ]:
            temp = output / (name + ".tmp")
            temp.write_bytes(body)
            temp.replace(output / name)

    for year in range(start, end + 1):
        year_start = len(accepted)
        for code, limit in QUOTAS.items():
            time.sleep(0.45)
            try:
                pool = shortlist(queries(code, year), code)
            except (ValueError, KeyError, TypeError) as exc:
                missed.append({"journal": code, "year": year, "reason": str(exc)[:200]})
                continue
            count = 0
            for _, doi, record in pool[: limit + 9]:
                if count >= limit:
                    break
                if doi in lib.data["papers"]:
                    continue
                time.sleep(0.4)
                try:
                    accepted.append(collect_one(lib, doi, record, year))
                    count += 1
                except (
                    ValueError,
                    KeyError,
                    TypeError,
                    IndexError,
                    OSError,
                    Image.DecompressionBombError,
                ) as exc:
                    missed.append(dict(doi=doi, year=year, reason=str(exc)[:200]))
                    if "96 MB" in str(exc):
                        save()
                        raise
            if count < limit:
                missed.append(
                    dict(journal=code, year=year, reason=f"收录 {count} 篇，少于目标 {limit} 篇")
                )
        save()
        print(
            f"{year} 年收录 {len(accepted)-year_start} 篇，累计 {len(accepted)} 篇，均待审核。",
            flush=True,
        )
    if not accepted:
        raise SystemExit("本轮未获得合格图像，请检查 skipped.json。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="按年份采集九种环境期刊，每年最多 18 篇，生成私有工作包"
    )
    parser.add_argument("--output", type=Path, required=True, help="新建的私有输出目录")
    parser.add_argument("--start", type=int, default=2018)
    parser.add_argument("--end", type=int, default=date.today().year)
    args = parser.parse_args()
    if args.output.exists() or not 2018 <= args.start <= args.end <= date.today().year:
        parser.error("请指定一个新目录和 2018 年至今的年份范围。")
    harvest(args.start, args.end, args.output)
