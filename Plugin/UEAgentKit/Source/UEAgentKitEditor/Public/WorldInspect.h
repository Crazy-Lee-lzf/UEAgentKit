#pragma once

#include "CoreMinimal.h"

class FJsonObject;

/**
 * Read-only live World / World Partition / Level Instance / DataLayer / HLOD inspection (Phase P0-A).
 *
 * Dispatches bounded queries via Bridge RPC `editor.world.inspect`:
 *   - list_maps
 *   - inspect_world
 *   - inspect_world_partition
 *   - inspect_level_instances
 *   - inspect_data_layers
 *   - inspect_hlod_config
 */
namespace UEAgentKitWorldInspect
{
	UEAGENTKITEDITOR_API bool TryInspectWorld(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage);
}
