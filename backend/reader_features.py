"""Reader-only metadata and integrity-checked, attributed publisher images."""
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from functools import lru_cache
from urllib.parse import urlsplit

from .citations import STYLES, for_papers
from .reader import gallery

ROOT = Path(__file__).resolve().parent
SOURCES = ROOT / "原图资源"
BY = "https://creativecommons.org/licenses/by/4.0/"


@lru_cache(maxsize=4)
def _read(path, stamp):
    return json.loads(path.read_text(encoding="utf-8"))


def read_cache(path):
    return _read(path, path.stat().st_mtime_ns) if path.is_file() else {}


def verified_original(f, p):
    """The allowlist is local and cannot be supplied by an imported work bundle."""
    if (f.get("status") != "approved" or f.get("verified") is not True
            or p.get("link_only") or f.get("license") != "CC BY 4.0"
            or not f.get("credit") or not f.get("evidence") or not f.get("history")):
        return None
    record = read_cache(SOURCES / "manifest.json").get(f["id"])
    if not record or any(record.get(k) != f.get(k) for k in
                         ("doi", "label", "source", "sha256", "license", "evidence")):
        return None
    if f["history"][-1].get("status") != "approved":
        return None
    if record.get("extension") not in ("jpg", "png") or not re.fullmatch(r"[0-9a-f]{64}", record["digest"]):
        return None
    src = urlsplit(record["source"])
    if not (src.scheme == "https" and not src.query and not src.fragment and
            (src.netloc == "pmc-oa-opendata.s3.amazonaws.com" or src.netloc.endswith(".copernicus.org"))):
        return None
    path = SOURCES / (record["digest"] + "." + record["extension"])
    if path.is_symlink() or not path.is_file() or path.stat().st_size != record["bytes"]:
        return None
    return record, path


def attributed_zip(f, p):
    payload = verified_original(f, p)
    if not payload:
        raise ValueError("该图没有已核验的原始文件或授权。")
    rec, path = payload
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != rec["digest"]:
        raise ValueError("原图文件与核验记录不一致，请重新核对。")
    attribute = [
        f["credit"], p["title"], f'{p["journal"]} ({p.get("year") or ""}), {f["label"]}.',
        p["url"], f.get("copyright_notice", ""), "CC BY 4.0 · " + BY,
        "来源原图 / Source image: " + rec["source"],
        "许可依据 / License information: " + f["evidence"],
        "原始图片文件未修改。转载时请保留署名、论文出处和许可链接，并注明后续修改。",
        "Original image file, unchanged. Credit the authors, cite the source, link the license and indicate any changes.",
        "图中另有声明的第三方素材按各自条款使用。 / Separate terms may apply to credited third-party content.",
    ]
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(zipfile.ZipInfo("figure." + rec["extension"]), raw)
        z.writestr(zipfile.ZipInfo("Attribution.txt"), "\n".join(filter(None, attribute)) + "\n")
    return b.getvalue()


def reading_copy(doi, paper):
    """Use only curated DOI matches or a DOI-specific canonical public landing page."""
    registry = read_cache(ROOT / "fulltext.json")
    pmc = registry.get("pmc", {}).get(doi, "")
    if re.fullmatch(r"PMC[1-9][0-9]*", pmc):
        return {"provider": "PMC", "url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmc}/"}
    repo = registry.get("repositories", {}).get(doi, "")
    if repo and urlsplit(repo).scheme == "https":
        return {"provider": "repository", "url": repo}
    published = gallery().get("fulltext", {}).get(doi, {})
    if published.get("provider") in {"PMC", "repository"} and published["url"].startswith("https://"):
        return {"provider": published["provider"], "url": published["url"]}
    # Do not publish links from arbitrary imported landing/evidence/source fields.
    cop = re.fullmatch(r"10\.5194/([a-z]+)-(\d+)-(\d+)-(\d{4})", doi)
    acl = re.fullmatch(r"10\.18653/(?:v1/)?([0-9]{4}\.[a-z0-9.-]+)", doi)
    if cop:
        journal, volume, page, year = cop.groups()
        url = f"https://{journal}.copernicus.org/articles/{volume}/{page}/{year}/"
        provider = "Copernicus"
    elif acl:
        url = f"https://aclanthology.org/{acl[1]}/"
        provider = "ACL Anthology"
    else:
        return None
    if paper.get("landing") == url:
        return {"provider": provider, "url": url}
    return None


def enrich(result, db):
    # No candidate DOI enters a public payload unless the paper itself is indexed.
    shown = {p["doi"]: p for p in result.get("papers", [])}
    for f in result["figures"]:
        raw = db["figures"][f["id"]]
        p = db["papers"][f["doi"]]
        if verified_original(raw, p):
            f["original"] = "originals/" + f["id"] + ".zip"
        shown.setdefault(f["doi"], dict(doi=f["doi"], title=f["paper"], authors=f["credit"],
                                        journal=f["journal"], year=f.get("year")))
    if not shown:
        return result
    # The order of insertion into the working catalogue breaks ties within a batch.
    sequence = {doi:i for i,doi in enumerate(db["papers"]) if doi in shown}
    def when(doi):
        p = db["papers"][doi]
        day = str(p.get("indexed_at") or p.get("retrieved") or "")[:10]
        return (day if re.fullmatch(r"\d{4}-\d\d-\d\d", day) else "", sequence[doi])
    fulltext = {}
    for doi in shown:
        access = reading_copy(doi, db["papers"][doi])
        if access:
            fulltext[doi] = access
    if fulltext:
        result["fulltext"] = fulltext
    result["recent"] = sorted(sequence, key=when, reverse=True)
    metrics = read_cache(ROOT / "journal_metrics.json") or gallery().get("metrics", {})
    names = {p["journal"] for p in shown.values()}
    result["metrics"] = dict(year=metrics.get("year"),
        journals={k:v for k,v in metrics.get("journals", {}).items() if k in names})
    result["styles"] = STYLES
    result["citations"] = for_papers(shown.values())
    return result
