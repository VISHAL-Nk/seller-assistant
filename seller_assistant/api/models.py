"""Request bodies. Blank strings count as missing; ids are checked for shape."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

OBJECT_ID = r"^[a-f0-9]{24}$"


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_none(cls, v):
        return None if isinstance(v, str) and not v.strip() else v


class DraftRequest(_Body):
    name: str = Field(min_length=2, max_length=200)
    categoryId: Optional[str] = Field(default=None, pattern=OBJECT_ID)
    features: Optional[str] = Field(default=None, max_length=3000)
    costPrice: Optional[float] = Field(default=None, gt=0, le=1_000_000)


class PriceCheckRequest(_Body):
    name: str = Field(min_length=2, max_length=200)
    categoryId: str = Field(pattern=OBJECT_ID)
    price: float = Field(gt=0, le=10_000_000)
    costPrice: Optional[float] = Field(default=None, gt=0, le=1_000_000)
    excludeProductId: Optional[str] = Field(default=None, pattern=OBJECT_ID)


class Kept(_Body):
    title: bool = False
    description: bool = False
    keywords: bool = False
    category: bool = False
    price: bool = False


class FeedbackRequest(_Body):
    finalPrice: float = Field(gt=0, le=10_000_000)
    productId: Optional[str] = Field(default=None, pattern=OBJECT_ID)
    kept: Kept = Field(default_factory=Kept)


class AskRequest(_Body):
    query: str = Field(min_length=1, max_length=3000)
