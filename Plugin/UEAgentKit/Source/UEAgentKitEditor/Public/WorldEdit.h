#pragma once

#include "CoreMinimal.h"

class FJsonObject;

/**
 * Bounded World / World Settings / World Partition / Level Instance / HLOD Layer
 * structural editing with Dry Run preview & atomic FScopedTransaction (Phase P0-A).
 *
 * Dispatches via Bridge RPCs `editor.world.previewEdit` (dryRun=true) and
 * `editor.world.applyEdit` (dryRun=false):
 *   - set_world_settings
 *   - configure_world_partition
 *   - edit_level_instance / batch_edit_level_instances
 *   - manage_hlod_layer / configure_hlod_layer
 *   - batch_configure_maps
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
