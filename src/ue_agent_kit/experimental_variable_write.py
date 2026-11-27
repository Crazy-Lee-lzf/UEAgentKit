"""Blueprint variable canonicalisation shared by the atomic Blueprint patch.

Only the strict bool/int/double/string encodings and the name/value
canonicalisation live here; the single-writer preview/apply/save pipeline this
module used to describe was removed in slice 16 because the atomic patch covers
that kind end to end.
"""

from __future__ import annotations

import math
import re
from typing import Any

MAX_VARIABLES = 16
MAX_VARIABLE_NAME = 64
MAX_STRING_VALUE = 1024
MAX_TYPE_TOKEN_LENGTH = 256

VARIABLE_TYPES = ("bool", "int", "double", "string")
PRIMITIVE_K2_TYPES = (
    "bool",
    "byte",
    "int",
    "int64",
    "float",
    "double",
    "string",
    "name",
    "text",
)
SHORTHAND_STRUCT_TYPES = {
    "vector": "struct:/Script/CoreUObject.Vector",
    "vector2d": "struct:/Script/CoreUObject.Vector2D",
    "rotator": "struct:/Script/CoreUObject.Rotator",
    "transform": "struct:/Script/CoreUObject.Transform",
    "linearcolor": "struct:/Script/CoreUObject.LinearColor",
    "color": "struct:/Script/CoreUObject.Color",
}
QUALIFIED_K2_PREFIXES = (
    "struct:",
    "enum:",
    "object:",
    "class:",
    "softobject:",
    "softclass:",
    "interface:",
)
CONTAINER_TYPES = ("None", "Array", "Set", "Map")
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_INT = re.compile(r"^-?(0|[1-9][0-9]*)$")
_DOUBLE = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")


class VariableWriteError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _object(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise VariableWriteError(
            "blueprint-variable-invalid-parameters",
            f"{label} must be an object.",
        )
    return value


def _string(value: Any, label: str, *, maximum: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > maximum or (not allow_empty and not value):
        requirement = f"at most {maximum} characters"
        if not allow_empty:
            requirement = "non-empty " + requirement
        raise VariableWriteError(
            "blueprint-variable-invalid-parameters",
            f"{label} must be a string of {requirement}.",
        )
    return value


def _reject_unknown(value: dict[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise VariableWriteError(
            "blueprint-variable-unknown-parameter",
            f"{label} contains unknown fields: {', '.join(unknown)}.",
        )


def canonical_variable_name(name: Any) -> str:
    normalized = _string(name, "variables[].name", maximum=MAX_VARIABLE_NAME)
    if _NAME.fullmatch(normalized) is None:
        raise VariableWriteError(
            "blueprint-variable-name-invalid",
            "variables[].name must be 1-64 ASCII letters, digits or '_' and start with a letter or '_'.",
        )
    return normalized


def _canonical_base_k2_type(token: str, label: str) -> str:
    if token in PRIMITIVE_K2_TYPES:
        return token
    lower = token.lower()
    if lower in SHORTHAND_STRUCT_TYPES:
        return SHORTHAND_STRUCT_TYPES[lower]
    for prefix in QUALIFIED_K2_PREFIXES:
        if token.startswith(prefix):
            path = token[len(prefix) :]
            if (
                path
                and len(path) <= 240
                and (path.startswith("/Script/") or path.startswith("/Game/"))
                and not any(ord(ch) < 0x21 or ord(ch) == 0x7F or ch in "<>," for ch in path)
            ):
                return token
            raise VariableWriteError(
                "blueprint-variable-type-not-allowed",
                f"{label} carries an invalid qualified asset path: {token}.",
            )
    raise VariableWriteError(
        "blueprint-variable-type-not-allowed",
        f"Unsupported K2 type '{token}'. Supported: bool, byte, int, int64, float, double, "
        "string, name, text, vector/rotator/transform/linearcolor/color, struct:<path>, "
        "enum:<path>, object:<path>, class:<path>, softobject:<path>, softclass:<path>, "
        "interface:<path>, and array<T>/set<T>/map<K,V>.",
    )


def canonical_k2_type_token(variable_type: Any, label: str = "variables[].type") -> str:
    """Validate and canonicalize a K2 variable/pin type token (Phase B2)."""

    raw = _string(variable_type, label, maximum=MAX_TYPE_TOKEN_LENGTH).strip()
    if raw.startswith("array<") and raw.endswith(">"):
        inner = raw[6:-1].strip()
        if inner.startswith(("array<", "set<", "map<")):
            raise VariableWriteError(
                "blueprint-variable-type-not-allowed",
                f"{label} does not allow nested containers.",
            )
        return f"array<{_canonical_base_k2_type(inner, label)}>"
    if raw.startswith("set<") and raw.endswith(">"):
        inner = raw[4:-1].strip()
        if inner.startswith(("array<", "set<", "map<")):
            raise VariableWriteError(
                "blueprint-variable-type-not-allowed",
                f"{label} does not allow nested containers.",
            )
        return f"set<{_canonical_base_k2_type(inner, label)}>"
    if raw.startswith("map<") and raw.endswith(">"):
        inner = raw[4:-1].strip()
        if "," not in inner:
            raise VariableWriteError(
                "blueprint-variable-type-not-allowed",
                f"{label} map<K,V> requires key and value types separated by ','.",
            )
        key_raw, val_raw = (part.strip() for part in inner.split(",", 1))
        if key_raw.startswith(("array<", "set<", "map<")) or val_raw.startswith(
            ("array<", "set<", "map<")
        ):
            raise VariableWriteError(
                "blueprint-variable-type-not-allowed",
                f"{label} does not allow nested containers in map<K,V>.",
            )
        return f"map<{_canonical_base_k2_type(key_raw, label)},{_canonical_base_k2_type(val_raw, label)}>"
    return _canonical_base_k2_type(raw, label)


def compose_variable_type(
    base_type: Any,
    container_type: Any = None,
    value_type: Any = None,
    label: str = "variables[].type",
) -> str:
    """Compose optional containerType/valueType onto a base K2 type token."""

    if container_type is None or container_type == "" or (
        isinstance(container_type, str) and container_type.lower() == "none"
    ):
        if value_type not in (None, ""):
            raise VariableWriteError(
                "blueprint-variable-invalid-parameters",
                "valueType is only valid when containerType is 'Map'.",
            )
        return canonical_k2_type_token(base_type, label)
    if not isinstance(container_type, str):
        raise VariableWriteError(
            "blueprint-variable-invalid-parameters",
            "containerType must be None, Array, Set or Map.",
        )
    container_lower = container_type.strip().lower()
    if container_lower not in ("array", "set", "map"):
        raise VariableWriteError(
            "blueprint-variable-invalid-parameters",
            f"Unsupported containerType '{container_type}'; expected None, Array, Set or Map.",
        )
    base_canonical = canonical_k2_type_token(base_type, label)
    if base_canonical.startswith(("array<", "set<", "map<")):
        raise VariableWriteError(
            "blueprint-variable-type-not-allowed",
            "Cannot wrap an already-container type with containerType.",
        )
    if container_lower == "array":
        if value_type not in (None, ""):
            raise VariableWriteError(
                "blueprint-variable-invalid-parameters",
                "valueType is only valid when containerType is 'Map'.",
            )
        return f"array<{base_canonical}>"
    if container_lower == "set":
        if value_type not in (None, ""):
            raise VariableWriteError(
                "blueprint-variable-invalid-parameters",
                "valueType is only valid when containerType is 'Map'.",
            )
        return f"set<{base_canonical}>"
    if value_type in (None, ""):
        raise VariableWriteError(
            "blueprint-variable-invalid-parameters",
            "containerType 'Map' requires valueType.",
        )
    value_canonical = canonical_k2_type_token(value_type, "variables[].valueType")
    if value_canonical.startswith(("array<", "set<", "map<")):
        raise VariableWriteError(
            "blueprint-variable-type-not-allowed",
            "Map valueType cannot be a nested container.",
        )
    return f"map<{base_canonical},{value_canonical}>"


def canonical_variable_value(
    variable_type: Any,
    value: Any,
    *,
    container_type: Any = None,
    value_type: Any = None,
) -> tuple[str, str]:
    """Return (canonical_k2_type, canonical_default_value_string)."""

    normalized_type = compose_variable_type(variable_type, container_type, value_type)
    if normalized_type in ("string", "name", "text"):
        if not isinstance(value, str):
            raise VariableWriteError(
                "blueprint-variable-invalid-parameters",
                "variables[].defaultValue must be a string.",
            )
        if len(value) > MAX_STRING_VALUE:
            raise VariableWriteError(
                "blueprint-variable-value-invalid",
                f"String default must be at most {MAX_STRING_VALUE} characters.",
            )
        if any(ord(character) < 0x20 or ord(character) == 0x7F for character in value):
            raise VariableWriteError(
                "blueprint-variable-value-invalid",
                "String default must not contain control characters.",
            )
        return normalized_type, value

    if normalized_type == "bool":
        raw = _string(value, "variables[].defaultValue", maximum=MAX_STRING_VALUE)
        if raw not in ("true", "false"):
            raise VariableWriteError(
                "blueprint-variable-value-invalid",
                "Boolean default must be exactly 'true' or 'false'.",
            )
        return normalized_type, raw

    if normalized_type in ("byte", "int", "int64"):
        raw = _string(value, "variables[].defaultValue", maximum=MAX_STRING_VALUE)
        if _INT.fullmatch(raw) is None or raw == "-0":
            raise VariableWriteError(
                "blueprint-variable-value-invalid",
                "Integer default must be canonical decimal without a leading plus or zero.",
            )
        number = int(raw)
        if normalized_type == "byte" and not 0 <= number <= 255:
            raise VariableWriteError(
                "blueprint-variable-value-invalid",
                "Byte default must be in [0, 255].",
            )
        if normalized_type == "int" and (number < -(2**31) or number > 2**31 - 1):
            raise VariableWriteError(
                "blueprint-variable-value-invalid",
                "Integer default must fit in signed 32-bit range.",
            )
        if normalized_type == "int64" and (number < -(2**63) or number > 2**63 - 1):
            raise VariableWriteError(
                "blueprint-variable-value-invalid",
                "Int64 default must fit in signed 64-bit range.",
            )
        return normalized_type, raw

    if normalized_type in ("float", "double"):
        raw = _string(value, "variables[].defaultValue", maximum=MAX_STRING_VALUE)
        if _DOUBLE.fullmatch(raw) is None or raw in ("-0", "-0.0"):
            raise VariableWriteError(
                "blueprint-variable-value-invalid",
                "Double default must be canonical finite decimal without exponent or negative zero.",
            )
        number = float(raw)
        if not math.isfinite(number):
            raise VariableWriteError(
                "blueprint-variable-value-invalid",
                "Double default must be finite.",
            )
        return normalized_type, raw

    # Struct, enum, object/class/soft/interface references, and containers:
    # allow omitted/empty default or a bounded printable UE default string.
    if value is None:
        return normalized_type, ""
    if not isinstance(value, str):
        raise VariableWriteError(
            "blueprint-variable-invalid-parameters",
            "variables[].defaultValue must be a string.",
        )
    if len(value) > MAX_STRING_VALUE or any(
        ord(character) < 0x20 or ord(character) == 0x7F for character in value
    ):
        raise VariableWriteError(
            "blueprint-variable-value-invalid",
            f"Default value must be at most {MAX_STRING_VALUE} characters without control characters.",
        )
    return normalized_type, value
