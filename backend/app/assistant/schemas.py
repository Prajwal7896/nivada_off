from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator


class AssistantChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: UUID | None = None

    @field_validator("message")
    @classmethod
    def validate_message_not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Message cannot be empty or whitespace only.")
        return stripped


class ComplaintDraftInput(BaseModel):
    description: str = Field(min_length=10, max_length=2000)
    address: str = Field(min_length=1, max_length=300)
    waste_location_type: Literal["Household", "Public Place"] | None = None


class ComplaintDraftOutput(BaseModel):
    description: str = Field(min_length=10, max_length=2000)
    address: str = Field(min_length=1, max_length=300)
    waste_location_type: Literal["Household", "Public Place"] | None = None


class AssistantChatResponse(BaseModel):
    conversation_id: UUID
    response: str = Field(min_length=1, max_length=4000)
    complaint_draft: ComplaintDraftOutput | None = None


class ComplaintListInput(BaseModel):

    limit: int = Field(default=5, ge=1, le=10)


class ComplaintDetailInput(BaseModel):
    complaint_id: int = Field(gt=0)


class GeographySearchInput(BaseModel):
    query: str = Field(min_length=2, max_length=100)


class HealthcareSearchInput(BaseModel):
    complaint_id: int = Field(gt=0)
    limit: int = Field(default=5, ge=1, le=10)


class ProviderLookupInput(BaseModel):
    complaint_id: int = Field(gt=0)
