"""Generate or refresh data/replay_cache.json for deterministic 50-message replay mode.

Captures every model call made during the full 50-message surge (Intake parsing +
Triage/Dispatch planning) by recording mock responses keyed by SHA-256 input hash
so `MODEL_MODE=replay` runs the complete demo with zero Bedrock calls.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Dict

from backend.agent import run_surge
from backend.db import InMemoryDynamoStore
from backend.model_provider import (
    DEFAULT_REPLAY_CACHE_PATH,
    ModelMode,
    ReplayCache,
    VigilanceModelProvider,
    compute_input_hash,
)
from backend.seed import seed_store


class _RecordingMockProvider(VigilanceModelProvider):
    """Runs deterministic mock completions while saving every response into ReplayCache."""

    def __init__(self, cache: ReplayCache) -> None:
        super().__init__(mode=ModelMode.MOCK, cache_path=cache.cache_path)
        self.cache = cache

    def complete(self, operation: str, payload: Dict[str, Any], system_prompt: str = "") -> str:
        response_text = super().complete(operation, payload, system_prompt)
        input_hash = compute_input_hash(operation, payload)
        self.cache.set(input_hash, operation, response_text, "vigilance-replay-seed")
        return response_text


def build_replay_cache(cache_path: Path = DEFAULT_REPLAY_CACHE_PATH) -> ReplayCache:
    """Run the seeded 50-message surge in recording mock mode and persist `cache_path`."""
    if cache_path.exists():
        cache_path.unlink()
    cache = ReplayCache(cache_path=cache_path)
    provider = _RecordingMockProvider(cache=cache)
    store = InMemoryDynamoStore()
    seed_store(store)
    run_surge(store, provider)
    cache.save()
    return cache


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Vigilance replay_cache.json for 50-message demo.")
    parser.add_argument(
        "--cache-path",
        type=Path,
        default=DEFAULT_REPLAY_CACHE_PATH,
        help="Path to write replay cache JSON.",
    )
    args = parser.parse_args()
    cache = build_replay_cache(cache_path=args.cache_path)
    print(f"Wrote {len(cache)} replay cache entries to {cache.cache_path}")


if __name__ == "__main__":
    main()
