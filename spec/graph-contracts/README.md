# Graph Layout Contracts — Experimental Preview

> **Status:** Opt-in experimental preview / local test-only surface. **No general production Blueprint Graph Apply endpoint is enabled by default.**

## Purpose and available surfaces

Graph Layout uses a canonical plan to describe bounded, deterministic Blueprint node positions. The current tree includes read-only graph context/preflight and layout-plan preview paths, plus dual-gated experimental Apply/Save tools. Actual availability always depends on the installed `UEAgentKitEditor` plugin, MCP startup flags, project identity, and `[UEAgentKit]` INI settings.

For end users and AI agents, start with:

- [AI Agent Quick Start](../../docs/AGENT_QUICKSTART_EN.md)
- [MCP Server contract](../MCP_SERVER.md)
- [Live Editor Bridge](../LIVE_EDITOR_BRIDGE.md)

Before calling any preview or apply tool, inspect `ue_get_capabilities`. Do not infer runtime availability solely from files present in the repository.

The default-off, dual-gated MCP Apply/Save loop for layout is documented in [Experimental MCP Apply](EXPERIMENTAL_MCP_APPLY.md). It requires both the MCP flag (`--enable-experimental-graph-layout-apply`) and the Editor project INI opt-in (`[UEAgentKit] ExperimentalGraphLayoutApply=True`).

The live atomic Blueprint patch, Action Registry node creation, and their gates are documented in [Blueprint experimental usage](../../docs/BLUEPRINT_AGENT_E2E_USAGE_EN.md). `ue_preview_graph_patch` remains an offline, read-only GraphPatch IR preview and never writes to the Editor.

## Contracts and reference implementation

The reference projection implementation and schema/fixtures remain under [`prototype/graph_contracts/`](../../prototype/graph_contracts/) for regression tests. They do **not** authorize arbitrary writes.

Read-only layout preview proposes a `LayoutPlan`; it never mutates or saves Blueprint assets. Where dual-gated experimental Apply is enabled, execution requires exact project, focused graph, revision/fingerprint, and confirmation checks. Dirty packages, running PIE, stale revisions, and cross-project calls fail closed. Reroute nodes and comment frames retain additional safety restrictions.

## Compatibility and limitations

- Public default profiles (`read`, `live`, `live-write`) keep experimental Blueprint graph/layout Apply disabled unless explicitly opted in.
- A default-off experimental path must not be described as a broadly enabled production feature.
- Authoritative availability is always the runtime `ue_get_capabilities` payload and registered tool schemas.
