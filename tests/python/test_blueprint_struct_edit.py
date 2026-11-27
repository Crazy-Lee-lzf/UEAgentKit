"""Phase B3 unit tests: Blueprint function & local variable structural editing."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from ue_agent_kit.blueprint_struct_edit import (  # noqa: E402
    STRUCT_EDIT_CAPABILITY,
    STRUCT_EDIT_METHOD,
    BlueprintStructEditError,
    build_add_component_params,
    build_add_interface_params,
    build_create_function_params,
    build_create_local_variable_params,
    build_edit_function_params,
    build_remove_component_params,
    build_remove_function_params,
    build_remove_interface_params,
    build_remove_local_variable_params,
    build_reparent_component_params,
    register_blueprint_struct_edit_handlers,
)

ASSET = "/Game/Blueprints/BP_Hero.BP_Hero"
GRAPH = "11111111-2222-4333-8444-555555555555"


class _FakeLiveEditor:
    def __init__(self, capabilities: list[str] | None = None) -> None:
        self.capabilities = (
            [STRUCT_EDIT_CAPABILITY] if capabilities is None else capabilities
        )
        self.calls: list[tuple[str, dict[str, Any], float | None]] = []
        self.result: dict[str, Any] = {"ok": True}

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
        return copy.deepcopy(self.result)


def _error_response(tool: str, exc: BaseException, *, read_only: bool) -> dict[str, Any]:
    return {
        "tool": tool,
        "ok": False,
        "readOnly": read_only,
        "error": {"code": getattr(exc, "code", "error"), "message": str(exc)},
    }


class BlueprintStructFunctionContractTests(unittest.TestCase):
    def test_create_function_normalizes_types_and_flags(self) -> None:
        params = build_create_function_params(
            asset_path=ASSET,
            function_name="ComputeDamage",
            inputs=[{"name": "Base", "type": "float"}, {"name": "HitLoc", "type": "vector"}],
            outputs=[{"name": "FinalDamage", "type": "float"}],
            is_pure=True,
            is_const=True,
            access_specifier="Protected",
            category="Combat",
            tooltip="Computes mitigated damage",
        )
        self.assertEqual(params["operation"], "createFunction")
        self.assertEqual(params["inputs"][1]["type"], "struct:/Script/CoreUObject.Vector")
        self.assertEqual(params["outputs"], [{"name": "FinalDamage", "type": "float"}])
        self.assertTrue(params["isPure"])
        self.assertTrue(params["isConst"])
        self.assertEqual(params["accessSpecifier"], "Protected")

    def test_create_function_rejects_engine_path_and_reserved_names(self) -> None:
        with self.assertRaises(BlueprintStructEditError) as raised:
            build_create_function_params(
                asset_path="/Engine/BP_Forbidden.BP_Forbidden",
                function_name="MyFunc",
            )
        self.assertEqual(raised.exception.code, "blueprint-struct-invalid-asset-path")

        with self.assertRaises(BlueprintStructEditError) as raised_name:
            build_create_function_params(
                asset_path=ASSET,
                function_name="UserConstructionScript",
            )
        self.assertEqual(raised_name.exception.code, "blueprint-struct-invalid-name")

        with self.assertRaises(BlueprintStructEditError) as raised_pin:
            build_create_function_params(
                asset_path=ASSET,
                function_name="MyFunc",
                inputs=[{"name": "then", "type": "bool"}],
            )
        self.assertEqual(raised_pin.exception.code, "blueprint-struct-invalid-pin-name")

    def test_edit_and_remove_function_require_target_anchor(self) -> None:
        with self.assertRaises(BlueprintStructEditError) as raised:
            build_edit_function_params(asset_path=ASSET, is_pure=True)
        self.assertEqual(raised.exception.code, "blueprint-struct-invalid-parameters")

        edit_params = build_edit_function_params(
            asset_path=ASSET,
            graph_guid=GRAPH,
            add_inputs=[{"name": "Scale", "type": "double"}],
            remove_inputs=["OldPin"],
            add_outputs=[{"name": "Result", "type": "array<int>"}],
        )
        self.assertEqual(edit_params["operation"], "editFunctionSignature")
        self.assertEqual(edit_params["graphGuid"], GRAPH)
        self.assertEqual(edit_params["addOutputs"][0]["type"], "array<int>")

        remove_params = build_remove_function_params(asset_path=ASSET, function_name="ComputeDamage")
        self.assertEqual(remove_params["operation"], "removeFunction")
        self.assertEqual(remove_params["functionName"], "ComputeDamage")

    def test_local_variable_params_support_containers_and_optional_defaults(self) -> None:
        params = build_create_local_variable_params(
            asset_path=ASSET,
            graph_guid=GRAPH,
            name="TempActors",
            variable_type="object:/Script/Engine.Actor",
            container_type="Array",
        )
        self.assertEqual(params["operation"], "createLocalVariable")
        self.assertEqual(params["type"], "array<object:/Script/Engine.Actor>")

        prim = build_create_local_variable_params(
            asset_path=ASSET,
            function_name="ComputeDamage",
            name="Accumulator",
            variable_type="int",
        )
        self.assertEqual(prim["type"], "int")
        self.assertNotIn("defaultValue", prim)

        rem = build_remove_local_variable_params(
            asset_path=ASSET,
            function_name="ComputeDamage",
            name="Accumulator",
        )
        self.assertEqual(rem["operation"], "removeLocalVariable")

    def test_handler_checks_capability_and_dispatches_single_rpc(self) -> None:
        sink: dict[str, Any] = {}
        live = _FakeLiveEditor(capabilities=[])
        register_blueprint_struct_edit_handlers(
            live_editor_service=live,
            handler_sink=sink,
            error_response=_error_response,
        )
        blocked = sink["ue_blueprint_create_function"](
            asset_path=ASSET,
            function_name="MyFunc",
        )
        self.assertFalse(blocked["ok"])
        self.assertEqual(blocked["error"]["code"], "live-editor-capability-missing")
        self.assertEqual(live.calls, [])

        live_ok = _FakeLiveEditor()
        live_ok.result = {"operation": "createFunction", "graphGuid": GRAPH, "saved": False}
        sink_ok: dict[str, Any] = {}
        register_blueprint_struct_edit_handlers(
            live_editor_service=live_ok,
            handler_sink=sink_ok,
            error_response=_error_response,
        )
        ok_resp = sink_ok["ue_blueprint_create_function"](
            asset_path=ASSET,
            function_name="MyFunc",
        )
        self.assertTrue(ok_resp["ok"])
        self.assertFalse(ok_resp["saved"])
        self.assertEqual(live_ok.calls[0][0], STRUCT_EDIT_METHOD)

    def test_scs_component_and_interface_builders(self) -> None:
        add_comp = build_add_component_params(
            asset_path=ASSET,
            component_class="/Script/Engine.StaticMeshComponent",
            component_name="WeaponMesh",
            parent_component_name="WeaponRoot",
            attach_socket_name="GripSocket",
        )
        self.assertEqual(add_comp["operation"], "addComponent")
        self.assertEqual(add_comp["parentComponentName"], "WeaponRoot")
        self.assertEqual(add_comp["attachSocketName"], "GripSocket")

        with self.assertRaises(BlueprintStructEditError) as raised_root:
            build_add_component_params(
                asset_path=ASSET,
                component_class="/Script/Engine.SceneComponent",
                component_name="RootComp",
                parent_component_name="Other",
                is_scene_root=True,
            )
        self.assertEqual(raised_root.exception.code, "blueprint-struct-invalid-parameters")

        rem_comp = build_remove_component_params(
            asset_path=ASSET,
            component_name="WeaponRoot",
            promote_children=True,
        )
        self.assertEqual(rem_comp["operation"], "removeComponent")
        self.assertTrue(rem_comp["promoteChildren"])

        with self.assertRaises(BlueprintStructEditError) as raised_cycle:
            build_reparent_component_params(
                asset_path=ASSET,
                component_name="WeaponRoot",
                new_parent_component_name="weaponroot",
            )
        self.assertEqual(raised_cycle.exception.code, "blueprint-struct-component-cycle")

        rep = build_reparent_component_params(
            asset_path=ASSET,
            component_name="WeaponMesh",
            new_parent_component_name="OtherRoot",
            attach_socket_name="",
        )
        self.assertEqual(rep["operation"], "reparentComponent")
        self.assertEqual(rep["attachSocketName"], "")

        add_if = build_add_interface_params(
            asset_path=ASSET,
            interface_class="/Game/Interfaces/BPI_Interact.BPI_Interact_C",
        )
        self.assertEqual(add_if["operation"], "addInterface")

        rem_if = build_remove_interface_params(
            asset_path=ASSET,
            interface_class="/Script/Engine.BlendableInterface",
            preserve_functions=True,
        )
        self.assertEqual(rem_if["operation"], "removeInterface")
        self.assertTrue(rem_if["preserveFunctions"])


if __name__ == "__main__":
    unittest.main()
