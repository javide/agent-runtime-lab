from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from typing import Any, Self
from urllib.error import HTTPError

import handler


class FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.body = json.dumps(payload).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def test_youtube_search_returns_bounded_metadata() -> None:
    captured_url = ""

    def opener(request: Any, timeout: int) -> FakeResponse:
        nonlocal captured_url
        captured_url = request.full_url
        assert timeout == 10
        return FakeResponse(
            {
                "items": [
                    {
                        "id": {"videoId": "abc123_-XYZ"},
                        "snippet": {
                            "title": "Example video",
                            "description": "Metadata only",
                            "channelTitle": "Example Channel",
                            "publishedAt": "2026-08-20T10:00:00Z",
                        },
                    }
                ]
            }
        )

    config = handler.ScoutConfig(youtube_api_key="test-api-key", search_topic="Example Research Subject")
    result = handler.search_youtube(
        config,
        published_after=datetime(2026, 8, 20, tzinfo=UTC),
        max_results=10,
        opener=opener,
    )
    assert result[0]["video_id"] == "abc123_-XYZ"
    assert "type=video" in captured_url
    assert "order=date" in captured_url


def test_youtube_error_does_not_expose_url_or_api_key() -> None:
    def opener(*_: object, **__: object) -> FakeResponse:
        raise HTTPError(
            "https://example.invalid/?key=sensitive-value",
            403,
            "Forbidden",
            {},
            io.BytesIO(),
        )

    config = handler.ScoutConfig(youtube_api_key="sensitive-value", search_topic="Private Subject")
    try:
        handler.search_youtube(
            config,
            published_after=datetime(2026, 8, 20, tzinfo=UTC),
            max_results=10,
            opener=opener,
        )
    except RuntimeError as error:
        assert str(error) == "YouTube search failed with HTTP status 403"
        assert "sensitive-value" not in str(error)
        assert "Private Subject" not in str(error)
    else:
        raise AssertionError("HTTP failure must be sanitized")


def test_agentcore_invocation_uses_long_deterministic_session_id() -> None:
    class Body:
        def read(self) -> bytes:
            return json.dumps(
                {"status": "no_relevant", "candidate_count": 1, "relevant_count": 0}
            ).encode()

    class Client:
        request: dict[str, Any] | None = None

        def invoke_agent_runtime(self, **kwargs: Any) -> dict[str, Any]:
            self.request = kwargs
            return {"response": Body()}

    client = Client()
    result = handler.invoke_agentcore(
        client,
        "arn:aws:bedrock-agentcore:region:111111111111:runtime/example",
        execution_id="execution-1",
        scheduled_at="2026-08-21T07:30:00+10:00",
        candidates=[
            {
                "video_id": "abc123_-XYZ",
                "title": "Example",
                "description": "",
                "channel_title": "Channel",
                "published_at": "2026-08-20T00:00:00Z",
                "status": "DISCOVERED",
                "summary": None,
                "confidence": None,
            }
        ],
    )
    assert result["status"] == "no_relevant"
    assert client.request is not None
    assert len(client.request["runtimeSessionId"]) >= 33


def test_run_searches_daily_even_when_backlog_fills_batch(monkeypatch: Any) -> None:
    monkeypatch.setenv("PRIVATE_CONFIG_PARAMETER", "/example/private-config")
    monkeypatch.setenv("AGENT_RUNTIME_ARN", "arn:aws:bedrock-agentcore:region:111111111111:runtime/example")
    backlog = [
        {
            "video_id": f"video{i:06d}",
            "title": f"Example {i}",
            "description": "",
            "channel_title": "Channel",
            "published_at": "2026-08-20T00:00:00Z",
            "status": "READY",
            "summary": "Stored summary",
            "confidence": 0.9,
        }
        for i in range(10)
    ]
    searched = False

    def fake_search(*_: object, **__: object) -> list[dict[str, str]]:
        nonlocal searched
        searched = True
        return []

    monkeypatch.setattr(
        handler,
        "load_config",
        lambda *_: handler.ScoutConfig(youtube_api_key="test-api-key", search_topic="Example Subject"),
    )
    monkeypatch.setattr(handler, "list_actionable", lambda *_args, **_kwargs: backlog)
    monkeypatch.setattr(handler, "search_youtube", fake_search)
    monkeypatch.setattr(
        handler,
        "invoke_agentcore",
        lambda *_args, **_kwargs: {
            "status": "sent",
            "candidate_count": 10,
            "relevant_count": 10,
        },
    )

    services = handler.Services(ssm=object(), table=object(), agentcore=object())
    handler.run({"scheduled_at": "2026-08-21T00:00:00Z"}, services)
    assert searched is True
