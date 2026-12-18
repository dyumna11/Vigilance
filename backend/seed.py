"""Seed script for Vigilance DynamoDB tables.

Loads synthetic data into a local/in-memory DynamoDB store by default, and into
AWS DynamoDB (`us-east-1`) only when `--aws` is explicitly passed.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.db import AwsDynamoStore, InMemoryDynamoStore, TABLE_NAMES
from backend.generate_data import (
    BASE_STORM_TIMESTAMP,
    DEFAULT_DATA_DIR,
    DEFAULT_SEED,
    generate_dataset,
)
from backend.models import ProtocolNote, Resource, Road, Shelter

DEFAULT_LOCAL_STATE_FILE = DEFAULT_DATA_DIR / "local_dynamodb_state.json"


def load_seed_payload_from_dir(data_dir: Path) -> Dict[str, List[Dict[str, Any]]]:
    """Load and validate seed JSON files from `data_dir`."""
    roads = [Road.model_validate(x).model_dump(mode="json", by_alias=True) for x in _read_json(data_dir / "roads.json")]
    resources = [Resource.model_validate(x).model_dump(mode="json") for x in _read_json(data_dir / "resources.json")]
    shelters = [Shelter.model_validate(x).model_dump(mode="json") for x in _read_json(data_dir / "shelters.json")]
    protocols = [ProtocolNote.model_validate(x).model_dump(mode="json") for x in _read_json(data_dir / "protocols.json")]
    return {
        "Roads": roads,
        "Resources": resources,
        "Shelters": shelters,
        "Protocols": protocols,
    }


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def seed_store(
    store: InMemoryDynamoStore | AwsDynamoStore,
    data_dir: Path = DEFAULT_DATA_DIR,
    reset_local: bool = True,
) -> Dict[str, int]:
    """Load Roads, Resources, Shelters, Protocols, and an initial AuditLog entry."""
    if data_dir.exists() and (data_dir / "roads.json").exists():
        tables_payload = load_seed_payload_from_dir(data_dir)
    else:
        tables_payload = generate_dataset(seed=DEFAULT_SEED).to_dynamo_tables()

    if isinstance(store, InMemoryDynamoStore):
        store.ensure_tables()
        if reset_local:
            for t in TABLE_NAMES:
                store.clear_table(t)

    counts: Dict[str, int] = {t: 0 for t in TABLE_NAMES}
    for table_name, items in tables_payload.items():
        for item in items:
            store.put_item(table_name, item)
            counts[table_name] += 1

    # Record a deterministic seed audit event so AuditLog is verified writable
    seed_audit_entry = {
        "id": "AUDIT-SEED-0001",
        "time": BASE_STORM_TIMESTAMP.isoformat(),
        "agent": "system_seeder",
        "action": "SEED_INITIAL_STATE",
        "cedar_result": "N/A",
        "reason": "Loaded deterministic synthetic district state (simulation only).",
        "is_simulation": True,
    }
    store.put_item("AuditLog", seed_audit_entry)
    counts["AuditLog"] += 1

    if isinstance(store, InMemoryDynamoStore):
        store.save()

    return counts


def run_seed(
    use_aws: bool = False,
    table_prefix: str = "vigilance",
    region: str = "us-east-1",
    data_dir: Path = DEFAULT_DATA_DIR,
    state_file: Optional[Path] = DEFAULT_LOCAL_STATE_FILE,
) -> Tuple[InMemoryDynamoStore | AwsDynamoStore, Dict[str, int]]:
    """Run seeding against local/in-memory DynamoDB (default) or AWS (`--aws`)."""
    if use_aws:
        store: InMemoryDynamoStore | AwsDynamoStore = AwsDynamoStore(
            table_prefix=table_prefix,
            region_name=region,
        )
    else:
        store = InMemoryDynamoStore(state_file=state_file)

    counts = seed_store(store, data_dir=data_dir)
    return store, counts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed Vigilance DynamoDB tables (local/in-memory by default)."
    )
    parser.add_argument(
        "--aws",
        action="store_true",
        help="Write seed items to AWS DynamoDB instead of local in-memory store.",
    )
    parser.add_argument(
        "--table-prefix",
        default="vigilance",
        help="DynamoDB table prefix when using --aws (default: vigilance).",
    )
    parser.add_argument(
        "--region",
        default="us-east-1",
        help="AWS region when using --aws (default: us-east-1).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="Path to synthetic seed JSON directory.",
    )
    parser.add_argument(
        "--memory-only",
        action="store_true",
        help="Do not persist local in-memory state to disk.",
    )
    args = parser.parse_args()

    state_file = None if (args.aws or args.memory_only) else DEFAULT_LOCAL_STATE_FILE
    _, counts = run_seed(
        use_aws=args.aws,
        table_prefix=args.table_prefix,
        region=args.region,
        data_dir=args.data_dir,
        state_file=state_file,
    )

    target = f"AWS DynamoDB ({args.region}, prefix={args.table_prefix})" if args.aws else (
        "in-memory DynamoDB" if state_file is None else f"local DynamoDB snapshot ({state_file})"
    )
    print(f"Seeded Vigilance data into {target}:")
    for table_name in TABLE_NAMES:
        print(f"  {table_name}: {counts[table_name]} items")


if __name__ == "__main__":
    main()
