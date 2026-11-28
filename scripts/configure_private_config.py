"""Create/update private SSM configuration without putting values in shell history."""

from __future__ import annotations

import argparse
import getpass
import json
from pathlib import Path
from typing import Any

import boto3

DEFAULT_PARAMETER = "/agent-runtime-lab/prod/private-config"


def prompt_nonempty(label: str, *, secret: bool = False, default: str | None = None) -> str:
    prompt = f"{label}{f' [{default}]' if default else ''}: "
    value = getpass.getpass(prompt) if secret else input(prompt)
    value = value.strip() or (default or "")
    if not value:
        raise SystemExit(f"{label} cannot be empty")
    return value


def add_topics(config: dict[str, object], names: list[str]) -> int:
    primary = config.get("search_topic")
    additional = config.get("additional_search_topics", [])
    if not isinstance(primary, str) or not isinstance(additional, list) or not isinstance(names, list):
        raise SystemExit("Existing private topic configuration is invalid.")

    topics: dict[str, str] = {}
    for name in [primary, *additional, *names]:
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 300:
            raise SystemExit("Each private search topic must contain 1 to 300 characters.")
        topics.setdefault(name.strip().casefold(), name.strip())
    if len(topics) > 16:
        raise SystemExit("Configure at most 16 search topics in total.")
    config["additional_search_topics"] = list(topics.values())[1:]
    return len(topics)


def store_config(ssm: Any, parameter_name: str, config: dict[str, object]) -> None:
    value = json.dumps(config, ensure_ascii=False)
    if len(value.encode()) > 4096:
        raise SystemExit("Private configuration exceeds the 4 KB Standard SecureString limit.")
    ssm.put_parameter(
        Name=parameter_name,
        Type="SecureString",
        Tier="Standard",
        Value=value,
        Overwrite=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", default="ap-southeast-2")
    parser.add_argument("--parameter-name", default=DEFAULT_PARAMETER)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--request-ses-verification", action="store_true")
    mode.add_argument("--add-topics-from", type=Path, metavar="FILE", help="append one private topic per line")
    args = parser.parse_args()

    ssm = boto3.client("ssm", region_name=args.region)
    if args.add_topics_from is not None:
        names = [line.strip() for line in args.add_topics_from.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not names:
            parser.error("the topics file contains no names")
        response = ssm.get_parameter(Name=args.parameter_name, WithDecryption=True)
        config = json.loads(response["Parameter"]["Value"])
        count = add_topics(config, names)
        store_config(ssm, args.parameter_name, config)
        print(f"Saved {count} private search topics in Parameter Store.")
        return

    topic = prompt_nonempty("Private search topic", secret=True)
    recipient = prompt_nonempty("Recipient email", secret=True)
    sender = prompt_nonempty("SES sender email", secret=True, default=recipient)
    api_key = prompt_nonempty("YouTube Data API v3 key", secret=True)

    config: dict[str, object] = {
        "search_topic": topic,
        "recipient_email": recipient,
        "sender_email": sender,
        "youtube_api_key": api_key,
    }
    try:
        existing = ssm.get_parameter(Name=args.parameter_name, WithDecryption=True)
    except ssm.exceptions.ParameterNotFound:
        pass
    else:
        additional = json.loads(existing["Parameter"]["Value"]).get("additional_search_topics", [])
        add_topics(config, additional)
    store_config(ssm, args.parameter_name, config)

    if args.request_ses_verification:
        ses = boto3.client("sesv2", region_name=args.region)
        for identity in sorted({sender, recipient}):
            try:
                ses.create_email_identity(EmailIdentity=identity)
            except ses.exceptions.AlreadyExistsException:
                pass

    print(f"Private configuration stored in {args.parameter_name}; no values were written to disk.")
    if args.request_ses_verification:
        print("Check the configured mailboxes and complete any SES verification requests.")


if __name__ == "__main__":
    main()
