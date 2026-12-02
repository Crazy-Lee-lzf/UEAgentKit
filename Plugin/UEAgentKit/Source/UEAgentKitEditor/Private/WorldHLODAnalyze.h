#pragma once

#include "CoreMinimal.h"

class FJsonObject;

/**
 * Deep read-only HLOD artifact analysis & staged diagnostics (Phase P1).
 * Dispatched from WorldInspect via `editor.world.inspect` with `action="analyze_hlod"`.
 */
namespace UEAgentKitWorldHLODAnalyze
{
	bool HandleAnalyzeHLOD(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage);
}
