"""存储抽象：本轮只实现 LocalStorage（本地磁盘 + StaticFiles 托管）。

保留 Protocol 形状是为了以后换 COS 时只改一处；**不引 STS / 预签名 / SDK**（决策 10/11/D16）。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Protocol


class Storage(Protocol):
    """写入返回 key，对外只暴露以 `/api/uploads/` 开头的相对 URL。"""

    def save(self, data: bytes, suffix: str) -> str: ...

    def url_for(self, key: str) -> str: ...

    def delete_by_url(self, url: str) -> None: ...


class LocalStorage:
    def __init__(self, root: Path, url_prefix: str) -> None:
        self._root = root
        self._url_prefix = url_prefix.rstrip("/")
        self._root.mkdir(parents=True, exist_ok=True)

    def save(self, data: bytes, suffix: str) -> str:
        """key 形如 `20261211-3f9a1c2d.jpg`：日期好排查，uuid 段不可枚举。"""
        key = f"{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:8]}{suffix}"
        (self._root / key).write_bytes(data)
        return key

    def url_for(self, key: str) -> str:
        return f"{self._url_prefix}/{key}"

    def delete_by_url(self, url: str) -> None:
        """只删自己前缀下的文件，取 basename 防目录穿越；文件不存在不报错。"""
        prefix = f"{self._url_prefix}/"
        if not url.startswith(prefix):
            return
        name = Path(url[len(prefix) :]).name
        target = self._root / name
        if target.is_file():
            target.unlink(missing_ok=True)


@lru_cache
def get_storage() -> LocalStorage:
    """进程内单例，锚在 backend/uploads（settings 已把相对路径解析成绝对路径）。"""
    from app.core.config import settings

    return LocalStorage(settings.upload_dir, settings.public_url_prefix)
