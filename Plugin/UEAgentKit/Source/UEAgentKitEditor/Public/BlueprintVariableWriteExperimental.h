#pragma once

#include "CoreMinimal.h"
#include "Engine/Blueprint.h"

class FJsonObject;

/**
 * Atomic seam for creating Blueprint member variables.
 *
 * Appends new top-level variables to one exact focused, saved Blueprint, and
 * only for the strict bool/int/double/string encodings below.  It never
 * renames, removes or retypes existing variables, never creates nodes, never
 * changes links, never compiles any Blueprint, and never saves.
 *
 * The engine's FBlueprintEditorUtils::AddMemberVariable is deliberately not
 * used: it synchronously regenerates the edited Blueprint's skeleton class and
 * may rewrite child Blueprint variables, which is outside this slice's
 * no-compile / no-collateral contract.  This module builds the same
 * FBPVariableDescription fields for the four supported primitive types.
 *
 * Slice 16 removed the standalone preview/apply/save pipeline (and its
 * one-click MCP tool) once the cross-writer atomic patch covered this kind; the
 * module is now the seam the patch calls plus the variables fingerprint.
 */
namespace UEAgentKitBlueprintVariableExperimental
{
	/**
	 * One variable-creation operation resolved against the live Blueprint.
	 *
	 * 0-3.4 seam: the cross-writer atomic patch (BlueprintPatchExperimental)
	 * creates variables through these functions instead of keeping a second copy
	 * of the name/type/default validation or of the FBPVariableDescription build.
	 * The single-writer Apply below calls the very same functions, so the two
	 * paths cannot drift.
	 *
	 * A variable is an asset-level object: it belongs to the Blueprint, not to a
	 * graph.  These functions therefore take the Blueprint only.  A patch still
	 * carries the graphGuid that authorized it, but that GUID is an identity
	 * anchor and never a constraint on where the variable lands.
	 */
	struct FAtomicVariableOperation
	{
		FString Name;
		/** Canonical K2 type token (primitives, struct/enum/object/class/soft/interface, containers). */
		FString Type;
		/** Optional containerType ("None"/"Array"/"Set"/"Map") and valueType (for Map). */
		FString ContainerType;
		FString ValueType;
		/** Requested default; canonicalized by the resolve step. */
		FString DefaultValue;
		/** Optional variable metadata (Phase B2). */
		bool bInstanceEditable = false;
		bool bExposeOnSpawn = false;
		FString Category;
		FString Tooltip;
		/** Phase B2: true makes this operation remove an existing member variable. */
		bool bRemove = false;
		/** True when the live Blueprint already owned the name. */
		bool bExistedBefore = false;
		/** Runtime-only snapshot for clean rollback of removeVariable. */
		bool bHasRemovedSnapshot = false;
		int32 RemovedIndex = INDEX_NONE;
		FBPVariableDescription RemovedSnapshot;
	};

	/**
	 * Maximum variables one Apply may create or remove.
	 */
	constexpr int32 MaxVariablesPerApply = 16;

	/**
	 * Validate one variable create/remove operation against the live Blueprint.
	 * Read-only.
	 */
	UEAGENTKITEDITOR_API bool TryResolveAtomicVariableOperation(
		UBlueprint* Blueprint,
		FAtomicVariableOperation& InOutOperation,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Create or remove resolved variables inside the CALLER's transaction.
	 */
	UEAGENTKITEDITOR_API bool TryApplyAtomicVariableOperations(
		UBlueprint* Blueprint,
		TArray<FAtomicVariableOperation>& InOutOperations,
		TArray<FGuid>& OutCreatedGuids,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Read every operation's variable back; bExpectAfter selects "exists with the
	 * requested type/default" or "does not exist because it did not exist before".
	 */
	UEAGENTKITEDITOR_API bool TryCheckAtomicVariableOperations(
		UBlueprint* Blueprint,
		const TArray<FAtomicVariableOperation>& Operations,
		bool bExpectAfter,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Remove the first AppliedCount operations' variables, in reverse order.
	 *
	 * Used by the atomic patch rollback.  A variable that this operation did not
	 * create (bExistedBefore) is never deleted.  Returns false when a variable
	 * survives its own removal, which means the caller cannot claim a clean restore.
	 */
	UEAGENTKITEDITOR_API bool TryRestoreAtomicVariableOperations(
		UBlueprint* Blueprint,
		const TArray<FAtomicVariableOperation>& Operations,
		int32 AppliedCount,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Blueprint-level variable state fingerprint (names, GUIDs, types, defaults,
	 * property flags, in declaration order).  The atomic patch reports it as
	 * `variablesFingerprint`; it is part of the public seam.
	 */
	UEAGENTKITEDITOR_API FString ComputeAtomicVariableStateFingerprint(UBlueprint* Blueprint);
}
