"""Pick the scoring backend from the environment.

FED_CHIRP_LLM_BACKEND=hermes (default) keeps the original local Hermes CLI.
FED_CHIRP_LLM_BACKEND=queue uses the file queue for Claude Duet routines
(see queue_client.py); it also needs FED_CHIRP_QUEUE_DIR.
"""

from __future__ import annotations

import os

from .hermes_client import HermesClient
from .queue_client import QueueClient

BACKENDS = ("hermes", "queue")


def client_from_env():
    name = os.environ.get("FED_CHIRP_LLM_BACKEND", "hermes").strip().lower()
    if name == "hermes":
        return HermesClient.from_env()
    if name == "queue":
        return QueueClient.from_env()
    raise ValueError(f"FED_CHIRP_LLM_BACKEND must be one of {BACKENDS}, got {name!r}")
