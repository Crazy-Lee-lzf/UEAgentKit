#pragma once

#include "CoreMinimal.h"

class FJsonObject;
class UBlueprint;
class UEdGraph;
class UEdGraphNode;

/**
 * Internal, fail-closed position-only Blueprint graph layout apply.
 *
 * The write path (ApplyToGraph/TryApply) remains deliberately NOT registered
 * on FUEAgentKitEditorBridge's socket dispatch and has no MCP/TS write surface.
 * P6 registers only the read-only BuildFocusedEditorPreflight adapter through
 * editor.getBlueprintGraphLayoutPreflight.
 *
 * The only mutation is UEdGraphNode::NodePosX / NodePosY inside one
 * FScopedTransaction.  It never adds/removes nodes, edits pins, compiles or
 * saves a package.
 */
namespace UEAgentKitBlueprintGraphLayout
{
	struct FNodeSnapshot
	{
		FGuid Guid;
		UEdGraphNode* Node = nullptr;
		int32 X = 0;
		int32 Y = 0;
		int32 Width = 0;
		int32 Height = 0;
		FString ClassPath;
		bool bComment = false;
		bool bReroute = false;
		int32 InputPinCount = 0;
		int32 OutputPinCount = 0;
		int32 InputLinkCount = 0;
		int32 OutputLinkCount = 0;
	};

	/** Read-only snapshot of the exact live graph used to build a LayoutPlan. */
	UEAGENTKITEDITOR_API bool BuildPreflight(
		UBlueprint* Blueprint,
		UEdGraph* Graph,
		TSharedPtr<FJsonObject>& OutPreflight,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Build one bounded page of the layout-only projection of an exact graph.
	 *
	 * This is deliberately separate from the unbounded canonical context: the
	 * projection carries only the identity, node geometry, pin/link topology and
	 * comment bounds required by the layout planner.  It never carries reflected
	 * defaults, titles, pin blobs or unrelated Blueprint defaults.  Callers page
	 * by offset/limit; the response carries canonical node/pin/edge set hashes
	 * computed over the whole graph so a client can prove that the concatenated
	 * pages are complete and unchanged.
	 */
	UEAGENTKITEDITOR_API bool BuildLayoutProjection(
		UBlueprint* Blueprint,
		UEdGraph* Graph,
		int32 Offset,
		int32 Limit,
		const FString& ExpectedPackageRevision,
		const FString& ExpectedGraphFingerprint,
		TSharedPtr<FJsonObject>& OutProjection,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Shape-only validation shared by the Editor apply and the offline test.
	 * It does not resolve a graph, so missing/unknown nodes remain a graph-level
	 * check performed by TryApply...().
	 */
	UEAGENTKITEDITOR_API bool ValidatePlanShape(
		const TSharedPtr<FJsonObject>& Plan,
		TArray<FString>& OutErrorCodes);

	/**
	 * Recompute the canonical layout hash from a plan's positions array.
	 * Shared with the Editor automation contract so the test proves the same
	 * canonicalisation the apply gate uses instead of duplicating hashing code.
	 */
	UEAGENTKITEDITOR_API bool ComputeLayoutHash(
		const TSharedPtr<FJsonObject>& Plan,
		FString& OutHash);

	/**
	 * Read-only preflight of the Blueprint Editor the user is actually looking
	 * at: the most recently activated ordinary Blueprint Editor and its focused
	 * graph.  This is the internal read surface behind P6's registered
	 * editor.getBlueprintGraphLayoutPreflight method; it never opens, focuses,
	 * loads, saves or mutates anything.
	 */
	UEAGENTKITEDITOR_API bool BuildFocusedEditorPreflight(
		TSharedPtr<FJsonObject>& OutPreflight,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Read-only preflight of one exact target Blueprint graph addressed by
	 * (AssetPath, GraphGuid), without requiring live Slate tab focus.
	 *
	 * Loads the Blueprint if it is a safe /Game asset not yet resident in
	 * memory, resolves the exact graph across UbergraphPages and FunctionGraphs,
	 * and intersects Graph->bEditable with any open BlueprintEditor's IsEditable
	 * check.  Never opens, focuses, saves or mutates anything.
	 */
	UEAGENTKITEDITOR_API bool BuildTargetGraphPreflight(
		const FString& AssetPath,
		const FString& GraphGuidText,
		UBlueprint*& OutBlueprint,
		UEdGraph*& OutGraph,
		TSharedPtr<FJsonObject>& OutPreflight,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Read-only strong content fingerprint of one exact graph.
	 *
	 * Covers sorted NodeGuid, node class, NodePosX/NodePosY, stored node
	 * width/height, comment text, object name, and every Pin's name, direction,
	 * type and sorted linked (node GUID, pin name) pairs.  It is the same hash
	 * the layout projection already uses, so an edit session can bind a batch
	 * to content rather than to an asset path plus a Dirty bool.
	 */
	UEAGENTKITEDITOR_API FString ComputeGraphContentFingerprint(UEdGraph* Graph);

	/** Resolve exact loaded Blueprint + exact graph by GUID; no mutation. */
	UEAGENTKITEDITOR_API bool ResolveExactTarget(
		const FString& AssetPath,
		const FString& GraphGuidText,
		UBlueprint*& OutBlueprint,
		UEdGraph*& OutGraph,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Record the graph an explicit focus request selected for one exact
	 * Blueprint.  Read-only preflight/context normally use the toolkit's live
	 * Slate focus; when a background or automation Editor loses keyboard focus
	 * between RPCs this explicit record is the fail-closed fallback, and it is
	 * only accepted for the Blueprint that owns the graph.
	 */
	UEAGENTKITEDITOR_API void SetExplicitFocusedGraph(UEdGraph* Graph);

	/**
	 * Apply a LayoutPlan request to an already-resolved graph.  The caller must
	 * still pass the exact request identity; this function re-checks revision and
	 * live graph fingerprint immediately before the transaction.
	 */
	UEAGENTKITEDITOR_API bool ApplyToGraph(
		UBlueprint* Blueprint,
		UEdGraph* Graph,
		const TSharedPtr<FJsonObject>& Request,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Full internal handler: resolve asset + graph from the request, verify the
	 * exact Blueprint editor is showing that graph and is editable, then apply.
	 */
	UEAGENTKITEDITOR_API bool TryApply(
		const TSharedPtr<FJsonObject>& Request,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage);
}
