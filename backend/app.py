"""Single-user review console, loopback only. Start with python3 -m backend.app --temporary --open."""

import argparse
from datetime import date
import json
import re
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

from . import cloud_store, papers
from .catalog import Library, ROOT, MAX_IMPORT, key, short, figid, review_data
from .reader_features import attributed_zip
from .figures import extract_pdf
from .reader import TEMPLATE

WEB = ROOT.parent / "admin"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/admin.js": ("admin.js", "text/javascript"),
    "/admin.css": ("admin.css", "text/css"),
}
LOCK = threading.RLock()
MAX_SEARCH = 50


def load_library(store=None, empty=False):
    """A shipped batch is a read-only starting point. Later edits stay in memory."""
    path = ROOT / "本批工作包.zip"
    if store is not None or empty or not path.is_file():
        return Library(store, seed=not empty and store is None)
    if path.stat().st_size > MAX_IMPORT:
        raise ValueError("本批工作包过大。请使用 --empty 启动，再手动恢复有效工作包。")
    lib = Library(seed=False)
    lib.restore(path.read_bytes())
    lib.dirty = False
    lib.startup_bundle = True
    return lib


def snapshot(lib):
    return dict(lib.snapshot(), startup_bundle=getattr(lib, "startup_bundle", False))


def search_number(value, lower, upper, label, default=None):
    if value in (None, ""):
        return default
    if not re.fullmatch(r"[0-9]{1,4}", str(value)) or not lower <= int(value) <= upper:
        raise ValueError(f"{label}应为 {lower} 至 {upper} 之间的整数。")
    return int(value)


def harvest(form):
    query = short(form.get("query"), 350)
    journal = short(form.get("journal"), 160)
    if not query and not journal:
        raise ValueError("请输入关键词、DOI 或选择期刊。")
    if re.match(r"^(?:https?://(?:dx\.)?doi\.org/|doi\s*:|10\.\d{4,9}/)", query, re.I):
        return [papers.get_paper(papers.normalize_doi(query))]
    year = date.today().year
    start = search_number(form.get("year_from"), 1000, year, "起始年份")
    end = search_number(form.get("year_to"), 1000, year, "结束年份")
    if start and end and start > end:
        raise ValueError("起始年份不能晚于结束年份。")
    limit = search_number(form.get("limit"), 1, MAX_SEARCH, "检索篇数", 10)
    return papers.search(query=query, journal=journal, year_from=start, year_to=end, limit=limit)


def auto_images(paper):
    try:
        found = papers.download_figures(paper)
    except papers.SourceUnavailable:
        found = []
    if found:
        for item in found:
            item["source"] = item.get("source_url") or item.get("source", "")
            item.setdefault("changes", "从开放全文获取原图，生成 WebP 预览和缩略图")
        return found
    return extract_pdf(papers.download_pdf(paper))


def review_page(data, nonce):
    """Render an authenticated view using the current in-memory review state."""
    html = TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(review_data(data), ensure_ascii=False).replace("<", "\\u003c")
    html = html.replace("<head>", '<head><meta name="robots" content="noindex, nofollow">')
    html = html.replace(
        "const byId = new Map(all.map",
        """for (const f of all) {
          f.image = '/image/' + f.id
          f.thumb = '/thumb/' + f.id
        }
        const byId = new Map(all.map""",
    )
    # Only the two trusted local scripts may run. Escape the data before insertion.
    html = html.replace("<script>", f'<script nonce="{nonce}">')
    return html.replace(
        '<script src="catalog.js"></script>',
        f'<script nonce="{nonce}">const GALLERY = {payload};</script>',
    ).encode("utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "EnvFigure"
    sys_version = ""

    def log_message(self, *args):
        pass

    def respond(
        self, body=b"", code=200, kind="application/json", filename=None, cookie=False, nonce=None
    ):
        if kind == "application/json":
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; style-src 'self' 'unsafe-inline'"
            + (f"; script-src 'nonce-{nonce}'" if nonce else ""),
        )
        if cookie:
            self.send_header(
                "Set-Cookie", self.server.session + "; SameSite=Strict; Path=/; HttpOnly"
            )
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def handle_request(self, post):
        s = self.server
        if self.headers.get("Host") != s.host or (
            post
            and (
                self.headers.get("Origin") != "http://" + s.host
                or self.headers.get("X-EnvFigure") != "1"
            )
        ):
            return self.respond({"error": "仅允许管理页面访问。"}, 403)
        path = urlsplit(self.path).path
        if not post and path in ASSETS:
            asset, kind = ASSETS[path]
            return self.respond(
                (WEB / asset).read_bytes(), kind=kind + "; charset=utf-8", cookie=path == "/"
            )
        if s.session not in self.headers.get("Cookie", "").split("; "):
            return self.respond({"error": "会话失效，请重新打开管理页。"}, 403)
        s.last = time.monotonic()
        if path == "/ping" and not post:
            return self.respond({"ok": True})
        with LOCK:
            try:
                if post:
                    self.action(path)
                else:
                    self.fetch(path)
            finally:
                s.last = time.monotonic()

    def fetch(self, path):
        lib = self.server.lib
        if path == "/state":
            return self.respond(snapshot(lib))
        if path == "/preview":
            nonce = secrets.token_hex(20)
            return self.respond(
                review_page(lib.data, nonce), kind="text/html; charset=utf-8", nonce=nonce
            )
        original = re.fullmatch(r"/originals/([0-9a-f]{20})\.zip", path)
        if original:
            row = lib.data["figures"].get(original[1])
            if row:
                try:
                    payload = attributed_zip(row, lib.data["papers"][row["doi"]])
                except (ValueError, OSError):
                    pass
                else:
                    return self.respond(payload, kind="application/zip",
                                        filename="EnvFigure-" + original[1] + ".zip")
            return self.respond({"error": "没有可下载的原图。"}, 404)
        m = re.fullmatch("/(thumb|image)/([0-9a-f]{20})", path)
        if m and m[2] in lib.data["figures"]:
            row = lib.data["figures"][m[2]]
            return self.respond(lib.blob(key(row, m[1] == "thumb")), kind="image/webp")
        if path in ("/public.zip", "/private.zip"):
            public = path == "/public.zip"
            return self.respond(
                lib.archive(public),
                kind="application/zip",
                filename="EnvFigure-" + ("gallery" if public else "work") + ".zip",
            )
        return self.respond({"error": "未找到资源。"}, 404)

    def action(self, path):
        s = self.server
        lib = s.lib
        n = int(self.headers.get("Content-Length", "0"))
        cap = {
            "/pdf": 48 * 1024**2,
            "/picture": 32 * 1024**2,
            "/restore": MAX_IMPORT,
            "/merge": MAX_IMPORT,
        }.get(path, 64 * 1024)
        if not 0 <= n <= cap:
            return self.respond({"error": f"文件超过 {cap//1024**2} MB 上限。"}, 413)
        if self.headers.get("X-Revision") != str(lib.revision):
            raise ValueError("目录已在其他页面更新，请刷新后重试。")
        if path == "/merge" and lib.store is not None:
            raise ValueError("云端目录暂不支持合并工作包。")
        raw = self.rfile.read(n)
        if path in ("/pdf", "/picture", "/restore", "/merge"):
            form = {k: v[0] for k, v in parse_qs(urlsplit(self.path).query).items()}
        else:
            form = json.loads(raw or b"{}")
            if not isinstance(form, dict):
                raise ValueError("表单无效。")
        result = {}
        if path == "/search":
            found = harvest(form)
            s.matches = {p["doi"]: p for p in found}
            result = {"rows": found}
        elif path == "/collect":
            ids = form.get("ids")
            if (
                not isinstance(ids, list)
                or not ids
                or len(ids) > MAX_SEARCH
                or any(not isinstance(i, str) or i not in s.matches for i in ids)
            ):
                raise ValueError("请重新检索并选择要收录的论文。")
            result = {"added": lib.add_papers([s.matches[i] for i in ids])}
        elif path == "/link":
            lib.set_link_only(form.get("doi"), form.get("enabled"))
        elif path == "/index":
            lib.set_index_public(form.get("doi"), form.get("enabled"))
        elif path in ("/pdf", "/picture", "/auto"):
            doi = form.get("doi")
            paper = lib.data["papers"].get(doi)
            if not paper:
                raise ValueError("请先采集并选择一篇论文。")
            if paper.get("link_only"):
                raise ValueError("仅链接的论文不提取配图。")
            if path == "/picture":
                page = short(form.get("page"))
                if page and (not page.isdecimal() or not 1 <= int(page) <= 9999):
                    raise ValueError("页码须为 1 至 9999。")
                if form.get("replace"):
                    uid = form["replace"]
                    if lib.data["figures"].get(uid, {}).get("doi") != doi:
                        raise ValueError("原图不存在或论文不匹配。")
                    lib.replace_picture(uid, raw, int(page) if page else None)
                    return self.respond(dict(result={"replaced": uid}, state=snapshot(lib)))
                entries = [
                    dict(
                        image=raw,
                        label=form.get("label"),
                        page=int(page) if page else None,
                        changes="手动补图，生成 WebP 预览和缩略图",
                    )
                ]
            elif path == "/pdf":
                entries = extract_pdf(raw)
            else:
                entries = auto_images(paper)
            if path != "/picture" and paper.get("excluded_labels"):
                excluded = {figid(doi, label) for label in paper["excluded_labels"]}
                entries = [row for row in entries if figid(doi, row["label"]) not in excluded]
                if not entries:
                    raise ValueError("本次提取的图号均在该文的排除记录中，未重新导入。")
            if not entries:
                raise ValueError("未识别出可用的完整配图。请检查图注或使用手动补图。")
            result = lib.add(doi, entries)
        elif path == "/review":
            lib.review(form)
        elif path == "/save":
            lib.save()
        elif path == "/restore":
            lib.restore(raw)
            lib.startup_bundle = False
            s.matches = {}
        elif path == "/merge":
            result = lib.merge(raw)
            s.matches = {}
        elif path == "/shutdown":
            threading.Thread(target=s.shutdown, daemon=True).start()
        else:
            return self.respond({"error": "未找到操作。"}, 404)
        # A serial queue only needs the revision until its final /state refresh.
        if path == "/auto" and form.get("compact") is True:
            return self.respond(dict(result=result, revision=lib.revision, dirty=lib.dirty))
        return self.respond(dict(result=result, state=snapshot(lib)))

    def dispatch(self, post):
        try:
            self.handle_request(post)
        except (ConnectionError, TimeoutError):
            return
        except (cloud_store.CloudError, ValueError) as e:
            self.respond({"error": short(e, 500) or "数据格式有误。"}, 400)
        except Exception as e:
            print("请求处理失败", type(e).__name__, flush=True)
            self.respond({"error": "处理失败，请检查文件格式、网络和来源后重试。"}, 400)

    def do_POST(self):
        self.dispatch(True)

    def do_GET(self):
        self.dispatch(False)


def make_server(library, port=0, idle=0):
    class Service(ThreadingHTTPServer):
        def service_actions(self):
            if idle and time.monotonic() - self.last > idle and LOCK.acquire(blocking=False):
                try:
                    if time.monotonic() - self.last > idle:
                        threading.Thread(target=self.shutdown, daemon=True).start()
                finally:
                    LOCK.release()

    srv = Service(("127.0.0.1", port), Handler)
    srv.host = "127.0.0.1:" + str(srv.server_port)
    srv.session = f"ef{srv.server_port}=" + secrets.token_hex(20)
    srv.lib = library
    srv.matches = {}
    srv.last = time.monotonic()
    return srv


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--empty", action="store_true", help="无云端目录时从空白开始")
    parser.add_argument("--temporary", action="store_true", help="忽略云端设置")
    parser.add_argument("--idle", type=int, default=900, help="未收到页面心跳后退出秒数，0 停用")
    args = parser.parse_args()
    store = None if args.temporary else cloud_store.connect()
    library = load_library(store, args.empty)
    with make_server(library, args.port, args.idle) as server:
        url = "http://" + server.host + "/"
        print("EnvFigure 管理台", url, flush=True)
        if getattr(library, "startup_bundle", False):
            print("已读取本批工作包。修改后请下载新工作包，下次用「恢复工作包」继续。")
        print("按 Control+C 退出。未保存的会话更改将在服务退出后丢失。", flush=True)
        if args.open:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
