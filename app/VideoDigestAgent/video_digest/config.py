"""Private runtime configuration access."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any

import boto3

from .models import PrivateConfig


@lru_cache(maxsize=1)
def load_private_config() -> PrivateConfig:
    """Load and validate the private SSM value without logging its contents."""

    parameter_name = os.environ["PRIVATE_CONFIG_PARAMETER"]
    client: Any = boto3.client("ssm")
    response = client.get_parameter(Name=parameter_name, WithDecryption=True)
    raw_value = response["Parameter"]["Value"]
    return PrivateConfig.model_validate(json.loads(raw_value))
