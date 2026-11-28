from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from video_digest.models import CandidateVideo, PrivateConfig, VideoDecision
from video_digest.service import run_job


def payload(status: str = "DISCOVERED") -> dict[str, Any]:
    return {
        "job": "assess_video_candidates",
        "execution_id": "execution-1",
        "scheduled_at": "2026-08-21T07:30:00+10:00",
        "candidates": [
            {
                "video_id": "abc123_-XYZ",
                "title": "Example",
                "description": "Metadata",
                "channel_title": "Example Channel",
                "published_at": "2026-08-20T00:00:00Z",
                "status": status,
                "summary": "Stored summary" if status == "READY" else None,
                "confidence": 0.9 if status == "READY" else None,
            }
        ],
    }


def private_config() -> PrivateConfig:
    return PrivateConfig(
        search_topic="Example Research Subject",
        recipient_email="reader@example.com",
        sender_email="sender@example.com",
    )


def test_low_confidence_candidate_does_not_send(monkeypatch: object) -> None:
    from video_digest import service

    monkeypatch.setattr(service, "save_decision", lambda *args, **kwargs: None)
    result = run_job(
        payload(),
        config_loader=private_config,
        table=object(),
        ses_client=object(),
        assessor=lambda subject, candidates: [
            VideoDecision(
                video_id=candidates[0].video_id,
                relevant=True,
                confidence=0.4,
                reason="Only a passing mention",
                summary="Metadata is ambiguous.",
            )
        ],
        now=datetime(2026, 8, 21, tzinfo=UTC),
    )
    assert result == {"status": "no_relevant", "candidate_count": 1, "relevant_count": 0}


def test_ready_candidate_skips_model_and_delivers(monkeypatch: object) -> None:
    from video_digest import service

    called = False

    def assessor(*_: object) -> list[VideoDecision]:
        nonlocal called
        called = True
        return []

    monkeypatch.setattr(service, "deliver_digest", lambda *args, **kwargs: "sent")
    result = run_job(
        payload("READY"),
        config_loader=private_config,
        table=object(),
        ses_client=object(),
        assessor=assessor,
        now=datetime(2026, 8, 21, tzinfo=UTC),
    )
    assert result["status"] == "sent"
    assert called is False


def test_multiple_assessment_batches_send_one_complete_digest(monkeypatch: Any) -> None:
    from video_digest import service

    job = payload()
    job["scheduled_at"] = "2026-11-27T20:30:00Z"
    original = job["candidates"][0]
    job["candidates"] = [{**original, "video_id": f"example{i:04d}"} for i in range(12)]
    batches: list[list[CandidateVideo]] = []
    emails: list[list[CandidateVideo]] = []

    def assess(subjects: tuple[str, ...], candidates: list[CandidateVideo]) -> list[VideoDecision]:
        assert subjects == ("Example Research Subject", "Second Example")
        batches.append(candidates)
        return [
            VideoDecision(video_id=item.video_id, relevant=True, confidence=0.9, reason="Match", summary="Summary")
            for item in candidates
        ]

    def deliver(*args: Any, digest_date: date, **_: Any) -> str:
        assert digest_date == date(2026, 11, 28)
        emails.append(args[3])
        return "sent"

    monkeypatch.setattr(
        service,
        "save_decision",
        lambda _, item, decision, **__: item.model_copy(update={"status": "READY", "summary": decision.summary}),
    )
    monkeypatch.setattr(service, "deliver_digest", deliver)
    result = run_job(
        job,
        config_loader=lambda: private_config().model_copy(update={"additional_search_topics": ["Second Example"]}),
        table=object(),
        ses_client=object(),
        assessor=assess,
    )
    assert sorted(map(len, batches)) == [2, 5, 5]
    assert result == {"status": "sent", "candidate_count": 12, "relevant_count": 12}
    assert len(emails) == 1
    assert {item.video_id for item in emails[0]} == {item["video_id"] for item in job["candidates"]}
