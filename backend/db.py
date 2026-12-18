"""Local in-memory and AWS DynamoDB store abstractions for Vigilance.

Provides a lightweight DynamoDB-compatible table interface with conditional
writes for local development and testing, plus a boto3-backed AWS DynamoDB
adapter used only when explicitly requested (e.g. `--aws`).
"""

from __future__ import annotations

import copy
import json
import re
import threading
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TABLE_NAMES: Tuple[str, ...] = (
    "Incidents",
    "Resources",
    "Assignments",
    "Roads",
    "Shelters",
    "Protocols",
    "AuditLog",
)


class ConditionalCheckFailedError(Exception):
    """Raised when a DynamoDB conditional write predicate evaluates to false."""


def _to_dynamo_compat(value: Any) -> Any:
    """Convert floats recursively to Decimal for boto3 DynamoDB compatibility."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_dynamo_compat(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_dynamo_compat(v) for v in value]
    return value


def _evaluate_condition(
    existing: Optional[Dict[str, Any]],
    condition_expression: Optional[str],
    expr_names: Optional[Dict[str, str]] = None,
    expr_values: Optional[Dict[str, Any]] = None,
) -> bool:
    """Evaluate simple DynamoDB ConditionExpressions used by Vigilance."""
    if not condition_expression:
        return True

    names = expr_names or {}
    values = expr_values or {}
    clauses = [c.strip() for c in condition_expression.split(" AND ") if c.strip()]

    for clause in clauses:
        if clause.startswith("attribute_not_exists(") and clause.endswith(")"):
            attr = clause[len("attribute_not_exists(") : -1].strip()
            attr = names.get(attr, attr)
            if existing is not None and attr in existing:
                return False
            continue

        if clause.startswith("attribute_exists(") and clause.endswith(")"):
            attr = clause[len("attribute_exists(") : -1].strip()
            attr = names.get(attr, attr)
            if existing is None or attr not in existing:
                return False
            continue

        match = re.fullmatch(r"([#A-Za-z0-9_]+)\s*=\s*(:[A-Za-z0-9_]+)", clause)
        if match:
            raw_attr, val_key = match.groups()
            attr = names.get(raw_attr, raw_attr)
            expected = values[val_key]
            if existing is None or existing.get(attr) != expected:
                return False
            continue

        raise ValueError(f"Unsupported ConditionExpression clause in local store: {clause}")

    return True


def _from_dynamo_compat(value: Any) -> Any:
    """Convert DynamoDB Decimal objects back to int/float for Python logic."""
    if isinstance(value, Decimal):
        return int(value) if value % 1 == 0 else float(value)
    if isinstance(value, dict):
        return {k: _from_dynamo_compat(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamo_compat(v) for v in value]
    return value


class InMemoryDynamoStore:
    """Thread-safe in-memory DynamoDB emulator with optional JSON persistence."""

    def __init__(self, state_file: Optional[Path] = None) -> None:
        self.state_file = state_file
        self._lock = threading.RLock()
        self.tables: Dict[str, Dict[str, Dict[str, Any]]] = {t: {} for t in TABLE_NAMES}
        if state_file is not None and state_file.exists():
            raw = json.loads(state_file.read_text(encoding="utf-8"))
            for t in TABLE_NAMES:
                self.tables[t] = raw.get(t, {})

    def ensure_tables(self) -> List[str]:
        with self._lock:
            for t in TABLE_NAMES:
                self.tables.setdefault(t, {})
            return list(TABLE_NAMES)

    def clear_table(self, table_name: str) -> None:
        with self._lock:
            self._require_table(table_name)
            self.tables[table_name] = {}

    def put_item(
        self,
        table_name: str,
        item: Dict[str, Any],
        condition_expression: Optional[str] = None,
        expression_attribute_names: Optional[Dict[str, str]] = None,
        expression_attribute_values: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            self._require_table(table_name)
            item_id = item["id"]
            existing = self.tables[table_name].get(item_id)
            if not _evaluate_condition(
                existing,
                condition_expression,
                expression_attribute_names,
                expression_attribute_values,
            ):
                raise ConditionalCheckFailedError(
                    f"Condition failed on {table_name}[{item_id}]: {condition_expression}"
                )
            stored = copy.deepcopy(item)
            self.tables[table_name][item_id] = stored
            return copy.deepcopy(stored)

    def update_item(
        self,
        table_name: str,
        item_id: str,
        updates: Dict[str, Any],
        condition_expression: Optional[str] = None,
        expression_attribute_names: Optional[Dict[str, str]] = None,
        expression_attribute_values: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            self._require_table(table_name)
            existing = self.tables[table_name].get(item_id)
            if not _evaluate_condition(
                existing,
                condition_expression,
                expression_attribute_names,
                expression_attribute_values,
            ):
                raise ConditionalCheckFailedError(
                    f"Condition failed updating {table_name}[{item_id}]: {condition_expression}"
                )
            merged = copy.deepcopy(existing) if existing is not None else {"id": item_id}
            merged.update(copy.deepcopy(updates))
            self.tables[table_name][item_id] = merged
            return copy.deepcopy(merged)

    def get_item(self, table_name: str, item_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._require_table(table_name)
            item = self.tables[table_name].get(item_id)
            return copy.deepcopy(item) if item is not None else None

    def scan(self, table_name: str) -> List[Dict[str, Any]]:
        with self._lock:
            self._require_table(table_name)
            return [copy.deepcopy(v) for v in self.tables[table_name].values()]

    def save(self) -> Optional[Path]:
        with self._lock:
            if self.state_file is None:
                return None
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(
                json.dumps(self.tables, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            return self.state_file

    def _require_table(self, table_name: str) -> None:
        if table_name not in self.tables:
            raise KeyError(f"Unknown table: {table_name}")


class AwsDynamoStore:
    """Thin boto3 DynamoDB adapter for AWS deployment in us-east-1."""

    def __init__(self, table_prefix: str = "vigilance", region_name: str = "us-east-1") -> None:
        import boto3  # Local import keeps unit tests decoupled if boto3 is absent

        self.table_prefix = table_prefix
        self.region_name = region_name
        self._resource = boto3.resource("dynamodb", region_name=region_name)

    def _table(self, logical_name: str) -> Any:
        if logical_name not in TABLE_NAMES:
            raise KeyError(f"Unknown table: {logical_name}")
        return self._resource.Table(f"{self.table_prefix}-{logical_name}")

    def put_item(
        self,
        table_name: str,
        item: Dict[str, Any],
        condition_expression: Optional[str] = None,
        expression_attribute_names: Optional[Dict[str, str]] = None,
        expression_attribute_values: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from botocore.exceptions import ClientError

        kwargs: Dict[str, Any] = {"Item": _to_dynamo_compat(item)}
        if condition_expression:
            kwargs["ConditionExpression"] = condition_expression
        if expression_attribute_names:
            kwargs["ExpressionAttributeNames"] = expression_attribute_names
        if expression_attribute_values:
            kwargs["ExpressionAttributeValues"] = _to_dynamo_compat(expression_attribute_values)
        try:
            self._table(table_name).put_item(**kwargs)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ConditionalCheckFailedError(str(exc)) from exc
            raise
        return item

    def update_item(
        self,
        table_name: str,
        item_id: str,
        updates: Dict[str, Any],
        condition_expression: Optional[str] = None,
        expression_attribute_names: Optional[Dict[str, str]] = None,
        expression_attribute_values: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from botocore.exceptions import ClientError

        names: Dict[str, str] = dict(expression_attribute_names or {})
        values: Dict[str, Any] = dict(_to_dynamo_compat(expression_attribute_values or {}))
        set_parts: List[str] = []
        for idx, (k, v) in enumerate(updates.items()):
            nk = f"#upd_k{idx}"
            vk = f":upd_v{idx}"
            names[nk] = k
            values[vk] = _to_dynamo_compat(v)
            set_parts.append(f"{nk} = {vk}")

        kwargs: Dict[str, Any] = {
            "Key": {"id": item_id},
            "UpdateExpression": "SET " + ", ".join(set_parts),
            "ReturnValues": "ALL_NEW",
        }
        if names:
            kwargs["ExpressionAttributeNames"] = names
        if values:
            kwargs["ExpressionAttributeValues"] = values
        if condition_expression:
            kwargs["ConditionExpression"] = condition_expression

        try:
            resp = self._table(table_name).update_item(**kwargs)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                raise ConditionalCheckFailedError(str(exc)) from exc
            raise
        return _from_dynamo_compat(resp.get("Attributes", {"id": item_id, **updates}))

    def get_item(self, table_name: str, item_id: str) -> Optional[Dict[str, Any]]:
        resp = self._table(table_name).get_item(Key={"id": item_id})
        item = resp.get("Item")
        return _from_dynamo_compat(item) if item is not None else None

    def scan(self, table_name: str) -> List[Dict[str, Any]]:
        resp = self._table(table_name).scan()
        return [_from_dynamo_compat(item) for item in resp.get("Items", [])]
