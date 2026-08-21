from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from video_digest.delivery import deliver_digest, render_email
from video_digest.models import CandidateVideo, PrivateConfig


def ready_candidate() -> CandidateVideo:
    return CandidateVideo(
        video_id="abc123_-XYZ",
        title="A <careful> title",
        description="",
        channel_title="Channel & Company",
        published_at="2026-08-20T00:00:00Z",
        status="READY",
        summary="A metadata-based <summary>.",
        confidence=0.95,
    )


class FakeTable:
    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}
        self.updates: list[dict[str, Any]] = []

    def put_item(self, **kwargs: Any) -> None:
        item = kwargs["Item"]
        if item["video_id"] in self.items:
            raise AssertionError("test did not expect a duplicate digest")
        self.items[item["video_id"]] = dict(item)

    def update_item(self, **kwargs: Any) -> None:
        self.updates.append(kwargs)
        key = kwargs["Key"]["video_id"]
        if key.startswith("DIGEST#"):
            self.items[key]["status"] = "SENT"


class FakeSes:
    def __init__(self) -> None:
        self.request: dict[str, Any] | None = None

    def send_email(self, **kwargs: Any) -> dict[str, str]:
        self.request = kwargs
        return {"MessageId": "message-123"}


def test_renderer_escapes_untrusted_content() -> None:
    _, _, html_body = render_email([ready_candidate()])
    assert "<careful>" not in html_body
    assert "&lt;careful&gt;" in html_body
    assert "Channel &amp; Company" in html_body


def test_delivery_reads_fixed_recipient_from_config() -> None:
    table = FakeTable()
    ses = FakeSes()
    config = PrivateConfig(
        search_topic="Example Research Subject",
        recipient_email="reader@example.com",
        sender_email="sender@example.com",
    )
    status = deliver_digest(
        table,
        ses,
        config,
        [ready_candidate()],
        now=datetime(2026, 8, 21, tzinfo=UTC),
    )
    assert status == "sent"
    assert ses.request is not None
    assert ses.request["Destination"] == {"ToAddresses": ["reader@example.com"]}
    assert len(table.updates) == 2
