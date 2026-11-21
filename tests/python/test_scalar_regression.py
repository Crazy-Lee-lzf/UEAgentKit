from __future__ import annotations

import json
import unittest
from pathlib import Path

from ue_agent_kit.fixtures import validate_fixture_plan


ROOT = Path(__file__).resolve().parents[2]


class ScalarRegressionTests(unittest.TestCase):
    def test_scalar_fixture_plan_is_valid(self) -> None:
        plan = ROOT / "tests" / "fixtures" / "scalar_patch_regression_plan.json"
        result = validate_fixture_plan(plan)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["fixtureCount"], 1)
        self.assertEqual(result["fixtures"][0]["kind"], "scalarAsset")

    def test_scalar_fixture_declares_all_supported_types_and_defaults(self) -> None:
        header = (
            ROOT
            / "Plugin"
            / "UEAgentKit"
            / "Source"
            / "UEAgentKitEditor"
            / "Public"
            / "ScalarWriteFixtureAsset.h"
        ).read_text(encoding="utf-8")
        source = (
            ROOT
            / "Plugin"
            / "UEAgentKit"
            / "Source"
            / "UEAgentKitEditor"
            / "Private"
            / "ScalarWriteFixtureAsset.cpp"
        ).read_text(encoding="utf-8")
        for token in (
            "bool BoolValue",
            "uint8 ByteValue",
            "int32 IntValue",
            "int64 Int64Value",
            "float FloatValue",
            "double DoubleValue",
            "FString StringValue",
            "FName NameValue",
            "FText TextValue",
            "EUEAgentKitScalarFixtureMode EnumValue",
            "TEnumAsByte<EUEAgentKitLegacyScalarFixtureMode> LegacyEnumValue",
        ):
            self.assertIn(token, header)
        for token in (
            "BoolValue(false)",
            "ByteValue(7)",
            "IntValue(-17)",
            "Int64Value(1234567890123LL)",
            "FloatValue(1.25f)",
            "DoubleValue(-2.5)",
            'StringValue(TEXT("Initial String"))',
            'NameValue(TEXT("InitialName"))',
            'FText::FromString(TEXT("Initial Text"))',
            "EUEAgentKitScalarFixtureMode::Alpha",
            "UEAK_LegacyAlpha",
        ):
            self.assertIn(token, source)

    def test_fixture_schema_accepts_scalar_regression_plan(self) -> None:
        schema_path = ROOT / "spec" / "write-fixture-plan.schema.json"
        plan_path = ROOT / "tests" / "fixtures" / "scalar_patch_regression_plan.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        self.assertEqual(plan["fixtures"][0]["expectedClass"], schema["$defs"]["scalarAsset"]["properties"]["expectedClass"]["const"])


if __name__ == "__main__":
    unittest.main()
