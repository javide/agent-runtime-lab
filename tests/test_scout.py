from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from typing import Any, Self
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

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

    result = handler.search_youtube(
        "Example Research Subject",
        api_key="test-api-key",
        published_after=datetime(2026, 8, 20, tzinfo=UTC),
        max_results=10,
        opener=opener,
    )
    assert result[0]["video_id"] == "abc123_-XYZ"
    assert "type=video" in captured_url
    assert "order=date" in captured_url
    assert parse_qs(urlsplit(captured_url).query)["q"] == ["Example Research Subject"]


def test_youtube_error_does_not_expose_url_or_api_key() -> None:
    def opener(*_: object, **__: object) -> FakeResponse:
        raise HTTPError(
            "https://example.invalid/?key=sensitive-value",
            403,
            "Forbidden",
            {},
            io.BytesIO(),
        )

    try:
        handler.search_youtube(
            "Private Subject",
            api_key="sensitive-value",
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


def test_classify_shorts_uses_batched_duration_and_player_metadata() -> None:
    video_ids = [f"video{i:06d}" for i in range(51)]
    requests: list[list[str]] = []
    sample = {
        video_ids[0]: {"contentDetails": {"duration": "PT3M"}, "player": {"embedWidth": "576", "embedHeight": "1024"}},
        video_ids[1]: {"contentDetails": {"duration": "PT45S"}, "player": {"embedWidth": "720", "embedHeight": "720"}},
        video_ids[2]: {"contentDetails": {"duration": "PT2M"}, "player": {"embedWidth": "1024", "embedHeight": "576"}},
        video_ids[3]: {"contentDetails": {"duration": "PT2M59S"}},
        video_ids[4]: {"contentDetails": {"duration": "PT0S"}},
        video_ids[5]: {"contentDetails": {"duration": "PT3M1S"}},
        video_ids[50]: {"contentDetails": {"duration": "P1DT1H"}},
    }

    def opener(request: Any, timeout: int) -> FakeResponse:
        url = urlsplit(request.full_url)
        query = parse_qs(url.query)
        assert timeout == 10
        assert url.path == "/youtube/v3/videos"
        assert query["part"] == ["contentDetails,player"]
        assert query["maxWidth"] == query["maxHeight"] == ["1024"]
        ids = query["id"][0].split(",")
        requests.append(ids)
        return FakeResponse({"items": [{"id": key, **sample[key]} for key in ids if key in sample]})

    result = handler.classify_shorts(video_ids, api_key="test-api-key", opener=opener)

    assert requests == [video_ids[:50], video_ids[50:]]
    assert result == {
        video_ids[0]: True,
        video_ids[1]: True,
        video_ids[2]: False,
        video_ids[3]: True,
        video_ids[5]: False,
        video_ids[50]: False,
    }


def test_run_searches_all_topics_and_invokes_once(monkeypatch: Any) -> None:
    monkeypatch.setenv("PRIVATE_CONFIG_PARAMETER", "/example/private-config")
    monkeypatch.setenv("AGENT_RUNTIME_ARN", "arn:aws:bedrock-agentcore:region:111111111111:runtime/example")
    candidates = [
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
        for i in range(12)
    ]
    searched: list[str] = []
    discovered: dict[str, dict[str, Any]] = {}
    excluded: list[str] = []
    invocations: list[list[dict[str, Any]]] = []
    backlog_short = {**candidates[0], "video_id": "oldshort123"}

    def fake_search(topic: str, **_: object) -> list[dict[str, str]]:
        searched.append(topic)
        return candidates[:7] if topic == "Example One" else candidates[6:]

    def fake_invoke(*_: object, candidates: list[dict[str, Any]], **__: object) -> dict[str, Any]:
        invocations.append(candidates)
        return {"status": "sent", "candidate_count": len(candidates), "relevant_count": len(candidates)}

    class Ssm:
        def get_parameter(self, **_: object) -> dict[str, Any]:
            return {
                "Parameter": {
                    "Value": json.dumps(
                        {
                            "youtube_api_key": "test-api-key",
                            "search_topic": "Example One",
                            "additional_search_topics": ["Example Two", "example one"],
                        }
                    )
                }
            }

    monkeypatch.setattr(handler, "list_actionable", lambda *_, **__: [*discovered.values(), backlog_short])
    monkeypatch.setattr(handler, "search_youtube", fake_search)
    monkeypatch.setattr(
        handler,
        "discover_candidate",
        lambda _, item, **__: discovered.setdefault(item["video_id"], item),
    )
    monkeypatch.setattr(
        handler,
        "classify_shorts",
        lambda ids, **_: {
            item_id: item_id in {candidates[0]["video_id"], backlog_short["video_id"]}
            for item_id in ids
            if item_id != candidates[1]["video_id"]
        },
    )
    monkeypatch.setattr(handler, "exclude_short", lambda _, video_id: excluded.append(video_id))
    monkeypatch.setattr(handler, "invoke_agentcore", fake_invoke)

    services = handler.Services(ssm=Ssm(), table=object(), agentcore=object())
    handler.run({"scheduled_at": "2026-08-21T00:00:00Z"}, services)
    assert sorted(searched) == ["Example One", "Example Two"]
    assert len(discovered) == 12
    assert set(excluded) == {candidates[0]["video_id"], backlog_short["video_id"]}
    assert len(invocations) == 1
    assert {item["video_id"] for item in invocations[0]} == {item["video_id"] for item in candidates[2:]}


def test_claimed_videos_are_not_requeued_after_a_partial_state_update() -> None:
    class Table:
        def scan(self, **_: object) -> dict[str, Any]:
            return {
                "Items": [
                    {"video_id": "DIGEST#DAY#2026-08-21", "status": "SENT", "candidate_ids": ["abc123_-XYZ"]},
                    {"video_id": "abc123_-XYZ", "status": "READY", "title": "Sent", "published_at": "2026-08-20"},
                    {"video_id": "abc456_-XYZ", "status": "READY", "title": "Queued", "published_at": "2026-08-20"},
                ]
            }

    assert [item["video_id"] for item in handler.list_actionable(Table(), limit=10)] == ["abc456_-XYZ"]


def test_run_with_only_shorts_skips_agentcore(monkeypatch: Any) -> None:
    class Table:
        updates: list[dict[str, Any]]

        def __init__(self) -> None:
            self.updates = []

        def update_item(self, **kwargs: Any) -> None:
            self.updates.append(kwargs)

    monkeypatch.setenv("PRIVATE_CONFIG_PARAMETER", "/example/private-config")
    monkeypatch.setattr(handler, "load_config", lambda *_: handler.ScoutConfig("test-api-key", ("Example",)))
    monkeypatch.setattr(handler, "search_youtube", lambda *_, **__: [])
    monkeypatch.setattr(handler, "list_actionable", lambda *_, **__: [{"video_id": "abc123_-XYZ"}])
    monkeypatch.setattr(handler, "classify_shorts", lambda *_, **__: {"abc123_-XYZ": True})

    table = Table()
    services = handler.Services(ssm=object(), table=table, agentcore=object())
    assert handler.run({}, services) == {"status": "no_candidates", "candidate_count": 0}
    assert len(table.updates) == 1
    assert table.updates[0]["Key"] == {"video_id": "abc123_-XYZ"}
    assert table.updates[0]["ExpressionAttributeValues"] == {":excluded": "EXCLUDED_SHORT"}
