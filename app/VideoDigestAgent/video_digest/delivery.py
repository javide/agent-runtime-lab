"""Deterministic, recipient-locked Amazon SES delivery."""

from __future__ import annotations

import hashlib
import html
from datetime import UTC, datetime
from typing import Any, Literal

from botocore.exceptions import ClientError

from .models import CandidateVideo, PrivateConfig
from .state import expiry_timestamp, mark_candidates

DeliveryStatus = Literal["sent", "already_sent", "delivery_uncertain"]


def digest_key(candidates: list[CandidateVideo]) -> str:
    material = "\n".join(sorted(candidate.video_id for candidate in candidates)).encode()
    return f"DIGEST#{hashlib.sha256(material, usedforsecurity=False).hexdigest()[:32]}"


def render_email(candidates: list[CandidateVideo]) -> tuple[str, str, str]:
    """Render escaped text and HTML without exposing the configured search topic."""

    subject = "New YouTube video digest"
    text_sections = ["New relevant YouTube videos were found:"]
    html_sections = ["<p>New relevant YouTube videos were found:</p><ul>"]
    for candidate in candidates:
        url = f"https://www.youtube.com/watch?v={candidate.video_id}"
        summary = candidate.summary or "The agent did not provide a summary."
        text_sections.append(
            f"\n{candidate.title}\nChannel: {candidate.channel_title}\nPublished: {candidate.published_at}\n"
            f"{summary}\n{url}"
        )
        html_sections.append(
            "<li>"
            f'<p><a href="{html.escape(url, quote=True)}">{html.escape(candidate.title)}</a><br>'
            f"Channel: {html.escape(candidate.channel_title)}<br>"
            f"Published: {html.escape(candidate.published_at)}</p>"
            f"<p>{html.escape(summary)}</p>"
            "</li>"
        )
    html_sections.append("</ul><p>Summaries are based on public YouTube metadata, not transcripts.</p>")
    return subject, "\n".join(text_sections), "".join(html_sections)


def _claim_digest(table: Any, key: str, now: datetime) -> str:
    try:
        table.put_item(
            Item={
                "video_id": key,
                "status": "SENDING",
                "created_at": now.astimezone(UTC).isoformat(),
                "expires_at": expiry_timestamp(now),
            },
            ConditionExpression="attribute_not_exists(video_id)",
        )
        return "CLAIMED"
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
            raise
    existing = table.get_item(Key={"video_id": key}, ConsistentRead=True).get("Item", {})
    return str(existing.get("status", "SENDING"))


def deliver_digest(
    table: Any,
    ses_client: Any,
    config: PrivateConfig,
    candidates: list[CandidateVideo],
    *,
    now: datetime,
) -> DeliveryStatus:
    """Send a claimed digest and make retries conservative about duplicate email."""

    key = digest_key(candidates)
    claim_status = _claim_digest(table, key, now)
    if claim_status == "SENT":
        mark_candidates(table, candidates, "NOTIFIED", now=now)
        return "already_sent"
    if claim_status != "CLAIMED":
        # SES has no idempotency token. An old SENDING record means the prior process
        # might have exited after SES accepted the email. Prefer a manual review over spam.
        mark_candidates(table, candidates, "DELIVERY_UNCERTAIN", now=now)
        return "delivery_uncertain"

    subject, text_body, html_body = render_email(candidates)
    try:
        response = ses_client.send_email(
            FromEmailAddress=config.sender_email,
            Destination={"ToAddresses": [config.recipient_email]},
            Content={
                "Simple": {
                    "Subject": {"Data": subject, "Charset": "UTF-8"},
                    "Body": {
                        "Text": {"Data": text_body, "Charset": "UTF-8"},
                        "Html": {"Data": html_body, "Charset": "UTF-8"},
                    },
                }
            },
        )
    except Exception:
        table.delete_item(
            Key={"video_id": key},
            ConditionExpression="#status = :sending",
            ExpressionAttributeNames={"#status": "status"},
            ExpressionAttributeValues={":sending": "SENDING"},
        )
        raise

    table.update_item(
        Key={"video_id": key},
        UpdateExpression="SET #status = :sent, message_id = :message_id, updated_at = :updated_at",
        ConditionExpression="#status = :sending",
        ExpressionAttributeNames={"#status": "status"},
        ExpressionAttributeValues={
            ":sent": "SENT",
            ":sending": "SENDING",
            ":message_id": str(response.get("MessageId", "unknown")),
            ":updated_at": now.astimezone(UTC).isoformat(),
        },
    )
    mark_candidates(table, candidates, "NOTIFIED", now=now)
    return "sent"
