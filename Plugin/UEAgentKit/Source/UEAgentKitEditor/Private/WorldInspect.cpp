#include "WorldInspect.h"
#include "WorldEditCore.h"

#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetRegistry/IAssetRegistry.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Engine/Level.h"
#include "Engine/LevelStreaming.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/WorldSettings.h"
#include "LevelInstance/LevelInstanceActor.h"
#include "LevelInstance/LevelInstanceSubsystem.h"
#include "LevelInstance/LevelInstanceTypes.h"
#include "Misc/PackageName.h"
#include "Modules/ModuleManager.h"
#include "UObject/Package.h"
#include "UObject/TopLevelAssetPath.h"
#include "UObject/UnrealType.h"
#include "WorldPartition/DataLayer/DataLayerAsset.h"
#include "WorldPartition/DataLayer/DataLayerInstance.h"
#include "WorldPartition/DataLayer/WorldDataLayers.h"
#include "WorldPartition/HLOD/HLODActor.h"
#include "WorldPartition/HLOD/HLODLayer.h"
#include "WorldPartition/HLOD/HLODModifier.h"
#include "WorldPartition/LevelInstance/LevelInstanceActorDesc.h"
#include "WorldPartition/WorldPartition.h"
#include "WorldPartition/WorldPartitionActorDesc.h"
#include "WorldPartition/WorldPartitionActorDescInstance.h"
#include "WorldPartition/WorldPartitionHelpers.h"

namespace UEAgentKitWorldInspect
{
	using namespace UEAgentKitWorldEdit;

	namespace
	{
		bool Fail(FString& OutCode, FString& OutMessage, const TCHAR* Code, const FString& Message)
		{
			OutCode = Code;
			OutMessage = Message;
			return false;
		}

		FString RuntimeBehaviorDisplayName(const ELevelInstanceRuntimeBehavior Behavior)
		{
			switch (Behavior)
			{
			case ELevelInstanceRuntimeBehavior::Partitioned:
				return TEXT("Embedded");
			case ELevelInstanceRuntimeBehavior::LevelStreaming:
				return TEXT("Standalone");
			case ELevelInstanceRuntimeBehavior::None:
				return TEXT("None");
			default:
				return TEXT("Unknown");
			}
		}

		FString RuntimeBehaviorRawName(const ELevelInstanceRuntimeBehavior Behavior)
		{
			switch (Behavior)
			{
			case ELevelInstanceRuntimeBehavior::Partitioned:
				return TEXT("Partitioned");
			case ELevelInstanceRuntimeBehavior::LevelStreaming:
				return TEXT("LevelStreaming");
			case ELevelInstanceRuntimeBehavior::None:
				return TEXT("None");
			default:
				return TEXT("Unknown");
			}
		}

		TSharedRef<FJsonObject> TransformToJson(const FTransform& Transform)
		{
			TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
			const FVector Loc = Transform.GetLocation();
			const FRotator Rot = Transform.Rotator();
			const FVector Scale = Transform.GetScale3D();

			TSharedRef<FJsonObject> LocObj = MakeShared<FJsonObject>();
			LocObj->SetNumberField(TEXT("x"), Loc.X);
			LocObj->SetNumberField(TEXT("y"), Loc.Y);
			LocObj->SetNumberField(TEXT("z"), Loc.Z);

			TSharedRef<FJsonObject> RotObj = MakeShared<FJsonObject>();
			RotObj->SetNumberField(TEXT("pitch"), Rot.Pitch);
			RotObj->SetNumberField(TEXT("yaw"), Rot.Yaw);
			RotObj->SetNumberField(TEXT("roll"), Rot.Roll);

			TSharedRef<FJsonObject> ScaleObj = MakeShared<FJsonObject>();
			ScaleObj->SetNumberField(TEXT("x"), Scale.X);
			ScaleObj->SetNumberField(TEXT("y"), Scale.Y);
			ScaleObj->SetNumberField(TEXT("z"), Scale.Z);

			Obj->SetObjectField(TEXT("location"), LocObj);
			Obj->SetObjectField(TEXT("rotation"), RotObj);
			Obj->SetObjectField(TEXT("scale"), ScaleObj);
			return Obj;
		}

		TSharedRef<FJsonObject> BoxToJson(const FBox& Box)
		{
			TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
			Obj->SetBoolField(TEXT("isValid"), Box.IsValid != 0);
			if (Box.IsValid)
			{
				TSharedRef<FJsonObject> MinObj = MakeShared<FJsonObject>();
				MinObj->SetNumberField(TEXT("x"), Box.Min.X);
				MinObj->SetNumberField(TEXT("y"), Box.Min.Y);
				MinObj->SetNumberField(TEXT("z"), Box.Min.Z);
				TSharedRef<FJsonObject> MaxObj = MakeShared<FJsonObject>();
				MaxObj->SetNumberField(TEXT("x"), Box.Max.X);
				MaxObj->SetNumberField(TEXT("y"), Box.Max.Y);
				MaxObj->SetNumberField(TEXT("z"), Box.Max.Z);
				Obj->SetObjectField(TEXT("min"), MinObj);
				Obj->SetObjectField(TEXT("max"), MaxObj);
			}
			return Obj;
		}

		TArray<TSharedPtr<FJsonValue>> NamesToJsonArray(const TArray<FName>& Names)
		{
			TArray<TSharedPtr<FJsonValue>> Out;
			Out.Reserve(Names.Num());
			for (const FName& Name : Names)
			{
				Out.Add(MakeShared<FJsonValueString>(Name.ToString()));
			}
			return Out;
		}

		void ReadOptionalStringArray(const TSharedPtr<FJsonObject>& Params, const TCHAR* Key, TArray<FString>& OutValues)
		{
			OutValues.Reset();
			const TArray<TSharedPtr<FJsonValue>>* Arr = nullptr;
			if (Params.IsValid() && Params->TryGetArrayField(Key, Arr) && Arr != nullptr)
			{
				for (const TSharedPtr<FJsonValue>& Val : *Arr)
				{
					if (Val.IsValid() && Val->Type == EJson::String && !Val->AsString().IsEmpty())
					{
						OutValues.Add(Val->AsString());
					}
				}
			}
		}

		int32 ReadBoundedInt(const TSharedPtr<FJsonObject>& Params, const TCHAR* Key, const int32 DefaultVal, const int32 MinVal, const int32 MaxVal)
		{
			double Raw = static_cast<double>(DefaultVal);
			if (Params.IsValid() && Params->TryGetNumberField(Key, Raw))
			{
				return FMath::Clamp(static_cast<int32>(Raw), MinVal, MaxVal);
			}
			return DefaultVal;
		}

		TSharedRef<FJsonObject> DescribeHLODLayer(const UHLODLayer* Layer)
		{
			TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
			if (Layer == nullptr)
			{
				Obj->SetBoolField(TEXT("available"), false);
				return Obj;
			}
			Obj->SetBoolField(TEXT("available"), true);
			Obj->SetStringField(TEXT("assetPath"), Layer->GetPathName());
			Obj->SetStringField(TEXT("packageName"), Layer->GetOutermost() != nullptr ? Layer->GetOutermost()->GetName() : FString());
			Obj->SetStringField(TEXT("name"), Layer->GetName());
			Obj->SetBoolField(TEXT("packageDirty"), Layer->GetOutermost() != nullptr && Layer->GetOutermost()->IsDirty());
#if WITH_EDITOR
			if (const UEnum* TypeEnum = StaticEnum<EHLODLayerType>())
			{
				const int64 RawVal = static_cast<int64>(Layer->GetLayerType());
				const int32 EnumIdx = TypeEnum->GetIndexByValue(RawVal);
				Obj->SetStringField(TEXT("layerType"), EnumIdx != INDEX_NONE ? TypeEnum->GetNameStringByIndex(EnumIdx) : FString());
				Obj->SetStringField(TEXT("layerTypeDisplayName"), EnumIdx != INDEX_NONE ? TypeEnum->GetDisplayNameTextByIndex(EnumIdx).ToString() : FString());
			}
			// Read spatial/cell/range via FProperty reflection to avoid UE 5.7 deprecation warnings
			// while still exposing legacy SpatialHash UHLODLayer values when present.
			if (const FBoolProperty* SpatialProp = FindFProperty<FBoolProperty>(UHLODLayer::StaticClass(), TEXT("bIsSpatiallyLoaded")))
			{
				Obj->SetBoolField(TEXT("isSpatiallyLoaded"), SpatialProp->GetPropertyValue_InContainer(Layer));
			}
			if (const FIntProperty* CellProp = FindFProperty<FIntProperty>(UHLODLayer::StaticClass(), TEXT("CellSize")))
			{
				Obj->SetNumberField(TEXT("cellSize"), static_cast<double>(CellProp->GetPropertyValue_InContainer(Layer)));
			}
			if (const FDoubleProperty* RangeProp = FindFProperty<FDoubleProperty>(UHLODLayer::StaticClass(), TEXT("LoadingRange")))
			{
				Obj->SetNumberField(TEXT("loadingRange"), RangeProp->GetPropertyValue_InContainer(Layer));
			}
			const UHLODLayer* ParentLayer = Layer->GetParentLayer();
			Obj->SetStringField(TEXT("parentLayer"), ParentLayer != nullptr ? ParentLayer->GetPathName() : FString());
			const UClass* BuilderCls = Layer->GetHLODBuilderClass().Get();
			const UClass* ActorCls = Layer->GetHLODActorClass().Get();
			const UClass* ModifierCls = Layer->GetHLODModifierClass().Get();
			Obj->SetStringField(TEXT("hlodBuilderClass"), BuilderCls != nullptr ? BuilderCls->GetPathName() : FString());
			Obj->SetStringField(TEXT("hlodActorClass"), ActorCls != nullptr ? ActorCls->GetPathName() : FString());
			Obj->SetStringField(TEXT("hlodModifierClass"), ModifierCls != nullptr ? ModifierCls->GetPathName() : FString());

			const UHLODBuilderSettings* BuilderSettings = Layer->GetHLODBuilderSettings();
			if (BuilderSettings != nullptr)
			{
				TSharedRef<FJsonObject> SettingsObj = MakeShared<FJsonObject>();
				SettingsObj->SetStringField(TEXT("classPath"), BuilderSettings->GetClass()->GetPathName());
				SettingsObj->SetObjectField(
					TEXT("properties"),
					ExportObjectProperties(BuilderSettings, TArray<FString>(), /*bIncludeAllEditable=*/ true, 128));
				Obj->SetObjectField(TEXT("builderSettings"), SettingsObj);
			}
#endif
			return Obj;
		}

		bool HandleListMaps(
			const TSharedPtr<FJsonObject>& Params,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString PathPrefix = TEXT("/Game");
			FString NameContains;
			bool bIncludeReferences = false;
			if (Params.IsValid())
			{
				FString ReqPrefix;
				if (Params->TryGetStringField(TEXT("pathPrefix"), ReqPrefix) && !ReqPrefix.TrimStartAndEnd().IsEmpty())
				{
					PathPrefix = ReqPrefix.TrimStartAndEnd();
				}
				Params->TryGetStringField(TEXT("nameContains"), NameContains);
				Params->TryGetBoolField(TEXT("includeReferences"), bIncludeReferences);
			}
			if (!PathPrefix.StartsWith(TEXT("/Game"), ESearchCase::CaseSensitive) || PathPrefix.Contains(TEXT("..")))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("pathPrefix must stay under /Game."));
			}

			const int32 Offset = ReadBoundedInt(Params, TEXT("offset"), 0, 0, 100000);
			const int32 Limit = ReadBoundedInt(Params, TEXT("limit"), DefaultInspectLimit, 1, MaxInspectLimit);

			FAssetRegistryModule& AssetRegistryModule = FModuleManager::LoadModuleChecked<FAssetRegistryModule>(TEXT("AssetRegistry"));
			IAssetRegistry& AssetRegistry = AssetRegistryModule.Get();

			FARFilter Filter;
			Filter.ClassPaths.Add(UWorld::StaticClass()->GetClassPathName());
			Filter.PackagePaths.Add(FName(*PathPrefix));
			Filter.bRecursivePaths = true;

			TArray<FAssetData> WorldAssets;
			AssetRegistry.GetAssets(Filter, WorldAssets);

			TSet<FName> KnownWorldPackages;
			TArray<FAssetData> Filtered;
			for (const FAssetData& Data : WorldAssets)
			{
				const FString PkgName = Data.PackageName.ToString();
				if (PkgName.Contains(TEXT("__ExternalActors__")) || PkgName.Contains(TEXT("__ExternalObjects__")))
				{
					continue;
				}
				KnownWorldPackages.Add(Data.PackageName);
				if (!NameContains.IsEmpty() && !Data.AssetName.ToString().Contains(NameContains, ESearchCase::IgnoreCase)
					&& !PkgName.Contains(NameContains, ESearchCase::IgnoreCase))
				{
					continue;
				}
				Filtered.Add(Data);
			}

			Filtered.Sort([](const FAssetData& A, const FAssetData& B)
			{
				return A.PackageName.LexicalLess(B.PackageName);
			});

			const int32 TotalCount = Filtered.Num();
			const int32 EndIdx = FMath::Min(TotalCount, Offset + Limit);

			TArray<TSharedPtr<FJsonValue>> Items;
			for (int32 Idx = Offset; Idx < EndIdx; ++Idx)
			{
				const FAssetData& Data = Filtered[Idx];
				TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
				Item->SetStringField(TEXT("assetPath"), Data.GetObjectPathString());
				Item->SetStringField(TEXT("packageName"), Data.PackageName.ToString());
				Item->SetStringField(TEXT("assetName"), Data.AssetName.ToString());

				UWorld* LoadedWorld = Cast<UWorld>(StaticFindObject(UWorld::StaticClass(), nullptr, *Data.GetObjectPathString()));
				Item->SetBoolField(TEXT("loaded"), LoadedWorld != nullptr);
				Item->SetBoolField(TEXT("dirty"), LoadedWorld != nullptr && LoadedWorld->GetOutermost() != nullptr && LoadedWorld->GetOutermost()->IsDirty());

				if (bIncludeReferences)
				{
					TArray<FName> DirectDeps;
					AssetRegistry.GetDependencies(Data.PackageName, DirectDeps, UE::AssetRegistry::EDependencyCategory::Package);
					TSet<FString> ReferencedMaps;
					for (const FName& DepPkg : DirectDeps)
					{
						if (DepPkg != Data.PackageName && KnownWorldPackages.Contains(DepPkg))
						{
							ReferencedMaps.Add(DepPkg.ToString());
						}
					}
					// Also inspect external actor packages of this map to discover WP LevelInstance map references.
					const FString ExternalActorsPath = ULevel::GetExternalActorsPath(Data.PackageName.ToString());
					TArray<FAssetData> ExtAssets;
					AssetRegistry.GetAssetsByPath(FName(*ExternalActorsPath), ExtAssets, true, true);
					for (const FAssetData& ExtData : ExtAssets)
					{
						TArray<FName> ExtDeps;
						AssetRegistry.GetDependencies(ExtData.PackageName, ExtDeps, UE::AssetRegistry::EDependencyCategory::Package);
						for (const FName& ExtDep : ExtDeps)
						{
							if (ExtDep != Data.PackageName && KnownWorldPackages.Contains(ExtDep))
							{
								ReferencedMaps.Add(ExtDep.ToString());
							}
						}
					}
					TArray<FString> SortedRefs = ReferencedMaps.Array();
					SortedRefs.Sort();
					TArray<TSharedPtr<FJsonValue>> RefValues;
					for (const FString& RefPkg : SortedRefs)
					{
						RefValues.Add(MakeShared<FJsonValueString>(RefPkg));
					}
					Item->SetNumberField(TEXT("referencedMapCount"), RefValues.Num());
					Item->SetArrayField(TEXT("referencedMaps"), RefValues);
				}

				Items.Add(MakeShared<FJsonValueObject>(Item));
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("list_maps"));
			Result->SetStringField(TEXT("pathPrefix"), PathPrefix);
			Result->SetNumberField(TEXT("totalCount"), TotalCount);
			Result->SetNumberField(TEXT("offset"), Offset);
			Result->SetNumberField(TEXT("limit"), Limit);
			Result->SetBoolField(TEXT("truncated"), EndIdx < TotalCount);
			Result->SetArrayField(TEXT("maps"), Items);
			OutResult = Result;
			return true;
		}

		bool HandleInspectWorld(
			const TSharedPtr<FJsonObject>& Params,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			bool bIncludeAllWorldSettings = false;
			TArray<FString> RequestedProps;
			if (Params.IsValid())
			{
				Params->TryGetStringField(TEXT("mapPath"), MapPath);
				Params->TryGetBoolField(TEXT("includeAllWorldSettings"), bIncludeAllWorldSettings);
				ReadOptionalStringArray(Params, TEXT("worldSettingsProperties"), RequestedProps);
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			UPackage* WorldPkg = World->GetOutermost();
			ULevel* PersistentLevel = World->PersistentLevel;
			AWorldSettings* WorldSettings = World->GetWorldSettings(false, false);

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("inspect_world"));
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetStringField(TEXT("packageName"), WorldPkg != nullptr ? WorldPkg->GetName() : FString());
			Result->SetBoolField(TEXT("isCurrentEditorWorld"), bIsCurrent);
			Result->SetBoolField(TEXT("loadedByRequest"), bLoadedByRequest);
			Result->SetBoolField(TEXT("packageDirty"), WorldPkg != nullptr && WorldPkg->IsDirty());
			Result->SetBoolField(TEXT("isPartitioned"), World->GetWorldPartition() != nullptr);
			Result->SetBoolField(TEXT("usingExternalActors"), PersistentLevel != nullptr && PersistentLevel->IsUsingExternalActors());
			Result->SetBoolField(TEXT("usingActorFolders"), PersistentLevel != nullptr && PersistentLevel->IsUsingActorFolders());

			TArray<UPackage*> DirtyPackages;
			CollectTargetWorldDirtyPackages(World, true, true, TSet<FGuid>(), DirtyPackages);
			TArray<TSharedPtr<FJsonValue>> DirtyPkgNames;
			for (UPackage* Pkg : DirtyPackages)
			{
				DirtyPkgNames.Add(MakeShared<FJsonValueString>(Pkg->GetName()));
			}
			Result->SetNumberField(TEXT("dirtyPackageCount"), DirtyPkgNames.Num());
			Result->SetArrayField(TEXT("dirtyPackages"), DirtyPkgNames);

			// WorldSettings summary + reflected properties (works for both native & custom AWorldSettings subclasses).
			TSharedRef<FJsonObject> WsJson = MakeShared<FJsonObject>();
			WsJson->SetBoolField(TEXT("available"), WorldSettings != nullptr);
			if (WorldSettings != nullptr)
			{
				WsJson->SetStringField(TEXT("objectPath"), WorldSettings->GetPathName());
				WsJson->SetStringField(TEXT("classPath"), WorldSettings->GetClass()->GetPathName());
				WsJson->SetStringField(TEXT("defaultGameMode"), WorldSettings->DefaultGameMode != nullptr ? WorldSettings->DefaultGameMode->GetPathName() : FString());
				WsJson->SetNumberField(TEXT("killZ"), WorldSettings->KillZ);
				WsJson->SetNumberField(TEXT("globalGravityZ"), WorldSettings->GlobalGravityZ);
				WsJson->SetBoolField(TEXT("overrideWorldGravity"), WorldSettings->bGlobalGravitySet != 0);
				WsJson->SetNumberField(TEXT("worldToMeters"), WorldSettings->WorldToMeters);
				WsJson->SetBoolField(TEXT("enableWorldBoundsChecks"), WorldSettings->AreWorldBoundsChecksEnabled());
#if WITH_EDITORONLY_DATA
				WsJson->SetStringField(TEXT("hlodSetupAsset"), WorldSettings->HLODSetupAsset.ToSoftObjectPath().ToString());
				WsJson->SetBoolField(TEXT("generateSingleClusterForLevel"), WorldSettings->bGenerateSingleClusterForLevel != 0);
#endif
				if (!RequestedProps.IsEmpty() || bIncludeAllWorldSettings)
				{
					WsJson->SetObjectField(
						TEXT("properties"),
						ExportObjectProperties(WorldSettings, RequestedProps, /*bIncludeAllEditable=*/ true, 160));
				}
			}
			Result->SetObjectField(TEXT("worldSettings"), WsJson);
			Result->SetObjectField(TEXT("worldPartition"), DescribeWorldPartition(World));

			// Classic streaming sublevels.
			TArray<TSharedPtr<FJsonValue>> StreamingArray;
			for (const ULevelStreaming* Streaming : World->GetStreamingLevels())
			{
				if (Streaming == nullptr)
				{
					continue;
				}
				TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
				Entry->SetStringField(TEXT("objectPath"), Streaming->GetPathName());
				Entry->SetStringField(TEXT("classPath"), Streaming->GetClass()->GetPathName());
				Entry->SetStringField(TEXT("worldAssetPackage"), Streaming->GetWorldAssetPackageName());
				Entry->SetBoolField(TEXT("alwaysLoaded"), Streaming->ShouldBeAlwaysLoaded());
				Entry->SetBoolField(TEXT("loaded"), Streaming->IsLevelLoaded());
#if WITH_EDITOR
				Entry->SetBoolField(TEXT("visibleInEditor"), Streaming->GetShouldBeVisibleInEditor());
#endif
				Entry->SetObjectField(TEXT("levelTransform"), TransformToJson(Streaming->LevelTransform));
				StreamingArray.Add(MakeShared<FJsonValueObject>(Entry));
			}
			Result->SetNumberField(TEXT("streamingLevelCount"), StreamingArray.Num());
			Result->SetArrayField(TEXT("streamingLevels"), StreamingArray);

			OutResult = Result;
			return true;
		}

		bool HandleInspectWorldPartition(
			const TSharedPtr<FJsonObject>& Params,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			bool bIncludeActorDescSummary = true;
			if (Params.IsValid())
			{
				Params->TryGetStringField(TEXT("mapPath"), MapPath);
				Params->TryGetBoolField(TEXT("includeActorDescSummary"), bIncludeActorDescSummary);
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("inspect_world_partition"));
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetBoolField(TEXT("isCurrentEditorWorld"), bIsCurrent);
			Result->SetBoolField(TEXT("loadedByRequest"), bLoadedByRequest);

			TSharedRef<FJsonObject> WpJson = DescribeWorldPartition(World);

#if WITH_EDITOR
			UWorldPartition* WP = World->GetWorldPartition();
			if (WP != nullptr && bIncludeActorDescSummary)
			{
				int32 TotalDescs = 0;
				int32 LoadedDescs = 0;
				int32 SpatiallyLoadedDescs = 0;
				TMap<FString, int32> GridCounts;
				TMap<FString, int32> HLODLayerCounts;
				FBox OverallBounds(ForceInit);

				if (WP->IsInitialized())
				{
					FWorldPartitionHelpers::ForEachActorDescInstance<AActor>(WP, [&](const FWorldPartitionActorDescInstance* Desc)
					{
						if (Desc == nullptr)
						{
							return true;
						}
						++TotalDescs;
						if (Desc->IsLoaded(false))
						{
							++LoadedDescs;
						}
						if (Desc->GetIsSpatiallyLoaded())
						{
							++SpatiallyLoadedDescs;
						}
						++GridCounts.FindOrAdd(Desc->GetRuntimeGrid().ToString());
						const FString HlodPath = Desc->GetHLODLayer().ToString();
						++HLODLayerCounts.FindOrAdd(HlodPath.IsEmpty() ? TEXT("<default>") : HlodPath);
						const FBox Bounds = Desc->GetRuntimeBounds();
						if (Bounds.IsValid)
						{
							OverallBounds += Bounds;
						}
						return true;
					});
				}

				WpJson->SetBoolField(TEXT("initialized"), WP->IsInitialized());
				WpJson->SetNumberField(TEXT("actorDescCount"), TotalDescs);
				WpJson->SetNumberField(TEXT("loadedActorDescCount"), LoadedDescs);
				WpJson->SetNumberField(TEXT("spatiallyLoadedActorDescCount"), SpatiallyLoadedDescs);
				WpJson->SetObjectField(TEXT("overallRuntimeBounds"), BoxToJson(OverallBounds));

				TSharedRef<FJsonObject> GridCountsObj = MakeShared<FJsonObject>();
				for (const TPair<FString, int32>& Pair : GridCounts)
				{
					GridCountsObj->SetNumberField(Pair.Key, Pair.Value);
				}
				WpJson->SetObjectField(TEXT("runtimeGridActorCounts"), GridCountsObj);

				TSharedRef<FJsonObject> HlodCountsObj = MakeShared<FJsonObject>();
				for (const TPair<FString, int32>& Pair : HLODLayerCounts)
				{
					HlodCountsObj->SetNumberField(Pair.Key, Pair.Value);
				}
				WpJson->SetObjectField(TEXT("hlodLayerActorCounts"), HlodCountsObj);
			}
#endif

			Result->SetObjectField(TEXT("worldPartition"), WpJson);
			OutResult = Result;
			return true;
		}

		void AppendLevelInstanceConflicts(
			UWorld* ParentWorld,
			const FString& ActorLabel,
			const FString& ActorGuidStr,
			const FString& WorldAssetPath,
			const ELevelInstanceRuntimeBehavior Behavior,
			const bool bSpatiallyLoaded,
			TArray<TSharedPtr<FJsonValue>>& OutConflicts)
		{
			auto AddConflict = [&](const TCHAR* Severity, const TCHAR* Code, const FString& Message)
			{
				TSharedRef<FJsonObject> Conflict = MakeShared<FJsonObject>();
				Conflict->SetStringField(TEXT("severity"), Severity);
				Conflict->SetStringField(TEXT("code"), Code);
				Conflict->SetStringField(TEXT("actorLabel"), ActorLabel);
				Conflict->SetStringField(TEXT("actorGuid"), ActorGuidStr);
				Conflict->SetStringField(TEXT("worldAsset"), WorldAssetPath);
				Conflict->SetStringField(TEXT("message"), Message);
				OutConflicts.Add(MakeShared<FJsonValueObject>(Conflict));
			};

			if (WorldAssetPath.IsEmpty())
			{
				AddConflict(TEXT("error"), TEXT("li-missing-world-asset"), TEXT("Level Instance has no WorldAsset assigned."));
				return;
			}

			FString ChildPkg, ChildObj, ChildName;
			if (!NormalizeGameAssetPath(WorldAssetPath, ChildPkg, ChildObj, ChildName)
				|| !FPackageName::DoesPackageExist(ChildPkg))
			{
				AddConflict(
					TEXT("error"),
					TEXT("li-broken-world-asset"),
					FString::Printf(TEXT("Referenced WorldAsset does not exist on disk: %s"), *WorldAssetPath));
				return;
			}

			const bool bParentPartitioned = ParentWorld != nullptr && ParentWorld->GetWorldPartition() != nullptr;
			const bool bParentStreaming = bParentPartitioned && ParentWorld->GetWorldPartition()->IsStreamingEnabled();

			if (!bParentPartitioned && Behavior == ELevelInstanceRuntimeBehavior::Partitioned)
			{
				AddConflict(
					TEXT("warning"),
					TEXT("li-embedded-in-non-wp-parent"),
					TEXT("Level Instance is set to Embedded (Partitioned) inside a non-World-Partition parent map."));
			}
			if (bParentPartitioned && !bParentStreaming && Behavior == ELevelInstanceRuntimeBehavior::Partitioned)
			{
				AddConflict(
					TEXT("info"),
					TEXT("li-embedded-in-non-streaming-wp"),
					TEXT("Embedded Level Instance is inside a World Partition map with EnableStreaming=false; actors will stay always loaded."));
			}

			// If child world is already loaded, inspect parent/child streaming compatibility.
			if (UWorld* ChildWorld = Cast<UWorld>(StaticFindObject(UWorld::StaticClass(), nullptr, *ChildObj)))
			{
				const UWorldPartition* ChildWP = ChildWorld->GetWorldPartition();
				if (Behavior == ELevelInstanceRuntimeBehavior::LevelStreaming && ChildWP != nullptr && ChildWP->IsStreamingEnabled() && bSpatiallyLoaded)
				{
					AddConflict(
						TEXT("info"),
						TEXT("li-standalone-with-streaming-child-wp"),
						TEXT("Standalone Level Instance references a streaming-enabled World Partition sublevel; verify whether sublevel internal streaming or always-loaded behavior is intended."));
				}
				if (Behavior == ELevelInstanceRuntimeBehavior::Partitioned && ChildWP != nullptr && ChildWP->GetDefaultHLODLayer() != nullptr
					&& ParentWorld != nullptr && ParentWorld->GetWorldPartition() != nullptr
					&& ParentWorld->GetWorldPartition()->GetDefaultHLODLayer() != nullptr
					&& ChildWP->GetDefaultHLODLayer() != ParentWorld->GetWorldPartition()->GetDefaultHLODLayer())
				{
					AddConflict(
						TEXT("warning"),
						TEXT("li-embedded-hlod-layer-mismatch"),
						FString::Printf(
							TEXT("Embedded Level Instance sublevel DefaultHLODLayer (%s) differs from parent map DefaultHLODLayer (%s)."),
							*ChildWP->GetDefaultHLODLayer()->GetName(),
							*ParentWorld->GetWorldPartition()->GetDefaultHLODLayer()->GetName()));
				}
			}
		}

		bool HandleInspectLevelInstances(
			const TSharedPtr<FJsonObject>& Params,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			FString LabelContains;
			FString WorldAssetContains;
			FString BehaviorFilter;
			bool bCheckConflicts = true;
			bool bIncludeNested = false;
			int32 MaxDepth = 2;

			if (Params.IsValid())
			{
				Params->TryGetStringField(TEXT("mapPath"), MapPath);
				Params->TryGetStringField(TEXT("labelContains"), LabelContains);
				Params->TryGetStringField(TEXT("worldAssetContains"), WorldAssetContains);
				Params->TryGetStringField(TEXT("behaviorFilter"), BehaviorFilter);
				Params->TryGetBoolField(TEXT("checkConflicts"), bCheckConflicts);
				Params->TryGetBoolField(TEXT("includeNested"), bIncludeNested);
				MaxDepth = ReadBoundedInt(Params, TEXT("maxDepth"), 2, 1, 5);
			}
			const int32 Offset = ReadBoundedInt(Params, TEXT("offset"), 0, 0, 100000);
			const int32 Limit = ReadBoundedInt(Params, TEXT("limit"), DefaultInspectLimit, 1, MaxInspectLimit);

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			struct FLevelInstanceRecord
			{
				FString Guid;
				FString Name;
				FString Label;
				FString ActorPath;
				FString WorldAsset;
				ELevelInstanceRuntimeBehavior Behavior = ELevelInstanceRuntimeBehavior::Partitioned;
				bool bLoaded = false;
				bool bSpatiallyLoaded = true;
				FString RuntimeGrid;
				FString HLODLayer;
				TArray<FName> DataLayers;
				FTransform Transform = FTransform::Identity;
			};

			TMap<FString, FLevelInstanceRecord> RecordsByKey;

			// 1) Collect loaded ALevelInstance actors in PersistentLevel.
			if (World->PersistentLevel != nullptr)
			{
				for (const TObjectPtr<AActor>& Actor : World->PersistentLevel->Actors)
				{
					const ALevelInstance* LI = Cast<ALevelInstance>(Actor.Get());
					if (LI == nullptr)
					{
						continue;
					}
					FLevelInstanceRecord Rec;
#if WITH_EDITOR
					Rec.Guid = LI->GetActorGuid().ToString(EGuidFormats::DigitsWithHyphensLower);
					Rec.Label = LI->GetActorLabel(false);
					Rec.Behavior = LI->GetDesiredRuntimeBehavior();
					Rec.HLODLayer = LI->GetHLODLayer() != nullptr ? LI->GetHLODLayer()->GetPathName() : FString();
					Rec.DataLayers = LI->GetDataLayerInstanceNames();
#else
					Rec.Label = LI->GetName();
#endif
					Rec.Name = LI->GetName();
					Rec.ActorPath = LI->GetPathName();
					Rec.WorldAsset = LI->GetWorldAsset().ToSoftObjectPath().ToString();
					Rec.bLoaded = true;
					Rec.bSpatiallyLoaded = LI->GetIsSpatiallyLoaded();
					Rec.RuntimeGrid = LI->GetRuntimeGrid().ToString();
					Rec.Transform = LI->GetActorTransform();

					const FString Key = !Rec.Guid.IsEmpty() ? Rec.Guid : Rec.ActorPath;
					RecordsByKey.Add(Key, MoveTemp(Rec));
				}
			}

			// 2) Also collect unloaded LevelInstance ActorDescs from WorldPartition so huge maps work without loading cells.
#if WITH_EDITOR
			UWorldPartition* WP = World->GetWorldPartition();
			if (WP != nullptr && WP->IsInitialized())
			{
				FWorldPartitionHelpers::ForEachActorDescInstance<ALevelInstance>(WP, [&](const FWorldPartitionActorDescInstance* DescInst)
				{
					if (DescInst == nullptr)
					{
						return true;
					}
					const FString GuidStr = DescInst->GetGuid().ToString(EGuidFormats::DigitsWithHyphensLower);
					if (RecordsByKey.Contains(GuidStr))
					{
						return true;
					}
					const FWorldPartitionActorDesc* RawDesc = DescInst->GetActorDesc();
					const FLevelInstanceActorDesc* LIDesc = static_cast<const FLevelInstanceActorDesc*>(RawDesc);

					FLevelInstanceRecord Rec;
					Rec.Guid = GuidStr;
					Rec.Name = DescInst->GetActorName().ToString();
					Rec.Label = DescInst->GetActorLabel().ToString();
					Rec.ActorPath = DescInst->GetActorSoftPath().ToString();
					Rec.bLoaded = DescInst->IsLoaded(false);
					Rec.bSpatiallyLoaded = DescInst->GetIsSpatiallyLoaded();
					Rec.RuntimeGrid = DescInst->GetRuntimeGrid().ToString();
					Rec.HLODLayer = DescInst->GetHLODLayer().ToString();
					Rec.Transform = DescInst->GetActorTransform();
					if (DescInst->HasResolvedDataLayerInstanceNames())
					{
						Rec.DataLayers = DescInst->GetDataLayerInstanceNames().ToArray();
					}
					if (LIDesc != nullptr)
					{
						const FName ChildPkg = LIDesc->GetChildContainerPackage();
						if (!ChildPkg.IsNone())
						{
							const FString PkgStr = ChildPkg.ToString();
							const FString ShortName = FPackageName::GetShortName(PkgStr);
							Rec.WorldAsset = PkgStr + TEXT(".") + ShortName;
						}
						Rec.Behavior = LIDesc->GetDesiredRuntimeBehavior();
					}
					RecordsByKey.Add(GuidStr, MoveTemp(Rec));
					return true;
				});
			}
#endif

			TArray<FLevelInstanceRecord> Filtered;
			for (const TPair<FString, FLevelInstanceRecord>& Pair : RecordsByKey)
			{
				const FLevelInstanceRecord& Rec = Pair.Value;
				if (!LabelContains.IsEmpty()
					&& !Rec.Label.Contains(LabelContains, ESearchCase::IgnoreCase)
					&& !Rec.Name.Contains(LabelContains, ESearchCase::IgnoreCase))
				{
					continue;
				}
				if (!WorldAssetContains.IsEmpty()
					&& !Rec.WorldAsset.Contains(WorldAssetContains, ESearchCase::IgnoreCase))
				{
					continue;
				}
				if (!BehaviorFilter.IsEmpty())
				{
					const FString Disp = RuntimeBehaviorDisplayName(Rec.Behavior);
					const FString Raw = RuntimeBehaviorRawName(Rec.Behavior);
					if (!Disp.Equals(BehaviorFilter, ESearchCase::IgnoreCase)
						&& !Raw.Equals(BehaviorFilter, ESearchCase::IgnoreCase))
					{
						continue;
					}
				}
				Filtered.Add(Rec);
			}

			Filtered.Sort([](const FLevelInstanceRecord& A, const FLevelInstanceRecord& B)
			{
				return A.Label != B.Label ? A.Label < B.Label : A.Guid < B.Guid;
			});

			const int32 TotalCount = Filtered.Num();
			const int32 EndIdx = FMath::Min(TotalCount, Offset + Limit);

			TArray<TSharedPtr<FJsonValue>> Items;
			TArray<TSharedPtr<FJsonValue>> Conflicts;
			int32 EmbeddedCount = 0;
			int32 StandaloneCount = 0;

			for (const FLevelInstanceRecord& Rec : Filtered)
			{
				if (Rec.Behavior == ELevelInstanceRuntimeBehavior::Partitioned)
				{
					++EmbeddedCount;
				}
				else if (Rec.Behavior == ELevelInstanceRuntimeBehavior::LevelStreaming)
				{
					++StandaloneCount;
				}
				if (bCheckConflicts)
				{
					AppendLevelInstanceConflicts(World, Rec.Label, Rec.Guid, Rec.WorldAsset, Rec.Behavior, Rec.bSpatiallyLoaded, Conflicts);
				}
			}

			for (int32 Idx = Offset; Idx < EndIdx; ++Idx)
			{
				const FLevelInstanceRecord& Rec = Filtered[Idx];
				TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
				Item->SetStringField(TEXT("guid"), Rec.Guid);
				Item->SetStringField(TEXT("name"), Rec.Name);
				Item->SetStringField(TEXT("label"), Rec.Label);
				Item->SetStringField(TEXT("actorPath"), Rec.ActorPath);
				Item->SetStringField(TEXT("worldAsset"), Rec.WorldAsset);
				Item->SetStringField(TEXT("runtimeBehavior"), RuntimeBehaviorDisplayName(Rec.Behavior));
				Item->SetStringField(TEXT("runtimeBehaviorRaw"), RuntimeBehaviorRawName(Rec.Behavior));
				Item->SetBoolField(TEXT("loaded"), Rec.bLoaded);
				Item->SetBoolField(TEXT("isSpatiallyLoaded"), Rec.bSpatiallyLoaded);
				Item->SetStringField(TEXT("runtimeGrid"), Rec.RuntimeGrid);
				Item->SetStringField(TEXT("hlodLayer"), Rec.HLODLayer);
				Item->SetArrayField(TEXT("dataLayers"), NamesToJsonArray(Rec.DataLayers));
				Item->SetObjectField(TEXT("transform"), TransformToJson(Rec.Transform));

				if (bIncludeNested && MaxDepth > 1 && !Rec.WorldAsset.IsEmpty())
				{
					TSharedRef<FJsonObject> SubParams = MakeShared<FJsonObject>();
					SubParams->SetStringField(TEXT("mapPath"), Rec.WorldAsset);
					SubParams->SetBoolField(TEXT("includeNested"), MaxDepth > 2);
					SubParams->SetNumberField(TEXT("maxDepth"), MaxDepth - 1);
					SubParams->SetBoolField(TEXT("checkConflicts"), false);
					SubParams->SetNumberField(TEXT("limit"), 64);
					TSharedPtr<FJsonObject> SubResult;
					FString SubCode, SubMsg;
					if (HandleInspectLevelInstances(SubParams, SubResult, SubCode, SubMsg) && SubResult.IsValid())
					{
						const TArray<TSharedPtr<FJsonValue>>* NestedArr = nullptr;
						if (SubResult->TryGetArrayField(TEXT("levelInstances"), NestedArr) && NestedArr != nullptr)
						{
							Item->SetArrayField(TEXT("nestedLevelInstances"), *NestedArr);
						}
					}
				}

				Items.Add(MakeShared<FJsonValueObject>(Item));
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("inspect_level_instances"));
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetBoolField(TEXT("isCurrentEditorWorld"), bIsCurrent);
			Result->SetNumberField(TEXT("totalCount"), TotalCount);
			Result->SetNumberField(TEXT("embeddedCount"), EmbeddedCount);
			Result->SetNumberField(TEXT("standaloneCount"), StandaloneCount);
			Result->SetNumberField(TEXT("offset"), Offset);
			Result->SetNumberField(TEXT("limit"), Limit);
			Result->SetBoolField(TEXT("truncated"), EndIdx < TotalCount);
			Result->SetArrayField(TEXT("levelInstances"), Items);
			if (bCheckConflicts)
			{
				Result->SetNumberField(TEXT("conflictCount"), Conflicts.Num());
				Result->SetArrayField(TEXT("conflicts"), Conflicts);
			}
			OutResult = Result;
			return true;
		}

		bool HandleInspectDataLayers(
			const TSharedPtr<FJsonObject>& Params,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			if (Params.IsValid())
			{
				Params->TryGetStringField(TEXT("mapPath"), MapPath);
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TArray<TSharedPtr<FJsonValue>> LayerValues;
			AWorldDataLayers* WorldDataLayers = World->GetWorldDataLayers();
			if (WorldDataLayers != nullptr)
			{
				WorldDataLayers->ForEachDataLayerInstance([&](UDataLayerInstance* Instance)
				{
					if (Instance == nullptr)
					{
						return true;
					}
					TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
					Item->SetStringField(TEXT("name"), Instance->GetDataLayerFName().ToString());
					Item->SetStringField(TEXT("shortName"), Instance->GetDataLayerShortName());
					Item->SetStringField(TEXT("fullName"), Instance->GetDataLayerFullName());
					const UDataLayerAsset* Asset = Instance->GetAsset();
					Item->SetStringField(TEXT("assetPath"), Asset != nullptr ? Asset->GetPathName() : FString());
					Item->SetBoolField(TEXT("isRuntime"), Instance->IsRuntime());
					Item->SetBoolField(TEXT("isVisible"), Instance->IsVisible());
					if (const UEnum* TypeEnum = StaticEnum<EDataLayerType>())
					{
						Item->SetStringField(TEXT("type"), TypeEnum->GetNameStringByValue(static_cast<int64>(Instance->GetType())));
					}
					Item->SetStringField(TEXT("initialRuntimeState"), GetDataLayerRuntimeStateName(Instance->GetInitialRuntimeState()));
					const UDataLayerInstance* Parent = Instance->GetParent();
					Item->SetStringField(TEXT("parentName"), Parent != nullptr ? Parent->GetDataLayerFName().ToString() : FString());
					LayerValues.Add(MakeShared<FJsonValueObject>(Item));
					return true;
				});
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("inspect_data_layers"));
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetBoolField(TEXT("worldDataLayersAvailable"), WorldDataLayers != nullptr);
			Result->SetNumberField(TEXT("count"), LayerValues.Num());
			Result->SetArrayField(TEXT("dataLayers"), LayerValues);
			OutResult = Result;
			return true;
		}

		bool HandleInspectHLODConfig(
			const TSharedPtr<FJsonObject>& Params,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			TArray<FString> HLODLayerPaths;
			bool bFollowParentChain = true;

			if (Params.IsValid())
			{
				Params->TryGetStringField(TEXT("mapPath"), MapPath);
				ReadOptionalStringArray(Params, TEXT("hlodLayerPaths"), HLODLayerPaths);
				Params->TryGetBoolField(TEXT("followParentChain"), bFollowParentChain);
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("inspect_hlod_config"));

			TArray<const UHLODLayer*> LayersToDescribe;
			TSet<const UHLODLayer*> SeenLayers;
			auto CollectLayerWithChain = [&](const UHLODLayer* StartLayer)
			{
				const UHLODLayer* Current = StartLayer;
				int32 Guard = 0;
				while (Current != nullptr && !SeenLayers.Contains(Current) && Guard++ < 16)
				{
					SeenLayers.Add(Current);
					LayersToDescribe.Add(Current);
#if WITH_EDITOR
					Current = bFollowParentChain ? Current->GetParentLayer() : nullptr;
#else
					Current = nullptr;
#endif
				}
			};

			if (!MapPath.IsEmpty() || HLODLayerPaths.IsEmpty())
			{
				UWorld* World = nullptr;
				bool bIsCurrent = false;
				bool bLoadedByRequest = false;
				if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
				Result->SetStringField(TEXT("worldPath"), World->GetPathName());
				Result->SetBoolField(TEXT("isCurrentEditorWorld"), bIsCurrent);
				UWorldPartition* WP = World->GetWorldPartition();
				Result->SetBoolField(TEXT("isPartitioned"), WP != nullptr);
#if WITH_EDITOR
				if (WP != nullptr)
				{
					const UHLODLayer* DefaultLayer = WP->GetDefaultHLODLayer();
					Result->SetStringField(TEXT("defaultHLODLayer"), DefaultLayer != nullptr ? DefaultLayer->GetPathName() : FString());
					CollectLayerWithChain(DefaultLayer);
				}
#endif
				// Also inspect any loaded Landscape actors' HLOD configuration via reflection (no hard Landscape module dep).
				TArray<TSharedPtr<FJsonValue>> LandscapeHlodItems;
				if (World->PersistentLevel != nullptr)
				{
					static const TArray<FString> LandscapeHlodPropNames = {
						TEXT("HLODLayer"),
						TEXT("bUseLandscapeForCullingInvisibleHLODVertices"),
						TEXT("HLODTextureSizePolicy"),
						TEXT("HLODTextureSize"),
						TEXT("HLODMaterialOverride"),
						TEXT("HLODMeshSourceLODPolicy"),
						TEXT("HLODMeshSourceLOD")
					};
					for (const TObjectPtr<AActor>& Actor : World->PersistentLevel->Actors)
					{
						if (Actor == nullptr)
						{
							continue;
						}
						const FString ClassName = Actor->GetClass()->GetName();
						if (!ClassName.Contains(TEXT("Landscape")))
						{
							continue;
						}
						if (Actor->GetClass()->FindPropertyByName(TEXT("HLODTextureSizePolicy")) == nullptr)
						{
							continue;
						}
						TSharedRef<FJsonObject> LandObj = MakeShared<FJsonObject>();
						LandObj->SetStringField(TEXT("actorPath"), Actor->GetPathName());
#if WITH_EDITOR
						LandObj->SetStringField(TEXT("label"), Actor->GetActorLabel(false));
						LandObj->SetStringField(TEXT("guid"), Actor->GetActorGuid().ToString(EGuidFormats::DigitsWithHyphensLower));
#endif
						LandObj->SetObjectField(
							TEXT("hlodProperties"),
							ExportObjectProperties(Actor.Get(), LandscapeHlodPropNames, false, 16));
						LandscapeHlodItems.Add(MakeShared<FJsonValueObject>(LandObj));
					}
				}
				Result->SetNumberField(TEXT("landscapeActorCount"), LandscapeHlodItems.Num());
				Result->SetArrayField(TEXT("landscapeHlod"), LandscapeHlodItems);
			}

			for (const FString& RawLayerPath : HLODLayerPaths)
			{
				FString PkgName, ObjPath, AssetName;
				if (!NormalizeGameAssetPath(RawLayerPath, PkgName, ObjPath, AssetName))
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("world-invalid-parameters"),
						FString::Printf(TEXT("Invalid /Game/ HLODLayer path: %s"), *RawLayerPath));
				}
				UHLODLayer* Layer = LoadObject<UHLODLayer>(nullptr, *ObjPath);
				if (Layer == nullptr)
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("hlod-layer-not-found"),
						FString::Printf(TEXT("UHLODLayer asset could not be loaded: %s"), *ObjPath));
				}
				CollectLayerWithChain(Layer);
			}

			TArray<TSharedPtr<FJsonValue>> LayerValues;
			for (const UHLODLayer* Layer : LayersToDescribe)
			{
				LayerValues.Add(MakeShared<FJsonValueObject>(DescribeHLODLayer(Layer)));
			}
			Result->SetNumberField(TEXT("hlodLayerCount"), LayerValues.Num());
			Result->SetArrayField(TEXT("hlodLayers"), LayerValues);

			OutResult = Result;
			return true;
		}
	}

	bool TryInspectWorld(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!Params.IsValid())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("Params must be a JSON object."));
		}
		FString Action;
		if (!Params->TryGetStringField(TEXT("action"), Action) || Action.IsEmpty())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("action is required."));
		}

		if (Action == TEXT("list_maps"))
		{
			return HandleListMaps(Params, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("inspect_world"))
		{
			return HandleInspectWorld(Params, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("inspect_world_partition"))
		{
			return HandleInspectWorldPartition(Params, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("inspect_level_instances"))
		{
			return HandleInspectLevelInstances(Params, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("inspect_data_layers"))
		{
			return HandleInspectDataLayers(Params, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("inspect_hlod_config"))
		{
			return HandleInspectHLODConfig(Params, OutResult, OutErrorCode, OutErrorMessage);
		}

		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("world-unsupported-action"),
			FString::Printf(TEXT("Unsupported editor.world.inspect action '%s'."), *Action));
	}
}
