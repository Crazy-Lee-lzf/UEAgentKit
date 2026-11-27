#pragma once

#include "CoreMinimal.h"

class FJsonObject;

/**
 * Bounded Blueprint structural editing (Phase B3 & B4):
 *   - Phase B3: Functions (createFunction, editFunctionSignature, removeFunction)
 *               and Local Variables (createLocalVariable, removeLocalVariable)
 *   - Phase B4: SCS Component Tree and Implemented Interfaces
 *
 * Security invariants:
 *   - Gated by the unified BlueprintStructuralEdit / ExperimentalGraphPatchEdit opt-in.
 *   - Authorized /Game/ Blueprint paths only (refuses /Engine and plugins).
 *   - PIE/SIE active guard.
 *   - Single atomic FScopedTransaction with Undo support.
 *   - Never auto-saves; explicit Save remains a separate R3 action.
 */
namespace UEAgentKitBlueprintStructEditExperimental
{
	inline const TCHAR* const ApplyMethod = TEXT("editor.applyBlueprintStructEdit");

	UEAGENTKITEDITOR_API bool TryApplyStructEdit(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage);
}
