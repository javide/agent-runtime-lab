"""Create/update private SSM configuration without putting values in shell history."""

from __future__ import annotations

import argparse
import getpass
import json

import boto3

DEFAULT_PARAMETER = "/agent-runtime-lab/prod/private-config"


def prompt_nonempty(label: str, *, secret: bool = False, default: str | None = None) -> str:
    prompt = f"{label}{f' [{default}]' if default else ''}: "
    value = getpass.getpass(prompt) if secret else input(prompt)
    value = value.strip() or (default or "")
    if not value:
        raise SystemExit(f"{label} cannot be empty")
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--region", default="ap-southeast-2")
    parser.add_argument("--parameter-name", default=DEFAULT_PARAMETER)
    parser.add_argument("--request-ses-verification", action="store_true")
    args = parser.parse_args()

    topic = prompt_nonempty("Private search topic", secret=True)
    recipient = prompt_nonempty("Recipient email", secret=True)
    sender = prompt_nonempty("SES sender email", secret=True, default=recipient)
    api_key = prompt_nonempty("YouTube Data API v3 key", secret=True)

    value = json.dumps(
        {
            "search_topic": topic,
            "recipient_email": recipient,
            "sender_email": sender,
            "youtube_api_key": api_key,
        }
    )
    ssm = boto3.client("ssm", region_name=args.region)
    ssm.put_parameter(
        Name=args.parameter_name,
        Type="SecureString",
        Tier="Standard",
        Value=value,
        Overwrite=True,
    )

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
