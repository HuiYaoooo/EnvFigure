"""Offline citations for the subset of papers intentionally included in a reader export."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json
import re
import unicodedata

from .reader import gallery

ROOT = Path(__file__).resolve().parent
STYLES = {
    "nature": "Nature",
    "est": "Environmental Science & Technology",
    "rcr": "Resources, Conservation and Recycling",
    "ieee": "IEEE",
}
DOI = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9+]+")
_TAG = re.compile(r"</?(?:i|b|sub|sup)>")
_SPECIAL = {
    "&": r"\&",
    "%": r"\%",
    "_": r"\_",
    "$": r"\$",
    "#": r"\#",
    "{": r"\{",
    "}": r"\}",
    "\\": r"\textbackslash{}",
    "^": r"\textasciicircum{}",
    "~": r"\textasciitilde{}",
}


def clean(s):
    return " ".join(str(s or "").replace("\x00", "").split())


def _tex(value):
    return "".join(_SPECIAL.get(c, c) for c in clean(value))


def _author(a):
    if a.get("literal"):
        return "{" + _tex(a["literal"]) + "}", clean(a["literal"])
    names = [clean(a.get(i)) for i in ("family", "suffix", "given") if a.get(i)]
    raw = ", ".join(names)
    ris = ", ".join(clean(a[i]) for i in ("family", "given", "suffix") if a.get(i))
    return _tex(raw), ris


def exports(p, meta):
    """Plain UTF-8 BibTeX and RIS. Never infer name boundaries from a surname or initials."""
    doi = clean(p["doi"]).lower()
    year = clean(meta.get("year") or p.get("year"))
    title = clean(meta.get("title") or p.get("title")).rstrip("☆")
    journal = clean(meta.get("booktitle") or p.get("journal"))
    authors = meta.get("author", [])
    lead = authors[0].get("family", "") if authors else ""
    slug = unicodedata.normalize("NFKD", lead).encode("ascii", "ignore").decode("ascii")
    key = (
        (re.sub("[^A-Za-z]", "", slug)[:22] or "EnvFigure")
        + re.sub("[^0-9]", "", year)
        + sha256(doi.encode()).hexdigest()[:10]
    )
    conference = meta.get("conference") or p.get("type") in (
        "paper-conference",
        "proceedings-article",
    )
    # Zotero maps JO to the abbreviation and JF to the full periodical title.
    # For conference papers C3 is the proceedings title, T2 is the event name.
    kind, jkey, ris_kind, rjournal = (
        ("inproceedings", "booktitle", "CONF", "C3")
        if conference
        else ("article", "journal", "JOUR", "JF")
    )
    fields = []
    ris = ["TY  - " + ris_kind]
    if title:
        fields.append(("title", "{" + _tex(title) + "}"))
        ris.append("TI  - " + title)
    if authors:
        parts = [_author(a) for a in authors]
        fields.append(("author", " and ".join(a[0] for a in parts)))
        ris.extend("AU  - " + a[1] for a in parts)
    elif clean(p.get("authors")):
        # For unverified records preserve the byline without inventing a given/family split.
        parts = [
            s.strip()
            for s in re.split(r";\s*|\s+&\s+|,\s+", clean(p["authors"]))
            if s.strip()
        ]
        fields.append(("author", " and ".join("{" + _tex(s) + "}" for s in parts)))
        ris.extend("AU  - " + s for s in parts)
    if conference and meta.get("editor"):
        editors = [_author(a) for a in meta["editor"]]
        fields.append(("editor", " and ".join(a[0] for a in editors)))
        ris.extend("A2  - " + a[1] for a in editors)
    if conference and clean(p.get("journal")) and clean(p["journal"]) != journal:
        ris.append("T2  - " + clean(p["journal"]))
    for field, tag, value in [
        (jkey, rjournal, journal),
        ("year", "PY", year),
        ("volume", "VL", meta.get("volume")),
        ("number", "IS", meta.get("issue")),
        ("publisher", "PB", meta.get("publisher") if conference else None),
        ("address", "C1", meta.get("place") if conference else None),
        ("isbn", "SN", meta.get("isbn") if conference else None),
    ]:
        if clean(value):
            fields.append((field, _tex(value)))
            ris.append(tag + "  - " + clean(value))
    page = clean(meta.get("page"))
    if page:
        span = (
            re.fullmatch(r"([A-Za-z]*\d+)[–-]+([A-Za-z]*\d+)", page)
            if not meta.get("article")
            else None
        )
        fields.append(("pages", "--".join(span.groups()) if span else _tex(page)))
        ris.append("SP  - " + (span[1] if span else page))
        if span:
            ris.append("EP  - " + span[2])
    fields += [("doi", doi), ("url", "https://doi.org/" + doi)]
    ris += ["DO  - " + doi, "UR  - https://doi.org/" + doi, "ER  - "]
    bib = "@" + kind + "{" + key + ",\n"
    bib += ",\n".join("  " + k + " = {" + v + "}" for k, v in fields) + "\n}\n"
    return {"bib": bib, "ris": "\r\n".join(ris) + "\r\n"}


@lru_cache(maxsize=2)
def _cache(path, updated):
    return json.loads(path.read_text(encoding="utf-8"))


def for_papers(papers):
    """No network or subprocess is invoked on export. Keys match each supplied DOI."""
    path = ROOT / "citations" / "library.json"
    records = _cache(path, path.stat().st_mtime_ns) if path.is_file() else {}
    result = {}
    for p in papers:
        doi = p.get("doi")
        if not isinstance(doi, str) or not DOI.fullmatch(doi):
            continue
        # Reuse only the public reference for this exact DOI, never the entire catalogue.
        published = gallery().get("citations", {}).get(doi)
        if published and doi.lower() not in records:
            result[doi] = {**published, "html": dict(published.get("html", {}))}
            continue
        rec = records.get(doi.lower(), {})
        result[doi] = item = exports(p, rec)
        html = rec.get("html", {})
        item["html"] = {
            k: v for k, v in html.items() if k in STYLES and "<" not in _TAG.sub("", v)
        }
        if len(item["html"]) != len(STYLES) or rec.get("partial"):
            item["partial"] = True
    return result
