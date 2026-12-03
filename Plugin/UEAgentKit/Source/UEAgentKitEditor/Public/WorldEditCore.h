#pragma once

#include "CoreMinimal.h"

class AActor;
class FJsonObject;
class FJsonValue;
class FProperty;
class FWorldPartitionActorDescInstance;
class UDataLayerInstance;
class UHLODLayer;
class ULevel;
class UObject;
class UPackage;
class UWorld;
class UWorldPartition;

/**
 * Shared foundation for bounded World / World Partition / Level Instance / HLOD
 * live inspection, editing, and explicit OFPA-aware map saving (Phase P0-A+).
 *
 * Security invariants:
 *   - Write operations require explicit opt-in ([UEAgentKit] WorldStructuralEdit=True)
 *     or test override, and refuse while PIE/SIE is active.
 *   - All target paths must be under authorized /Game/ content (refuses /Engine
 *     and read-only plugins).
 *   - Memory edits run inside atomic FScopedTransaction and NEVER auto-save.
 *   - Explicit Save is a dedicated R3 action saving only authorized dirty packages
 *     of the target world (and its OFPA External Actors/Objects), never Save All.
 */
namespace UEAgentKitWorldEdit
{
	inline const TCHAR* const InspectMethod = TEXT("editor.world.inspect");
	inline const TCHAR* const PreviewEditMethod = TEXT("editor.world.previewEdit");
	inline const TCHAR* const ApplyEditMethod = TEXT("editor.world.applyEdit");
	inline const TCHAR* const SaveMethod = TEXT("editor.world.save");

	constexpr int32 MaxAssetPathLength = 512;
	constexpr int32 MaxBatchMaps = 64;
	constexpr int32 MaxBatchActors = 256;
	constexpr int32 MaxPropertyUpdates = 64;
	constexpr int32 MaxInspectLimit = 500;
	constexpr int32 DefaultInspectLimit = 100;

	/** Returns whether World structural editing is opted-in via [UEAgentKit] WorldStructuralEdit=True. */
	UEAGENTKITEDITOR_API bool IsWorldEditAvailable();
	UEAGENTKITEDITOR_API void SetWorldEditEnabledForTest(bool bEnabled);
	UEAGENTKITEDITOR_API void ClearWorldEditEnabledForTest();

	/** Validates a /Game/ package or object path (no traversal, backslashes, or control chars). */
	UEAGENTKITEDITOR_API bool IsSafeGamePath(const FString& Path);

	/** Validates a read-only template map path (/Game/... or /Engine/Maps/Templates/...). */
	UEAGENTKITEDITOR_API bool IsAllowedTemplateMapPath(const FString& Path);

	/** Normalizes /Game/Maps/Foo or /Game/Maps/Foo.Foo into both package name and object path. */
	UEAGENTKITEDITOR_API bool NormalizeGameAssetPath(
		const FString& RawPath,
		FString& OutPackageName,
		FString& OutObjectPath,
		FString& OutAssetName);

	/** Resolves either the current Editor UWorld (when MapPath is empty) or loads a /Game/ UWorld. */
	UEAGENTKITEDITOR_API bool ResolveTargetWorld(
		const FString& MapPath,
		UWorld*& OutWorld,
		bool& bOutIsCurrentEditorWorld,
		bool& bOutLoadedByRequest,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/** Resolves a dot-separated property path across UObject subobjects and UScriptStruct fields. */
	struct FResolvedPropertyTarget
	{
		UObject* OwnerObject = nullptr;
		FProperty* Property = nullptr;
		void* ValueAddress = nullptr;
		FString CanonicalPath;
	};

	UEAGENTKITEDITOR_API bool ResolveObjectPropertyPath(
		UObject* RootObject,
		const FString& PropertyPath,
		FResolvedPropertyTarget& OutTarget,
		FString& OutError);

	/** Exports a single reflected FProperty (scalar, enum, object/soft/class ref, struct, container) to JSON. */
	UEAGENTKITEDITOR_API bool ExportReflectedPropertyValue(
		const FProperty* Property,
		const void* ValueAddress,
		TSharedPtr<FJsonValue>& OutValue,
		FString& OutError);

	/** Imports JSON into a single reflected FProperty (accepts enum names OR DisplayNames, path strings or null for refs). */
	UEAGENTKITEDITOR_API bool ImportReflectedPropertyValue(
		FProperty* Property,
		void* ValueAddress,
		const TSharedPtr<FJsonValue>& JsonValue,
		FString& OutError);

	/** Validates a JSON value against a reflected FProperty WITHOUT modifying the target object. */
	UEAGENTKITEDITOR_API bool ValidateReflectedPropertyValue(
		FProperty* Property,
		const TSharedPtr<FJsonValue>& JsonValue,
		FString& OutError);

	/** Exports a UObject's editable/reflected properties (bounded) to a JSON object. */
	UEAGENTKITEDITOR_API TSharedRef<FJsonObject> ExportObjectProperties(
		const UObject* Object,
		const TArray<FString>& RequestedPropertyNames,
		bool bIncludeAllEditable,
		int32 MaxProperties = 128);

	/** Unified description of UWorldPartition across RuntimeHashSet and RuntimeSpatialHash (UE 5.7 & 5.6). */
	UEAGENTKITEDITOR_API TSharedRef<FJsonObject> DescribeWorldPartition(UWorld* World);

	/** Collects dirty packages belonging to a target UWorld (.umap + optional OFPA external packages). */
	UEAGENTKITEDITOR_API void CollectTargetWorldDirtyPackages(
		UWorld* World,
		bool bIncludeWorldPackage,
		bool bIncludeExternalActors,
		const TSet<FGuid>& FilterActorGuids,
		TArray<UPackage*>& OutPackages);

	/** Explicit R3 save for a world package and/or its dirty OFPA external packages (and optional /Game/ assets). */
	UEAGENTKITEDITOR_API bool TrySaveWorldPackages(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/** Pins an unloaded WP External Actor via FWorldPartitionReference so dirty edits survive until save/release. */
	UEAGENTKITEDITOR_API bool PinExternalActor(
		UWorldPartition* WorldPartition,
		const FGuid& ActorGuid,
		AActor*& OutActor,
		bool& bOutWasAlreadyLoaded,
		FString& OutError);

	/** Releases pinned FWorldPartitionReferences for a world (all or matching FilterGuids; optionally skips dirty). */
	UEAGENTKITEDITOR_API void ReleasePinnedExternalActors(
		const FString& WorldPackageName,
		const TSet<FGuid>& FilterGuids,
		bool bSkipDirty,
		int32& OutReleasedCount,
		int32& OutSkippedDirtyCount,
		int32& OutRemainingCount);

	/** Lists Actor GUIDs currently pinned by UEAgentKit for a given world package. */
	UEAGENTKITEDITOR_API void GetPinnedExternalActorGuids(
		const FString& WorldPackageName,
		TArray<FGuid>& OutGuids);

	/** Releases every pinned FWorldPartitionReference (called on module shutdown). */
	UEAGENTKITEDITOR_API void ClearAllPinnedExternalActors();

	/** Checks whether a UWorld has any unsaved dirty main or OFPA external packages. */
	UEAGENTKITEDITOR_API bool HasUnsavedDirtyWorldPackages(
		UWorld* World,
		TArray<FString>& OutDirtyPackages);

	/** Safely uninitializes WorldPartition and clears RF_Standalone on a non-current /Game/ UWorld before GC. */
	UEAGENTKITEDITOR_API void DetachInactiveGameWorldForGC(UWorld* InactiveWorld);

	/** JSON conversion helpers for FTransform, FVector, and FBox. */
	UEAGENTKITEDITOR_API TSharedRef<FJsonObject> ExportVectorJson(const FVector& Vec);
	UEAGENTKITEDITOR_API TSharedRef<FJsonObject> ExportTransformJson(const FTransform& Transform);
	UEAGENTKITEDITOR_API TSharedRef<FJsonObject> ExportBoxJson(const FBox& Box);
	UEAGENTKITEDITOR_API bool ParseVectorJson(const TSharedPtr<FJsonObject>& Obj, FVector& OutVec, FString& OutError);
	UEAGENTKITEDITOR_API bool ParseTransformJson(
		const TSharedPtr<FJsonObject>& Obj,
		FTransform& InOutTransform,
		bool& bOutAnyFieldSet,
		FString& OutError);

	/** Resolves an actor (loaded or unloaded WP ActorDescInstance) by actorGuid / actorPath / actorName / actorLabel. */
	UEAGENTKITEDITOR_API bool ResolveActorBySelector(
		UWorld* World,
		const TSharedPtr<FJsonObject>& Selector,
		AActor*& OutLoadedActor,
		const FWorldPartitionActorDescInstance*& OutDescInstance,
		FString& OutError);

	/** Resolves a DataLayerInstance in World by Asset path, InstanceName, ShortName, or FullName. */
	UEAGENTKITEDITOR_API UDataLayerInstance* ResolveDataLayerInstance(
		UWorld* World,
		const FString& Identifier);
}
