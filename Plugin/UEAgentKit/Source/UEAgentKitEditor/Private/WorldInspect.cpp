#include "WorldInspect.h"
#include "WorldEditCore.h"
#include "WorldHLODAnalyze.h"

#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetRegistry/IAssetRegistry.h"
#include "Components/ActorComponent.h"
#include "Components/MeshComponent.h"
#include "Components/PrimitiveComponent.h"
#include "Components/SceneComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Engine/Level.h"
#include "Engine/LevelStreaming.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "GameFramework/GameModeBase.h"
#include "GameFramework/WorldSettings.h"
#include "LevelInstance/LevelInstanceActor.h"
#include "LevelInstance/LevelInstanceSubsystem.h"
#include "LevelInstance/LevelInstanceTypes.h"
#include "Materials/MaterialInterface.h"
#include "Misc/PackageName.h"
#include "Modules/ModuleManager.h"
#include "UObject/Package.h"
#include "UObject/TopLevelAssetPath.h"
#include "UObject/UnrealType.h"
#include "WorldPartition/ActorDescContainer.h"
#include "WorldPartition/ActorDescContainerSubsystem.h"
#include "WorldPartition/DataLayer/DataLayerAsset.h"
#include "WorldPartition/DataLayer/DataLayerInstance.h"
#include "WorldPartition/DataLayer/WorldDataLayers.h"
#include "WorldPartition/HLOD/HLODActor.h"
#include "WorldPartition/HLOD/HLODLayer.h"
#include "WorldPartition/HLOD/HLODModifier.h"
#include "WorldPartition/LevelInstance/LevelInstanceActorDesc.h"
#include "WorldPartition/RuntimeHashSet/RuntimePartition.h"
#include "WorldPartition/RuntimeHashSet/RuntimePartitionLHGrid.h"
#include "WorldPartition/RuntimeHashSet/WorldPartitionRuntimeHashSet.h"
#include "WorldPartition/WorldPartition.h"
#include "WorldPartition/WorldPartitionActorDesc.h"
#include "WorldPartition/WorldPartitionActorDescInstance.h"
#include "WorldPartition/WorldPartitionHandle.h"
#include "WorldPartition/WorldPartitionHelpers.h"
#include "WorldPartition/WorldPartitionRuntimeSpatialHash.h"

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
			bool bIncludeCells = false;
			bool bIncludeActorDescs = false;
			int32 CellLimit = 200;
			int32 Offset = 0;
			int32 Limit = DefaultInspectLimit;
			if (Params.IsValid())
			{
				Params->TryGetStringField(TEXT("mapPath"), MapPath);
				Params->TryGetBoolField(TEXT("includeActorDescSummary"), bIncludeActorDescSummary);
				Params->TryGetBoolField(TEXT("includeCells"), bIncludeCells);
				Params->TryGetBoolField(TEXT("includeActorDescs"), bIncludeActorDescs);
				double Tmp = 0.0;
				if (Params->TryGetNumberField(TEXT("cellLimit"), Tmp))
				{
					CellLimit = FMath::Clamp(static_cast<int32>(Tmp), 1, MaxInspectLimit);
				}
				if (Params->TryGetNumberField(TEXT("offset"), Tmp))
				{
					Offset = FMath::Max(0, static_cast<int32>(Tmp));
				}
				if (Params->TryGetNumberField(TEXT("limit"), Tmp))
				{
					Limit = FMath::Clamp(static_cast<int32>(Tmp), 1, MaxInspectLimit);
				}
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
			if (WP != nullptr && (bIncludeActorDescSummary || bIncludeCells || bIncludeActorDescs))
			{
				struct FGridCellConfig
				{
					int32 CellSize = 25600;
					FVector Origin = FVector::ZeroVector;
					bool bIs2D = true;
				};
				TMap<FString, FGridCellConfig> GridCellConfigs;
				FGridCellConfig DefaultGridConfig;

				const TArray<TSharedPtr<FJsonValue>>* PartArr = nullptr;
				if (WpJson->TryGetArrayField(TEXT("runtimePartitions"), PartArr) && PartArr != nullptr)
				{
					for (int32 Idx = 0; Idx < PartArr->Num(); ++Idx)
					{
						const TSharedPtr<FJsonObject> PartObj = (*PartArr)[Idx].IsValid() ? (*PartArr)[Idx]->AsObject() : nullptr;
						if (!PartObj.IsValid())
						{
							continue;
						}
						FString PartName;
						PartObj->TryGetStringField(TEXT("name"), PartName);
						FGridCellConfig Cfg;
						const TSharedPtr<FJsonObject>* MainLayerObj = nullptr;
						if (PartObj->TryGetObjectField(TEXT("mainLayer"), MainLayerObj) && MainLayerObj != nullptr && MainLayerObj->IsValid())
						{
							double Cs = 25600.0;
							if ((*MainLayerObj)->TryGetNumberField(TEXT("cellSize"), Cs))
							{
								Cfg.CellSize = FMath::Max(100, static_cast<int32>(Cs));
							}
							const TSharedPtr<FJsonObject>* OrigObj = nullptr;
							if ((*MainLayerObj)->TryGetObjectField(TEXT("origin"), OrigObj) && OrigObj != nullptr && OrigObj->IsValid())
							{
								FString IgnErr;
								ParseVectorJson(*OrigObj, Cfg.Origin, IgnErr);
							}
							(*MainLayerObj)->TryGetBoolField(TEXT("is2D"), Cfg.bIs2D);
						}
						if (Idx == 0)
						{
							DefaultGridConfig = Cfg;
						}
						if (!PartName.IsEmpty())
						{
							GridCellConfigs.Add(PartName, Cfg);
						}
					}
				}
				else if (WpJson->TryGetArrayField(TEXT("grids"), PartArr) && PartArr != nullptr)
				{
					for (int32 Idx = 0; Idx < PartArr->Num(); ++Idx)
					{
						const TSharedPtr<FJsonObject> GridObj = (*PartArr)[Idx].IsValid() ? (*PartArr)[Idx]->AsObject() : nullptr;
						if (!GridObj.IsValid())
						{
							continue;
						}
						FString GridName;
						GridObj->TryGetStringField(TEXT("gridName"), GridName);
						FGridCellConfig Cfg;
						double Cs = 25600.0;
						if (GridObj->TryGetNumberField(TEXT("cellSize"), Cs))
						{
							Cfg.CellSize = FMath::Max(100, static_cast<int32>(Cs));
						}
						const TSharedPtr<FJsonObject>* OrigObj = nullptr;
						if (GridObj->TryGetObjectField(TEXT("origin"), OrigObj) && OrigObj != nullptr && OrigObj->IsValid())
						{
							double OX = 0.0, OY = 0.0;
							(*OrigObj)->TryGetNumberField(TEXT("x"), OX);
							(*OrigObj)->TryGetNumberField(TEXT("y"), OY);
							Cfg.Origin = FVector(OX, OY, 0.0);
						}
						Cfg.bIs2D = true;
						if (Idx == 0)
						{
							DefaultGridConfig = Cfg;
						}
						if (!GridName.IsEmpty())
						{
							GridCellConfigs.Add(GridName, Cfg);
						}
					}
				}

				struct FCellBucket
				{
					FString GridName;
					FIntVector Coords = FIntVector::ZeroValue;
					int32 CellSize = 25600;
					bool bIs2D = true;
					FBox CellBounds = FBox(ForceInit);
					FBox ContentBounds = FBox(ForceInit);
					int32 ActorCount = 0;
					int32 LoadedActorCount = 0;
					TArray<FString> SampleActors;
				};
				TMap<FString, FCellBucket> CellBuckets;

				int32 TotalDescs = 0;
				int32 LoadedDescs = 0;
				int32 SpatiallyLoadedDescs = 0;
				TMap<FString, int32> GridCounts;
				TMap<FString, int32> HLODLayerCounts;
				FBox OverallBounds(ForceInit);
				TArray<TSharedPtr<FJsonValue>> DescItems;

				if (WP->IsInitialized())
				{
					FWorldPartitionHelpers::ForEachActorDescInstance<AActor>(WP, [&](const FWorldPartitionActorDescInstance* Desc)
					{
						if (Desc == nullptr)
						{
							return true;
						}
						const int32 DescIndex = TotalDescs++;
						const bool bLoaded = Desc->IsLoaded(false);
						const bool bSpatial = Desc->GetIsSpatiallyLoaded();
						if (bLoaded)
						{
							++LoadedDescs;
						}
						if (bSpatial)
						{
							++SpatiallyLoadedDescs;
						}
						const FString GridStr = Desc->GetRuntimeGrid().ToString();
						++GridCounts.FindOrAdd(GridStr);
						const FString HlodPath = Desc->GetHLODLayer().ToString();
						++HLODLayerCounts.FindOrAdd(HlodPath.IsEmpty() ? TEXT("<default>") : HlodPath);
						const FBox Bounds = Desc->GetRuntimeBounds();
						if (Bounds.IsValid)
						{
							OverallBounds += Bounds;
						}

						if (bIncludeCells && bSpatial && Bounds.IsValid)
						{
							FString LookupGrid = GridStr;
							int32 ColonIdx = INDEX_NONE;
							if (LookupGrid.FindChar(TEXT(':'), ColonIdx))
							{
								LookupGrid = LookupGrid.Left(ColonIdx);
							}
							const FGridCellConfig* CfgPtr = GridCellConfigs.Find(LookupGrid);
							const FGridCellConfig& Cfg = CfgPtr != nullptr ? *CfgPtr : DefaultGridConfig;
							const double InvCell = 1.0 / static_cast<double>(FMath::Max(100, Cfg.CellSize));
							const FVector Center = Bounds.GetCenter() - Cfg.Origin;
							const int32 CX = FMath::FloorToInt(Center.X * InvCell);
							const int32 CY = FMath::FloorToInt(Center.Y * InvCell);
							const int32 CZ = Cfg.bIs2D ? 0 : FMath::FloorToInt(Center.Z * InvCell);
							const FString BucketKey = FString::Printf(TEXT("%s|%d,%d,%d"), *LookupGrid, CX, CY, CZ);
							FCellBucket& Bucket = CellBuckets.FindOrAdd(BucketKey);
							if (Bucket.ActorCount == 0)
							{
								Bucket.GridName = LookupGrid.IsEmpty() || LookupGrid == TEXT("None") ? TEXT("MainGrid") : LookupGrid;
								Bucket.Coords = FIntVector(CX, CY, CZ);
								Bucket.CellSize = Cfg.CellSize;
								Bucket.bIs2D = Cfg.bIs2D;
								const FVector MinPt(
									Cfg.Origin.X + static_cast<double>(CX) * Cfg.CellSize,
									Cfg.Origin.Y + static_cast<double>(CY) * Cfg.CellSize,
									Cfg.bIs2D ? Bounds.Min.Z : (Cfg.Origin.Z + static_cast<double>(CZ) * Cfg.CellSize));
								const FVector MaxPt(
									MinPt.X + Cfg.CellSize,
									MinPt.Y + Cfg.CellSize,
									Cfg.bIs2D ? Bounds.Max.Z : (MinPt.Z + Cfg.CellSize));
								Bucket.CellBounds = FBox(MinPt, MaxPt);
							}
							++Bucket.ActorCount;
							if (bLoaded)
							{
								++Bucket.LoadedActorCount;
							}
							Bucket.ContentBounds += Bounds;
							if (Bucket.SampleActors.Num() < 8)
							{
								Bucket.SampleActors.Add(Desc->GetActorLabelOrName().ToString());
							}
						}

						if (bIncludeActorDescs && DescIndex >= Offset && DescItems.Num() < Limit)
						{
							TSharedRef<FJsonObject> DescObj = MakeShared<FJsonObject>();
							DescObj->SetStringField(TEXT("guid"), Desc->GetGuid().ToString(EGuidFormats::DigitsWithHyphensLower));
							DescObj->SetStringField(TEXT("name"), Desc->GetActorNameString());
							DescObj->SetStringField(TEXT("label"), Desc->GetActorLabelString());
							DescObj->SetStringField(TEXT("actorPath"), Desc->GetActorSoftPath().ToString());
							DescObj->SetStringField(TEXT("classPath"), Desc->GetBaseClass().IsValid() ? Desc->GetBaseClass().ToString() : (Desc->GetActorNativeClass() != nullptr ? Desc->GetActorNativeClass()->GetPathName() : FString()));
							DescObj->SetStringField(TEXT("packageName"), Desc->GetActorPackage().ToString());
							DescObj->SetBoolField(TEXT("loaded"), bLoaded);
							DescObj->SetBoolField(TEXT("isSpatiallyLoaded"), bSpatial);
							DescObj->SetStringField(TEXT("runtimeGrid"), GridStr);
							DescObj->SetStringField(TEXT("hlodLayer"), HlodPath);
							DescObj->SetStringField(TEXT("folderPath"), Desc->GetFolderPath().ToString());
							TArray<TSharedPtr<FJsonValue>> DlArr;
							for (const FName& DlName : Desc->GetDataLayers())
							{
								DlArr.Add(MakeShared<FJsonValueString>(DlName.ToString()));
							}
							DescObj->SetArrayField(TEXT("dataLayers"), DlArr);
							DescObj->SetObjectField(TEXT("runtimeBounds"), ExportBoxJson(Bounds));
							DescObj->SetObjectField(TEXT("editorBounds"), ExportBoxJson(Desc->GetEditorBounds()));
							DescItems.Add(MakeShared<FJsonValueObject>(DescObj));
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

				if (bIncludeCells)
				{
					TArray<FCellBucket> SortedBuckets;
					CellBuckets.GenerateValueArray(SortedBuckets);
					SortedBuckets.Sort([](const FCellBucket& A, const FCellBucket& B)
					{
						if (A.GridName != B.GridName) { return A.GridName < B.GridName; }
						if (A.Coords.X != B.Coords.X) { return A.Coords.X < B.Coords.X; }
						if (A.Coords.Y != B.Coords.Y) { return A.Coords.Y < B.Coords.Y; }
						return A.Coords.Z < B.Coords.Z;
					});
					TArray<TSharedPtr<FJsonValue>> CellValues;
					const int32 EmitCount = FMath::Min(SortedBuckets.Num(), CellLimit);
					for (int32 i = 0; i < EmitCount; ++i)
					{
						const FCellBucket& B = SortedBuckets[i];
						TSharedRef<FJsonObject> CellObj = MakeShared<FJsonObject>();
						CellObj->SetStringField(TEXT("gridName"), B.GridName);
						TSharedRef<FJsonObject> CoordObj = MakeShared<FJsonObject>();
						CoordObj->SetNumberField(TEXT("x"), B.Coords.X);
						CoordObj->SetNumberField(TEXT("y"), B.Coords.Y);
						CoordObj->SetNumberField(TEXT("z"), B.Coords.Z);
						CellObj->SetObjectField(TEXT("cellCoords"), CoordObj);
						CellObj->SetNumberField(TEXT("cellSize"), B.CellSize);
						CellObj->SetBoolField(TEXT("is2D"), B.bIs2D);
						CellObj->SetNumberField(TEXT("actorCount"), B.ActorCount);
						CellObj->SetNumberField(TEXT("loadedActorCount"), B.LoadedActorCount);
						CellObj->SetObjectField(TEXT("cellBounds"), ExportBoxJson(B.CellBounds));
						CellObj->SetObjectField(TEXT("contentBounds"), ExportBoxJson(B.ContentBounds));
						TArray<TSharedPtr<FJsonValue>> Samples;
						for (const FString& S : B.SampleActors)
						{
							Samples.Add(MakeShared<FJsonValueString>(S));
						}
						CellObj->SetArrayField(TEXT("sampleActors"), Samples);
						CellValues.Add(MakeShared<FJsonValueObject>(CellObj));
					}
					WpJson->SetNumberField(TEXT("occupiedCellCount"), SortedBuckets.Num());
					WpJson->SetBoolField(TEXT("cellsTruncated"), SortedBuckets.Num() > CellLimit);
					WpJson->SetArrayField(TEXT("cells"), CellValues);
				}

				if (bIncludeActorDescs)
				{
					WpJson->SetNumberField(TEXT("actorDescsOffset"), Offset);
					WpJson->SetNumberField(TEXT("actorDescsLimit"), Limit);
					WpJson->SetBoolField(TEXT("actorDescsTruncated"), Offset + DescItems.Num() < TotalDescs);
					WpJson->SetArrayField(TEXT("actorDescs"), DescItems);
				}
			}

			TArray<FGuid> PinnedGuids;
			if (World->GetPackage() != nullptr)
			{
				GetPinnedExternalActorGuids(World->GetPackage()->GetName(), PinnedGuids);
			}
			TArray<TSharedPtr<FJsonValue>> PinnedArr;
			for (const FGuid& G : PinnedGuids)
			{
				PinnedArr.Add(MakeShared<FJsonValueString>(G.ToString(EGuidFormats::DigitsWithHyphensLower)));
			}
			WpJson->SetNumberField(TEXT("pinnedExternalActorCount"), PinnedArr.Num());
			WpJson->SetArrayField(TEXT("pinnedExternalActorGuids"), PinnedArr);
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

		bool JsonValuesMatch(const TSharedPtr<FJsonValue>& Actual, const TSharedPtr<FJsonValue>& Expected)
		{
			if (!Actual.IsValid() || !Expected.IsValid())
			{
				return !Actual.IsValid() && !Expected.IsValid();
			}
			if (Actual->Type == EJson::Null || Expected->Type == EJson::Null)
			{
				return Actual->Type == EJson::Null && Expected->Type == EJson::Null;
			}
			if (Actual->Type == EJson::Boolean && Expected->Type == EJson::Boolean)
			{
				return Actual->AsBool() == Expected->AsBool();
			}
			if (Actual->Type == EJson::Number && Expected->Type == EJson::Number)
			{
				return FMath::IsNearlyEqual(Actual->AsNumber(), Expected->AsNumber(), 1e-4);
			}
			if (Actual->Type == EJson::String && Expected->Type == EJson::String)
			{
				return Actual->AsString().Equals(Expected->AsString(), ESearchCase::IgnoreCase);
			}
			// Enum object {name, displayName, value} vs string or number filter
			if (Actual->Type == EJson::Object && (Expected->Type == EJson::String || Expected->Type == EJson::Number))
			{
				const TSharedPtr<FJsonObject> ActualObj = Actual->AsObject();
				if (ActualObj.IsValid())
				{
					if (Expected->Type == EJson::String)
					{
						FString Name, Disp;
						if (ActualObj->TryGetStringField(TEXT("name"), Name) && Name.Equals(Expected->AsString(), ESearchCase::IgnoreCase))
						{
							return true;
						}
						if (ActualObj->TryGetStringField(TEXT("displayName"), Disp) && Disp.Equals(Expected->AsString(), ESearchCase::IgnoreCase))
						{
							return true;
						}
					}
					else if (Expected->Type == EJson::Number)
					{
						double Val = 0.0;
						if (ActualObj->TryGetNumberField(TEXT("value"), Val) && FMath::IsNearlyEqual(Val, Expected->AsNumber(), 1e-4))
						{
							return true;
						}
					}
				}
			}
			return false;
		}

		bool MatchesClassFilter(const FString& ClassName, const FString& ClassPath, const FString& Filter)
		{
			if (Filter.IsEmpty())
			{
				return true;
			}
			return ClassName.Equals(Filter, ESearchCase::IgnoreCase)
				|| ClassPath.Equals(Filter, ESearchCase::IgnoreCase)
				|| ClassName.Contains(Filter, ESearchCase::IgnoreCase)
				|| ClassPath.Contains(Filter, ESearchCase::IgnoreCase);
		}

		bool MatchesHLODFilter(const FString& ActualHlodPath, const FString& Filter)
		{
			if (Filter.IsEmpty())
			{
				return true;
			}
			if (Filter.Equals(TEXT("<default>"), ESearchCase::IgnoreCase) || Filter.Equals(TEXT("<none>"), ESearchCase::IgnoreCase))
			{
				return ActualHlodPath.IsEmpty();
			}
			return ActualHlodPath.Equals(Filter, ESearchCase::IgnoreCase)
				|| ActualHlodPath.Contains(Filter, ESearchCase::IgnoreCase);
		}

		void CollectActorDataLayerIdentifiers(const AActor* Actor, TArray<FString>& OutDisplayNames, TArray<FString>& OutMatchTokens)
		{
			OutDisplayNames.Reset();
			OutMatchTokens.Reset();
			if (Actor == nullptr)
			{
				return;
			}
#if WITH_EDITOR
			for (const UDataLayerInstance* Inst : Actor->GetDataLayerInstancesForLevel())
			{
				if (Inst == nullptr)
				{
					continue;
				}
				const FString ShortName = Inst->GetDataLayerShortName();
				const FString FullName = Inst->GetDataLayerFullName();
				const FString FNameStr = Inst->GetDataLayerFName().ToString();
				OutDisplayNames.AddUnique(!ShortName.IsEmpty() ? ShortName : FNameStr);
				OutMatchTokens.AddUnique(FNameStr);
				OutMatchTokens.AddUnique(ShortName);
				OutMatchTokens.AddUnique(FullName);
				if (const UDataLayerAsset* Asset = Inst->GetAsset())
				{
					OutMatchTokens.AddUnique(Asset->GetPathName());
					OutMatchTokens.AddUnique(Asset->GetName());
				}
			}
			for (const UDataLayerAsset* Asset : Actor->GetDataLayerAssets(true))
			{
				if (Asset == nullptr)
				{
					continue;
				}
				OutMatchTokens.AddUnique(Asset->GetPathName());
				OutMatchTokens.AddUnique(Asset->GetName());
				if (OutDisplayNames.IsEmpty())
				{
					OutDisplayNames.AddUnique(Asset->GetName());
				}
			}
#endif
		}

		TSharedRef<FJsonObject> DescribeComponent(
			const UActorComponent* Component,
			const bool bIsRoot,
			const bool bIncludeProperties,
			const TArray<FString>& RequestedPropNames)
		{
			TSharedRef<FJsonObject> CompJson = MakeShared<FJsonObject>();
			CompJson->SetStringField(TEXT("name"), Component->GetName());
			CompJson->SetStringField(TEXT("objectPath"), Component->GetPathName());
			CompJson->SetStringField(TEXT("className"), Component->GetClass()->GetName());
			CompJson->SetStringField(TEXT("classPath"), Component->GetClass()->GetPathName());
			CompJson->SetBoolField(TEXT("isRootComponent"), bIsRoot);

			const USceneComponent* SceneComp = Cast<USceneComponent>(Component);
			CompJson->SetBoolField(TEXT("isSceneComponent"), SceneComp != nullptr);
			if (SceneComp != nullptr)
			{
				CompJson->SetObjectField(TEXT("relativeTransform"), ExportTransformJson(SceneComp->GetRelativeTransform()));
				CompJson->SetObjectField(TEXT("worldTransform"), ExportTransformJson(SceneComp->GetComponentTransform()));
				CompJson->SetStringField(TEXT("attachParent"), SceneComp->GetAttachParent() != nullptr ? SceneComp->GetAttachParent()->GetName() : FString());
			}

			if (const UPrimitiveComponent* PrimComp = Cast<UPrimitiveComponent>(Component))
			{
				CompJson->SetBoolField(TEXT("includeInHLOD"), PrimComp->bEnableAutoLODGeneration != 0);
				if (const UEnum* PolicyEnum = StaticEnum<EHLODBatchingPolicy>())
				{
					CompJson->SetStringField(TEXT("hlodBatchingPolicy"), PolicyEnum->GetNameStringByValue(static_cast<int64>(PrimComp->HLODBatchingPolicy)));
				}
				CompJson->SetObjectField(TEXT("bounds"), ExportBoxJson(PrimComp->Bounds.GetBox()));
			}

			if (const UStaticMeshComponent* SmComp = Cast<UStaticMeshComponent>(Component))
			{
				const UStaticMesh* Mesh = SmComp->GetStaticMesh();
				CompJson->SetStringField(TEXT("staticMesh"), Mesh != nullptr ? Mesh->GetPathName() : FString());
			}

			if (const UMeshComponent* MeshComp = Cast<UMeshComponent>(Component))
			{
				TArray<TSharedPtr<FJsonValue>> MatArr;
				const int32 NumMats = MeshComp->GetNumMaterials();
				for (int32 SlotIdx = 0; SlotIdx < NumMats; ++SlotIdx)
				{
					const UMaterialInterface* Mat = MeshComp->GetMaterial(SlotIdx);
					TSharedRef<FJsonObject> SlotObj = MakeShared<FJsonObject>();
					SlotObj->SetNumberField(TEXT("slotIndex"), SlotIdx);
					SlotObj->SetStringField(TEXT("materialPath"), Mat != nullptr ? Mat->GetPathName() : FString());
					MatArr.Add(MakeShared<FJsonValueObject>(SlotObj));
				}
				CompJson->SetArrayField(TEXT("materials"), MatArr);
			}

			if (bIncludeProperties || !RequestedPropNames.IsEmpty())
			{
				CompJson->SetObjectField(
					TEXT("properties"),
					ExportObjectProperties(Component, RequestedPropNames, bIncludeProperties, 64));
			}

			return CompJson;
		}

		bool HandleQueryActors(
			const TSharedPtr<FJsonObject>& Params,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			bool bIncludeLoaded = true;
			bool bIncludeUnloaded = true;
			FString ClassFilter;
			FString NameContains;
			FString LabelContains;
			FString FolderPrefix;
			FString DataLayerFilter;
			FString HLODLayerFilter;
			FString RuntimeGridFilter;
			bool bHasSpatialFilter = false;
			bool bFilterSpatiallyLoaded = false;
			bool bHasHlodRelevantFilter = false;
			bool bFilterIncludeInHlod = false;
			bool bOnlyDirty = false;
			bool bHasBoundsFilter = false;
			FBox BoundsFilterBox(ForceInit);
			FString PropFilterPath;
			TSharedPtr<FJsonValue> PropFilterEquals;
			TArray<FString> IncludePropertyValues;
			int32 Offset = 0;
			int32 Limit = DefaultInspectLimit;

			if (Params.IsValid())
			{
				Params->TryGetStringField(TEXT("mapPath"), MapPath);
				Params->TryGetBoolField(TEXT("includeLoaded"), bIncludeLoaded);
				Params->TryGetBoolField(TEXT("includeUnloaded"), bIncludeUnloaded);
				Params->TryGetStringField(TEXT("classFilter"), ClassFilter);
				Params->TryGetStringField(TEXT("nameContains"), NameContains);
				Params->TryGetStringField(TEXT("labelContains"), LabelContains);
				Params->TryGetStringField(TEXT("folderPrefix"), FolderPrefix);
				Params->TryGetStringField(TEXT("dataLayer"), DataLayerFilter);
				Params->TryGetStringField(TEXT("hlodLayer"), HLODLayerFilter);
				Params->TryGetStringField(TEXT("runtimeGrid"), RuntimeGridFilter);
				if (Params->TryGetBoolField(TEXT("isSpatiallyLoaded"), bFilterSpatiallyLoaded))
				{
					bHasSpatialFilter = true;
				}
				if (Params->TryGetBoolField(TEXT("includeInHLOD"), bFilterIncludeInHlod))
				{
					bHasHlodRelevantFilter = true;
				}
				Params->TryGetBoolField(TEXT("onlyDirty"), bOnlyDirty);
				ReadOptionalStringArray(Params, TEXT("includePropertyValues"), IncludePropertyValues);

				const TSharedPtr<FJsonObject>* MinObj = nullptr;
				const TSharedPtr<FJsonObject>* MaxObj = nullptr;
				const bool bHasMin = Params->TryGetObjectField(TEXT("boundsMin"), MinObj) && MinObj != nullptr && MinObj->IsValid();
				const bool bHasMax = Params->TryGetObjectField(TEXT("boundsMax"), MaxObj) && MaxObj != nullptr && MaxObj->IsValid();
				if (bHasMin || bHasMax)
				{
					if (!bHasMin || !bHasMax)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("Both boundsMin and boundsMax are required when filtering by spatial bounds."));
					}
					FVector BMin = FVector::ZeroVector;
					FVector BMax = FVector::ZeroVector;
					FString VecErr;
					if (!ParseVectorJson(*MinObj, BMin, VecErr) || !ParseVectorJson(*MaxObj, BMax, VecErr))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), VecErr);
					}
					BoundsFilterBox = FBox(BMin.ComponentMin(BMax), BMin.ComponentMax(BMax));
					bHasBoundsFilter = true;
				}

				const TSharedPtr<FJsonObject>* PropFilterObj = nullptr;
				if (Params->TryGetObjectField(TEXT("propertyFilter"), PropFilterObj) && PropFilterObj != nullptr && PropFilterObj->IsValid())
				{
					if (!(*PropFilterObj)->TryGetStringField(TEXT("path"), PropFilterPath) || PropFilterPath.IsEmpty())
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("propertyFilter.path must be a non-empty property path."));
					}
					PropFilterEquals = (*PropFilterObj)->TryGetField(TEXT("equals"));
					if (!PropFilterEquals.IsValid())
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("propertyFilter.equals is required."));
					}
				}

				double Tmp = 0.0;
				if (Params->TryGetNumberField(TEXT("offset"), Tmp))
				{
					Offset = FMath::Max(0, static_cast<int32>(Tmp));
				}
				if (Params->TryGetNumberField(TEXT("limit"), Tmp))
				{
					Limit = FMath::Clamp(static_cast<int32>(Tmp), 1, MaxInspectLimit);
				}
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			// Pre-resolve DataLayer filter to match both Asset path and Instance FName/ShortName cleanly.
			TArray<FString> DataLayerFilterTokens;
			if (!DataLayerFilter.IsEmpty())
			{
				DataLayerFilterTokens.Add(DataLayerFilter);
				if (const UDataLayerInstance* ResolvedDl = ResolveDataLayerInstance(World, DataLayerFilter))
				{
					DataLayerFilterTokens.AddUnique(ResolvedDl->GetDataLayerFName().ToString());
					DataLayerFilterTokens.AddUnique(ResolvedDl->GetDataLayerShortName());
					DataLayerFilterTokens.AddUnique(ResolvedDl->GetDataLayerFullName());
					if (const UDataLayerAsset* Asset = ResolvedDl->GetAsset())
					{
						DataLayerFilterTokens.AddUnique(Asset->GetPathName());
						DataLayerFilterTokens.AddUnique(Asset->GetName());
					}
				}
			}

			auto MatchesDataLayerTokens = [&](const TArray<FString>& CandidateTokens) -> bool
			{
				if (DataLayerFilterTokens.IsEmpty())
				{
					return true;
				}
				for (const FString& Cand : CandidateTokens)
				{
					for (const FString& Wanted : DataLayerFilterTokens)
					{
						if (Cand.Equals(Wanted, ESearchCase::IgnoreCase) || Cand.Contains(Wanted, ESearchCase::IgnoreCase))
						{
							return true;
						}
					}
				}
				return false;
			};

			TSet<FGuid> SeenLoadedGuids;
			TArray<TSharedPtr<FJsonValue>> MatchedActors;
			int32 TotalMatched = 0;
			int32 LoadedMatched = 0;
			int32 UnloadedMatched = 0;

			UWorldPartition* WP = World->GetWorldPartition();

			// 1. Loaded actors across PersistentLevel and loaded streaming levels.
			if (bIncludeLoaded)
			{
				TArray<ULevel*> Levels;
				if (World->PersistentLevel != nullptr)
				{
					Levels.Add(World->PersistentLevel);
				}
				for (ULevel* Lvl : World->GetLevels())
				{
					if (Lvl != nullptr)
					{
						Levels.AddUnique(Lvl);
					}
				}

				for (ULevel* Level : Levels)
				{
					const FString LevelName = Level->GetPackage() != nullptr ? Level->GetPackage()->GetName() : FString();
					for (AActor* Actor : Level->Actors)
					{
						if (Actor == nullptr || !IsValid(Actor))
						{
							continue;
						}
#if WITH_EDITOR
						const FGuid ActorGuid = Actor->GetActorGuid();
						if (ActorGuid.IsValid())
						{
							SeenLoadedGuids.Add(ActorGuid);
						}
						const FString Label = Actor->GetActorLabel(false);
						const FString FolderStr = Actor->GetFolderPath().ToString();
						const bool bSpatiallyLoaded = Actor->GetIsSpatiallyLoaded();
						const FString GridStr = Actor->GetRuntimeGrid().ToString();
						const UHLODLayer* HlodLayer = Actor->GetHLODLayer();
						const FString HlodPath = HlodLayer != nullptr ? HlodLayer->GetPathName() : FString();
						const bool bIncludeInHlod = Actor->bEnableAutoLODGeneration != 0;
						const bool bIsExternal = Actor->IsPackageExternal();
#else
						const FGuid ActorGuid;
						const FString Label = Actor->GetName();
						const FString FolderStr;
						const bool bSpatiallyLoaded = false;
						const FString GridStr;
						const FString HlodPath;
						const bool bIncludeInHlod = true;
						const bool bIsExternal = false;
#endif
						const FString Name = Actor->GetName();
						const FString ClassName = Actor->GetClass()->GetName();
						const FString ClassPath = Actor->GetClass()->GetPathName();
						const UPackage* ActorPkg = Actor->GetPackage();
						const bool bDirty = ActorPkg != nullptr && ActorPkg->IsDirty();

						if (!MatchesClassFilter(ClassName, ClassPath, ClassFilter)) { continue; }
						if (!NameContains.IsEmpty() && !Name.Contains(NameContains, ESearchCase::IgnoreCase) && !Label.Contains(NameContains, ESearchCase::IgnoreCase)) { continue; }
						if (!LabelContains.IsEmpty() && !Label.Contains(LabelContains, ESearchCase::IgnoreCase)) { continue; }
						if (!FolderPrefix.IsEmpty() && !FolderStr.StartsWith(FolderPrefix, ESearchCase::IgnoreCase)) { continue; }
						if (bHasSpatialFilter && bSpatiallyLoaded != bFilterSpatiallyLoaded) { continue; }
						if (bHasHlodRelevantFilter && bIncludeInHlod != bFilterIncludeInHlod) { continue; }
						if (!RuntimeGridFilter.IsEmpty() && !GridStr.Equals(RuntimeGridFilter, ESearchCase::IgnoreCase)) { continue; }
						if (!MatchesHLODFilter(HlodPath, HLODLayerFilter)) { continue; }
						if (bOnlyDirty && !bDirty) { continue; }

						TArray<FString> DlDisplay, DlTokens;
						CollectActorDataLayerIdentifiers(Actor, DlDisplay, DlTokens);
						if (!MatchesDataLayerTokens(DlTokens)) { continue; }

						const FBox ActorBounds = Actor->GetComponentsBoundingBox(true);
						if (bHasBoundsFilter)
						{
							const FBox EffectiveBox = ActorBounds.IsValid ? ActorBounds : FBox(Actor->GetActorLocation(), Actor->GetActorLocation());
							if (!BoundsFilterBox.Intersect(EffectiveBox))
							{
								continue;
							}
						}

						if (!PropFilterPath.IsEmpty())
						{
							FResolvedPropertyTarget Target;
							FString ResErr;
							TSharedPtr<FJsonValue> ActualVal;
							if (!ResolveObjectPropertyPath(Actor, PropFilterPath, Target, ResErr)
								|| !ExportReflectedPropertyValue(Target.Property, Target.ValueAddress, ActualVal, ResErr)
								|| !JsonValuesMatch(ActualVal, PropFilterEquals))
							{
								continue;
							}
						}

						const int32 MatchIndex = TotalMatched++;
						++LoadedMatched;
						if (MatchIndex < Offset || MatchedActors.Num() >= Limit)
						{
							continue;
						}

						TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
						Item->SetStringField(TEXT("guid"), ActorGuid.IsValid() ? ActorGuid.ToString(EGuidFormats::DigitsWithHyphensLower) : FString());
						Item->SetStringField(TEXT("name"), Name);
						Item->SetStringField(TEXT("label"), Label);
						Item->SetStringField(TEXT("className"), ClassName);
						Item->SetStringField(TEXT("classPath"), ClassPath);
						Item->SetStringField(TEXT("actorPath"), Actor->GetPathName());
						Item->SetStringField(TEXT("levelPackage"), LevelName);
						Item->SetBoolField(TEXT("loaded"), true);
						Item->SetBoolField(TEXT("isExternal"), bIsExternal);
						Item->SetStringField(TEXT("packageName"), ActorPkg != nullptr ? ActorPkg->GetName() : FString());
						Item->SetBoolField(TEXT("packageDirty"), bDirty);
						Item->SetStringField(TEXT("folderPath"), FolderStr);
						Item->SetBoolField(TEXT("isSpatiallyLoaded"), bSpatiallyLoaded);
						Item->SetStringField(TEXT("runtimeGrid"), GridStr);
						Item->SetStringField(TEXT("hlodLayer"), HlodPath);
						Item->SetBoolField(TEXT("includeInHLOD"), bIncludeInHlod);
						Item->SetObjectField(TEXT("transform"), ExportTransformJson(Actor->GetActorTransform()));
						Item->SetObjectField(TEXT("bounds"), ExportBoxJson(ActorBounds));

						TArray<TSharedPtr<FJsonValue>> DlJson;
						for (const FString& D : DlDisplay)
						{
							DlJson.Add(MakeShared<FJsonValueString>(D));
						}
						Item->SetArrayField(TEXT("dataLayers"), DlJson);

						if (const UStaticMeshComponent* SmComp = Actor->FindComponentByClass<UStaticMeshComponent>())
						{
							if (const UStaticMesh* Mesh = SmComp->GetStaticMesh())
							{
								Item->SetStringField(TEXT("staticMesh"), Mesh->GetPathName());
							}
						}

						if (!IncludePropertyValues.IsEmpty())
						{
							Item->SetObjectField(
								TEXT("requestedProperties"),
								ExportObjectProperties(Actor, IncludePropertyValues, false, IncludePropertyValues.Num()));
						}

						MatchedActors.Add(MakeShared<FJsonValueObject>(Item));
					}
				}
			}

			// 2. Unloaded World Partition ActorDescInstances (skipped if propertyFilter or includeInHLOD requires loaded actor).
#if WITH_EDITOR
			if (bIncludeUnloaded && WP != nullptr && PropFilterPath.IsEmpty() && !bHasHlodRelevantFilter && !bOnlyDirty)
			{
				auto ProcessUnloadedActorDesc = [&](
					const FGuid& Guid,
					const FString& Name,
					const FString& Label,
					const FString& ClassPath,
					const FString& ActorSoftPath,
					const FString& ActorPackage,
					const FString& FolderStr,
					const bool bSpatiallyLoaded,
					const FString& GridStr,
					const FString& HlodPath,
					const FBox& Bounds,
					const TArray<FName>& DataLayerNames)
				{
					FString ClassName = ClassPath;
					int32 DotIdx = INDEX_NONE;
					if (ClassPath.FindLastChar(TEXT('.'), DotIdx))
					{
						ClassName = ClassPath.Mid(DotIdx + 1);
					}

					if (!MatchesClassFilter(ClassName, ClassPath, ClassFilter)) { return; }
					if (!NameContains.IsEmpty() && !Name.Contains(NameContains, ESearchCase::IgnoreCase) && !Label.Contains(NameContains, ESearchCase::IgnoreCase)) { return; }
					if (!LabelContains.IsEmpty() && !Label.Contains(LabelContains, ESearchCase::IgnoreCase)) { return; }
					if (!FolderPrefix.IsEmpty() && !FolderStr.StartsWith(FolderPrefix, ESearchCase::IgnoreCase)) { return; }
					if (bHasSpatialFilter && bSpatiallyLoaded != bFilterSpatiallyLoaded) { return; }
					if (!RuntimeGridFilter.IsEmpty() && !GridStr.Equals(RuntimeGridFilter, ESearchCase::IgnoreCase)) { return; }
					if (!MatchesHLODFilter(HlodPath, HLODLayerFilter)) { return; }
					if (bHasBoundsFilter && (!Bounds.IsValid || !BoundsFilterBox.Intersect(Bounds))) { return; }

					TArray<FString> DlTokens;
					for (const FName& DlName : DataLayerNames)
					{
						DlTokens.Add(DlName.ToString());
					}
					if (!MatchesDataLayerTokens(DlTokens)) { return; }

					const int32 MatchIndex = TotalMatched++;
					++UnloadedMatched;
					if (MatchIndex < Offset || MatchedActors.Num() >= Limit)
					{
						return;
					}

					TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
					Item->SetStringField(TEXT("guid"), Guid.ToString(EGuidFormats::DigitsWithHyphensLower));
					Item->SetStringField(TEXT("name"), Name);
					Item->SetStringField(TEXT("label"), Label);
					Item->SetStringField(TEXT("className"), ClassName);
					Item->SetStringField(TEXT("classPath"), ClassPath);
					Item->SetStringField(TEXT("actorPath"), ActorSoftPath);
					Item->SetBoolField(TEXT("loaded"), false);
					Item->SetBoolField(TEXT("isExternal"), true);
					Item->SetStringField(TEXT("packageName"), ActorPackage);
					Item->SetBoolField(TEXT("packageDirty"), false);
					Item->SetStringField(TEXT("folderPath"), FolderStr);
					Item->SetBoolField(TEXT("isSpatiallyLoaded"), bSpatiallyLoaded);
					Item->SetStringField(TEXT("runtimeGrid"), GridStr);
					Item->SetStringField(TEXT("hlodLayer"), HlodPath);
					Item->SetObjectField(TEXT("bounds"), ExportBoxJson(Bounds));

					TArray<TSharedPtr<FJsonValue>> DlJson;
					for (const FString& D : DlTokens)
					{
						DlJson.Add(MakeShared<FJsonValueString>(D));
					}
					Item->SetArrayField(TEXT("dataLayers"), DlJson);

					MatchedActors.Add(MakeShared<FJsonValueObject>(Item));
				};

				int32 IteratedUnloadedDescs = 0;
				if (WP->IsInitialized())
				{
					FWorldPartitionHelpers::ForEachActorDescInstance<AActor>(WP, [&](const FWorldPartitionActorDescInstance* Desc)
					{
						if (Desc == nullptr)
						{
							return true;
						}
						++IteratedUnloadedDescs;
						const FGuid Guid = Desc->GetGuid();
						if (SeenLoadedGuids.Contains(Guid))
						{
							return true;
						}
						const FString ClassPath = Desc->GetBaseClass().IsValid()
							? Desc->GetBaseClass().ToString()
							: (Desc->GetActorNativeClass() != nullptr ? Desc->GetActorNativeClass()->GetPathName() : FString());
						ProcessUnloadedActorDesc(
							Guid,
							Desc->GetActorNameString(),
							Desc->GetActorLabelString(),
							ClassPath,
							Desc->GetActorSoftPath().ToString(),
							Desc->GetActorPackage().ToString(),
							Desc->GetFolderPath().ToString(),
							Desc->GetIsSpatiallyLoaded(),
							Desc->GetRuntimeGrid().ToString(),
							Desc->GetHLODLayer().ToString(),
							Desc->GetRuntimeBounds(),
							Desc->GetDataLayers());
						return true;
					});
				}
				if ((!WP->IsInitialized() || (!bIsCurrent && IteratedUnloadedDescs == 0))
					&& World->GetPackage() != nullptr
					&& UActorDescContainerSubsystem::Get() != nullptr)
				{
					// Non-current WorldPartition map: ensure AssetRegistry knows about recently saved OFPA files,
					// then enumerate descriptors read-only via UActorDescContainerSubsystem.
					const FString WorldPkgStr = World->GetPackage()->GetName();
					IAssetRegistry& AR = FModuleManager::LoadModuleChecked<FAssetRegistryModule>(TEXT("AssetRegistry")).Get();
					const TArray<FString> ExtActorPaths = ULevel::GetExternalActorsPaths(WorldPkgStr);
					if (!ExtActorPaths.IsEmpty())
					{
						AR.ScanPathsSynchronous(ExtActorPaths, /*bForceRescan=*/ true);
					}
					UActorDescContainerSubsystem& ContainerSub = UActorDescContainerSubsystem::GetChecked();
					UActorDescContainer::FInitializeParams InitParams(World->GetPackage()->GetFName());
					InitParams.bShouldRegisterEditorDeletages = false;
					if (UActorDescContainer* Container = ContainerSub.RegisterContainer(InitParams))
					{
						ON_SCOPE_EXIT
						{
							ContainerSub.UnregisterContainer(Container);
						};
						for (FActorDescList::TConstIterator<AActor> It(Container); It; ++It)
						{
							const FWorldPartitionActorDesc* Desc = *It;
							if (Desc == nullptr)
							{
								continue;
							}
							const FGuid Guid = Desc->GetGuid();
							if (SeenLoadedGuids.Contains(Guid))
							{
								continue;
							}
							const FString ClassPath = Desc->GetBaseClass().IsValid()
								? Desc->GetBaseClass().ToString()
								: (Desc->GetActorNativeClass() != nullptr ? Desc->GetActorNativeClass()->GetPathName() : FString());
							ProcessUnloadedActorDesc(
								Guid,
								Desc->GetActorNameString(),
								Desc->GetActorLabelString(),
								ClassPath,
								Desc->GetActorSoftPath().ToString(),
								Desc->GetActorPackage().ToString(),
								Desc->GetFolderPath().ToString(),
								Desc->GetIsSpatiallyLoaded(),
								Desc->GetRuntimeGrid().ToString(),
								Desc->GetHLODLayer().ToString(),
								Desc->GetRuntimeBounds(),
								Desc->GetDataLayers());
						}
					}
				}
			}
#endif

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("query_actors"));
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetBoolField(TEXT("isCurrentEditorWorld"), bIsCurrent);
			Result->SetNumberField(TEXT("totalCount"), TotalMatched);
			Result->SetNumberField(TEXT("loadedMatchedCount"), LoadedMatched);
			Result->SetNumberField(TEXT("unloadedMatchedCount"), UnloadedMatched);
			Result->SetNumberField(TEXT("offset"), Offset);
			Result->SetNumberField(TEXT("limit"), Limit);
			Result->SetBoolField(TEXT("truncated"), Offset + MatchedActors.Num() < TotalMatched);
			Result->SetArrayField(TEXT("actors"), MatchedActors);
			OutResult = Result;
			return true;
		}

		bool HandleInspectActor(
			const TSharedPtr<FJsonObject>& Params,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			bool bLoadTemporarily = false;
			bool bIncludeAllProperties = false;
			bool bIncludeComponentProperties = false;
			FString TargetComponentName;
			TArray<FString> RequestedProps;
			TArray<FString> RequestedCompProps;

			if (Params.IsValid())
			{
				Params->TryGetStringField(TEXT("mapPath"), MapPath);
				Params->TryGetBoolField(TEXT("loadTemporarily"), bLoadTemporarily);
				Params->TryGetBoolField(TEXT("includeAllProperties"), bIncludeAllProperties);
				Params->TryGetBoolField(TEXT("includeComponentProperties"), bIncludeComponentProperties);
				Params->TryGetStringField(TEXT("componentName"), TargetComponentName);
				ReadOptionalStringArray(Params, TEXT("propertyNames"), RequestedProps);
				ReadOptionalStringArray(Params, TEXT("componentPropertyNames"), RequestedCompProps);
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			AActor* LoadedActor = nullptr;
			const FWorldPartitionActorDescInstance* Desc = nullptr;
			FString ResolveErr;
			if (!ResolveActorBySelector(World, Params, LoadedActor, Desc, ResolveErr))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-not-found"), ResolveErr);
			}

			// Strictly read-only temporary load via scoped FWorldPartitionReference (auto-released on scope exit).
			FWorldPartitionReference TempRef;
			bool bTemporarilyLoaded = false;
#if WITH_EDITOR
			if (LoadedActor == nullptr && Desc != nullptr && bLoadTemporarily)
			{
				if (UWorldPartition* WP = World->GetWorldPartition())
				{
					TempRef = FWorldPartitionReference(WP, Desc->GetGuid());
					if (TempRef.IsValid())
					{
						LoadedActor = TempRef.GetActor();
						bTemporarilyLoaded = (LoadedActor != nullptr);
					}
				}
			}
#endif

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("inspect_actor"));
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetBoolField(TEXT("isCurrentEditorWorld"), bIsCurrent);
			Result->SetBoolField(TEXT("loaded"), LoadedActor != nullptr);
			Result->SetBoolField(TEXT("temporarilyLoaded"), bTemporarilyLoaded);

			TSharedRef<FJsonObject> ActorObj = MakeShared<FJsonObject>();
			if (LoadedActor != nullptr)
			{
#if WITH_EDITOR
				const FGuid Guid = LoadedActor->GetActorGuid();
				ActorObj->SetStringField(TEXT("guid"), Guid.IsValid() ? Guid.ToString(EGuidFormats::DigitsWithHyphensLower) : FString());
				ActorObj->SetStringField(TEXT("label"), LoadedActor->GetActorLabel(false));
				ActorObj->SetStringField(TEXT("folderPath"), LoadedActor->GetFolderPath().ToString());
				ActorObj->SetBoolField(TEXT("isExternal"), LoadedActor->IsPackageExternal());
				ActorObj->SetBoolField(TEXT("isSpatiallyLoaded"), LoadedActor->GetIsSpatiallyLoaded());
				ActorObj->SetStringField(TEXT("runtimeGrid"), LoadedActor->GetRuntimeGrid().ToString());
				const UHLODLayer* Hlod = LoadedActor->GetHLODLayer();
				ActorObj->SetStringField(TEXT("hlodLayer"), Hlod != nullptr ? Hlod->GetPathName() : FString());
				ActorObj->SetBoolField(TEXT("includeInHLOD"), LoadedActor->bEnableAutoLODGeneration != 0);
				ActorObj->SetBoolField(TEXT("isHLODRelevant"), LoadedActor->IsHLODRelevant());
#endif
				ActorObj->SetStringField(TEXT("name"), LoadedActor->GetName());
				ActorObj->SetStringField(TEXT("className"), LoadedActor->GetClass()->GetName());
				ActorObj->SetStringField(TEXT("classPath"), LoadedActor->GetClass()->GetPathName());
				ActorObj->SetStringField(TEXT("actorPath"), LoadedActor->GetPathName());
				const UPackage* Pkg = LoadedActor->GetPackage();
				ActorObj->SetStringField(TEXT("packageName"), Pkg != nullptr ? Pkg->GetName() : FString());
				ActorObj->SetBoolField(TEXT("packageDirty"), Pkg != nullptr && Pkg->IsDirty());
				ActorObj->SetObjectField(TEXT("transform"), ExportTransformJson(LoadedActor->GetActorTransform()));
				ActorObj->SetObjectField(TEXT("bounds"), ExportBoxJson(LoadedActor->GetComponentsBoundingBox(true)));

				TArray<TSharedPtr<FJsonValue>> TagArr;
				for (const FName& Tag : LoadedActor->Tags)
				{
					TagArr.Add(MakeShared<FJsonValueString>(Tag.ToString()));
				}
				ActorObj->SetArrayField(TEXT("tags"), TagArr);

				TArray<FString> DlDisplay, DlTokens;
				CollectActorDataLayerIdentifiers(LoadedActor, DlDisplay, DlTokens);
				TArray<TSharedPtr<FJsonValue>> DlArr;
				for (const FString& D : DlDisplay)
				{
					DlArr.Add(MakeShared<FJsonValueString>(D));
				}
				ActorObj->SetArrayField(TEXT("dataLayers"), DlArr);

				if (bIncludeAllProperties || !RequestedProps.IsEmpty())
				{
					ActorObj->SetObjectField(
						TEXT("properties"),
						ExportObjectProperties(LoadedActor, RequestedProps, bIncludeAllProperties, 128));
				}

				TArray<UActorComponent*> Components;
				LoadedActor->GetComponents(Components);
				TArray<TSharedPtr<FJsonValue>> CompArr;
				for (const UActorComponent* Comp : Components)
				{
					if (Comp == nullptr)
					{
						continue;
					}
					if (!TargetComponentName.IsEmpty() && !Comp->GetName().Equals(TargetComponentName, ESearchCase::IgnoreCase))
					{
						continue;
					}
					const bool bIsRoot = (Comp == LoadedActor->GetRootComponent());
					const bool bExportCompProps = bIncludeComponentProperties || !TargetComponentName.IsEmpty();
					CompArr.Add(MakeShared<FJsonValueObject>(
						DescribeComponent(Comp, bIsRoot, bExportCompProps, RequestedCompProps)));
				}
				ActorObj->SetNumberField(TEXT("componentCount"), CompArr.Num());
				ActorObj->SetArrayField(TEXT("components"), CompArr);
			}
			else if (Desc != nullptr)
			{
				ActorObj->SetStringField(TEXT("guid"), Desc->GetGuid().ToString(EGuidFormats::DigitsWithHyphensLower));
				ActorObj->SetStringField(TEXT("name"), Desc->GetActorNameString());
				ActorObj->SetStringField(TEXT("label"), Desc->GetActorLabelString());
				ActorObj->SetStringField(TEXT("actorPath"), Desc->GetActorSoftPath().ToString());
				ActorObj->SetStringField(TEXT("classPath"), Desc->GetBaseClass().IsValid() ? Desc->GetBaseClass().ToString() : (Desc->GetActorNativeClass() != nullptr ? Desc->GetActorNativeClass()->GetPathName() : FString()));
				ActorObj->SetStringField(TEXT("packageName"), Desc->GetActorPackage().ToString());
				ActorObj->SetBoolField(TEXT("isExternal"), true);
				ActorObj->SetStringField(TEXT("folderPath"), Desc->GetFolderPath().ToString());
				ActorObj->SetBoolField(TEXT("isSpatiallyLoaded"), Desc->GetIsSpatiallyLoaded());
				ActorObj->SetStringField(TEXT("runtimeGrid"), Desc->GetRuntimeGrid().ToString());
				ActorObj->SetStringField(TEXT("hlodLayer"), Desc->GetHLODLayer().ToString());
				ActorObj->SetObjectField(TEXT("bounds"), ExportBoxJson(Desc->GetRuntimeBounds()));
				ActorObj->SetObjectField(TEXT("editorBounds"), ExportBoxJson(Desc->GetEditorBounds()));
				TArray<TSharedPtr<FJsonValue>> DlArr;
				for (const FName& DlName : Desc->GetDataLayers())
				{
					DlArr.Add(MakeShared<FJsonValueString>(DlName.ToString()));
				}
				ActorObj->SetArrayField(TEXT("dataLayers"), DlArr);
				ActorObj->SetNumberField(TEXT("componentCount"), 0);
				ActorObj->SetArrayField(TEXT("components"), TArray<TSharedPtr<FJsonValue>>());
			}

			Result->SetObjectField(TEXT("actor"), ActorObj);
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
		if (Action == TEXT("query_actors"))
		{
			return HandleQueryActors(Params, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("inspect_actor"))
		{
			return HandleInspectActor(Params, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("analyze_hlod"))
		{
			return UEAgentKitWorldHLODAnalyze::HandleAnalyzeHLOD(Params, OutResult, OutErrorCode, OutErrorMessage);
		}

		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("world-unsupported-action"),
			FString::Printf(TEXT("Unsupported editor.world.inspect action '%s'."), *Action));
	}
}
