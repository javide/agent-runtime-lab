"""DynamoDB state transitions for candidate and delivery records."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import boto3
from botocore.exceptions import ClientError

from .models import CandidateVideo, VideoDecision


def state_table() -> Any:
    """Return the configured DynamoDB table resource."""

    return boto3.resource("dynamodb").Table(os.environ["STATE_TABLE_NAME"])


def expiry_timestamp(now: datetime) -> int:
    retention_days = int(os.getenv("STATE_RETENTION_DAYS", "90"))
    return int((now + timedelta(days=retention_days)).timestamp())


def save_decision(
    table: Any,
    candidate: CandidateVideo,
    decision: VideoDecision,
    *,
    relevant: bool,
    now: datetime,
) -> CandidateVideo | None:
    """Persist one model decision if the candidate is still undispatched."""

    next_status = "READY" if relevant else "REJECTED"
    try:
        table.update_item(
            Key={"video_id": candidate.video_id},
            UpdateExpression=(
                "SET #status = :next_status, confidence = :confidence, decision_reason = :reason, "
                "summary = :summary, updated_at = :updated_at, expires_at = :expires_at"
            ),
            ConditionExpression="#status = :discovered",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={
                ":next_status": next_status,
                ":confidence": Decimal(str(decision.confidence)),
                ":reason": decision.reason,
                ":summary": decision.summary,
                ":updated_at": now.astimezone(UTC).isoformat(),
                ":expires_at": expiry_timestamp(now),
                ":discovered": "DISCOVERED",
            },
        )
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return None
        raise

    if not relevant:
        return None
    return candidate.model_copy(
        update={
            "status": "READY",
            "summary": decision.summary,
            "confidence": decision.confidence,
        }
    )


def mark_candidates(table: Any, candidates: list[CandidateVideo], status: str, *, now: datetime) -> None:
    """Move ready candidates to a terminal delivery state."""

    for candidate in candidates:
        try:
            table.update_item(
                Key={"video_id": candidate.video_id},
                UpdateExpression="SET #status = :status, updated_at = :updated_at, expires_at = :expires_at",
                ConditionExpression="#status = :ready",
                ExpressionAttributeNames={"#status": "status"},
                ExpressionAttributeValues={
                    ":status": status,
                    ":updated_at": now.astimezone(UTC).isoformat(),
                    ":expires_at": expiry_timestamp(now),
                    ":ready": "READY",
                },
            )
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
