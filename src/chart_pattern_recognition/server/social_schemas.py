"""发帖队列 API 传输对象；只做 DTO，不承载业务逻辑。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SocialPostCreate(_Model):
    """前端提交的待发帖内容；图片为 base64 编码的 PNG。"""

    symbol: str = Field(min_length=1, max_length=32)
    market: Literal["spot", "usdm"]
    interval: str = Field(min_length=1, max_length=8)
    base_asset: str = Field(min_length=1, max_length=24)
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=5000)
    template: Literal["structure", "convergence", "review", "custom"] = "custom"
    image_base64: str | None = None


class SocialPostDTO(_Model):
    id: str
    created_at: int
    symbol: str
    market: str
    interval: str
    base_asset: str
    title: str
    content: str
    template: str
    image_path: str | None
    image_url: str | None
    status: str
    post_url: str | None = None
    error: str | None = None
    updated_at: int | None = None


class SocialPostListResponse(_Model):
    posts: list[SocialPostDTO]


class SocialPostSentRequest(_Model):
    post_url: str = Field(min_length=1, max_length=500)


class SocialPostFailedRequest(_Model):
    error: str = Field(min_length=1, max_length=500)
