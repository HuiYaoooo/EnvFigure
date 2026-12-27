"""Read the checked-in gallery snapshot as JSON, never as executable JavaScript."""

from functools import lru_cache
import json
from pathlib import Path
import re

DOCS = Path(__file__).resolve().parents[1] / "docs"
TEMPLATE = DOCS / "index.html"


@lru_cache(maxsize=1)
def gallery():
    """Use only the public metadata shipped with the reader; restart to reload."""
    path = DOCS / "catalog.js"
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8").strip()
    prefix = "const GALLERY = "
    if not text.startswith(prefix) or not text.endswith(";"):
        raise ValueError("无法读取 docs/catalog.js 中的图库数据。")
    return json.loads(text[len(prefix):-1])


def examples():
    """The original demo subset is identified by the reader's stable legacy IDs."""
    return {
        f["legacy"]: f for f in gallery().get("figures", [])
        if type(f.get("legacy")) is int and 0 <= f["legacy"] < 15
    }


def example_image(index):
    name = examples()[index]["image"]
    if not re.fullmatch(r"assets/[a-f0-9]{64}\.webp", name):
        raise ValueError("示例图路径无效。")
    path = DOCS / name
    if path.is_symlink() or path.resolve().parent != DOCS.resolve() / "assets":
        raise ValueError("示例图必须位于 docs/assets 目录。")
    return path.read_bytes()
