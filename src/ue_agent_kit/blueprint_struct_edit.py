"""Blueprint structural editing handlers (Phase B3: Functions & Local Variables).

Dispatches bounded Blueprint structural operations over the single Live Editor
Bridge RPC ``editor.applyBlueprintStructEdit``. Handlers are registered into the
``ue_blueprint_edit`` facade's handler sink so no extra top-level MCP tools are
added to the client surface.

All mutations run inside a single Unreal ``FScopedTransaction`` (Undo-safe),
target authorized ``/Game/`` Blueprints only, refuse while PIE is active, and
never auto-save.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .editor_bridge import LiveEditorError
from .experimental_variable_write import (
    VariableWriteError,
    canonical_k2_type_token,
    canonical_variable_name,
    canonical_variable_value,
    compose_variable_type,
)

STRUCT_EDIT_CAPABILITY = "editor.applyBlueprintStructEdit"
STRUCT_EDIT_METHOD = "editor.applyBlueprintStructEdit"
MAX_REQUEST_BYTES = 128 * 1024
MAX_SIGNATURE_PINS = 16

_GUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_ACCESS_SPECIFIERS = ("Public", "Protected", "Private")
_RESERVED_PIN_NAMES = frozenset(("execute", "then", "self", "output_get", "outputdelegate"))


class BlueprintStructEditError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _check_game_blueprint_path(asset_path: Any) -> str:
    if (
        not isinstance(asset_path, str)
        or not asset_path
        or len(asset_path) > 512
        or not asset_path.startswith("/Game/")
        or "\\" in asset_path
        or ":" in asset_path
        or ".." in asset_path
        or any(ord(ch) < 32 or ord(ch) == 0x7F for ch in asset_path)
    ):
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-asset-path",
            "asset_path must be an authorized /Game/<Path>/<Name>.<Name> Blueprint path.",
        )
    slash = asset_path.rfind("/")
    dot = asset_path.rfind(".")
    if dot <= slash + 1 or dot >= len(asset_path) - 1:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-asset-path",
            "asset_path must be an authorized /Game/<Path>/<Name>.<Name> Blueprint path.",
        )
    return asset_path


def _check_identifier(value: Any, label: str, *, forbid_reserved_pins: bool = False) -> str:
    try:
        name = canonical_variable_name(value)
    except VariableWriteError as exc:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-name",
            f"{label} must be 1-64 ASCII letters, digits or '_' and start with a letter or '_'.",
        ) from exc
    if forbid_reserved_pins and name.lower() in _RESERVED_PIN_NAMES:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-pin-name",
            f"{label} '{name}' is a reserved Blueprint pin name.",
        )
    return name


def _check_optional_guid(value: Any, label: str) -> str:
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or _GUID_RE.fullmatch(value) is None:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            f"{label} must be one canonical lower-case GUID.",
        )
    return value


def _normalize_signature_pins(pins: Any, label: str) -> list[dict[str, str]]:
    if pins is None:
        return []
    if not isinstance(pins, list):
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            f"{label} must be a list of {{name, type}} objects.",
        )
    if len(pins) > MAX_SIGNATURE_PINS:
        raise BlueprintStructEditError(
            "blueprint-struct-pin-limit",
            f"{label} may contain at most {MAX_SIGNATURE_PINS} parameters.",
        )
    normalized: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, raw in enumerate(pins):
        if not isinstance(raw, dict):
            raise BlueprintStructEditError(
                "blueprint-struct-invalid-parameters",
                f"{label}[{index}] must be an object with 'name' and 'type'.",
            )
        unknown = sorted(set(raw) - {"name", "type"})
        if unknown:
            raise BlueprintStructEditError(
                "blueprint-struct-unknown-parameter",
                f"{label}[{index}] contains unknown fields: {', '.join(unknown)}.",
            )
        pin_name = _check_identifier(
            raw.get("name"), f"{label}[{index}].name", forbid_reserved_pins=True
        )
        if pin_name.lower() in seen:
            raise BlueprintStructEditError(
                "blueprint-struct-duplicate-pin",
                f"Duplicate parameter name '{pin_name}' in {label}.",
            )
        seen.add(pin_name.lower())
        try:
            pin_type = canonical_k2_type_token(raw.get("type"), f"{label}[{index}].type")
        except VariableWriteError as exc:
            raise BlueprintStructEditError(exc.code, exc.message) from exc
        normalized.append({"name": pin_name, "type": pin_type})
    return normalized


def _normalize_pin_name_list(names: Any, label: str) -> list[str]:
    if names is None:
        return []
    if not isinstance(names, list):
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            f"{label} must be a list of parameter name strings.",
        )
    if len(names) > MAX_SIGNATURE_PINS:
        raise BlueprintStructEditError(
            "blueprint-struct-pin-limit",
            f"{label} may contain at most {MAX_SIGNATURE_PINS} items.",
        )
    result: list[str] = []
    for index, raw in enumerate(names):
        if not isinstance(raw, str) or not raw or len(raw) > 64:
            raise BlueprintStructEditError(
                "blueprint-struct-invalid-parameters",
                f"{label}[{index}] must be a non-empty string of at most 64 characters.",
            )
        result.append(raw)
    return result


def build_create_function_params(
    *,
    asset_path: str,
    function_name: str,
    inputs: list[dict[str, Any]] | None = None,
    outputs: list[dict[str, Any]] | None = None,
    is_pure: bool = False,
    is_const: bool = False,
    access_specifier: str = "Public",
    category: str = "",
    tooltip: str = "",
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    normalized_name = _check_identifier(function_name, "function_name")
    if normalized_name.lower() in ("userconstructionscript", "eventgraph"):
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-name",
            f"function_name '{normalized_name}' is reserved.",
        )
    if not isinstance(is_pure, bool) or not isinstance(is_const, bool):
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "is_pure and is_const must be booleans.",
        )
    if not isinstance(access_specifier, str) or access_specifier not in _ACCESS_SPECIFIERS:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            f"access_specifier must be one of {', '.join(_ACCESS_SPECIFIERS)}.",
        )
    if not isinstance(category, str) or len(category) > 128:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "category must be a string of at most 128 characters.",
        )
    if not isinstance(tooltip, str) or len(tooltip) > 512:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "tooltip must be a string of at most 512 characters.",
        )
    params: dict[str, Any] = {
        "operation": "createFunction",
        "assetPath": normalized_asset,
        "functionName": normalized_name,
        "isPure": is_pure,
        "isConst": is_const,
        "accessSpecifier": access_specifier,
    }
    norm_inputs = _normalize_signature_pins(inputs, "inputs")
    norm_outputs = _normalize_signature_pins(outputs, "outputs")
    if norm_inputs:
        params["inputs"] = norm_inputs
    if norm_outputs:
        params["outputs"] = norm_outputs
    if category:
        params["category"] = category
    if tooltip:
        params["tooltip"] = tooltip
    return params


def build_edit_function_params(
    *,
    asset_path: str,
    function_name: str = "",
    graph_guid: str = "",
    add_inputs: list[dict[str, Any]] | None = None,
    remove_inputs: list[str] | None = None,
    add_outputs: list[dict[str, Any]] | None = None,
    remove_outputs: list[str] | None = None,
    is_pure: bool | None = None,
    is_const: bool | None = None,
    access_specifier: str | None = None,
    category: str | None = None,
    tooltip: str | None = None,
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    norm_guid = _check_optional_guid(graph_guid, "graph_guid")
    norm_name = _check_identifier(function_name, "function_name") if function_name else ""
    if not norm_guid and not norm_name:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "edit_function requires function_name or graph_guid.",
        )
    params: dict[str, Any] = {
        "operation": "editFunctionSignature",
        "assetPath": normalized_asset,
    }
    if norm_name:
        params["functionName"] = norm_name
    if norm_guid:
        params["graphGuid"] = norm_guid
    norm_add_in = _normalize_signature_pins(add_inputs, "add_inputs")
    norm_rem_in = _normalize_pin_name_list(remove_inputs, "remove_inputs")
    norm_add_out = _normalize_signature_pins(add_outputs, "add_outputs")
    norm_rem_out = _normalize_pin_name_list(remove_outputs, "remove_outputs")
    if norm_add_in:
        params["addInputs"] = norm_add_in
    if norm_rem_in:
        params["removeInputs"] = norm_rem_in
    if norm_add_out:
        params["addOutputs"] = norm_add_out
    if norm_rem_out:
        params["removeOutputs"] = norm_rem_out
    if is_pure is not None:
        if not isinstance(is_pure, bool):
            raise BlueprintStructEditError(
                "blueprint-struct-invalid-parameters", "is_pure must be a boolean."
            )
        params["isPure"] = is_pure
    if is_const is not None:
        if not isinstance(is_const, bool):
            raise BlueprintStructEditError(
                "blueprint-struct-invalid-parameters", "is_const must be a boolean."
            )
        params["isConst"] = is_const
    if access_specifier is not None:
        if not isinstance(access_specifier, str) or access_specifier not in _ACCESS_SPECIFIERS:
            raise BlueprintStructEditError(
                "blueprint-struct-invalid-parameters",
                f"access_specifier must be one of {', '.join(_ACCESS_SPECIFIERS)}.",
            )
        params["accessSpecifier"] = access_specifier
    if category is not None:
        if not isinstance(category, str) or len(category) > 128:
            raise BlueprintStructEditError(
                "blueprint-struct-invalid-parameters",
                "category must be a string of at most 128 characters.",
            )
        params["category"] = category
    if tooltip is not None:
        if not isinstance(tooltip, str) or len(tooltip) > 512:
            raise BlueprintStructEditError(
                "blueprint-struct-invalid-parameters",
                "tooltip must be a string of at most 512 characters.",
            )
        params["tooltip"] = tooltip
    return params


def build_remove_function_params(
    *,
    asset_path: str,
    function_name: str = "",
    graph_guid: str = "",
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    norm_guid = _check_optional_guid(graph_guid, "graph_guid")
    norm_name = _check_identifier(function_name, "function_name") if function_name else ""
    if not norm_guid and not norm_name:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "remove_function requires function_name or graph_guid.",
        )
    params: dict[str, Any] = {
        "operation": "removeFunction",
        "assetPath": normalized_asset,
    }
    if norm_name:
        params["functionName"] = norm_name
    if norm_guid:
        params["graphGuid"] = norm_guid
    return params


def build_create_local_variable_params(
    *,
    asset_path: str,
    name: str,
    variable_type: str,
    function_name: str = "",
    graph_guid: str = "",
    container_type: str = "",
    value_type: str = "",
    default_value: str | None = None,
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    norm_guid = _check_optional_guid(graph_guid, "graph_guid")
    norm_func = _check_identifier(function_name, "function_name") if function_name else ""
    if not norm_guid and not norm_func:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "create_local_variable requires function_name or graph_guid.",
        )
    norm_name = _check_identifier(name, "name", forbid_reserved_pins=True)
    try:
        if default_value in (None, ""):
            canonical_type = compose_variable_type(
                variable_type,
                container_type or None,
                value_type or None,
                label="variable_type",
            )
            canonical_default = ""
        else:
            canonical_type, canonical_default = canonical_variable_value(
                variable_type,
                default_value,
                container_type=container_type or None,
                value_type=value_type or None,
            )
    except VariableWriteError as exc:
        raise BlueprintStructEditError(exc.code, exc.message) from exc
    params: dict[str, Any] = {
        "operation": "createLocalVariable",
        "assetPath": normalized_asset,
        "name": norm_name,
        "type": canonical_type,
    }
    if norm_func:
        params["functionName"] = norm_func
    if norm_guid:
        params["graphGuid"] = norm_guid
    if canonical_default:
        params["defaultValue"] = canonical_default
    return params


def build_remove_local_variable_params(
    *,
    asset_path: str,
    name: str,
    function_name: str = "",
    graph_guid: str = "",
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    norm_guid = _check_optional_guid(graph_guid, "graph_guid")
    norm_func = _check_identifier(function_name, "function_name") if function_name else ""
    if not norm_guid and not norm_func:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "remove_local_variable requires function_name or graph_guid.",
        )
    norm_name = _check_identifier(name, "name")
    params: dict[str, Any] = {
        "operation": "removeLocalVariable",
        "assetPath": normalized_asset,
        "name": norm_name,
    }
    if norm_func:
        params["functionName"] = norm_func
    if norm_guid:
        params["graphGuid"] = norm_guid
    return params


def _check_safe_class_path(value: Any, label: str) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 512
        or not (value.startswith("/Script/") or value.startswith("/Game/"))
        or "\\" in value
        or ".." in value
        or any(ord(ch) < 32 or ord(ch) == 0x7F for ch in value)
    ):
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            f"{label} must be a valid /Script/... or /Game/... class path.",
        )
    return value


def build_add_component_params(
    *,
    asset_path: str,
    component_class: str,
    component_name: str,
    parent_component_name: str = "",
    attach_socket_name: str = "",
    is_scene_root: bool = False,
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    normalized_class = _check_safe_class_path(component_class, "component_class")
    normalized_name = _check_identifier(
        component_name, "component_name", forbid_reserved_pins=True
    )
    if not isinstance(is_scene_root, bool):
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "is_scene_root must be a boolean.",
        )
    if not isinstance(parent_component_name, str) or len(parent_component_name) > 64:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "parent_component_name must be a string of at most 64 characters.",
        )
    if not isinstance(attach_socket_name, str) or len(attach_socket_name) > 64:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "attach_socket_name must be a string of at most 64 characters.",
        )
    if is_scene_root and parent_component_name:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "is_scene_root=true cannot be combined with parent_component_name.",
        )
    params: dict[str, Any] = {
        "operation": "addComponent",
        "assetPath": normalized_asset,
        "componentClass": normalized_class,
        "componentName": normalized_name,
    }
    if parent_component_name:
        params["parentComponentName"] = parent_component_name
    if attach_socket_name:
        params["attachSocketName"] = attach_socket_name
    if is_scene_root:
        params["isSceneRoot"] = True
    return params


def build_remove_component_params(
    *,
    asset_path: str,
    component_name: str,
    promote_children: bool = False,
    reparent_children_to: str = "",
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    normalized_name = _check_identifier(component_name, "component_name")
    if not isinstance(promote_children, bool):
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "promote_children must be a boolean.",
        )
    if not isinstance(reparent_children_to, str) or len(reparent_children_to) > 64:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "reparent_children_to must be a string of at most 64 characters.",
        )
    params: dict[str, Any] = {
        "operation": "removeComponent",
        "assetPath": normalized_asset,
        "componentName": normalized_name,
    }
    if promote_children:
        params["promoteChildren"] = True
    if reparent_children_to:
        params["reparentChildrenTo"] = reparent_children_to
    return params


def build_reparent_component_params(
    *,
    asset_path: str,
    component_name: str,
    new_parent_component_name: str = "",
    attach_socket_name: str | None = None,
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    normalized_name = _check_identifier(component_name, "component_name")
    if not isinstance(new_parent_component_name, str) or len(new_parent_component_name) > 64:
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "new_parent_component_name must be a string of at most 64 characters.",
        )
    if new_parent_component_name and new_parent_component_name.lower() == normalized_name.lower():
        raise BlueprintStructEditError(
            "blueprint-struct-component-cycle",
            f"Component '{normalized_name}' cannot be reparented to itself.",
        )
    params: dict[str, Any] = {
        "operation": "reparentComponent",
        "assetPath": normalized_asset,
        "componentName": normalized_name,
        "newParentComponentName": new_parent_component_name,
    }
    if attach_socket_name is not None:
        if not isinstance(attach_socket_name, str) or len(attach_socket_name) > 64:
            raise BlueprintStructEditError(
                "blueprint-struct-invalid-parameters",
                "attach_socket_name must be a string of at most 64 characters.",
            )
        params["attachSocketName"] = attach_socket_name
    return params


def build_add_interface_params(
    *,
    asset_path: str,
    interface_class: str,
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    normalized_interface = _check_safe_class_path(interface_class, "interface_class")
    return {
        "operation": "addInterface",
        "assetPath": normalized_asset,
        "interfaceClass": normalized_interface,
    }


def build_remove_interface_params(
    *,
    asset_path: str,
    interface_class: str,
    preserve_functions: bool = False,
) -> dict[str, Any]:
    normalized_asset = _check_game_blueprint_path(asset_path)
    normalized_interface = _check_safe_class_path(interface_class, "interface_class")
    if not isinstance(preserve_functions, bool):
        raise BlueprintStructEditError(
            "blueprint-struct-invalid-parameters",
            "preserve_functions must be a boolean.",
        )
    params: dict[str, Any] = {
        "operation": "removeInterface",
        "assetPath": normalized_asset,
        "interfaceClass": normalized_interface,
    }
    if preserve_functions:
        params["preserveFunctions"] = True
    return params


def register_blueprint_struct_edit_handlers(
    *,
    live_editor_service: Any,
    handler_sink: dict[str, Any],
    error_response: Any,
) -> None:
    """Register Blueprint structural-edit handlers into the ue_blueprint_edit sink."""

    def _call(tool_name: str, params: dict[str, Any]) -> dict[str, Any]:
        if live_editor_service is None:
            raise LiveEditorError("live-editor-unavailable", "No live Editor service is configured.")
        status = live_editor_service.status()
        observed = status.get("capabilities") if isinstance(status, dict) else None
        if not isinstance(observed, list) or STRUCT_EDIT_CAPABILITY not in observed:
            raise LiveEditorError(
                "live-editor-capability-missing",
                f"The live Editor does not advertise {STRUCT_EDIT_CAPABILITY} "
                "([UEAgentKit] BlueprintStructuralEdit=True).",
            )
        encoded = json.dumps(params, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_REQUEST_BYTES:
            raise LiveEditorError(
                "blueprint-struct-request-too-large",
                f"Structural edit request exceeds {MAX_REQUEST_BYTES // 1024} KiB.",
            )
        payload = live_editor_service.call_method(
            STRUCT_EDIT_METHOD, params, timeout_seconds=60.0
        )
        return {
            "schemaVersion": "1.0",
            "tool": tool_name,
            "ok": True,
            "readOnly": False,
            "destructive": True,
            "saved": False,
            "source": "live-editor-memory",
            "result": payload,
        }

    def ue_blueprint_create_function(
        asset_path: str,
        function_name: str,
        inputs: list[dict[str, Any]] | None = None,
        outputs: list[dict[str, Any]] | None = None,
        is_pure: bool = False,
        is_const: bool = False,
        access_specifier: str = "Public",
        category: str = "",
        tooltip: str = "",
    ) -> dict[str, Any]:
        try:
            params = build_create_function_params(
                asset_path=asset_path,
                function_name=function_name,
                inputs=inputs,
                outputs=outputs,
                is_pure=is_pure,
                is_const=is_const,
                access_specifier=access_specifier,
                category=category,
                tooltip=tooltip,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    def ue_blueprint_edit_function(
        asset_path: str,
        function_name: str = "",
        graph_guid: str = "",
        add_inputs: list[dict[str, Any]] | None = None,
        remove_inputs: list[str] | None = None,
        add_outputs: list[dict[str, Any]] | None = None,
        remove_outputs: list[str] | None = None,
        is_pure: bool | None = None,
        is_const: bool | None = None,
        access_specifier: str | None = None,
        category: str | None = None,
        tooltip: str | None = None,
    ) -> dict[str, Any]:
        try:
            params = build_edit_function_params(
                asset_path=asset_path,
                function_name=function_name,
                graph_guid=graph_guid,
                add_inputs=add_inputs,
                remove_inputs=remove_inputs,
                add_outputs=add_outputs,
                remove_outputs=remove_outputs,
                is_pure=is_pure,
                is_const=is_const,
                access_specifier=access_specifier,
                category=category,
                tooltip=tooltip,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    def ue_blueprint_remove_function(
        asset_path: str,
        function_name: str = "",
        graph_guid: str = "",
    ) -> dict[str, Any]:
        try:
            params = build_remove_function_params(
                asset_path=asset_path,
                function_name=function_name,
                graph_guid=graph_guid,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    def ue_blueprint_create_local_variable(
        asset_path: str,
        name: str,
        variable_type: str,
        function_name: str = "",
        graph_guid: str = "",
        container_type: str = "",
        value_type: str = "",
        default_value: str | None = None,
    ) -> dict[str, Any]:
        try:
            params = build_create_local_variable_params(
                asset_path=asset_path,
                name=name,
                variable_type=variable_type,
                function_name=function_name,
                graph_guid=graph_guid,
                container_type=container_type,
                value_type=value_type,
                default_value=default_value,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    def ue_blueprint_remove_local_variable(
        asset_path: str,
        name: str,
        function_name: str = "",
        graph_guid: str = "",
    ) -> dict[str, Any]:
        try:
            params = build_remove_local_variable_params(
                asset_path=asset_path,
                name=name,
                function_name=function_name,
                graph_guid=graph_guid,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    def ue_blueprint_add_component(
        asset_path: str,
        component_class: str,
        component_name: str,
        parent_component_name: str = "",
        attach_socket_name: str = "",
        is_scene_root: bool = False,
    ) -> dict[str, Any]:
        try:
            params = build_add_component_params(
                asset_path=asset_path,
                component_class=component_class,
                component_name=component_name,
                parent_component_name=parent_component_name,
                attach_socket_name=attach_socket_name,
                is_scene_root=is_scene_root,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    def ue_blueprint_remove_component(
        asset_path: str,
        component_name: str,
        promote_children: bool = False,
        reparent_children_to: str = "",
    ) -> dict[str, Any]:
        try:
            params = build_remove_component_params(
                asset_path=asset_path,
                component_name=component_name,
                promote_children=promote_children,
                reparent_children_to=reparent_children_to,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    def ue_blueprint_reparent_component(
        asset_path: str,
        component_name: str,
        new_parent_component_name: str = "",
        attach_socket_name: str | None = None,
    ) -> dict[str, Any]:
        try:
            params = build_reparent_component_params(
                asset_path=asset_path,
                component_name=component_name,
                new_parent_component_name=new_parent_component_name,
                attach_socket_name=attach_socket_name,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    def ue_blueprint_add_interface(
        asset_path: str,
        interface_class: str,
    ) -> dict[str, Any]:
        try:
            params = build_add_interface_params(
                asset_path=asset_path,
                interface_class=interface_class,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    def ue_blueprint_remove_interface(
        asset_path: str,
        interface_class: str,
        preserve_functions: bool = False,
    ) -> dict[str, Any]:
        try:
            params = build_remove_interface_params(
                asset_path=asset_path,
                interface_class=interface_class,
                preserve_functions=preserve_functions,
            )
            return _call("ue_blueprint_edit", params)
        except (
            LiveEditorError,
            BlueprintStructEditError,
            FileNotFoundError,
            OSError,
            ValueError,
            RuntimeError,
        ) as exc:
            return error_response("ue_blueprint_edit", exc, read_only=False)

    handler_sink["ue_blueprint_create_function"] = ue_blueprint_create_function
    handler_sink["ue_blueprint_edit_function"] = ue_blueprint_edit_function
    handler_sink["ue_blueprint_remove_function"] = ue_blueprint_remove_function
    handler_sink["ue_blueprint_create_local_variable"] = ue_blueprint_create_local_variable
    handler_sink["ue_blueprint_remove_local_variable"] = ue_blueprint_remove_local_variable
    handler_sink["ue_blueprint_add_component"] = ue_blueprint_add_component
    handler_sink["ue_blueprint_remove_component"] = ue_blueprint_remove_component
    handler_sink["ue_blueprint_reparent_component"] = ue_blueprint_reparent_component
    handler_sink["ue_blueprint_add_interface"] = ue_blueprint_add_interface
    handler_sink["ue_blueprint_remove_interface"] = ue_blueprint_remove_interface


__all__ = [
    "BlueprintStructEditError",
    "STRUCT_EDIT_CAPABILITY",
    "STRUCT_EDIT_METHOD",
    "build_add_component_params",
    "build_add_interface_params",
    "build_create_function_params",
    "build_create_local_variable_params",
    "build_edit_function_params",
    "build_remove_component_params",
    "build_remove_function_params",
    "build_remove_interface_params",
    "build_remove_local_variable_params",
    "build_reparent_component_params",
    "register_blueprint_struct_edit_handlers",
]
