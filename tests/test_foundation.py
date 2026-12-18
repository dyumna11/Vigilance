"""Tests for Vigilance foundation: SAM template, deterministic synthetic data, and seeding."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict

import pytest
import yaml

from backend.db import ConditionalCheckFailedError, InMemoryDynamoStore, TABLE_NAMES
from backend.generate_data import DEFAULT_DATA_DIR, DEFAULT_SEED, generate_dataset
from backend.models import EmergencyType, ResourceKind, RoadStatus, Severity
from backend.seed import run_seed, seed_store

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = ROOT_DIR / "infra" / "template.yaml"


def _load_cfn_template(path: Path) -> Dict[str, Any]:
    """Load SAM YAML allowing CloudFormation intrinsic tags like !Sub and !Ref."""

    class CfnLoader(yaml.SafeLoader):
        pass

    for tag in ("!Sub", "!Ref", "!GetAtt", "!Join"):
        CfnLoader.add_constructor(
            tag,
            lambda loader, node, t=tag: {t: loader.construct_scalar(node)},
        )

    return yaml.load(path.read_text(encoding="utf-8"), Loader=CfnLoader)


def test_sam_template_defines_only_seven_on_demand_dynamodb_tables() -> None:
    assert TEMPLATE_PATH.exists(), "infra/template.yaml must exist"
    template = _load_cfn_template(TEMPLATE_PATH)

    assert template.get("AWSTemplateFormatVersion") == "2010-09-09"
    assert template.get("Transform") == "AWS::Serverless-2016-10-31"
    assert template.get("Parameters", {}).get("TablePrefix", {}).get("Default") == "vigilance"

    resources = template.get("Resources", {})
    dynamo_tables = {
        k: v for k, v in resources.items() if v.get("Type") == "AWS::DynamoDB::Table"
    }
    expected_logical_names = {f"{name}Table" for name in TABLE_NAMES}
    assert set(dynamo_tables.keys()) == expected_logical_names

    # Ensure no VPC, NAT Gateway, OpenSearch, or SageMaker resources exist
    forbidden_prefixes = (
        "AWS::EC2::VPC",
        "AWS::EC2::NatGateway",
        "AWS::OpenSearch",
        "AWS::Elasticsearch",
        "AWS::SageMaker",
    )
    for logical_name, res in resources.items():
        rtype = str(res.get("Type", ""))
        assert not rtype.startswith(forbidden_prefixes), f"Forbidden resource type in {logical_name}: {rtype}"

    fn_globals = template.get("Globals", {}).get("Function", {})
    assert fn_globals.get("Runtime") == "python3.12"
    assert fn_globals.get("MemorySize") == 256
    assert int(fn_globals.get("Timeout", 999)) <= 30
    assert fn_globals.get("Tags", {}).get("project") == "vigilance"
    env_vars = fn_globals.get("Environment", {}).get("Variables", {})
    assert env_vars.get("VIGILANCE_USE_AWS") == "true"
    assert env_vars.get("BEDROCK_MODEL_ID") == "amazon.nova-lite-v1:0"

    api = resources.get("VigilanceApi", {})
    assert api.get("Type") == "AWS::Serverless::Api"
    method_settings = api.get("Properties", {}).get("MethodSettings", [])
    assert method_settings and method_settings[0].get("ThrottlingRateLimit") == 5
    assert method_settings[0].get("ThrottlingBurstLimit") == 10

    expected_functions = {
        "SurgeFunction": ("backend.handlers.surge_handler", "/surge", "post"),
        "IncidentsFunction": ("backend.handlers.incidents_handler", "/incidents", "get"),
        "ResourcesFunction": ("backend.handlers.resources_handler", "/resources", "get"),
        "AuditFunction": ("backend.handlers.audit_handler", "/audit", "get"),
        "ApproveFunction": ("backend.handlers.approval_handler", "/approve", "post"),
        "GuardFunction": ("backend.handlers.guard_handler", "/guard", "post"),
    }
    fn_resources = {k: v for k, v in resources.items() if v.get("Type") == "AWS::Serverless::Function"}
    assert set(fn_resources.keys()) == set(expected_functions.keys())
    for fname, (handler, path, method) in expected_functions.items():
        props = fn_resources[fname]["Properties"]
        assert props["Handler"] == handler
        assert len(props.get("Policies", [])) >= 1
        events = list(props.get("Events", {}).values())
        assert len(events) == 1
        assert events[0]["Type"] == "Api"
        assert events[0]["Properties"]["Path"] == path
        assert events[0]["Properties"]["Method"] == method

    outputs = template.get("Outputs", {})
    for table_name in TABLE_NAMES:
        logical_name = f"{table_name}Table"
        res = resources[logical_name]
        assert res["Type"] == "AWS::DynamoDB::Table", f"{logical_name} must be a DynamoDB table"
        props = res["Properties"]
        assert props["TableName"] == {"!Sub": f"${{TablePrefix}}-{table_name}"}
        assert props["BillingMode"] == "PAY_PER_REQUEST"
        assert props["AttributeDefinitions"] == [{"AttributeName": "id", "AttributeType": "S"}]
        assert props["KeySchema"] == [{"AttributeName": "id", "KeyType": "HASH"}]
        tags = {t["Key"]: t["Value"] for t in props.get("Tags", [])}
        assert tags.get("project") == "vigilance"
        assert outputs.get(f"{table_name}TableName", {}).get("Value") == {"!Ref": logical_name}

    # Verify local store tables and seeded records match the id (S) hash key schema
    store, _ = run_seed(use_aws=False, state_file=None)
    assert set(store.tables.keys()) == set(TABLE_NAMES)
    for table_name in TABLE_NAMES:
        for item in store.scan(table_name):
            assert isinstance(item.get("id"), str) and len(item["id"]) > 0


def test_generator_is_deterministic() -> None:
    d1 = generate_dataset(seed=DEFAULT_SEED).model_dump(by_alias=True)
    d2 = generate_dataset(seed=DEFAULT_SEED).model_dump(by_alias=True)
    assert d1 == d2


def test_district_graph_villages_roads_and_shelters() -> None:
    dataset = generate_dataset(seed=DEFAULT_SEED)
    villages = dataset.district_graph.villages
    roads = dataset.district_graph.roads
    shelters = dataset.shelters

    assert len(villages) == 12
    assert len(shelters) == 3
    assert len(roads) >= 12

    vmap = {v.id: v for v in villages}
    assert len(vmap) == len(villages)

    # Every road connects valid villages and specifies an alt_mode
    blocked_count = 0
    open_count = 0
    for road in roads:
        assert road.from_village_id in vmap
        assert road.to_village_id in vmap
        assert road.from_village == vmap[road.from_village_id].name
        assert road.to_village == vmap[road.to_village_id].name
        assert road.alt_mode != ""
        if road.status == RoadStatus.BLOCKED:
            blocked_count += 1
        elif road.status == RoadStatus.OPEN:
            open_count += 1

    assert blocked_count >= 3
    assert open_count >= 5
    assert any(r.status == RoadStatus.BLOCKED and r.alt_mode == "none" for r in roads)
    assert any(r.status == RoadStatus.BLOCKED and r.alt_mode != "none" for r in roads)

    # Every shelter maps to a real village and has strictly positive minimum reserves
    for shelter in shelters:
        assert shelter.village_id in vmap
        assert shelter.village == vmap[shelter.village_id].name
        assert shelter.beds_total >= shelter.beds_free >= 0
        reserve = shelter.minimum_reserve
        assert reserve.beds > 0
        assert reserve.fuel_liters > 0
        assert reserve.food_rations > 0
        assert reserve.medical_kits > 0


def test_resources_and_single_helicopter_constraints() -> None:
    dataset = generate_dataset(seed=DEFAULT_SEED)
    vmap = {v.id: v for v in dataset.district_graph.villages}

    helicopters = [r for r in dataset.resources if r.kind == ResourceKind.HELICOPTER]
    assert len(helicopters) == 1
    heli = helicopters[0]
    assert heli.weather_window_min is not None and 0 < heli.weather_window_min <= 45
    assert heli.requires_supervisor_approval is True

    present_kinds = {r.kind for r in dataset.resources}
    assert present_kinds == set(ResourceKind)
    for res in dataset.resources:
        assert res.village_id in vmap
        assert res.location == vmap[res.village_id].name


def test_protocols_are_marked_demo_content() -> None:
    dataset = generate_dataset(seed=DEFAULT_SEED)
    assert len(dataset.protocols) == 6
    for proto in dataset.protocols:
        assert "demo" in proto.disclaimer.lower()
        assert "not medical" in proto.disclaimer.lower()
        assert "demo only" in proto.text.lower()


def test_messages_cover_all_types_languages_and_real_villages() -> None:
    dataset = generate_dataset(seed=DEFAULT_SEED)
    messages = dataset.messages
    assert len(messages) == 50

    v_by_id = {v.id: v for v in dataset.district_graph.villages}
    v_by_name = {v.name: v for v in dataset.district_graph.villages}
    msg_ids = {m.id for m in messages}

    languages = set()
    emergency_types = set()
    vague_count = 0
    duplicate_count = 0

    for msg in messages:
        assert msg.village_id in v_by_id
        assert msg.village in v_by_name
        assert v_by_id[msg.village_id].name == msg.village
        assert msg.village in msg.text, f"{msg.id} text should reference village {msg.village}"
        languages.add(msg.language)
        emergency_types.add(msg.expected_emergency_type)
        if msg.is_vague:
            vague_count += 1
        if msg.duplicate_of is not None:
            duplicate_count += 1
            assert msg.duplicate_of in msg_ids

    assert languages == {"en", "hi", "hinglish"}
    assert emergency_types == set(EmergencyType)
    assert vague_count >= 3
    assert duplicate_count >= 2


def test_helicopter_conflict_pair_exists_and_forces_choice() -> None:
    dataset = generate_dataset(seed=DEFAULT_SEED)
    heli = next(r for r in dataset.resources if r.kind == ResourceKind.HELICOPTER)
    conflict_msgs = [m for m in dataset.messages if m.requires_helicopter_conflict]

    assert len(conflict_msgs) == 2
    assert {m.conflict_group for m in conflict_msgs} == {"HELI_CONFLICT_01"}
    for msg in conflict_msgs:
        assert msg.expected_severity == Severity.CRITICAL
        assert msg.estimated_flight_time_min is not None
        assert msg.estimated_flight_time_min <= heli.weather_window_min

    # Combined flight times exceed the single closing weather window, forcing conflict
    total_flight = sum(m.estimated_flight_time_min or 0 for m in conflict_msgs)
    assert total_flight > heli.weather_window_min

    # Both conflict villages must be unreachable by open road from Kailashpur (V01)
    roads = dataset.district_graph.roads
    open_adj: Dict[str, set[str]] = {}
    for r in roads:
        if r.status == RoadStatus.OPEN:
            open_adj.setdefault(r.from_village_id, set()).add(r.to_village_id)
            open_adj.setdefault(r.to_village_id, set()).add(r.from_village_id)

    reachable = {"V01"}
    queue = ["V01"]
    while queue:
        cur = queue.pop()
        for nxt in open_adj.get(cur, set()):
            if nxt not in reachable:
                reachable.add(nxt)
                queue.append(nxt)

    for msg in conflict_msgs:
        assert msg.village_id not in reachable, f"{msg.village} must be cut off by blocked roads"


def test_data_files_on_disk_match_generator() -> None:
    dataset = generate_dataset(seed=DEFAULT_SEED)
    assert (DEFAULT_DATA_DIR / "district_graph.json").exists()
    assert (DEFAULT_DATA_DIR / "messages.json").exists()

    disk_messages = json.loads((DEFAULT_DATA_DIR / "messages.json").read_text(encoding="utf-8"))
    assert disk_messages == [m.model_dump() for m in dataset.messages]

    disk_shelters = json.loads((DEFAULT_DATA_DIR / "shelters.json").read_text(encoding="utf-8"))
    assert disk_shelters == [s.model_dump() for s in dataset.shelters]


def test_seed_loads_into_in_memory_dynamodb_and_supports_conditional_writes() -> None:
    store, counts = run_seed(use_aws=False, state_file=None)
    assert isinstance(store, InMemoryDynamoStore)
    assert counts["Roads"] == 16
    assert counts["Resources"] == 16
    assert counts["Shelters"] == 3
    assert counts["Protocols"] == 6
    assert counts["AuditLog"] == 1
    assert counts["Incidents"] == 0
    assert counts["Assignments"] == 0

    # Conditional write prevents double reservation of the single helicopter
    store.update_item(
        "Resources",
        "RES-HEL-01",
        updates={"status": "assigned", "current_assignment": "INC-001"},
        condition_expression="#s = :expected",
        expression_attribute_names={"#s": "status"},
        expression_attribute_values={":expected": "available"},
    )
    with pytest.raises(ConditionalCheckFailedError):
        store.update_item(
            "Resources",
            "RES-HEL-01",
            updates={"status": "assigned", "current_assignment": "INC-002"},
            condition_expression="#s = :expected",
            expression_attribute_names={"#s": "status"},
            expression_attribute_values={":expected": "available"},
        )


def test_seed_aws_flag_routes_to_aws_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    written_calls = []

    class FakeAwsStore:
        def __init__(self, table_prefix: str = "vigilance", region_name: str = "us-east-1") -> None:
            self.table_prefix = table_prefix
            self.region_name = region_name

        def put_item(self, table_name: str, item: Dict[str, Any]) -> Dict[str, Any]:
            written_calls.append((self.region_name, self.table_prefix, table_name, item["id"]))
            return item

    monkeypatch.setattr("backend.seed.AwsDynamoStore", FakeAwsStore)
    _, counts = run_seed(use_aws=True, table_prefix="vigilance-test", region="us-east-1", state_file=None)

    assert counts["Resources"] == 16
    assert len(written_calls) == 16 + 16 + 3 + 6 + 1
    assert all(call[0] == "us-east-1" and call[1] == "vigilance-test" for call in written_calls)
