"""EnvFigure's stateless Crossref + PMC Open Data importer.

Only public DOI metadata, issue filters and canonical public file IDs leave the
process. A match is a candidate for human review, never permission to publish.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
import xml.etree.ElementTree as ET
from contextlib import nullcontext
from html import unescape
from urllib.parse import quote, unquote

import requests

_WORKS = "https://api.crossref.org/works"
_IDCONV = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"
_CLOUD = "https://pmc-oa-opendata.s3.amazonaws.com"
_ISSN = {
    "Nature": "0028-0836",
    "Nature Communications": "2041-1723",
    "Environmental Science & Technology": "0013-936X",
    "Nature Climate Change": "1758-678X",
    "Nature Geoscience": "1752-0894",
    "Nature Water": "2731-6084",
    "Global Change Biology": "1365-2486",
    "Science Advances": "2375-2548",
    "Communications Earth & Environment": "2662-4435",
    "Environment International": "0160-4120",
    "Water Research": "0043-1354",
    "Environmental Pollution": "0269-7491",
    "Environmental Research": "0013-9351",
    "Science of The Total Environment": "0048-9697",
    "Atmospheric Chemistry and Physics": "1680-7324",
    "Hydrology and Earth System Sciences": "1607-7938",
    "Biogeosciences": "1726-4189",
    "SOIL": "2199-398X",
    "The Cryosphere": "1994-0424",
    "Earth System Dynamics": "2190-4987",
    "Ocean Science": "1812-0792",
    "Natural Hazards and Earth System Sciences": "1684-9981",
    "Earth System Science Data": "1866-3516",
    "Proceedings of the National Academy of Sciences": "0027-8424",
}
JOURNAL_ISSN = _ISSN
_MIB = 1024 * 1024
_DOI_PREFIX = re.compile(r"^(?:doi\s*[:：]\s*|https?://(?:dx\.|www\.)?doi\.org/)", re.I)


class SourceUnavailable(ValueError):
    """Remote transport or response error, as opposed to an explicit refusal."""


class _Throttled(SourceUnavailable):
    def __init__(self, retry_after):
        super().__init__("来源请求过于频繁，请稍后再试。")
        self.retry_after = retry_after


def normalize_doi(doi: str) -> str:
    if not isinstance(doi, str):
        raise ValueError("请输入有效的 DOI。")
    doi = unquote(_DOI_PREFIX.sub("", doi.strip())).strip().lower()
    if (
        len(doi) > 255
        or not re.fullmatch(r"10\.\d{4,9}/[-._;()/:a-z0-9+]+", doi, re.ASCII)
        or any(x in {"", ".", ".."} for x in doi.split("/"))
    ):
        raise ValueError("请输入完整 DOI，例如 10.1038/s41467-020-20741-9。")
    return doi


def _read(
    url, *, params=None, cap=4 * _MIB, accept="application/json", deadline=None, session=None
):
    deadline = deadline or time.monotonic() + 30
    for attempt in range(2):
        try:
            return _request(url, params, cap, accept, deadline, session)
        except _Throttled as e:
            wait = str(e.retry_after or "3")
            if attempt or not re.fullmatch(r"\d{1,2}", wait) or int(wait) > 8:
                raise
            delay = max(1, int(wait))
            if time.monotonic() + delay >= deadline:
                raise
            time.sleep(delay)


def _request(url, params, cap, accept, deadline, session):
    # Only call with locally constructed URLs. Do not follow server Location,
    # use ambient credentials/proxies, or share cookies across requests.
    try:
        with nullcontext(session) if session is not None else requests.Session() as client:
            client.trust_env = False
            client.cookies.clear()
            headers = {
                "User-Agent": "EnvFigure/1.0",
                "Accept": accept,
                "Accept-Encoding": "identity",
            }
            with client.get(
                url,
                params=params,
                headers=headers,
                timeout=(6, 15),
                stream=True,
                allow_redirects=False,
            ) as response:
                if response.status_code == 429:
                    raise _Throttled(response.headers.get("Retry-After"))
                if response.status_code != 200:
                    raise SourceUnavailable(
                        f"公开来源返回 HTTP {response.status_code}，请稍后再试。"
                    )
                length = response.headers.get("Content-Length", "")
                if length and (not length.isdecimal() or len(length) > 12 or int(length) > cap):
                    raise SourceUnavailable("来源文件过大或长度无效。")
                buf = bytearray()
                for part in response.iter_content(64 * 1024):
                    if time.monotonic() > deadline:
                        raise SourceUnavailable("读取公开来源超时。")
                    if len(buf) + len(part) > cap:
                        raise SourceUnavailable("来源文件超过读取上限。")
                    buf.extend(part)
                return bytes(buf)
    except requests.RequestException as error:
        raise SourceUnavailable("公开来源连接失败，请检查网络后重试。") from error


def _json(url, params=None, *, cap=4 * _MIB):
    try:
        obj = json.loads(_read(url, params=params, cap=cap))
    except (json.JSONDecodeError, UnicodeError) as e:
        raise SourceUnavailable("公开来源未返回有效的 JSON。") from e
    if not isinstance(obj, dict):
        raise SourceUnavailable("公开来源返回了无法识别的记录。")
    return obj


def _plain(text):
    return " ".join(unescape(re.sub(r"<[^>]*>", "", text or "")).split())


def _journal(text):
    text = _plain(text)
    if text.lower() in {"es&t", "es & t", "environmental science and technology"}:
        return "Environmental Science & Technology"
    return next((j for j in _ISSN if j.lower() == text.lower()), text)


def _license(items):
    """TDM and accepted-manuscript terms do not authorize reuse of the VOR."""
    active = set()
    for item in items:
        if item.get("content-version") != "vor":
            continue
        parts = (item.get("start", {}).get("date-parts") or [[]])[0]
        try:
            if len(parts) != 3 or dt.date(*parts) > dt.date.today():
                continue
        except (TypeError, ValueError):
            continue
        addr = item.get("URL", "").strip().lower()
        cc = re.fullmatch(
            r"https?://creativecommons\.org/licenses/"
            r"(by(?:-nc)?(?:-sa|-nd)?)/([1-4]\.0|2\.5)/?",
            addr,
        )
        if cc:
            key, version = cc.groups()
            active.add(
                (
                    f"CC {key.upper()} {version}",
                    f"https://creativecommons.org/licenses/{key}/{version}/",
                )
            )
        elif re.fullmatch(r"https?://creativecommons\.org/publicdomain/zero/1\.0/?", addr):
            active.add(("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"))
        else:
            active.add(("", ""))
    return active.pop() if len(active) == 1 else ("", "")


def _can_fetch(name):
    return name == "CC0 1.0" or name == "CC BY 4.0"


def _pdf_link(doi, links):
    # Canonical paths for the MVP journals. A metadata URL must match exactly.
    allowed = ""
    if re.fullmatch(r"10\.1038/[a-z0-9-]+", doi):
        allowed = "https://www.nature.com/articles/" + doi.split("/")[1] + ".pdf"
    elif re.fullmatch(r"10\.1021/[a-z0-9.-]+", doi):
        allowed = "https://pubs.acs.org/doi/pdf/" + doi
    if allowed and any(
        x.get("URL") == allowed
        and x.get("content-version") == "vor"
        and x.get("content-type") == "application/pdf"
        for x in links
    ):
        return allowed
    return ""


def _paper(row):
    doi = normalize_doi(row.get("DOI"))
    title = _plain((row.get("title") or [""])[0])
    if not title:
        raise ValueError("未找到文献标题。")
    journal = _journal((row.get("container-title") or [""])[0])
    year = None
    for field in ("published", "issued", "published-online", "published-print"):
        parts = (row.get(field, {}).get("date-parts") or [[]])[0]
        if parts and isinstance(parts[0], int):
            year = parts[0]
            break
    authors = [
        _plain(a.get("name") or " ".join(filter(None, (a.get("given"), a.get("family")))))
        for a in row.get("author", [])
    ]
    rights, license_url = _license(row.get("license", []))
    return {
        "doi": doi,
        "title": title,
        "authors": ", ".join(filter(None, authors)),
        "journal": journal,
        "year": year,
        "url": "https://doi.org/" + quote(doi, safe="/"),
        "license": rights,
        "license_url": license_url,
        "pdf_url": _pdf_link(doi, row.get("link", [])) if _can_fetch(rights) else "",
    }


def get_paper(doi: str) -> dict:
    doi = normalize_doi(doi)
    row = _json(f"{_WORKS}/{quote(doi, safe='/')}").get("message")
    if not isinstance(row, dict) or normalize_doi(row.get("DOI")) != doi:
        raise ValueError("Crossref 未返回匹配该 DOI 的记录。")
    return _paper(row)


def search(
    query: str,
    journal: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 10,
) -> list[dict]:
    """One ranked batch of up to 50 articles. A journal alone finds recent papers."""
    query = (query or "").strip()
    journal = _journal(journal)
    if not query and not journal:
        raise ValueError("请输入论文关键词、DOI 或指定期刊。")
    if len(query) > 300 or len(journal) > 180:
        raise ValueError("检索条件过长。")
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("每批可查 1 至 50 篇。")
    for y in (year_from, year_to):
        if y is not None and (type(y) is not int or not 1000 <= y <= 9999):
            raise ValueError("年份应为四位数字。")
    if year_from and year_to and year_from > year_to:
        raise ValueError("开始年份不能晚于结束年份。")

    if _DOI_PREFIX.match(query) or re.match(r"^10\.\d+/", query):
        batch = [get_paper(query)]
    else:
        filters = ["type:journal-article"]
        params = {
            "rows": min(100, limit * 2),
            "select": "DOI,title,container-title,author,published,license,link",
        }
        if query:
            params["query.title"] = query
        else:
            params.update(sort="published", order="desc")
        if journal in _ISSN:
            filters.append("issn:" + _ISSN[journal])
        elif journal:
            params["query.container-title"] = journal
        if year_from:
            filters.append(f"from-pub-date:{year_from}-01-01")
        if year_to:
            filters.append(f"until-pub-date:{year_to}-12-31")
        params["filter"] = ",".join(filters)
        res = _json(_WORKS, params).get("message")
        if not isinstance(res, dict) or not isinstance(res.get("items"), list):
            raise SourceUnavailable("Crossref 返回了无法识别的检索结果。")
        batch = []
        for row in res["items"]:
            try:
                batch.append(_paper(row))
            except (ValueError, TypeError, AttributeError, IndexError):
                continue
    hits = {}
    for paper in batch:
        if journal and paper["journal"].casefold() != journal.casefold():
            continue
        year = paper["year"]
        if year_from and (not year or year < year_from):
            continue
        if year_to and (not year or year > year_to):
            continue
        hits.setdefault(paper["doi"], paper)
        if len(hits) == limit:
            break
    return list(hits.values())


def _verified(paper):
    # Uploaded data, search results and browser-provided URLs are untrusted.
    fresh = get_paper(paper.get("doi"))
    if not _can_fetch(fresh["license"]):
        raise ValueError("正式发表版未核实为 CC BY 4.0 或 CC0 1.0，请仅保留链接或人工核验。")
    return fresh


def _pmc(fresh):
    """Resolve the current version in PMC's official Open Data service."""
    doi = fresh["doi"]
    info = _json(
        _IDCONV,
        {"ids": doi, "format": "json", "versions": "yes", "idtype": "doi", "tool": "EnvFigure"},
        cap=_MIB,
    )
    for record in info.get("records", []):
        if str(record.get("doi")).lower() != doi:
            continue
        for version in record.get("versions", []):
            vid = version.get("pmcid", "")
            if version.get("current") is not True or not re.fullmatch(r"PMC[0-9]+\.[0-9]+", vid):
                continue
            base = f"{_CLOUD}/{vid}/{vid}"
            meta = _json(base + ".json", cap=_MIB)
            expected = "CC BY" if fresh["license"] == "CC BY 4.0" else "CC0"
            if (
                str(meta.get("doi")).lower() != doi
                or f"{meta.get('pmcid')}.{meta.get('version')}" != vid
                or meta.get("is_pmc_openaccess") is not True
                or meta.get("is_retracted") is not False
                or meta.get("is_manuscript") is not False
                or meta.get("license_code") != expected
            ):
                raise ValueError("PMC 版本、开放许可或撤稿记录需人工核验，暂停自动获取。")
            return vid, meta
    return None


def _listed(uri, vid, filename):
    return str(uri).split("?", 1)[0] == f"s3://pmc-oa-opendata/{vid}/{filename}"


def download_pdf(paper: dict) -> bytes:
    """Obtain an OA PDF without reading any URL supplied by a user."""
    fresh = _verified(paper)
    url = fresh["pdf_url"]
    try:
        record = _pmc(fresh)
        if record:
            vid, meta = record
            if _listed(meta.get("pdf_url"), vid, vid + ".pdf"):
                url = f"{_CLOUD}/{vid}/{vid}.pdf"
    except SourceUnavailable:
        if not url:
            raise
    if not url:
        raise ValueError("未找到可验证的公开 PDF，请手动提供获准使用的 PDF。")
    try:
        data = _read(url, cap=30 * _MIB, accept="application/pdf, */*")
    except SourceUnavailable as e:
        raise ValueError(f"{e}也可手动提供获准使用的 PDF。") from e
    if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-4096:]:
        raise ValueError("来源未返回完整 PDF，请手动提供获准使用的 PDF。")
    return data


def _jats(xml, doi, vid, media):
    if b"<!ENTITY" in xml.upper() or b"\x00" in xml:
        raise ValueError("图注文件格式不支持。")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as error:
        raise ValueError("PMC 图注解析失败。") from error
    m = root.find("front/article-meta/article-id[@pub-id-type='doi']")
    if m is None or (m.text or "").strip().lower() != doi:
        raise ValueError("PMC 图注的 DOI 与文献不一致。")
    rows = []
    for fig in root.iter("fig"):
        label = " ".join((fig.findtext("label") or "").split())
        graphics = list(fig.iter("graphic"))
        if not label or len(graphics) != 1:
            continue  # Never treat an isolated panel as a whole figure.
        filename = graphics[0].get("{http://www.w3.org/1999/xlink}href", "")
        if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,240}\.(?:jpe?g|png)", filename, re.I):
            continue
        if not any(_listed(uri, vid, filename) for uri in media):
            continue
        cap = fig.find("caption")
        caption = "" if cap is None else " ".join(" ".join(cap.itertext()).split())
        label = re.sub(r"^Figure\s+", "Fig. ", label, flags=re.I)
        rows.append((label, caption, f"{_CLOUD}/{vid}/{filename}"))
    return rows


def download_figures(paper: dict, main_only: bool = False) -> list[dict]:
    """Collect labeled JATS figures, excluding formula, panel and supplement files."""
    fresh = _verified(paper)
    if fresh["doi"].startswith("10.5194/"):
        from . import copernicus

        return copernicus.download(fresh)
    record = _pmc(fresh)
    if not record:
        return []
    vid, meta = record
    if not _listed(meta.get("xml_url"), vid, vid + ".xml"):
        return []
    xml = _read(f"{_CLOUD}/{vid}/{vid}.xml", cap=6 * _MIB, accept="*/*")
    rows = _jats(xml, fresh["doi"], vid, meta.get("media_urls", []))
    if main_only:
        rows = [row for row in rows if re.match(r"^Fig\.?\s*[0-9]", row[0], re.I)]
    deadline = time.monotonic() + 75
    result, left = [], 36 * _MIB
    with requests.Session() as client:
        client.trust_env = False
        for label, caption, url in rows[:24]:
            if time.monotonic() >= deadline or left <= 0:
                break
            try:
                data = _read(
                    url, cap=min(left, 8 * _MIB), accept="*/*", deadline=deadline, session=client
                )
            except _Throttled:
                if not result:
                    raise
                break
            except SourceUnavailable:
                continue
            left -= len(data)
            if not data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
                continue
            result.append(
                {
                    "label": label,
                    "caption": caption,
                    "page": None,
                    "source_url": url,
                    "image": data,
                    "warning": "PMC 原图，需核对图注和第三方署名。",
                }
            )
    if result and len(result) < len(rows):
        result[0]["warning"] += f"受网络或容量限制，仅取回 {len(result)}/{len(rows)} 张。"
    return result
