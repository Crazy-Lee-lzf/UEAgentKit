#pragma once

#include "CoreMinimal.h"

class FJsonObject;

/**
 * Internal Phase P0-B world editing handlers dispatched from WorldEdit.cpp:
 *   - Map lifecycle: create_map, duplicate_map, open_map, close_map, release_external_actors
 *   - Actor & Component CRUD/Batch: spawn_actor, duplicate_actor, delete_actor,
 *     set_actor_properties, batch_edit_actors (incl. unloaded WP External Actors)
 *   - DataLayer management: manage_data_layer, assign_data_layers
 *   - Classic streaming sublevels: manage_sublevel
 */
namespace UEAgentKitWorldEditActorsAndMaps
{
	bool TryDispatchP0BEdit(
		const FString& Action,
		const TSharedPtr<FJsonObject>& Params,
		bool bDryRun,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage,
		bool& bOutHandled);
}
