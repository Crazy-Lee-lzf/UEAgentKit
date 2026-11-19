from __future__ import annotations

import sys
import unittest
from pathlib import Path


TOOL_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = TOOL_ROOT / "src"
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

SCRIPTS = TOOL_ROOT / "scripts"

# The commandlet launchers the MCP write chain spawns.  Each one starts its own
# UnrealEditor-Cmd, so each one needs the port argument.
COMMANDLET_SCRIPTS = (
    "RunPatch.ps1",
    "RunAssetCatalog.ps1",
    "RunExport.ps1",
    "RunReflectionExport.ps1",
)


class CommandletPortTests(unittest.TestCase):
    """DEF-01: a commandlet child must not fight the Editor for a fixed port.

    Every UnrealEditor-Cmd re-runs the project module set, including any plugin
    that opens a fixed local HTTP/MCP port.  When the interactive Editor owns that
    port the child cannot bind, exits 1, and the caller reports a generic failure
    even though the patch was fine.  These checks keep the fix wired: the shared
    helper exists, every commandlet launcher calls it, and the value reaches the
    command line as `-MCPPort=`.
    """

    def test_shared_helper_resolves_auto_off_and_a_pinned_port(self) -> None:
        text = (SCRIPTS / "Common.ps1").read_text(encoding="utf-8")
        self.assertIn("function Get-UeakCommandletPortArgument", text)
        self.assertIn("function Get-UeakFreeTcpPort", text)
        self.assertIn('@("-MCPPort=$Port")', text)
        self.assertIn('@("off", "none", "disable")', text)
        self.assertIn("between 1 and 65535", text)

    def test_every_commandlet_launcher_passes_the_port(self) -> None:
        for name in COMMANDLET_SCRIPTS:
            with self.subTest(script=name):
                text = (SCRIPTS / name).read_text(encoding="utf-8")
                self.assertIn('[string]$McpPort = "auto"', text)
                self.assertIn("Get-UeakCommandletPortArgument -McpPort $McpPort", text)
                self.assertIn("$Arguments += @(", text)

    def test_default_is_auto_so_the_fix_needs_no_operator_action(self) -> None:
        # "auto" is the default on every launcher: a fix that only works when the
        # operator remembers a switch would leave the reported failure in place.
        for name in COMMANDLET_SCRIPTS:
            with self.subTest(script=name):
                text = (SCRIPTS / name).read_text(encoding="utf-8")
                self.assertNotIn('[string]$McpPort = "off"', text)
                self.assertNotIn('[string]$McpPort = ""', text)


if __name__ == "__main__":
    unittest.main()
