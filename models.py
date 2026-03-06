from __future__ import annotations

from pydantic import BaseModel, Field


class Segment(BaseModel):
    start: float = Field(description="Start time in seconds")
    end: float = Field(description="End time in seconds")
    label: str = Field(description="Short description of the segment content")

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 2)


class SuggestedCutdown(BaseModel):
    name: str = Field(description="Name of the cutdown, e.g. '60s LinkedIn Ad'")
    description: str = Field(description="Why this cutdown works for LinkedIn")
    segments: list[Segment] = Field(description="Ordered list of segments")
    total_duration: float = Field(description="Total duration in seconds")
    post_type: str = Field(
        default="organic",
        description="'organic' for feed posts, 'ad' for sponsored content",
    )


class LinkedInPost(BaseModel):
    headline: str = Field(default="", description="Ad headline (for sponsored content)")
    body: str = Field(description="Post body text with line breaks")
    hashtags: list[str] = Field(default_factory=list, description="3-5 relevant hashtags")
    cta: str = Field(default="", description="Call to action text")


class BriefingResponse(BaseModel):
    chapters: list[Segment] = Field(description="Structural chapters of the video")
    highlights: list[Segment] = Field(description="Strongest moments in the video")
    suggestions: list[SuggestedCutdown] = Field(description="2-3 LinkedIn-optimized cutdown approaches")
    summary: str = Field(description="Brief overview of the video content")


class ConversationResponse(BaseModel):
    message: str = Field(description="Natural language response to the user")
    segments: list[Segment] = Field(
        default_factory=list,
        description="Relevant segments referenced in the response",
    )
    updated_edit_plan: list[Segment] | None = Field(
        default=None,
        description="Full updated edit plan if changes were made, null otherwise",
    )
    total_duration: float | None = Field(
        default=None,
        description="Total duration of the updated edit plan in seconds",
    )
    linkedin_post: LinkedInPost | None = Field(
        default=None,
        description="Draft LinkedIn post copy if generated or updated",
    )


class RenderJob(BaseModel):
    segments: list[Segment]
    output_format: str = Field(default="mp4")
    target_aspect: str = Field(default="16:9", description="16:9, 9:16, or 1:1")
