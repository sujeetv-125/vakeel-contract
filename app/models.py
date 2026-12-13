from datetime import datetime, timezone
from typing import Optional, Literal

from pydantic import BaseModel, Field


class Contract(BaseModel):

    id: Optional[str] = Field(
        default=None,
        description="The unique identifier of the contract"
    )

    filename: str = Field(
        ...,
        description="The stored filename of the contract"
    )

    original_filename: str = Field(
        ...,
        description="The original uploaded filename"
    )

    upload_date: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="The date and time when the contract was uploaded"
    )

    text_content: Optional[str] = Field(
        default=None,
        description="The extracted text content from the contract"
    )

    page_count: Optional[int] = Field(
        default=None,
        ge=0,
        description="The number of pages in the contract"
    )

    word_count: Optional[int] = Field(
        default=None,
        ge=0,
        description="The number of words in the contract"
    )

    status: Literal["uploaded","in_progress", "processed", "failed"] = Field(
        default="uploaded",
        description="The processing status of the contract"
    )