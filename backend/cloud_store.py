"""EnvFigure 的可选 Supabase 存储。仅由后端调用，不在本地建立数据库或缓存。"""

import os
import re

import requests


_TABLE = "/rest/v1/envfigure_catalog"
_BUCKET = "envfigure-private"
_FILE = re.compile(r"(?:assets|thumbs)/[0-9a-f]{64}\.webp")
_VERSION_CONFLICT = "云端目录有更新。请重新载入最新目录后再操作。"


class CloudError(RuntimeError):
    """可以安全显示给管理者的错误，不含云端返回的原始报文。"""


class Conflict(CloudError):
    """已有其他写入，不能覆盖。"""


def connect():
    """仅从服务端环境读取配置。未配置时不联网，配置不完整时拒绝静默降级。"""
    url = os.getenv("ENVFIGURE_SUPABASE_URL", "").strip()
    secret = os.getenv("ENVFIGURE_SUPABASE_KEY", "").strip()
    if not url and not secret:
        return None
    if not re.fullmatch(r"https://[a-z0-9-]+\.supabase\.co/?", url):
        raise CloudError("请配置有效的 Supabase 项目 HTTPS 地址。")
    if not re.fullmatch(r"sb_secret_[A-Za-z0-9_.-]+", secret):
        raise CloudError("请在服务端配置 Supabase 的 sb_secret_ 密钥。")
    return _Store(url.rstrip("/"), secret)


def _json(response):
    try:
        return response.json()
    except ValueError:
        raise CloudError("无法识别云端响应，请检查项目地址与初始化状态。") from None


def _check_file(key, data):
    if not isinstance(key, str) or not _FILE.fullmatch(key):
        raise CloudError("云端图片路径无效。")
    if not isinstance(data, bytes) or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise CloudError("云端图片必须是 WebP 格式。")


class _Store:
    def __init__(self, url, secret):
        self._url = url
        self._secret = secret

    def _request(self, method, path, *, headers=None, allowed=(), **kwargs):
        # 禁用重定向，防止将 apikey 转发给其他主机。失败后先查目录，不自动重试写入。
        try:
            response = requests.request(
                method,
                self._url + path,
                headers={"apikey": self._secret, **(headers or {})},
                timeout=(5, 30),
                allow_redirects=False,
                **kwargs,
            )
        except requests.RequestException:
            raise CloudError("云端连接异常，请先重新载入目录核对保存状态。") from None
        if response.status_code in (200, 201, *allowed):
            return response
        if response.status_code in (401, 403):
            raise CloudError("云端拒绝访问，请检查服务端密钥和数据库授权。")
        raise CloudError(f"云端请求失败（HTTP {response.status_code}），请核对项目配置和保存状态。")

    def load(self) -> tuple[int, dict]:
        rows = _json(self._request("GET", _TABLE, params={"id": "eq.1", "select": "version,data"}))
        if rows == []:
            return 0, {}
        if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict):
            version, data = rows[0].get("version"), rows[0].get("data")
            if type(version) is int and version > 0 and isinstance(data, dict):
                return version, data
        raise CloudError("云端目录格式异常，已停止读取以保护原数据。")

    def save(self, version: int, data: dict) -> int:
        if type(version) is not int or version < 0 or not isinstance(data, dict):
            raise CloudError("目录版本或数据格式错误。")
        params = {"select": "version"}
        payload = {"version": version + 1, "data": data}
        if version == 0:
            # 初次插入依赖单行主键约束，不能用 upsert 覆盖并发创建的目录。
            payload["id"] = 1
        else:
            # 版本比较与写入在一条 SQL UPDATE 中完成。
            params.update(id="eq.1", version=f"eq.{version}")
        response = self._request(
            "POST" if version == 0 else "PATCH",
            _TABLE,
            params=params,
            json=payload,
            headers={"Prefer": "return=representation"},
            allowed=(409,),
        )
        if response.status_code == 409:
            raise Conflict(_VERSION_CONFLICT)
        rows = _json(response)
        if rows == []:
            raise Conflict(_VERSION_CONFLICT)
        if rows != [{"version": version + 1}]:
            raise CloudError("云端未返回预期版本，请重新载入目录核对保存状态。")
        return version + 1

    def put(self, key: str, data: bytes) -> None:
        _check_file(key, data)
        bucket = _json(self._request("GET", f"/storage/v1/bucket/{_BUCKET}"))
        if not isinstance(bucket, dict) or bucket.get("public") is not False:
            raise CloudError("未能确认图片桶为私有，已停止上传。")
        response = self._request(
            "POST",
            f"/storage/v1/object/{_BUCKET}/{key}",
            data=data,
            headers={"Content-Type": "image/webp", "x-upsert": "false"},
            allowed=(400, 409),
        )
        if response.status_code in (400, 409):
            # Storage 不同版本可能以 400 或 409 表示重名。相同内容可安全重用。
            if self.get(key) != data:
                raise Conflict("云端同名图片内容不同，已保留原文件，请核对图片版本。")

    def get(self, key: str) -> bytes:
        if not isinstance(key, str) or not _FILE.fullmatch(key):
            raise CloudError("云端图片路径无效。")
        data = self._request("GET", f"/storage/v1/object/authenticated/{_BUCKET}/{key}").content
        _check_file(key, data)
        return data
