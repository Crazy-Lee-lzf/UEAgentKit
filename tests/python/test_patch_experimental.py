from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ue_agent_kit.editor_bridge import LiveEditorError  # noqa: E402
from ue_agent_kit.experimental_patch import (  # noqa: E402
    APPLY_CAPABILITY,
    APPLY_CONFIRMATION_PREFIX,
    APPLY_METHOD,
    APPLY_SCHEMA_VERSION,
    APPLY_TOOL_NAME,
    MAX_REQUEST_BYTES,
    PREVIEW_CAPABILITY,
    PREVIEW_METHOD,
    PREVIEW_SCHEMA_VERSION,
    PREVIEW_TOOL_NAME,
    SAVE_CAPABILITY,
    SAVE_METHOD,
    SAVE_TOOL_NAME,
    PatchError,
    build_apply_parameters,
    build_save_parameters,
    confirmation_for_plan,
    describe_rollback,
    save_confirmation_for_plan,
    validate_apply_result,
    validate_preview_parameters,
    validate_preview_result,
)
from ue_agent_kit.mcp_patch_experimental import (  # noqa: E402
    register_patch_experimental_tools,
)

PLAN_ID = "sha256:" + "a" * 64
ASSET = "/Game/UEAgentKitTests/BP_AtomicPatch_Target.BP_AtomicPatch_Target"
GRAPH = "11111111-2222-4333-8444-555555555555"
NODE_A = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
PIN_A = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
NODE_B = "cccccccc-dddd-4eee-8fff-000000000000"
PIN_B = "dddddddd-eeee-4fff-8000-111111111111"
STATE_FINGERPRINT = "sha256:" + "b" * 64
AFTER_STATE_FINGERPRINT = "sha256:" + "c" * 64
GRAPH_FINGERPRINT = "sha1:" + "d" * 40
PACKAGE_REVISION = "sha256:" + "e" * 64
VARIABLE_GUID = "eeeeeeee-ffff-4aaa-8bbb-cccccccccccc"
NODE_C = "ffffffff-0000-4111-8222-333333333333"
PIN_C = "99999999-8888-4777-8666-555555555555"


def _operation(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "p1",
        "kind": "setPinDefault",
        "nodeGuid": NODE_A,
        "pinName": "Condition",
        "pinGuid": PIN_A,
        "type": "bool",
        "value": "true",
    }
    item.update(overrides)
    return item


def _second_operation() -> dict[str, Any]:
    return {
        "opId": "p2",
        "kind": "setPinDefault",
        "nodeGuid": NODE_B,
        "pinName": "Condition",
        "pinGuid": PIN_B,
        "type": "bool",
        "value": "false",
    }


def _variable(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "v1",
        "kind": "createVariable",
        "name": "AgentCount",
        "type": "int",
        "defaultValue": "7",
    }
    item.update(overrides)
    return item


def _variable_preview_entry(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "v1",
        "kind": "createVariable",
        "name": "AgentCount",
        "type": "int",
        "defaultValue": "7",
        "existedBefore": False,
        "status": "validated",
    }
    item.update(overrides)
    return item


def _variable_apply_entry(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "v1",
        "kind": "createVariable",
        "name": "AgentCount",
        "type": "int",
        "defaultValue": "7",
        "existedBefore": False,
        "guid": VARIABLE_GUID,
        "status": "applied",
        "rolledBack": False,
    }
    item.update(overrides)
    return item


def _node(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "n1",
        "kind": "createNode",
        "nodeType": "branch",
        "x": 120,
        "y": -40,
    }
    item.update(overrides)
    return item


def _node_contract_fields(**overrides: Any) -> dict[str, Any]:
    item = {
        "nodeType": "branch",
        "nodeClass": "/Script/BlueprintGraph.K2Node_IfThenElse",
        "x": 120,
        "y": -40,
        "inputPins": ["execute", "Condition"],
        "outputPins": ["then", "else"],
        "inputPinTypes": {"execute": "exec", "Condition": "bool"},
        "outputPinTypes": {"then": "exec", "else": "exec"},
    }
    item.update(overrides)
    return item


def _node_preview_entry(**overrides: Any) -> dict[str, Any]:
    item = {"opId": "n1", "kind": "createNode", "status": "validated"}
    item.update(_node_contract_fields())
    item.update(overrides)
    return item


def _node_apply_entry(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "n1",
        "kind": "createNode",
        "nodeGuid": "ffffffff-0000-4111-8222-333333333333",
        "status": "applied",
        "rolledBack": False,
    }
    item.update(_node_contract_fields())
    item.update(overrides)
    return item


def _connect(
    *,
    from_ref: str = NODE_B,
    from_pin: str = "ReturnValue",
    to_ref: str = NODE_A,
    to_pin: str = "Condition",
    opId: str = "c1",
) -> dict[str, Any]:
    return {
        "opId": opId,
        "kind": "connect",
        "from": from_ref,
        "fromPin": from_pin,
        "to": to_ref,
        "toPin": to_pin,
    }


def _connect_preview_entry(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "c1",
        "kind": "connect",
        "status": "validated",
        "fromTempId": "tmp:br",
        "fromPin": "then",
        "fromType": "exec",
        "toNodeGuid": NODE_A,
        "toPinGuid": PIN_A,
        "toPin": "execute",
        "toType": "exec",
    }
    item.update(overrides)
    return item


def _connect_apply_entry(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "c1",
        "kind": "connect",
        "status": "applied",
        "rolledBack": False,
        "fromNodeGuid": NODE_B,
        "fromPin": "then",
        "fromPinGuid": PIN_B,
        "fromType": "exec",
        "toNodeGuid": NODE_A,
        "toPin": "execute",
        "toPinGuid": PIN_A,
        "toType": "exec",
    }
    item.update(overrides)
    return item


def _rewire(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "r1",
        "kind": "rewirePin",
        "targetNodeGuid": NODE_A,
        "targetPinName": "Condition",
        "targetPinGuid": PIN_A,
        "oldSourceNodeGuid": NODE_B,
        "oldSourcePinName": "ReturnValue",
        "oldSourcePinGuid": PIN_B,
        "newSourceNodeGuid": NODE_C,
        "newSourcePinName": "ReturnValue",
        "newSourcePinGuid": PIN_C,
    }
    item.update(overrides)
    return item


def _rewire_entry(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "r1",
        "kind": "rewirePin",
        "status": "validated",
        "targetNodeGuid": NODE_A,
        "targetPinName": "Condition",
        "targetPinGuid": PIN_A,
        "oldSourceNodeGuid": NODE_B,
        "oldSourcePinName": "ReturnValue",
        "oldSourcePinGuid": PIN_B,
        "newSourceNodeGuid": NODE_C,
        "newSourcePinName": "ReturnValue",
        "newSourcePinGuid": PIN_C,
        "pinKind": "bool",
    }
    item.update(overrides)
    return item


def _removed_edge(**overrides: Any) -> dict[str, Any]:
    item = {
        "fromNodeGuid": NODE_B,
        "fromPinName": "ReturnValue",
        "fromPinGuid": PIN_B,
        "toNodeGuid": NODE_A,
        "toPinName": "Condition",
        "toPinGuid": PIN_A,
    }
    item.update(overrides)
    return item


def _remove(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "x1",
        "kind": "removeNode",
        "nodeGuid": NODE_A,
        "expectedNodeClass": "/Script/BlueprintGraph.K2Node_IfThenElse",
        "removedEdges": [_removed_edge()],
    }
    item.update(overrides)
    return item


def _remove_entry(**overrides: Any) -> dict[str, Any]:
    item = {
        "opId": "x1",
        "kind": "removeNode",
        "status": "validated",
        "nodeGuid": NODE_A,
        "nodeClass": "/Script/BlueprintGraph.K2Node_IfThenElse",
        "nodePinCount": 5,
        "removedEdges": [_removed_edge() | {"fromKind": "bool", "toKind": "bool"}],
    }
    item.update(overrides)
    return item


def _accessor(
    node_type: str = "variable_get",
    *,
    name: str = "Counter",
    guid: str = VARIABLE_GUID,
    variable_type: str = "int",
    **overrides: Any,
) -> dict[str, Any]:
    item = {
        "opId": "n1",
        "kind": "createNode",
        "nodeType": node_type,
        "x": 200,
        "y": 120,
        "variableName": name,
        "variableGuid": guid,
        "variableType": variable_type,
    }
    item.update(overrides)
    return item


def _accessor_contract_fields(
    node_type: str = "variable_get",
    *,
    name: str = "Counter",
    variable_type: str = "int",
) -> dict[str, Any]:
    if node_type == "variable_get":
        return {
            "nodeType": node_type,
            "nodeClass": "/Script/BlueprintGraph.K2Node_VariableGet",
            "x": 200,
            "y": 120,
            "inputPins": [],
            "outputPins": [name],
            "inputPinTypes": {},
            "outputPinTypes": {name: variable_type},
            "variableName": name,
            "variableGuid": VARIABLE_GUID,
            "variableType": variable_type,
            "variableAccess": "read",
        }
    return {
        "nodeType": node_type,
        "nodeClass": "/Script/BlueprintGraph.K2Node_VariableSet",
        "x": 200,
        "y": 120,
        "inputPins": ["execute", name],
        "outputPins": ["then", "Output_Get"],
        "inputPinTypes": {"execute": "exec", name: variable_type},
        "outputPinTypes": {"then": "exec", "Output_Get": variable_type},
        "variableName": name,
        "variableGuid": VARIABLE_GUID,
        "variableType": variable_type,
        "variableAccess": "write",
    }


def _preview(**overrides: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "schemaVersion": PREVIEW_SCHEMA_VERSION,
        "experimental": True,
        "readOnly": True,
        "wroteBlueprint": False,
        "savedPackage": False,
        "compiled": False,
        "planId": PLAN_ID,
        "assetPath": ASSET,
        "graphGuid": GRAPH,
        "packageRevision": PACKAGE_REVISION,
        "graphFingerprint": GRAPH_FINGERPRINT,
        "stateFingerprint": STATE_FINGERPRINT,
        "variablesFingerprint": STATE_FINGERPRINT,
        "nodesFingerprint": STATE_FINGERPRINT,
        "edgesFingerprint": STATE_FINGERPRINT,
        "variableCount": 2,
        "operationCount": 1,
        "nodeCount": 4,
        "linkCount": 3,
        "requiredConfirmation": APPLY_CONFIRMATION_PREFIX + PLAN_ID,
        "migratedKinds": [
            "setPinDefault",
            "createVariable",
            "createNode",
            "connect",
            "disconnect",
            "rewirePin",
            "removeNode",
            "removeVariable",
            "createCustomEvent",
            "createEvent",
        ],
        "operations": [
            {
                "opId": "p1",
                "kind": "setPinDefault",
                "nodeGuid": NODE_A,
                "pinName": "Condition",
                "pinGuid": PIN_A,
                "type": "bool",
                "beforeValue": "false",
                "afterValue": "true",
                "status": "validated",
            }
        ],
    }
    result.update(overrides)
    return result


def _apply(**overrides: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "schemaVersion": APPLY_SCHEMA_VERSION,
        "experimental": True,
        "applied": True,
        "writeOccurred": True,
        "singleTransaction": True,
        "transactionCount": 1,
        "undoVerified": True,
        "redoVerified": True,
        "saved": False,
        "compiled": False,
        "autoSave": False,
        "planId": PLAN_ID,
        "assetPath": ASSET,
        "graphGuid": GRAPH,
        "confirmation": APPLY_CONFIRMATION_PREFIX + PLAN_ID,
        "requiredSaveConfirmation": save_confirmation_for_plan(PLAN_ID),
        "graphFingerprintAfter": GRAPH_FINGERPRINT,
        "stateFingerprintAfter": AFTER_STATE_FINGERPRINT,
        "variablesFingerprintBefore": STATE_FINGERPRINT,
        "variablesFingerprintAfter": AFTER_STATE_FINGERPRINT,
        "nodesFingerprintBefore": STATE_FINGERPRINT,
        "nodesFingerprintAfter": AFTER_STATE_FINGERPRINT,
        "edgesFingerprintBefore": STATE_FINGERPRINT,
        "edgesFingerprintAfter": AFTER_STATE_FINGERPRINT,
        "variableCountBefore": 2,
        "variableCountAfter": 2,
        "nodeCountBefore": 4,
        "nodeCountAfter": 4,
        "createdNodeCount": 0,
        "removedNodeCount": 0,
        "removedNodeEdgeCount": 0,
        "createdEdgeCount": 0,
        "removedEdgeCount": 0,
        "linkCountBefore": 3,
        "linkCountAfter": 3,
        "operationCount": 1,
        "appliedOperationCount": 1,
        "results": [
            {
                "opId": "p1",
                "kind": "setPinDefault",
                "nodeGuid": NODE_A,
                "pinName": "Condition",
                "pinGuid": PIN_A,
                "type": "bool",
                "beforeValue": "false",
                "afterValue": "true",
                "status": "applied",
                "rolledBack": False,
            }
        ],
    }
    result.update(overrides)
    return result


def _save(**overrides: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "action": "save-experimental-blueprint-patch",
        "saved": True,
        "assetPath": ASSET,
        "graphGuid": GRAPH,
        "planId": PLAN_ID,
        "assetSha256": "sha256:" + "f" * 64,
        "packageDirty": False,
        "independentReloadVerified": False,
    }
    result.update(overrides)
    return result


class _FakeServer:
    def __init__(self) -> None:
        self.tools: dict[str, Any] = {}

    def tool(self, *, annotations: Any = None):
        def decorate(function: Any) -> Any:
            self.tools[function.__name__] = function
            return function

        return decorate


class _FakeLiveEditor:
    def __init__(self, capabilities: list[str] | None = None) -> None:
        self.capabilities = (
            capabilities
            if capabilities is not None
            else [
                PREVIEW_CAPABILITY,
                APPLY_CAPABILITY,
                SAVE_CAPABILITY,
            ]
        )
        self.calls: list[tuple[str, dict[str, Any], float | None]] = []
        self.results: dict[str, Any] = {
            PREVIEW_METHOD: _preview(),
            APPLY_METHOD: _apply(),
            SAVE_METHOD: _save(),
        }
        self.errors: dict[str, BaseException] = {}

    def status(self) -> dict[str, Any]:
        return {"state": "available", "capabilities": self.capabilities}

    def call_method(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        self.calls.append((method, copy.deepcopy(dict(params or {})), timeout_seconds))
        if method in self.errors:
            raise self.errors[method]
        return copy.deepcopy(self.results[method])


def _annotations(**kwargs: Any) -> dict[str, Any]:
    return kwargs


def _broken_error_response(tool: str, exc: BaseException, *, read_only: bool) -> dict[str, Any]:
    return {
        "tool": tool,
        "ok": False,
        "readOnly": read_only,
        "error": {"code": getattr(exc, "code", "error"), "message": str(exc)},
    }


class PatchContractTests(unittest.TestCase):
    def test_single_operation_normalizes_like_the_pin_default_writer(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_operation()],
        )
        self.assertEqual(
            request["operations"],
            [
                {
                    "opId": "p1",
                    "kind": "setPinDefault",
                    "nodeGuid": NODE_A,
                    "pinName": "Condition",
                    "pinGuid": PIN_A,
                    "type": "bool",
                    "value": "true",
                }
            ],
        )
        # validate_pin_default_parameters is the single source of truth, so an
        # encoding the single writer refuses is refused here with the same code.
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation(value="TRUE")],
            )
        self.assertEqual(raised.exception.code, "graph-pin-default-value-invalid")

    def test_operation_order_is_preserved(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_second_operation(), _operation()],
        )
        self.assertEqual([item["opId"] for item in request["operations"]], ["p2", "p1"])
        self.assertEqual(request["operations"][0]["value"], "false")
        self.assertEqual(request["operations"][1]["value"], "true")

    def test_unknown_kinds_are_refused(self) -> None:
        # Every designed kind is migrated now (`removeNode` closed the list in slice
        # 13), so the only kind-level refusal left is "not an atomic patch kind".
        for kind in ("moveNode", "setDefault", "pinDefault"):
            with self.subTest(kind=kind):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_operation(kind=kind)],
                    )
                self.assertEqual(raised.exception.code, "graph-patch-kind-not-allowed")

    def test_mixed_known_and_unknown_patch_is_refused(self) -> None:
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation(), _operation(opId="p2", kind="moveNode")],
            )
        self.assertEqual(raised.exception.code, "graph-patch-kind-not-allowed")

    def test_duplicate_ids_and_targets_are_refused(self) -> None:
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation(), _second_operation() | {"opId": "p1"}],
            )
        self.assertEqual(raised.exception.code, "graph-patch-duplicate-op-id")

        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation(), _operation(opId="p2", value="false")],
            )
        self.assertEqual(raised.exception.code, "graph-patch-duplicate-target")

    def test_bounds_and_identity_are_enforced(self) -> None:
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation(opId=f"p{index}") for index in range(65)],
            )
        self.assertEqual(raised.exception.code, "graph-patch-invalid-operations")

        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(asset_path=ASSET, graph_guid=GRAPH, operations=[])
        self.assertEqual(raised.exception.code, "graph-patch-invalid-operations")

        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation(opId="bad id")],
            )
        self.assertEqual(raised.exception.code, "graph-patch-invalid-parameters")

        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid="not-a-guid",
                operations=[_operation()],
            )
        self.assertEqual(raised.exception.code, "graph-patch-invalid-identifier")

    def test_unknown_operation_fields_are_refused(self) -> None:
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation(confirmation="ignored")],
            )
        self.assertEqual(raised.exception.code, "graph-patch-unknown-parameter")

    def test_pin_default_encoding_rules_are_inherited(self) -> None:
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation(value="True")],
            )
        self.assertEqual(raised.exception.code, "graph-pin-default-value-invalid")

        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation(type="object")],
            )
        self.assertEqual(raised.exception.code, "graph-pin-default-type-not-allowed")

    def test_create_variable_operation_is_normalized_like_the_variable_writer(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_variable()],
        )
        self.assertEqual(
            request["operations"],
            [
                {
                    "opId": "v1",
                    "kind": "createVariable",
                    "name": "AgentCount",
                    "type": "int",
                    "defaultValue": "7",
                }
            ],
        )
        # The variable writer stays the single source of truth for the default
        # encoding, so anything it refuses is refused here with its own code.
        for variable_type, value in (
            ("bool", "TRUE"),
            ("int", "+1"),
            ("double", "1e3"),
            ("double", "-0.0"),
            ("string", "line\nbreak"),
        ):
            with self.subTest(variable_type=variable_type, value=value):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_variable(type=variable_type, defaultValue=value)],
                    )
                self.assertEqual(raised.exception.code, "blueprint-variable-value-invalid")
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_variable(type="bogusType")],
            )
        self.assertEqual(raised.exception.code, "blueprint-variable-type-not-allowed")
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_variable(name="1Bad")],
            )
        self.assertEqual(raised.exception.code, "blueprint-variable-name-invalid")

    def test_create_variable_names_are_unique_and_bounded(self) -> None:
        # FName semantics: two names that only differ in case would collide at
        # write time, so the ambiguity is refused before anything is sent.
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_variable(), _variable(opId="v2", name="agentcount")],
            )
        self.assertEqual(raised.exception.code, "graph-patch-duplicate-target")

        # One patch may not create more variables than the single writer may.
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_variable(opId=f"v{index}", name=f"Var{index}") for index in range(17)],
            )
        self.assertEqual(raised.exception.code, "graph-patch-create-variable-limit")

        # Sixteen is still legal.
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_variable(opId=f"v{index}", name=f"Var{index}") for index in range(16)],
        )
        self.assertEqual(len(request["operations"]), 16)

    def test_create_variable_rejects_foreign_fields(self) -> None:
        for extra in (
            {"nodeGuid": NODE_A},
            {"pinGuid": PIN_A},
            {"guid": VARIABLE_GUID},
            {"value": "7"},
        ):
            with self.subTest(extra=extra):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_variable(**extra)],
                    )
                self.assertEqual(raised.exception.code, "graph-patch-unknown-parameter")

    def test_mixed_pin_default_and_variable_patch_is_accepted(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_operation(), _variable(opId="v1")],
        )
        self.assertEqual(
            [item["kind"] for item in request["operations"]],
            ["setPinDefault", "createVariable"],
        )
        self.assertEqual(request["operations"][1]["defaultValue"], "7")

    def test_create_node_operation_is_normalized_like_the_graph_edit_writer(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_node()],
        )
        # Only nodeType/x/y travel: no tempId and no literal, because this kind
        # creates a node and touches no edge.
        self.assertEqual(
            request["operations"],
            [{"opId": "n1", "kind": "createNode", "nodeType": "branch", "x": 120, "y": -40}],
        )

        for node_type in sorted(
            (
                "branch",
                "sequence",
                "not_bool",
                "bool_or",
                "int_add",
                "int_equal",
                "double_add",
                "string_concat",
            )
        ):
            with self.subTest(node_type=node_type):
                accepted = validate_preview_parameters(
                    asset_path=ASSET,
                    graph_guid=GRAPH,
                    operations=[_node(nodeType=node_type)],
                )
                self.assertEqual(accepted["operations"][0]["nodeType"], node_type)

        # The graph-edit whitelist is the single source of truth: a nodeType only
        # the single writer knows (an allowlisted call_function) is not migrated.
        # `variable_get`/`variable_set` left this group in slice 15: they are
        # migrated, but only with the three identity fields.
        for node_type in ("call_function", "call_owned_pure_function"):
            with self.subTest(node_type=node_type):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_node(nodeType=node_type)],
                    )
                self.assertEqual(raised.exception.code, "graph-edit-node-type-not-allowed")

        # An accessor without its identity is refused by the writer's own rules.
        for node_type, code in (
            ("variable_get", "graph-edit-variable-name-invalid"),
            ("variable_set", "graph-edit-variable-name-invalid"),
        ):
            with self.subTest(node_type=node_type):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_node(nodeType=node_type)],
                    )
                self.assertEqual(raised.exception.code, code)

    def test_create_node_coordinates_and_limits_are_enforced(self) -> None:
        for coordinate in (-100_001, 100_001, 1.5, "10", True):
            with self.subTest(coordinate=coordinate):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_node(x=coordinate)],
                    )
                self.assertEqual(raised.exception.code, "graph-edit-invalid-parameters")

        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_node(x=-100_000, y=100_000)],
        )
        self.assertEqual(request["operations"][0]["x"], -100_000)

        # Phase B1 raised the per-patch node bound to 32 (and total ops to 64).
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_node(opId=f"n{index}") for index in range(32)],
        )
        self.assertEqual(len(request["operations"]), 32)
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_node(opId=f"n{index}") for index in range(33)],
            )
        self.assertEqual(raised.exception.code, "graph-patch-create-node-limit")

    def test_create_node_rejects_foreign_fields(self) -> None:
        for extra in (
            {"nodeGuid": NODE_A},
            {"inputLiterals": []},
            {"defaultValue": "1"},
            {"from": NODE_A},
        ):
            with self.subTest(extra=extra):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_node(**extra)],
                    )
                self.assertEqual(raised.exception.code, "graph-patch-unknown-parameter")

        # A variable field on a primitive nodeType is not an unknown field: it is
        # the single writer's own "this nodeType has no variable binding" refusal.
        for extra in (
            {"variableName": "Counter"},
            {"variableGuid": VARIABLE_GUID},
            {"variableType": "int"},
        ):
            with self.subTest(extra=extra):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_node(**extra)],
                    )
                self.assertEqual(
                    raised.exception.code,
                    "graph-edit-variable-field-not-allowed",
                )

    def test_variable_accessor_create_node_is_normalized(self) -> None:
        # Slice 15: the two accessor nodeTypes travel through createNode with the
        # three identity fields, and nothing else changes about the shape.
        for node_type in ("variable_get", "variable_set"):
            with self.subTest(node_type=node_type):
                request = validate_preview_parameters(
                    asset_path=ASSET,
                    graph_guid=GRAPH,
                    operations=[_accessor(node_type, tempId="tmp:acc")],
                )
                self.assertEqual(
                    request["operations"][0],
                    {
                        "opId": "n1",
                        "kind": "createNode",
                        "nodeType": node_type,
                        "x": 200,
                        "y": 120,
                        "variableName": "Counter",
                        "variableGuid": VARIABLE_GUID,
                        "variableType": "int",
                        "tempId": "tmp:acc",
                    },
                )

        # A later connect may name the accessor by its tempId; the pin is the
        # variable name for a get.
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                _accessor("variable_get", tempId="tmp:acc"),
                _connect(from_ref="tmp:acc", from_pin="Counter", to_ref=NODE_A, to_pin="A"),
            ],
        )
        self.assertEqual(request["operations"][1]["from"], "tmp:acc")
        self.assertEqual(request["operations"][1]["fromPin"], "Counter")

        # Every field the writer validates is refused with the writer's own code.
        for mutation, code in (
            ({"variableName": ""}, "graph-edit-variable-name-invalid"),
            ({"variableName": "Output_Get"}, "graph-edit-variable-name-invalid"),
            ({"variableName": "Not An Identifier"}, "graph-edit-variable-name-invalid"),
            ({"variableGuid": "not-a-guid"}, "graph-edit-variable-guid-invalid"),
            ({"variableGuid": VARIABLE_GUID.upper()}, "graph-edit-variable-guid-invalid"),
            ({"variableType": "bogusType"}, "graph-edit-variable-type-invalid"),
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_accessor(**mutation)],
                    )
                self.assertEqual(raised.exception.code, code)

        # A missing field is the writer's own per-field refusal, never a generic
        # "unknown parameter".
        for field, code in (
            ("variableName", "graph-edit-variable-name-invalid"),
            ("variableGuid", "graph-edit-variable-guid-invalid"),
            ("variableType", "graph-edit-variable-type-invalid"),
        ):
            with self.subTest(missing=field):
                operation = _accessor()
                del operation[field]
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[operation],
                    )
                self.assertEqual(raised.exception.code, code)

        # Accessors count against the same 32-node bound as primitives.
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_accessor(opId=f"n{index}") for index in range(33)],
            )
        self.assertEqual(raised.exception.code, "graph-patch-create-node-limit")

        # The kind list itself did not grow: this is still createNode.
        preview = _preview(
            operations=[
                {
                    "opId": "n1",
                    "kind": "createNode",
                    "status": "validated",
                    **_accessor_contract_fields(),
                }
            ]
        )
        normalized = validate_preview_result(preview)
        self.assertEqual(normalized["operations"][0]["variableName"], "Counter")
        self.assertEqual(normalized["operations"][0]["variableAccess"], "read")
        self.assertEqual(len(preview["migratedKinds"]), 10)
        self.assertNotIn("variableGet", preview["migratedKinds"])
        self.assertNotIn("variableSet", preview["migratedKinds"])

    def test_variable_accessor_result_entries_are_validated(self) -> None:
        for node_type in ("variable_get", "variable_set"):
            with self.subTest(node_type=node_type):
                preview = _preview(
                    operations=[
                        {
                            "opId": "n1",
                            "kind": "createNode",
                            "status": "validated",
                            **_accessor_contract_fields(node_type),
                        }
                    ]
                )
                normalized = validate_preview_result(preview)
                self.assertEqual(normalized["operations"][0]["nodeType"], node_type)

        # The pin contract is the variable-dependent one: a get with the wrong
        # output pin name is refused.
        bad = _accessor_contract_fields("variable_get")
        bad["outputPins"] = ["OtherName"]
        with self.assertRaises(PatchError) as raised:
            validate_preview_result(
                _preview(operations=[{"opId": "n1", "kind": "createNode", "status": "validated", **bad}])
            )
        self.assertEqual(raised.exception.code, "graph-patch-preview-invalid")

        # A set that claims the read access is refused too.
        bad_access = _accessor_contract_fields("variable_set")
        bad_access["variableAccess"] = "read"
        with self.assertRaises(PatchError) as raised:
            validate_preview_result(
                _preview(
                    operations=[
                        {
                            "opId": "n1",
                            "kind": "createNode",
                            "status": "validated",
                            **bad_access,
                        }
                    ]
                )
            )
        self.assertEqual(raised.exception.code, "graph-patch-preview-invalid")

        applied = _apply(
            nodeCountBefore=4,
            nodeCountAfter=5,
            createdNodeCount=1,
            results=[
                {
                    "opId": "n1",
                    "kind": "createNode",
                    "nodeGuid": "ffffffff-0000-4111-8222-333333333333",
                    "status": "applied",
                    "rolledBack": False,
                    **_accessor_contract_fields("variable_set"),
                }
            ],
        )
        normalized_apply = validate_apply_result(applied)
        self.assertEqual(normalized_apply["results"][0]["variableType"], "int")

    def test_create_node_temp_id_is_optional_and_validated(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_node(tempId="tmp:br")],
        )
        self.assertEqual(request["operations"][0]["tempId"], "tmp:br")

        # A createNode without a tempId stays legal.
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_node()],
        )
        self.assertNotIn("tempId", request["operations"][0])

        for temp_id in ("tmp:", "tmp:" + "a" * 65, "tmp:a b", "temp:a", 7):
            with self.subTest(temp_id=temp_id):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_node(tempId=temp_id)],
                    )
                self.assertIn(
                    raised.exception.code,
                    ("graph-edit-temp-id-invalid", "graph-patch-invalid-parameters"),
                )

        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_node(opId="n1", tempId="tmp:a"), _node(opId="n2", tempId="tmp:a")],
            )
        self.assertEqual(raised.exception.code, "graph-patch-duplicate-temp-id")

    def test_connect_operation_is_normalized(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                _node(tempId="tmp:br"),
                _connect(from_ref="tmp:br", from_pin="then", to_ref=NODE_A, to_pin="execute"),
            ],
        )
        self.assertEqual(
            request["operations"][1],
            {
                "opId": "c1",
                "kind": "connect",
                "from": "tmp:br",
                "fromPin": "then",
                "to": NODE_A,
                "toPin": "execute",
            },
        )

        # Existing-to-existing and existing-to-new both stay legal.
        validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                _connect(from_ref=NODE_A, from_pin="then", to_ref=NODE_B, to_pin="execute"),
            ],
        )

    def test_connect_temp_id_rules_are_enforced_before_any_write(self) -> None:
        cases = (
            (
                [_connect(from_ref="tmp:missing", from_pin="then", to_ref=NODE_A, to_pin="execute")],
                "graph-patch-unknown-temp-id",
            ),
            (
                # Forward reference: the createNode comes afterwards.
                [
                    _connect(from_ref="tmp:later", from_pin="then", to_ref=NODE_A, to_pin="execute"),
                    _node(opId="n1", tempId="tmp:later"),
                ],
                "graph-patch-forward-temp-id",
            ),
            (
                [_connect(from_ref="not-a-guid", from_pin="then", to_ref=NODE_A, to_pin="execute")],
                "graph-patch-invalid-identifier",
            ),
            (
                [_connect(from_ref="tmp:", from_pin="then", to_ref=NODE_A, to_pin="execute")],
                "graph-edit-temp-id-invalid",
            ),
        )
        for operations, code in cases:
            with self.subTest(code=code):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=operations,
                    )
                self.assertEqual(raised.exception.code, code)

        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[
                    _connect(from_ref=NODE_A, from_pin="then", to_ref=NODE_B, to_pin="execute"),
                    _connect(
                        opId="c2",
                        from_ref=NODE_A,
                        from_pin="else",
                        to_ref=NODE_B,
                        to_pin="execute",
                    ),
                ],
            )
        self.assertEqual(raised.exception.code, "graph-edit-connection-duplicate")

    def test_four_kind_patch_is_accepted_together(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                _operation(),
                _variable(opId="v1"),
                _node(opId="n1", tempId="tmp:br"),
                _connect(from_ref="tmp:br", from_pin="then", to_ref=NODE_A, to_pin="execute"),
            ],
        )
        self.assertEqual(
            [item["kind"] for item in request["operations"]],
            ["setPinDefault", "createVariable", "createNode", "connect"],
        )

    def test_connect_result_entries_are_validated(self) -> None:
        preview = _preview(
            operations=[
                _node_preview_entry(tempId="tmp:br"),
                _connect_preview_entry(),
            ],
            operationCount=2,
        )
        normalized = validate_preview_result(preview)
        self.assertEqual(normalized["operations"][1]["fromTempId"], "tmp:br")
        self.assertEqual(normalized["operations"][1]["toNodeGuid"], NODE_A)
        self.assertNotIn("fromNodeGuid", normalized["operations"][1])

        for mutation in (
            {"fromTempId": "tmp:never-declared"},
            {"fromNodeGuid": NODE_A, "fromTempId": "tmp:br"},
            {"fromPinGuid": PIN_A},
            {"fromType": "int"},
            {"fromType": "object"},
            {"toPin": ""},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_result(
                        _preview(
                            operations=[
                                _node_preview_entry(tempId="tmp:br"),
                                _connect_preview_entry(**mutation),
                            ],
                            operationCount=2,
                        )
                    )
                self.assertEqual(raised.exception.code, "graph-patch-preview-invalid")

        apply = _apply(
            linkCountBefore=3,
            linkCountAfter=4,
            createdEdgeCount=1,
            results=[_connect_apply_entry()],
        )
        normalized_apply = validate_apply_result(apply)
        self.assertEqual(normalized_apply["results"][0]["fromNodeGuid"], NODE_B)

        for mutation in (
            {"createdEdgeCount": 2},
            {"linkCountAfter": 3},
            {"results": [_connect_apply_entry(fromPinGuid="not-a-guid")]},
            {"edgesFingerprintAfter": "sha256:short"},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_apply_result(apply | mutation)
                self.assertEqual(raised.exception.code, "graph-patch-apply-invalid")

    def test_disconnect_operation_is_normalized(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                {
                    "opId": "d1",
                    "kind": "disconnect",
                    "from": NODE_B,
                    "fromPin": "ReturnValue",
                    "to": NODE_A,
                    "toPin": "Condition",
                }
            ],
        )
        self.assertEqual(
            request["operations"],
            [
                {
                    "opId": "d1",
                    "kind": "disconnect",
                    "from": NODE_B,
                    "fromPin": "ReturnValue",
                    "to": NODE_A,
                    "toPin": "Condition",
                }
            ],
        )
        # The endpoint shape is the connect shape, so a bad GUID and an unknown
        # field are refused with the same codes.
        for operations, code in (
            (
                [
                    {
                        "opId": "d1",
                        "kind": "disconnect",
                        "from": "not-a-guid",
                        "fromPin": "ReturnValue",
                        "to": NODE_A,
                        "toPin": "Condition",
                    }
                ],
                "graph-patch-invalid-identifier",
            ),
            (
                [
                    {
                        "opId": "d1",
                        "kind": "disconnect",
                        "from": NODE_B,
                        "fromPin": "ReturnValue",
                        "to": NODE_A,
                        "toPin": "Condition",
                        "value": "true",
                    }
                ],
                "graph-patch-unknown-parameter",
            ),
        ):
            with self.subTest(code=code):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=operations,
                    )
                self.assertEqual(raised.exception.code, code)

    def test_rewire_operation_is_normalized(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_rewire()],
        )
        self.assertEqual(request["operations"][0], _rewire())

        for mutation, code in (
            ({"newSourcePinGuid": "not-a-guid"}, "graph-rewire-invalid-identifier"),
            ({"targetPinName": ""}, "graph-patch-invalid-parameters"),
            ({"pinKind": "bool"}, "graph-patch-unknown-parameter"),
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_rewire(**mutation)],
                    )
                self.assertEqual(raised.exception.code, code)

    def test_rewire_result_entries_are_validated(self) -> None:
        preview = _preview(operations=[_rewire_entry()])
        normalized = validate_preview_result(preview)
        self.assertEqual(normalized["operations"][0]["pinKind"], "bool")
        self.assertEqual(normalized["operations"][0]["targetPinGuid"], PIN_A)

        for mutation in (
            {"pinKind": "object"},
            {"oldSourcePinGuid": "not-a-guid"},
            {"newSourceNodeGuid": None},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_result(_preview(operations=[_rewire_entry(**mutation)]))
                self.assertEqual(raised.exception.code, "graph-patch-preview-invalid")

        # A rewire keeps the link count, so a changed count is refused.
        apply = _apply(
            linkCountBefore=3,
            linkCountAfter=3,
            results=[
                _rewire_entry(status="applied", rolledBack=False),
            ],
        )
        normalized_apply = validate_apply_result(apply)
        self.assertEqual(normalized_apply["results"][0]["pinKind"], "bool")

        with self.assertRaises(PatchError) as raised:
            validate_apply_result(apply | {"linkCountAfter": 4})
        self.assertEqual(raised.exception.code, "graph-patch-apply-invalid")

        apply = _apply(
            linkCountBefore=3,
            linkCountAfter=2,
            results=[
                {
                    **_connect_apply_entry(),
                    "kind": "disconnect",
                }
            ],
            removedEdgeCount=1,
        )
        normalized_apply = validate_apply_result(apply)
        self.assertEqual(normalized_apply["results"][0]["kind"], "disconnect")

        for mutation in (
            {"removedEdgeCount": 0},
            {"linkCountAfter": 3},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_apply_result(apply | mutation)
                self.assertEqual(raised.exception.code, "graph-patch-apply-invalid")

    def test_remove_node_operation_is_normalized(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_remove()],
        )
        self.assertEqual(request["operations"][0], _remove())
        # An isolated node carries an empty edge list.
        validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_remove(removedEdges=[])],
        )

        # Multiple incident edges (up to 16) are legal under Phase B1.
        multi_edge_req = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                _remove(
                    removedEdges=[
                        _removed_edge(),
                        _removed_edge(toPinName="B", toPinGuid=PIN_C),
                    ]
                )
            ],
        )
        self.assertEqual(len(multi_edge_req["operations"][0]["removedEdges"]), 2)

        for mutation, code in (
            ({"nodeGuid": "not-a-guid"}, "graph-remove-invalid-identifier"),
            ({"removedEdges": None}, "graph-remove-invalid-parameters"),
            (
                {
                    "removedEdges": [
                        _removed_edge(toPinName=f"Pin{idx}") for idx in range(17)
                    ]
                },
                "graph-remove-removed-edges-invalid",
            ),
            (
                {"removedEdges": [_removed_edge(), _removed_edge()]},
                "graph-remove-removed-edges-invalid",
            ),
            (
                {"removedEdges": [_removed_edge(toPinGuid="not-a-guid")]},
                "graph-remove-removed-edges-invalid",
            ),
            ({"removed_edges": []}, "graph-patch-unknown-parameter"),
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_parameters(
                        asset_path=ASSET,
                        graph_guid=GRAPH,
                        operations=[_remove(**mutation)],
                    )
                self.assertEqual(raised.exception.code, code)

    def test_remove_node_bounds_and_duplicates_are_enforced(self) -> None:
        # Phase B1 allows up to 16 distinct removeNode ops per patch, refuses 17,
        # and refuses removing the same node twice.
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_remove(), _remove(opId="x2", nodeGuid=NODE_C)],
        )
        self.assertEqual(len(request["operations"]), 2)

        with self.assertRaises(PatchError) as dup_raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_remove(opId="x1"), _remove(opId="x2")],
            )
        self.assertEqual(dup_raised.exception.code, "graph-patch-duplicate-target")

        with self.assertRaises(PatchError) as limit_raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[
                    _remove(
                        opId=f"x{idx}",
                        nodeGuid=f"{idx:08x}-0000-4000-8000-000000000001",
                        removedEdges=[],
                    )
                    for idx in range(17)
                ],
            )
        self.assertEqual(limit_raised.exception.code, "graph-patch-remove-node-limit")

    def test_connect_replace_existing_and_wide_pin_types(self) -> None:
        req = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                {
                    "opId": "c1",
                    "kind": "connect",
                    "from": NODE_B,
                    "fromPin": "ReturnValue",
                    "to": NODE_A,
                    "toPin": "Condition",
                    "replaceExisting": True,
                }
            ],
        )
        self.assertTrue(req["operations"][0]["replaceExisting"])

        # replaceExisting is rejected on disconnect and must be boolean on connect.
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[
                    {
                        "opId": "d1",
                        "kind": "disconnect",
                        "from": NODE_B,
                        "fromPin": "ReturnValue",
                        "to": NODE_A,
                        "toPin": "Condition",
                        "replaceExisting": True,
                    }
                ],
            )
        self.assertEqual(raised.exception.code, "graph-patch-unknown-parameter")

        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[
                    {
                        "opId": "c1",
                        "kind": "connect",
                        "from": NODE_B,
                        "fromPin": "ReturnValue",
                        "to": NODE_A,
                        "toPin": "Condition",
                        "replaceExisting": "yes",
                    }
                ],
            )
        self.assertEqual(raised.exception.code, "graph-patch-invalid-parameters")

        # Generalized K2 pin types (object upcast + struct + array) and replacedEdges
        # link-count accounting are accepted in preview & apply results.
        preview = _preview(
            operations=[
                _connect_preview_entry(
                    fromTempId=None,
                    fromNodeGuid=NODE_B,
                    fromPinGuid=PIN_B,
                    fromType="object:/Script/Engine.Character",
                    toType="object:/Script/Engine.Actor",
                    replaceExisting=True,
                )
            ]
        )
        # Drop None key for clean preview entry
        preview["operations"][0].pop("fromTempId", None)
        norm_preview = validate_preview_result(preview)
        self.assertTrue(norm_preview["operations"][0]["replaceExisting"])

        replaced_edge = {
            "fromNodeGuid": NODE_C,
            "fromPin": "OldOut",
            "fromPinGuid": PIN_C,
            "toNodeGuid": NODE_A,
            "toPin": "execute",
            "toPinGuid": PIN_A,
        }
        apply = _apply(
            linkCountBefore=3,
            linkCountAfter=3,
            createdEdgeCount=1,
            replacedEdgeCount=1,
            results=[
                _connect_apply_entry(
                    fromType="struct:/Script/CoreUObject.Vector",
                    toType="struct:/Script/CoreUObject.Vector",
                    replacedEdges=[replaced_edge],
                )
            ],
        )
        norm_apply = validate_apply_result(apply)
        self.assertEqual(len(norm_apply["results"][0]["replacedEdges"]), 1)

        with self.assertRaises(PatchError) as raised:
            validate_apply_result(apply | {"linkCountAfter": 4})
        self.assertEqual(raised.exception.code, "graph-patch-apply-invalid")

    def test_remove_node_result_entries_are_validated(self) -> None:
        preview = _preview(operations=[_remove_entry()])
        normalized = validate_preview_result(preview)
        self.assertEqual(normalized["operations"][0]["nodeGuid"], NODE_A)
        self.assertEqual(
            normalized["operations"][0]["removedEdges"][0]["toPinGuid"],
            PIN_A,
        )

        for mutation in (
            {"nodeClass": ""},
            {"removedEdges": None},
            {"removedEdges": [{"fromNodeGuid": NODE_B}]},
            {"removedEdges": [_removed_edge()]},
            {"removedEdges": [_removed_edge() | {"fromKind": "not_a_real_kind", "toKind": "bool"}]},
            {"nodePinCount": -1},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_result(_preview(operations=[_remove_entry(**mutation)]))
                self.assertEqual(raised.exception.code, "graph-patch-preview-invalid")

        applied = _apply(
            nodeCountBefore=4,
            nodeCountAfter=3,
            linkCountBefore=3,
            linkCountAfter=2,
            removedNodeCount=1,
            removedNodeEdgeCount=1,
            results=[
                {
                    **_remove_entry(),
                    "status": "applied",
                    "rolledBack": False,
                }
            ],
        )
        normalized_apply = validate_apply_result(applied)
        self.assertEqual(normalized_apply["results"][0]["kind"], "removeNode")

        for mutation in (
            {"removedNodeCount": 0},
            {"removedNodeEdgeCount": 0},
            {"nodeCountAfter": 4},
            {"linkCountAfter": 3},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_apply_result(applied | mutation)
                self.assertEqual(raised.exception.code, "graph-patch-apply-invalid")

    def test_seven_kind_patch_is_accepted_together(self) -> None:
        request = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                _operation(),
                _variable(opId="v1"),
                _node(opId="n1", tempId="tmp:br"),
                _connect(from_ref="tmp:br", from_pin="then", to_ref=NODE_A, to_pin="execute"),
                {
                    "opId": "d1",
                    "kind": "disconnect",
                    "from": NODE_B,
                    "fromPin": "ReturnValue",
                    "to": NODE_A,
                    "toPin": "Condition",
                },
                _rewire(opId="r1"),
                _remove(opId="x1", removedEdges=[]),
            ],
        )
        self.assertEqual(
            [item["kind"] for item in request["operations"]],
            [
                "setPinDefault",
                "createVariable",
                "createNode",
                "connect",
                "disconnect",
                "rewirePin",
                "removeNode",
            ],
        )

    def test_node_result_entries_are_validated(self) -> None:
        preview = _preview(
            operations=[_node_preview_entry()],
            operationCount=1,
        )
        normalized = validate_preview_result(preview)
        self.assertEqual(normalized["operations"][0]["nodeType"], "branch")
        self.assertEqual(normalized["operations"][0]["x"], 120)
        self.assertNotIn("nodeGuid", normalized["operations"][0])

        # A preview cannot know the created node GUID yet.
        with self.assertRaises(PatchError) as raised:
            validate_preview_result(
                _preview(operations=[_node_preview_entry(nodeGuid="ffffffff-0000-4111-8222-333333333333")])
            )
        self.assertEqual(raised.exception.code, "graph-patch-preview-invalid")

        # The declared contract must equal the writer's table, not a caller's idea.
        for mutation in (
            {"nodeClass": "/Script/BlueprintGraph.K2Node_ExecutionSequence"},
            {"inputPins": ["execute"]},
            {"inputPinTypes": {"execute": "exec", "Condition": "int"}},
            {"x": 100_001},
            {"nodeType": "call_function"},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_preview_result(_preview(operations=[_node_preview_entry(**mutation)]))
                self.assertEqual(raised.exception.code, "graph-patch-preview-invalid")

        apply = _apply(
            nodeCountBefore=4,
            nodeCountAfter=5,
            createdNodeCount=1,
            results=[_node_apply_entry()],
        )
        normalized_apply = validate_apply_result(apply)
        self.assertEqual(
            normalized_apply["results"][0]["nodeGuid"],
            "ffffffff-0000-4111-8222-333333333333",
        )
        self.assertEqual(normalized_apply["results"][0]["nodeType"], "branch")

        for mutation in (
            {"createdNodeCount": 2},
            {"nodeCountAfter": 4},
            {"results": [_node_apply_entry(nodeGuid="not-a-guid")]},
            {"nodesFingerprintBefore": "not-a-sha256"},
            {"nodesFingerprintAfter": "sha256:short"},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_apply_result(apply | mutation)
                self.assertEqual(raised.exception.code, "graph-patch-apply-invalid")

    def test_variable_result_entries_are_validated(self) -> None:
        preview = _preview(
            operationCount=1,
            operations=[_variable_preview_entry()],
        )
        normalized = validate_preview_result(preview)
        self.assertEqual(normalized["operations"][0]["name"], "AgentCount")
        self.assertEqual(normalized["variableCount"], 2)

        # A preview cannot know the created GUID yet.
        with self.assertRaises(PatchError) as raised:
            validate_preview_result(_preview(operations=[_variable_preview_entry(guid=VARIABLE_GUID)]))
        self.assertEqual(raised.exception.code, "graph-patch-preview-invalid")

        apply = _apply(
            variableCountBefore=2,
            variableCountAfter=3,
            results=[_variable_apply_entry()],
        )
        normalized_apply = validate_apply_result(apply)
        self.assertEqual(normalized_apply["results"][0]["guid"], VARIABLE_GUID)

        for mutation in (
            {"variableCountAfter": 4},
            {"results": [_variable_apply_entry(guid="not-a-guid")]},
            {"variablesFingerprintBefore": "not-a-sha256"},
            {"variablesFingerprintAfter": "sha256:short"},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_apply_result(apply | mutation)
                self.assertEqual(raised.exception.code, "graph-patch-apply-invalid")

    def test_preview_tampering_fails_closed(self) -> None:
        validate_preview_result(_preview())

        for mutation, label in (
            ({"planId": "sha256:" + "f" * 63}, "planId"),
            ({"operationCount": 2}, "operationCount"),
            ({"migratedKinds": ["setPinDefault"]}, "migratedKinds"),
            ({"requiredConfirmation": APPLY_CONFIRMATION_PREFIX + "other"}, "confirmation"),
            ({"stateFingerprint": "sha256:short"}, "stateFingerprint"),
            ({"graphFingerprint": "sha1:short"}, "graphFingerprint"),
            ({"operations": []}, "operations"),
        ):
            with self.subTest(label=label):
                tampered = copy.deepcopy(_preview())
                tampered.update(mutation)
                with self.assertRaises(PatchError) as raised:
                    validate_preview_result(tampered)
                self.assertEqual(raised.exception.code, "graph-patch-preview-invalid")

    def test_apply_parameters_are_derived_from_fields_only(self) -> None:
        params = build_apply_parameters(
            plan_id=PLAN_ID,
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_operation()],
        )
        self.assertEqual(params["planId"], PLAN_ID)
        self.assertEqual(params["confirmation"], confirmation_for_plan(PLAN_ID))
        self.assertEqual(params["operations"][0]["value"], "true")

        with self.assertRaises(PatchError) as raised:
            build_apply_parameters(
                plan_id=PLAN_ID,
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation()],
                confirmation="SET EXPERIMENTAL BLUEPRINT PATCH wrong",
            )
        self.assertEqual(raised.exception.code, "graph-patch-confirmation-required")

        with self.assertRaises(PatchError) as raised:
            build_apply_parameters(
                plan_id="sha256:" + "a" * 63,
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[_operation()],
            )
        self.assertEqual(raised.exception.code, "graph-patch-invalid-parameters")

    def test_apply_result_and_save_parameters_bind_the_same_receipt(self) -> None:
        validate_apply_result(_apply())
        params = build_save_parameters(_apply())
        self.assertEqual(params["planId"], PLAN_ID)
        self.assertEqual(params["expectedGraphFingerprint"], GRAPH_FINGERPRINT)
        self.assertEqual(params["expectedStateFingerprint"], AFTER_STATE_FINGERPRINT)
        self.assertEqual(params["expectedNodeCount"], 4)
        self.assertEqual(params["expectedLinkCount"], 3)
        self.assertEqual(params["confirmation"], save_confirmation_for_plan(PLAN_ID))

        with self.assertRaises(PatchError) as raised:
            build_save_parameters(_apply(), "SAVE EXPERIMENTAL BLUEPRINT PATCH wrong")
        self.assertEqual(raised.exception.code, "graph-patch-confirmation-required")

        for mutation in (
            {"applied": False},
            {"saved": True},
            {"singleTransaction": False},
            {"transactionCount": 2},
            {"results": []},
            {"nodeCountAfter": -1},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(PatchError) as raised:
                    validate_apply_result(_apply(**mutation))
                self.assertEqual(raised.exception.code, "graph-patch-apply-invalid")

    def test_rollback_details_are_extracted_verbatim(self) -> None:
        details = {
            "writeOccurred": False,
            "transactionOpened": True,
            "rolledBack": True,
            "results": [
                {"opId": "p1", "kind": "setPinDefault", "status": "applied", "rolledBack": True},
                {
                    "opId": "p2",
                    "kind": "setPinDefault",
                    "status": "failed",
                    "errorCode": "graph-pin-default-pin-connected",
                    "errorMessage": "Pin became linked.",
                    "rolledBack": False,
                },
            ],
        }
        described = describe_rollback(details)
        self.assertFalse(described["writeOccurred"])
        self.assertTrue(described["rolledBack"])
        self.assertEqual([item["status"] for item in described["results"]], ["applied", "failed"])
        self.assertEqual(
            described["results"][1]["errorCode"],
            "graph-pin-default-pin-connected",
        )
        self.assertEqual(describe_rollback(None), {})
        self.assertEqual(describe_rollback({"results": "no"}), {})


class PatchToolTests(unittest.TestCase):
    def _register(self, live_editor: _FakeLiveEditor, *, error_response: Any = None) -> _FakeServer:
        server = _FakeServer()
        kwargs: dict[str, Any] = {
            "server": server,
            "live_editor_service": live_editor,
            "tool_annotations_type": _annotations,
        }
        if error_response is not None:
            kwargs["error_response"] = error_response
        register_patch_experimental_tools(**kwargs)
        return server

    def test_tools_are_registered_with_exact_names(self) -> None:
        server = self._register(_FakeLiveEditor())
        self.assertEqual(
            set(server.tools),
            {PREVIEW_TOOL_NAME, APPLY_TOOL_NAME, SAVE_TOOL_NAME},
        )

    def test_preview_apply_save_happy_path(self) -> None:
        live_editor = _FakeLiveEditor()
        server = self._register(live_editor)

        preview = server.tools[PREVIEW_TOOL_NAME](
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_operation()],
        )
        self.assertTrue(preview["ok"])
        self.assertTrue(preview["readOnly"])
        self.assertEqual(preview["result"]["planId"], PLAN_ID)

        applied = server.tools[APPLY_TOOL_NAME](
            plan_id=preview["result"]["planId"],
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_operation()],
        )
        self.assertTrue(applied["ok"])
        self.assertFalse(applied["saved"])
        self.assertEqual(applied["result"]["transactionCount"], 1)

        saved = server.tools[SAVE_TOOL_NAME](apply_result=applied["result"])
        self.assertTrue(saved["ok"])
        self.assertTrue(saved["result"]["saved"])

        self.assertEqual(
            [call[0] for call in live_editor.calls],
            [PREVIEW_METHOD, APPLY_METHOD, SAVE_METHOD],
        )

    def test_apply_never_sends_an_unvalidatable_request(self) -> None:
        live_editor = _FakeLiveEditor()
        server = self._register(live_editor, error_response=_broken_error_response)

        response = server.tools[APPLY_TOOL_NAME](
            plan_id=PLAN_ID,
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_operation(kind="moveNode")],
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "graph-patch-kind-not-allowed")
        self.assertEqual(live_editor.calls, [])

    def test_failed_apply_reports_per_operation_results(self) -> None:
        live_editor = _FakeLiveEditor()
        live_editor.errors[APPLY_METHOD] = LiveEditorError(
            "graph-patch-apply-fault-injected",
            "Injected test fault on operation p2.",
            details={
                "schemaVersion": APPLY_SCHEMA_VERSION,
                "applied": False,
                "writeOccurred": False,
                "transactionOpened": True,
                "rolledBack": True,
                "operationCount": 2,
                "results": [
                    {
                        "opId": "p1",
                        "kind": "setPinDefault",
                        "status": "applied",
                        "errorCode": "",
                        "errorMessage": "",
                        "rolledBack": True,
                    },
                    {
                        "opId": "p2",
                        "kind": "setPinDefault",
                        "status": "failed",
                        "errorCode": "graph-patch-apply-fault-injected",
                        "errorMessage": "Injected test fault on operation p2.",
                        "rolledBack": False,
                    },
                ],
            },
        )
        server = self._register(live_editor)

        response = server.tools[APPLY_TOOL_NAME](
            plan_id=PLAN_ID,
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_operation(), _second_operation()],
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "graph-patch-apply-fault-injected")
        self.assertFalse(response["writeOccurred"])
        self.assertTrue(response["rolledBack"])
        self.assertEqual(len(response["results"]), 2)
        self.assertEqual(response["results"][0]["status"], "applied")
        self.assertTrue(response["results"][0]["rolledBack"])
        self.assertEqual(response["results"][1]["status"], "failed")
        self.assertEqual(
            response["results"][1]["errorCode"],
            "graph-patch-apply-fault-injected",
        )

    def test_missing_capability_is_refused_before_any_call(self) -> None:
        live_editor = _FakeLiveEditor(capabilities=[PREVIEW_CAPABILITY])
        server = self._register(live_editor, error_response=_broken_error_response)

        response = server.tools[APPLY_TOOL_NAME](
            plan_id=PLAN_ID,
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[_operation()],
        )
        self.assertFalse(response["ok"])
        self.assertEqual(response["error"]["code"], "live-editor-capability-missing")
        self.assertEqual(live_editor.calls, [])

    def test_largest_legal_patch_stays_below_the_bridge_boundary(self) -> None:
        # 16 operations with a 1024-character string default each is the largest
        # patch this contract can produce; it must still fit the 60 KiB boundary,
        # so the size guard is a backstop for future kinds rather than a bound on
        # what a caller can ask for today.
        operations = [
            {
                "opId": f"p{index}",
                "kind": "setPinDefault",
                "nodeGuid": f"aaaaaaaa-bbbb-4ccc-8ddd-{index:012d}",
                "pinName": f"Pin{index}",
                "pinGuid": f"bbbbbbbb-cccc-4ddd-8eee-{index:012d}",
                "type": "string",
                "value": "x" * 1024,
            }
            for index in range(16)
        ]
        params = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=operations,
        )
        encoded = json.dumps(params, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.assertLess(len(encoded), MAX_REQUEST_BYTES)


class PhaseB2PatchContractTests(unittest.TestCase):
    """Phase B2: full K2 variable types/containers/metadata, removeVariable, and events."""

    def test_create_variable_supports_k2_types_containers_and_metadata(self) -> None:
        params = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                {
                    "opId": "v1",
                    "kind": "createVariable",
                    "name": "SpawnOffset",
                    "type": "vector",
                    "instanceEditable": True,
                    "exposeOnSpawn": True,
                    "category": "Combat|Tuning",
                    "tooltip": "Offset applied at spawn",
                },
                {
                    "opId": "v2",
                    "kind": "createVariable",
                    "name": "TargetActors",
                    "type": "object:/Script/Engine.Actor",
                    "containerType": "Array",
                },
                {
                    "opId": "v3",
                    "kind": "createVariable",
                    "name": "StatTable",
                    "type": "name",
                    "containerType": "Map",
                    "valueType": "float",
                },
                {
                    "opId": "v4",
                    "kind": "removeVariable",
                    "name": "ObsoleteFlag",
                },
            ],
        )
        ops = params["operations"]
        self.assertEqual(ops[0]["type"], "struct:/Script/CoreUObject.Vector")
        self.assertEqual(ops[0]["defaultValue"], "")
        self.assertTrue(ops[0]["instanceEditable"])
        self.assertTrue(ops[0]["exposeOnSpawn"])
        self.assertEqual(ops[0]["category"], "Combat|Tuning")
        self.assertEqual(ops[1]["type"], "array<object:/Script/Engine.Actor>")
        self.assertEqual(ops[2]["type"], "map<name,float>")
        self.assertEqual(ops[3], {"opId": "v4", "kind": "removeVariable", "name": "ObsoleteFlag"})

    def test_create_variable_rejects_nested_containers_and_bad_map(self) -> None:
        with self.assertRaises(PatchError) as raised:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[
                    {
                        "opId": "v1",
                        "kind": "createVariable",
                        "name": "Nested",
                        "type": "array<array<int>>",
                    }
                ],
            )
        self.assertEqual(raised.exception.code, "blueprint-variable-type-not-allowed")

        with self.assertRaises(PatchError) as raised_map:
            validate_preview_parameters(
                asset_path=ASSET,
                graph_guid=GRAPH,
                operations=[
                    {
                        "opId": "v1",
                        "kind": "createVariable",
                        "name": "BrokenMap",
                        "type": "int",
                        "containerType": "Map",
                    }
                ],
            )
        self.assertEqual(raised_map.exception.code, "blueprint-variable-invalid-parameters")

    def test_variable_accessor_accepts_non_primitive_k2_types(self) -> None:
        params = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                {
                    "opId": "g1",
                    "kind": "createNode",
                    "nodeType": "variable_get",
                    "variableName": "SpawnOffset",
                    "variableGuid": "12345678-1234-4123-8123-1234567890ab",
                    "variableType": "vector",
                    "x": 100,
                    "y": 200,
                    "tempId": "tmp:get_vec",
                }
            ],
        )
        self.assertEqual(
            params["operations"][0]["variableType"],
            "struct:/Script/CoreUObject.Vector",
        )

    def test_create_custom_event_and_event_wire_with_temp_id(self) -> None:
        params = validate_preview_parameters(
            asset_path=ASSET,
            graph_guid=GRAPH,
            operations=[
                {
                    "opId": "e1",
                    "kind": "createCustomEvent",
                    "eventName": "ApplyDamage",
                    "x": 0,
                    "y": 0,
                    "isCallInEditor": True,
                    "parameters": [
                        {"name": "Amount", "type": "float"},
                        {"name": "HitLocation", "type": "vector"},
                    ],
                    "tempId": "tmp:ev_dmg",
                },
                {
                    "opId": "e2",
                    "kind": "createEvent",
                    "eventName": "ReceiveBeginPlay",
                    "ownerClass": "/Script/Engine.Actor",
                    "x": 0,
                    "y": 300,
                    "tempId": "tmp:ev_bp",
                },
                {
                    "opId": "n1",
                    "kind": "createNode",
                    "nodeType": "branch",
                    "x": 300,
                    "y": 0,
                    "tempId": "tmp:br",
                },
                {
                    "opId": "c1",
                    "kind": "connect",
                    "from": "tmp:ev_dmg",
                    "fromPin": "then",
                    "to": "tmp:br",
                    "toPin": "execute",
                },
            ],
        )
        self.assertEqual(
            params["operations"][0]["parameters"][1],
            {"name": "HitLocation", "type": "struct:/Script/CoreUObject.Vector"},
        )
        self.assertEqual(params["operations"][1]["ownerClass"], "/Script/Engine.Actor")

    def test_apply_result_accounts_for_removed_variables_and_created_events(self) -> None:
        applied = _apply(
            variableCountBefore=2,
            variableCountAfter=1,
            removedVariableCount=1,
            nodeCountBefore=1,
            nodeCountAfter=2,
            createdNodeCount=1,
            operationCount=2,
            appliedOperationCount=2,
            results=[
                {
                    "opId": "v1",
                    "kind": "removeVariable",
                    "name": "ObsoleteFlag",
                    "type": "bool",
                    "existedBefore": True,
                    "removed": True,
                    "status": "applied",
                    "rolledBack": False,
                },
                {
                    "opId": "e1",
                    "kind": "createCustomEvent",
                    "eventName": "OnTriggered",
                    "nodeClass": "/Script/BlueprintGraph.K2Node_CustomEvent",
                    "nodeGuid": "ffffffff-0000-4111-8222-333333333333",
                    "x": 0,
                    "y": 0,
                    "outputPins": ["then", "Amount"],
                    "outputPinTypes": {"then": "exec", "Amount": "float"},
                    "status": "applied",
                    "rolledBack": False,
                },
            ],
        )
        normalized = validate_apply_result(applied)
        self.assertEqual(normalized["variableCountAfter"], 1)
        self.assertEqual(normalized["nodeCountAfter"], 2)


if __name__ == "__main__":
    unittest.main()
