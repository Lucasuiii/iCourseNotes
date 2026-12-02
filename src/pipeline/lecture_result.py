"""Shared lecture outcomes for application and workflow adapters."""
from dataclasses import dataclass
from enum import StrEnum


class LectureStatus(StrEnum):
    SUMMARY = "summary"
    NO_CONTENT = "no_content"
    DELETED = "deleted"
    RETRYABLE = "retryable"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True)
class LectureResult:
    status: LectureStatus
    summary: str | None = None
    error: Exception | None = None
