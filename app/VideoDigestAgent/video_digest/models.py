"""Validated boundary models for agent input and output."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CandidateVideo(BaseModel):
    """A bounded, untrusted YouTube search candidate."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    video_id: str = Field(min_length=11, max_length=11)
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=1_000)
    channel_title: str = Field(default="", max_length=200)
    published_at: str = Field(min_length=1, max_length=40)
    status: str = "DISCOVERED"
    summary: str | None = Field(default=None, max_length=600)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator("video_id")
    @classmethod
    def valid_video_id(cls, value: str) -> str:
        if not all(character.isalnum() or character in "-_" for character in value):
            raise ValueError("video_id contains unsupported characters")
        return value

    @field_validator("status")
    @classmethod
    def valid_status(cls, value: str) -> str:
        if value not in {"DISCOVERED", "READY"}:
            raise ValueError("candidate status must be DISCOVERED or READY")
        return value


class VideoDecision(BaseModel):
    """One model-generated relevance decision."""

    video_id: str
    relevant: bool
    confidence: float
    reason: str
    summary: str


class DecisionBatch(BaseModel):
    """Structured output requested from the Strands agent."""

    decisions: list[VideoDecision]


class InvocationPayload(BaseModel):
    """AgentCore invocation contract used by the scout."""

    model_config = ConfigDict(extra="forbid")

    job: str
    execution_id: str = Field(min_length=1, max_length=200)
    scheduled_at: str = Field(min_length=1, max_length=50)
    candidates: list[CandidateVideo] = Field(min_length=1, max_length=10)

    @field_validator("job")
    @classmethod
    def supported_job(cls, value: str) -> str:
        if value != "assess_video_candidates":
            raise ValueError("unsupported job")
        return value


class PrivateConfig(BaseModel):
    """Private settings loaded from SSM and never returned to callers."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    search_topic: str = Field(min_length=1, max_length=300)
    recipient_email: str = Field(min_length=3, max_length=320)
    sender_email: str = Field(min_length=3, max_length=320)

    @field_validator("recipient_email", "sender_email")
    @classmethod
    def plausible_email(cls, value: str) -> str:
        if "@" not in value or value.startswith("@") or value.endswith("@"):
            raise ValueError("invalid email address")
        return value
