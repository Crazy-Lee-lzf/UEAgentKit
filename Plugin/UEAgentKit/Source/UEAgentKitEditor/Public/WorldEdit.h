#pragma once

#include "CoreMinimal.h"

class FJsonObject;

/**
 * Bounded World / World Settings / World Partition / Level Instance / HLOD Layer /
 * Map Lifecycle / Actor & Component / DataLayer / Sublevel structural editing with
 * Dry Run preview & atomic FScopedTransaction (Phase P0-A + P0-B).
 *
 * Dispatches via Bridge RPCs `editor.world.previewEdit` (dryRun=true) and
 * `editor.world.applyEdit` (dryRun=false):
 *   P0-A: set_world_settings, configure_world_partition, edit_level_instance,
 *         batch_edit_level_instances, add_level_instance, remove_level_instance,
 *         manage_hlod_layer, configure_hlod_layer, batch_configure_maps
 *   P0-B: create_map, duplicate_map, open_map, close_map, release_external_actors,
 *         spawn_actor, duplicate_actor, delete_actor, set_actor_properties,
 *         batch_edit_actors, manage_data_layer, assign_data_layers, manage_sublevel
 */
namespace UEAgentKitWorldEdit
{
	UEAGENTKITEDITOR_API bool TryPreviewWorldEdit(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	UEAGENTKITEDITOR_API bool TryApplyWorldEdit(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage);
}
