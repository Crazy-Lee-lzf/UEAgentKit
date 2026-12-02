#pragma once

#include "CoreMinimal.h"

class FJsonObject;

/**
 * Read-only live World / World Partition / Level Instance / DataLayer / HLOD / Actor inspection (Phase P0-A + P0-B).
 *
 * Dispatches bounded queries via Bridge RPC `editor.world.inspect`:
 *   - list_maps
 *   - inspect_world
 *   - inspect_world_partition (supports includeCells & includeActorDescs)
 *   - inspect_level_instances
 *   - inspect_data_layers
 *   - inspect_hlod_config
 *   - query_actors (loaded + unloaded WP ActorDescs with multi-criteria filtering)
 *   - inspect_actor (actor + components + reflected properties, optional read-only temporary load)
 *   - analyze_hlod (Phase P1: HLOD source mappings, coverage, anomalies, resource stats, stage diagnostics)
 */
namespace UEAgentKitWorldInspect
{
	UEAGENTKITEDITOR_API bool TryInspectWorld(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage);
}
