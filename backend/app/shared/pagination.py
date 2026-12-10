from typing import Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """分页出参，字段名与前端 api/index.ts 的 PageResult 对齐。"""

    items: list[T]
    total: int
    page: int
    pageSize: int


def paginate(page: int, page_size: int) -> tuple[int, int]:
    """把越界的 page / pageSize 夹到合理区间，避免大 pageSize 打穿库。"""
    page = max(1, page)
    page_size = min(100, max(1, page_size))
    return (page - 1) * page_size, page_size
