"""EnvFigure. The private working set is held in memory. Only explicit saves leave it."""

from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urlsplit
import hashlib
import io
import json
import re
import zipfile
import zlib

from PIL import Image

from . import papers, reader
from .reader_features import enrich, attributed_zip
from .figures import process_image, distance

ROOT = Path(__file__).resolve().parent
CC = "https://creativecommons.org/licenses/by/4.0/"
MAX_MEDIA = 96 * 1024**2
MAX_IMPORT = 128 * 1024**2
MAX_PUBLIC = 512 * 1024**2
MAX_ITEM = 10 * 1024**2
MAX_CATALOG = 16 * 1024**2
MAX_MANIFEST = 2 * 1024**2
TYPES = [
    "桑基图",
    "柱状图",
    "流程图",
    "组合图",
    "气泡图",
    "矩阵图",
    "地图",
    "折线图",
    "散点图",
    "网络图",
    "箱线图",
    "热力图",
    "示意图",
    "小提琴图",
    "直方图",
    "面积图",
    "三元图",
    "雷达图",
    "饼图",
    "等值线图",
    "其他",
]
TOPICS = [
    "废塑料贸易",
    "环境影响评估",
    "贸易流向",
    "回收经济性",
    "污染排放",
    "系统边界",
    "情景比较",
    "不确定性",
    "气候变化",
    "大气环境",
    "水资源",
    "水污染",
    "碳循环",
    "土壤环境",
    "生态系统",
    "生物多样性",
    "海洋环境",
    "冰冻圈",
    "极端事件",
    "土地利用",
    "温室气体",
    "环境健康",
    "塑料污染",
    "能源转型",
    "废弃物管理",
    "化学污染物",
    "环境教育",
    "可持续发展",
]
# Keep the original topic vocabulary available to older schema-1 clients.
RESEARCH_TOPICS = [
    "物料组成",
    "处置路径",
    "技术适配",
    "智能体",
    "机器学习",
    "自然语言处理",
]
STATES = ("pending", "approved", "link", "withdrawn")
LICENSES = {"CC BY 4.0": CC, "CC0 1.0": "https://creativecommons.org/publicdomain/zero/1.0/"}
JOURNALS = list(papers.JOURNAL_ISSN)
RCR = {
    "title": "RCR 2020 ｜全球废塑料贸易网络与中国进口禁令",
    "url": "https://www.sciencedirect.com/science/article/abs/pii/S0921344919304975",
}
REVIEW_HINT = re.compile(
    r"©|copyright|permission|reprint|reproduc(?:ed|tion)|adapted|modified from|"
    r"\b(?:maps?|cartography|basemap|geographic|credit|photographs?|illustrations?|"
    r"shapefile|icons?|arcgis|esri|biorender|openstreetmap|stock image)\b|"
    r"mapbox|bing maps|google earth|third.party|courtesy|provided by",
    re.I,
)


def now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def short(value, size=500):
    return str(value or "").strip()[:size]


def _topics(value):
    if not isinstance(value, list) or any(t not in TOPICS + RESEARCH_TOPICS for t in value):
        raise ValueError("请从已有的论文主题中选择标签。")
    return list(dict.fromkeys(value))


def _english_title(value):
    if not isinstance(value, str) or len(value) > 500:
        raise ValueError("英文图名须为不超过 500 个字符的文本。")
    return value.strip()


def https(url):
    try:
        u = urlsplit(url)
        return bool(
            u.scheme == "https"
            and u.hostname
            and not u.username
            and not u.password
            and not any(c.isspace() or c in '<>"\\' for c in url)
        )
    except (ValueError, TypeError, AttributeError):
        return False


def figid(doi, label):
    clean = re.sub(r"\b(?:figure|fig)\b\.?", "fig", label.lower())
    clean = re.sub(r"[\s.]+", "", clean)
    return hashlib.sha256((doi + "|" + clean).encode()).hexdigest()[:20]


def key(row, thumb=False):
    return ("thumbs/" if thumb else "assets/") + row["sha256"] + ".webp"


def _check_webp(content, thumbnail):
    # Keep the same bounds as the encoder. Decode the full frame: a valid header
    # is insufficient to tell if the compressed stream is actually usable.
    edge = 540 if thumbnail else 2000
    with Image.open(io.BytesIO(content), formats=("WEBP",)) as image:
        if image.n_frames != 1 or max(image.size) > edge or image.width * image.height > edge**2:
            raise ValueError("工作包图片超过尺寸上限或包含多帧。")
        image.load()


def check_approval(f, p):
    if f.get("license") not in LICENSES or not https(f.get("evidence", "")):
        raise ValueError(
            "请核实该图适用的许可并填写可访问的 HTTPS 证据链接。其他授权请先保留为仅链接。"
        )
    if f.get("verified") is not True:
        raise ValueError("需要逐图核对图注、第三方素材和图像完整性。")
    if not all(
        short(x)
        for x in [
            f.get("credit"),
            f.get("kind"),
            f.get("title"),
            f.get("reviewer"),
            f.get("changes"),
            p["title"],
            p["journal"],
            p["doi"],
        ]
    ):
        raise ValueError("通过审核前，请补齐原文信息、图名、类型、署名、处理说明和审核人。")
    if f["kind"] not in TYPES:
        raise ValueError("请选择已有的图片类型。")


def validate(data):
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise ValueError("不支持该版本的目录。")
    if not all(isinstance(data.get(k), dict) for k in ("papers", "figures")):
        raise ValueError("目录结构不完整。")
    if len(data["figures"]) > 5000 or len(data["papers"]) > 5000:
        raise ValueError("本版最多支持 5000 条目录记录。")
    for doi, p in data["papers"].items():
        if papers.normalize_doi(doi) != doi or p["doi"] != doi or not https(p["url"]):
            raise ValueError("论文标识或原文地址有误。")
        if not all(isinstance(p.get(k), str) for k in ("title", "authors", "journal")):
            raise ValueError("论文信息损坏。")
        if "topics" in p and _topics(p["topics"]) != p["topics"]:
            raise ValueError("论文主题标签重复。")
        if "index_public" in p and type(p["index_public"]) is not bool:
            raise ValueError("论文索引设置无效。")
        excluded = p.get("excluded_labels", [])
        if not isinstance(excluded, list) or not all(isinstance(x, str) for x in excluded):
            raise ValueError("排除的图号无效。")
    for i, f in data["figures"].items():
        if i != figid(f["doi"], f["label"]) or f["id"] != i or f["doi"] not in data["papers"]:
            raise ValueError("图片和来源论文不对应。")
        if not re.fullmatch("[0-9a-f]{64}", f["sha256"]) or not re.fullmatch(
            "[0-9a-f]{1,64}", f["dhash"]
        ):
            raise ValueError("图片指纹无效。")
        if f["status"] not in STATES or (f["kind"] and f["kind"] not in TYPES):
            raise ValueError("图片的类型或状态无效。")
        if not isinstance(f.get("history"), list):
            raise ValueError("缺少审核记录。")
        if "title_en" in f:
            _english_title(f["title_en"])
        notice = f.get("copyright_notice", "")
        if not isinstance(notice, str) or len(notice) > 1000:
            raise ValueError("图片版权声明有误。")
        if f["status"] == "approved":
            check_approval(f, data["papers"][f["doi"]])
    if data.get("links", []) not in [[], [RCR]]:
        raise ValueError("仅链接记录有误。")


def _load_catalog(data):
    """Fill missing fields in schema-1 packages. Preserve intentionally empty values."""
    validate(data)
    papers_missing = [p for p in data["papers"].values() if "topics" not in p]
    figures_missing = [f for f in data["figures"].values() if "title_en" not in f]
    if not papers_missing and not figures_missing:
        return data
    rows = reader.examples()
    topics = {r["doi"]: r["topics"] for r in rows.values()}
    for p in papers_missing:
        p["topics"] = _topics(topics.get(p["doi"], []))
    for f in figures_missing:
        f["title_en"] = ""
        index = f.get("legacy")
        sample = rows.get(index) if type(index) is int else None
        if sample and all(f.get(k) == sample[k] for k in ("doi", "label", "title")):
            if f.get("source") == sample["url"]:
                f["title_en"] = _english_title(sample["title_en"])
    return data


class Library:
    def __init__(self, store=None, seed=True):
        self.store = store
        self.version = 0
        self.revision = 0
        self.dirty = False
        self.data = {"schema": 1, "papers": {}, "figures": {}, "links": []}
        self.blobs = {}
        if store is not None:
            self.version, data = store.load()
            if self.version:
                self.data = _load_catalog(data)
                return
        if seed:
            self.seed()

    def changed(self):
        self.revision += 1
        self.dirty = True

    def seed(self):
        """Start a fresh review of the public examples without inheriting approvals."""
        byline = {p["doi"]: p["authors"] for p in reader.gallery().get("papers", [])}
        for index, row in sorted(reader.examples().items()):
            doi = row["doi"]
            self.add_papers([dict(
                doi=doi, title=row["paper"], authors=byline.get(doi, row["credit"]), journal=row["journal"],
                year=row["year"], topics=row["topics"], license=row["license"],
                license_url=row["license_url"],
            )])
            result = self.add(doi, [dict(
                legacy=index, label=row["label"], page=row["page"], kind=row["kind"],
                title=row["title"], title_en=row["title_en"], source=row["url"],
                image=reader.example_image(index), credit=row["credit"],
                changes=row["changes"] + "，从公开预览重新生成示例图",
            )])
            for uid in result["ids"]:
                self.data["figures"][uid]["copyright_notice"] = row.get("copyright_notice", "")
        self.data["links"] = [RCR]
        self.dirty = False
        self.revision = 0

    def add_papers(self, records):
        pending = {}
        for r in records:
            doi = papers.normalize_doi(r["doi"])
            if doi in self.data["papers"] or doi in pending:
                continue
            p = {
                k: short(r.get(k), 3000)
                for k in ("title", "journal", "authors", "license", "license_url", "pdf_url")
            }
            p.update(doi=doi, year=r.get("year"), url="https://doi.org/" + doi)
            p["indexed_at"] = now()
            p["topics"] = _topics(r.get("topics", []))
            for field in (
                "published",
                "landing",
                "xml",
                "screening",
                "subtype",
                "pmcid",
                "license_text",
                "rights_text",
                "copyright",
                "epmc_date",
                "retrieved",
            ):
                if r.get(field):
                    p[field] = short(r[field], 2200)
            pending[doi] = p
        if pending:
            if len(self.data["papers"]) + len(pending) > 5000:
                raise ValueError("本版最多支持 5000 篇论文。")
            self.data["papers"].update(pending)
            self.changed()
        return len(pending)

    def set_index_public(self, doi, enabled):
        if doi not in self.data["papers"] or type(enabled) is not bool:
            raise ValueError("请选择文献和索引状态。")
        self.data["papers"][doi]["index_public"] = enabled
        self.changed()

    def set_link_only(self, doi, enabled):
        if doi not in self.data["papers"] or type(enabled) is not bool:
            raise ValueError("请选择文献。")
        if any(row["doi"] == doi for row in self.data["figures"].values()):
            raise ValueError("已有配图，请在版权审核页按图处理。")
        self.data["papers"][doi]["link_only"] = enabled
        self.changed()

    def replace_picture(self, uid, raw, page):
        # Explicit correction, never an implicit overwrite during import.
        old = self.data["figures"].get(uid)
        if not old or old["status"] != "pending":
            raise ValueError("只能校正待审核图片。")
        candidate = Library(seed=False)
        candidate.data["papers"] = self.data["papers"]
        candidate.data["figures"] = {i: r for i, r in self.data["figures"].items() if i != uid}
        update = dict(
            label=old["label"],
            image=raw,
            page=page or old["page"],
            title=old["title"],
            title_en=old["title_en"],
            kind=old["kind"],
            description=old["description"],
            legacy=old["legacy"],
            credit=old["credit"],
            changes="手动校正图片，生成 WebP 预览和缩略图",
        )
        r = candidate.add(old["doi"], [update])
        if not r["added"]:
            raise ValueError("同一论文已有完全相同的图片，未更改。")
        fresh = candidate.data["figures"][uid]
        if fresh["sha256"] == old["sha256"]:
            raise ValueError("与原图像素完全一致，未更改。")
        fresh["history"] = [
            *old["history"],
            dict(
                time=now(),
                status="pending",
                reviewer="",
                note="手动校正图片，原图像标识 " + old["sha256"] + "。需重新核实许可。",
            ),
        ]
        fresh.update(
            verified=False,
            license="",
            evidence="",
            note=old["note"],
            priority=True,
            warning="已手动换图，请重新核对配图内容、第三方素材与许可。",
        )
        updated = {**self.data["figures"], uid: fresh}
        required = {key(row, t) for row in updated.values() for t in [True, False]}
        blobs = {k: v for k, v in self.blobs.items() if k in required}
        blobs.update(candidate.blobs)
        if sum(map(len, blobs.values())) > MAX_MEDIA:
            raise ValueError("本次会话图片超过 96 MB 容量。")
        self.blobs = blobs
        self.data["figures"] = updated
        self.changed()

    def add(self, doi, candidates):
        if doi not in self.data["papers"]:
            raise ValueError("请先采集来源论文。")
        p = self.data["papers"][doi]
        if p.get("link_only"):
            raise ValueError("此文献已设为仅链接，请先切换为普通文献。")
        records = self.data["figures"]
        pending, files, skipped = {}, {}, []
        for item in candidates:
            label = short(item["label"], 90)
            if not label:
                raise ValueError("请填写原文图号。")
            uid = figid(doi, label)
            if uid in records or uid in pending:
                skipped.append(label + " · 同一论文已有该图号")
                continue
            converted = process_image(item["image"])
            sha = converted["sha256"]
            others = list(records.values()) + list(pending.values())
            same = [x for x in others if x["sha256"] == sha]
            duplicate = next((x for x in same if x["doi"] == doi), None)
            if duplicate:
                skipped.append(label + " · 像素与 " + duplicate["label"] + " 相同")
                continue
            similar = [x["id"] for x in others if distance(converted["dhash"], x["dhash"]) <= 5]
            license_name = short(p["license"])
            f = dict(
                id=uid,
                doi=doi,
                label=label,
                page=item.get("page"),
                title=short(item.get("title") or label),
                title_en=_english_title(item.get("title_en", "")),
                kind=item.get("kind", ""),
                description=short(item.get("description"), 800),
                caption=short(item.get("caption"), 4000),
                warning=short(item.get("warning")),
                source=item.get("source", ""),
                legacy=item.get("legacy"),
                similar=similar,
                status="pending",
                priority=bool(
                    item.get("kind") == "地图" or REVIEW_HINT.search(item.get("caption") or "")
                ),
                verified=False,
                reviewer="",
                history=[],
                note="",
                license=license_name if license_name in LICENSES else "",
                evidence=p["url"] if license_name in LICENSES else "",
                credit=short(item.get("credit") or p["authors"], 3000),
                changes=item.get("changes", "从 PDF 裁出图区，生成 WebP 预览和缩略图"),
                preview_bytes=len(converted["preview"]),
                thumb_bytes=len(converted["thumb"]),
                original_bytes=len(item["image"]),
            )
            f.update({k: converted[k] for k in ("sha256", "dhash", "width", "height")})
            if not same:
                for is_thumb, field in [(False, "preview"), (True, "thumb")]:
                    blob = converted[field]
                    files[key(f, is_thumb)] = blob
            pending[uid] = f
        if sum(map(len, self.blobs.values())) + sum(map(len, files.values())) > MAX_MEDIA:
            raise ValueError("本次会话图片达到 96 MB 上限。请先保存，并在新会话中继续。")
        if pending:
            if len(records) + len(pending) > 5000:
                raise ValueError("本版最多支持 5000 张图片。")
            records.update(pending)
            self.blobs.update(files)
            self.changed()
        return dict(
            added=len(pending),
            skipped=skipped,
            ids=list(pending),
            similar=sum(bool(x["similar"]) for x in pending.values()),
        )

    def review(self, values):
        row = self.data["figures"].get(values.get("id"))
        if row is None:
            raise ValueError("找不到这张图片。")
        f = row.copy()
        status = values.get("status")
        if status not in STATES:
            raise ValueError("请选择审核结果。")
        topics = _topics(values["topics"]) if "topics" in values else None
        if "title_en" in values:
            f["title_en"] = _english_title(values["title_en"])
        for field, size in dict(
            kind=40,
            title=500,
            description=800,
            credit=3000,
            copyright_notice=1000,
            license=90,
            evidence=2000,
            reviewer=80,
            changes=500,
            note=600,
        ).items():
            if field in values:
                f[field] = short(values[field], size)
        if f["kind"] and f["kind"] not in TYPES:
            raise ValueError("图片类型有误。")
        if f["evidence"] and not https(f["evidence"]):
            raise ValueError("证据链接须使用 HTTPS。")
        f["verified"] = values.get("verified") is True and status == "approved"
        f["status"] = status
        if status == "approved":
            check_approval(f, self.data["papers"][f["doi"]])
        event = {
            k: f[k]
            for k in (
                "status",
                "reviewer",
                "license",
                "evidence",
                "credit",
                "changes",
                "note",
                "verified",
            )
        }
        if f.get("copyright_notice"):
            event["copyright_notice"] = f["copyright_notice"]
        f["history"] = [*row["history"], dict(event, time=now())]
        paper = self.data["papers"][f["doi"]]
        if topics is not None:
            paper["topics"] = topics
        if values.get("cover") is True and status in ("approved", "pending"):
            paper["cover_id"] = f["id"]
        elif paper.get("cover_id") == f["id"] and (
            values.get("cover") is False or status in ("withdrawn", "link")
        ):
            paper.pop("cover_id", None)
        self.data["figures"][f["id"]] = f
        self.changed()

    def blob(self, name):
        if name in self.blobs:
            return self.blobs[name]
        if self.store:
            return self.store.get(name)
        raise ValueError("缺少图片，请重新导入。")

    def save(self):
        if not self.store:
            raise ValueError("未连接云端。可以手动下载工作包。")
        validate(self.data)
        for name, blob in self.blobs.items():
            self.store.put(name, blob)
        self.version = self.store.save(self.version, self.data)
        self.blobs.clear()
        self.dirty = False
        self.revision += 1

    def snapshot(self):
        return dict(
            **self.data,
            types=TYPES,
            topics=TOPICS + RESEARCH_TOPICS if any(t in RESEARCH_TOPICS for p in
                self.data["papers"].values() for t in p.get("topics", [])) else TOPICS,
            journals=JOURNALS,
            cloud=bool(self.store),
            version=self.version,
            revision=self.revision,
            dirty=self.dirty
        )

    def archive(self, public=False):
        validate(self.data)
        limit = MAX_PUBLIC if public else MAX_IMPORT
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            manifest = {}
            media_bytes = 0
            if public:
                data = public_data(self.data)
                ids = [f["id"] for f in data["figures"]]
                z.writestr("index.html", reader.TEMPLATE.read_bytes())
                for row in data["figures"]:
                    if row.get("original"):
                        z.writestr(row["original"], attributed_zip(
                            self.data["figures"][row["id"]], self.data["papers"][row["doi"]]))
                        if buf.tell() > limit:
                            raise ValueError("读者版原图超过单包上限，请分批导出。")
                z.writestr(
                    "catalog.js",
                    "const GALLERY = "
                    + json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
                    + ";",
                )
            else:
                ids = list(self.data["figures"])
                metadata = json.dumps(self.data, ensure_ascii=False).encode("utf-8")
                if len(metadata) > MAX_CATALOG:
                    raise ValueError("工作包目录过大，请分批处理。")
                z.writestr("private.json", metadata)
                manifest["private.json"] = hashlib.sha256(metadata).hexdigest()
            seen = set()
            for uid in ids:
                for thumb in [True, False]:
                    name = key(self.data["figures"][uid], thumb)
                    if name not in seen:
                        content = self.blob(name)
                        if not public:
                            media_bytes += len(content)
                            if media_bytes > MAX_MEDIA or len(content) > MAX_ITEM:
                                raise ValueError("工作包图片超过恢复容量，请分批处理。")
                            # Source pixel IDs cannot verify a lossy WebP file. Bind the
                            # exact exported bytes to their path in a separate manifest.
                            manifest[name] = hashlib.sha256(content).hexdigest()
                        z.writestr(name, content)
                        seen.add(name)
                    if buf.tell() > limit - 1024 * 1024:
                        raise ValueError("单个归档超过容量限制，请分批处理。")
            if not public:
                z.writestr("sha256.json", json.dumps(manifest, sort_keys=True))
        if buf.tell() > limit:
            raise ValueError("单个归档超过容量限制，请分批处理。")
        return buf.getvalue()

    def restore(self, raw):
        if self.store:
            raise ValueError("连接云端时不支持用工作包覆盖目录。")
        try:
            if len(raw) > MAX_IMPORT:
                raise ValueError("工作包太大。")
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                entries = z.infolist()
                names = set(z.namelist())
                if (
                    len(entries) > 10002
                    or len(entries) != len(names)
                    or any(
                        e.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        for e in entries
                    )
                    or sum(x.file_size for x in entries) > MAX_IMPORT
                    or z.getinfo("private.json").file_size > MAX_CATALOG
                    or z.getinfo("sha256.json").file_size > MAX_MANIFEST
                ):
                    raise ValueError("工作包太大。")
                manifest = json.loads(z.read("sha256.json"))
                if not isinstance(manifest, dict) or set(manifest) != names - {"sha256.json"}:
                    raise ValueError("文件清单与工作包不符。")

                def read_checked(name):
                    content = z.read(name)
                    if hashlib.sha256(content).hexdigest() != manifest[name]:
                        raise ValueError("工作包文件校验失败。")
                    return content

                data = _load_catalog(json.loads(read_checked("private.json")))
                paths = {
                    key(f, thumb): thumb
                    for f in data["figures"].values()
                    for thumb in (True, False)
                }
                if names != set(paths) | {"private.json", "sha256.json"}:
                    raise ValueError("图片清单与目录不符。")
                if sum(z.getinfo(path).file_size for path in paths) > MAX_MEDIA or any(
                    z.getinfo(path).file_size > MAX_ITEM for path in paths
                ):
                    raise ValueError("工作包图片超过会话容量。")
                blobs = {}
                for path, thumb in paths.items():
                    content = read_checked(path)
                    _check_webp(content, thumb)
                    blobs[path] = content
        except (
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            ValueError,
            RuntimeError,
            zipfile.BadZipFile,
            OSError,
            SyntaxError,
            Image.DecompressionBombError,
            zlib.error,
            OverflowError,
            EOFError,
        ) as e:
            raise ValueError("工作包不完整或格式有误，请选择本工具导出的私有工作包。") from e
        self.blobs, self.data = blobs, data
        self.changed()
        self.dirty = False

    def merge(self, raw):
        """Merge entirely new papers from a verified work package, never approvals."""
        if self.store:
            raise ValueError("请在临时会话中合并工作包。")
        other = Library(seed=False)
        other.restore(raw)
        papers_in = other.data["papers"]
        new = papers_in.keys() - self.data["papers"].keys()
        fresh = {}
        for doi, p in papers_in.items():
            if doi in new:
                fresh[doi] = dict(p, index_public=False, link_only=False)
                fresh[doi].pop("cover_id", None)
        additions = {}
        files = {}
        known = list(self.data["figures"].values())
        for uid, f in other.data["figures"].items():
            if f["doi"] not in new:
                continue
            if uid in self.data["figures"]:
                raise ValueError("图号标识冲突，未合并。")
            row = dict(f, status="pending", verified=False, reviewer="", legacy=None)
            row["similar"] = [g["id"] for g in known if distance(g["dhash"], row["dhash"]) <= 5]
            additions[uid] = row
            known.append(row)
            for thumb in [True, False]:
                path = key(row, thumb)
                if path not in self.blobs:
                    files[path] = other.blobs[path]
        merged = dict(
            self.data,
            papers={**self.data["papers"], **fresh},
            figures={**self.data["figures"], **additions},
        )
        validate(merged)
        if sum(map(len, self.blobs.values())) + sum(map(len, files.values())) > MAX_MEDIA:
            raise ValueError("合并后图片超过 96 MiB，原工作包未改变。")
        if len(json.dumps(merged, ensure_ascii=False).encode()) > MAX_CATALOG:
            raise ValueError("合并后目录超过容量，原工作包未改变。")
        if fresh:
            self.data = merged
            self.blobs.update(files)
            self.changed()
        return dict(
            added_papers=len(new),
            added_figures=len(additions),
            skipped_papers=len(papers_in) - len(new),
        )


def _paper_item(p):
    # Index inclusion does not expose candidate IDs, image URLs or review decisions.
    return dict(
        doi=p["doi"],
        title=p["title"],
        authors=p["authors"],
        year=p.get("year"),
        journal=p["journal"],
        url=p["url"],
        topics=list(p.get("topics", [])),
    )


def _figure_item(f, p):
    item = {
        k: f[k]
        for k in (
            "id",
            "doi",
            "label",
            "page",
            "kind",
            "title",
            "license",
            "credit",
            "changes",
            "legacy",
        )
    }
    item.update(
        topics=list(p.get("topics", [])),
        title_en=f.get("title_en", ""),
        paper=p["title"],
        journal=p["journal"],
        year=p.get("year"),
        url=p["url"],
        license_url=LICENSES.get(f["license"], ""),
        thumb=key(f, True),
        image=key(f),
    )
    if f.get("copyright_notice"):
        item["copyright_notice"] = f["copyright_notice"]
    # The evidence field and any non-public upload URL always stay private.
    src = f.get("source", "")
    if https(src) and not urlsplit(src).query:
        host = urlsplit(src).hostname
        if host == "pmc-oa-opendata.s3.amazonaws.com" or host.endswith(".copernicus.org"):
            item["source"] = src
    return item


def _select_covers(data, figures):
    groups = {}
    for f in figures:
        groups.setdefault(f["doi"], []).append(f)
    for doi, group in groups.items():
        desired = data["papers"][doi].get("cover_id")
        selected = next((f for f in group if f["id"] == desired), None)
        if not selected:
            selected = next(
                (f for f in group if figid(doi, f["label"]) == figid(doi, "Fig. 1")), group[0]
            )
        for f in group:
            f["cover"] = f is selected


def review_data(data):
    """Private local view. Never passed into the public export function."""
    papers = data["papers"]
    figures = []
    for f in data["figures"].values():
        p = papers[f["doi"]]
        if f["status"] not in ("pending", "approved") or p.get("link_only"):
            continue
        item = _figure_item(f, p)
        item["reviewPending"] = f["status"] == "pending"
        item["evidence"] = f.get("evidence") or p.get("landing") or p["url"]
        if f.get("legacy") is not None and https(f.get("source")):
            item["source"] = f["source"]
        figures.append(item)
    _select_covers(data, figures)
    return enrich(dict(
        reviewPreview=True,
        figures=figures,
        papers=[
            (
                dict(_paper_item(p), localSelection=True)
                if p.get("localSelection") is True
                else _paper_item(p)
            )
            for p in papers.values()
        ],
        links=list(data.get("links", [])),
    ), data)


def public_data(data):
    figures, links = [], list(data.get("links", []))
    index = []
    for p in data["papers"].values():
        if p.get("index_public") is True:
            index.append(_paper_item(p))
        elif p.get("link_only"):
            links.append(dict(title=p["title"], url=p["url"]))
    for f in data["figures"].values():
        p = data["papers"][f["doi"]]
        if p.get("link_only"):
            continue
        if f["status"] == "link":
            item = dict(title=p["title"], url=p["url"])
            if item not in links and not p.get("index_public"):
                links.append(item)
        elif f["status"] == "approved":
            check_approval(f, p)
            figures.append(_figure_item(f, p))
    _select_covers(data, figures)
    result = dict(figures=figures, links=links)
    if index:
        result["papers"] = index
    return enrich(result, data)
