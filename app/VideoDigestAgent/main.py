"""Amazon Bedrock AgentCore Runtime entrypoint."""

from __future__ import annotations

from typing import Any

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from video_digest import run_job

app = BedrockAgentCoreApp()


@app.entrypoint
def invoke(payload: dict[str, Any], context: Any) -> dict[str, Any]:
    """Process a private scheduled job without logging its payload."""

    result = run_job(payload)
    app.logger.info(
        "job_completed status=%s candidate_count=%s relevant_count=%s session_id=%s",
        result["status"],
        result["candidate_count"],
        result["relevant_count"],
        getattr(context, "session_id", "unknown"),
    )
    return result


if __name__ == "__main__":
    app.run()
