from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from botocore.exceptions import ClientError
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
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.items[item["video_id"]] = dict(item)

    def get_item(self, **kwargs: Any) -> dict[str, Any]:
        return {"Item": self.items[kwargs["Key"]["video_id"]]}

    def update_item(self, **kwargs: Any) -> None:
        self.updates.append(kwargs)
        key = kwargs["Key"]["video_id"]
        if key.startswith("DIGEST#"):
            self.items[key]["status"] = "SENT"

    def delete_item(self, **kwargs: Any) -> None:
        self.items.pop(kwargs["Key"]["video_id"], None)


class FakeSes:
    def __init__(self) -> None:
        self.request: dict[str, Any] | None = None

    def send_email(self, **kwargs: Any) -> dict[str, str]:
        self.request = kwargs
        return {"MessageId": "message-123"}


class RejectingSes:
    def send_email(self, **kwargs: Any) -> dict[str, str]:
        del kwargs
        raise ClientError(
            {
                "Error": {
                    "Code": "MessageRejected",
                    "Message": "Email address reader@example.com is not verified",
                },
                "ResponseMetadata": {"HTTPStatusCode": 400},
            },
            "SendEmail",
        )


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
        digest_date=date(2026, 8, 21),
        now=datetime(2026, 8, 21, tzinfo=UTC),
    )
    assert status == "sent"
    assert ses.request is not None
    assert ses.request["Destination"] == {"ToAddresses": ["reader@example.com"]}
    assert len(table.updates) == 2


def test_delivery_sanitizes_ses_errors_and_releases_claim() -> None:
    table = FakeTable()
    config = PrivateConfig(
        search_topic="Example Research Subject",
        recipient_email="reader@example.com",
        sender_email="sender@example.com",
    )

    with pytest.raises(RuntimeError, match="^email delivery failed$") as error:
        deliver_digest(
            table,
            RejectingSes(),
            config,
            [ready_candidate()],
            digest_date=date(2026, 8, 21),
            now=datetime(2026, 8, 21, tzinfo=UTC),
        )

    assert "reader@example.com" not in str(error.value)
    assert not any(key.startswith("DIGEST#") for key in table.items)


def test_a_changed_candidate_set_cannot_send_a_second_digest_on_the_same_day() -> None:
    table = FakeTable()
    first_mail = FakeSes()
    second_mail = FakeSes()
    config = PrivateConfig(
        search_topic="Example Research Subject",
        recipient_email="reader@example.com",
        sender_email="sender@example.com",
    )
    day = date(2026, 8, 21)
    now = datetime(2026, 8, 21, tzinfo=UTC)

    assert deliver_digest(table, first_mail, config, [ready_candidate()], digest_date=day, now=now) == "sent"
    other = ready_candidate().model_copy(update={"video_id": "abc456_-XYZ"})
    assert deliver_digest(table, second_mail, config, [other], digest_date=day, now=now) == "already_sent"
    assert first_mail.request is not None
    assert second_mail.request is None
    assert table.items["DIGEST#DAY#2026-08-21"]["candidate_ids"] == ["abc123_-XYZ"]


def test_an_ambiguous_ses_failure_keeps_the_daily_claim() -> None:
    class TimingOutSes:
        def send_email(self, **_: Any) -> None:
            raise TimeoutError

    table = FakeTable()
    config = PrivateConfig(
        search_topic="Example Research Subject",
        recipient_email="reader@example.com",
        sender_email="sender@example.com",
    )
    now = datetime(2026, 8, 21, tzinfo=UTC)
    with pytest.raises(RuntimeError, match="^email delivery failed$"):
        deliver_digest(table, TimingOutSes(), config, [ready_candidate()], digest_date=now.date(), now=now)

    retry = FakeSes()
    status = deliver_digest(table, retry, config, [ready_candidate()], digest_date=now.date(), now=now)
    assert status == "delivery_uncertain"
    assert retry.request is None
