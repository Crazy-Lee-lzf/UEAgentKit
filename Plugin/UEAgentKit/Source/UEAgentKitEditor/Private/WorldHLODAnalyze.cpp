#include "WorldHLODAnalyze.h"
#include "WorldEditCore.h"

#include "Components/InstancedStaticMeshComponent.h"
#include "Components/MeshComponent.h"
#include "Components/PrimitiveComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Engine/Brush.h"
#include "Engine/Level.h"
#include "Engine/Light.h"
#include "Engine/StaticMesh.h"
#include "Engine/Texture.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "GameFramework/Info.h"
#include "GameFramework/Volume.h"
#include "HAL/FileManager.h"
#include "LevelInstance/LevelInstanceActor.h"
#include "LevelInstance/LevelInstanceTypes.h"
#include "Materials/MaterialInterface.h"
#include "Misc/PackageName.h"
#include "Runtime/Launch/Resources/Version.h"
#include "StaticMeshResources.h"
#include "UObject/Package.h"
#include "UObject/UnrealType.h"
#include "WorldPartition/ActorDescContainerInstance.h"
#include "WorldPartition/DataLayer/WorldDataLayers.h"
#include "WorldPartition/HLOD/HLODActor.h"
#include "WorldPartition/HLOD/HLODActorDesc.h"
#include "WorldPartition/HLOD/HLODLayer.h"
#include "WorldPartition/HLOD/HLODSourceActors.h"
#include "WorldPartition/HLOD/HLODSourceActorsFromCell.h"
#include "WorldPartition/HLOD/HLODSourceActorsFromLevel.h"
#include "WorldPartition/HLOD/HLODStats.h"
#include "WorldPartition/LevelInstance/LevelInstanceActorDesc.h"
#include "WorldPartition/WorldPartition.h"
#include "WorldPartition/WorldPartitionActorContainerID.h"
#include "WorldPartition/WorldPartitionActorDescInstance.h"
#include "WorldPartition/WorldPartitionHandle.h"
#include "WorldPartition/WorldPartitionHelpers.h"
#include "WorldPartition/WorldPartitionMiniMap.h"

namespace UEAgentKitWorldHLODAnalyze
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

		bool IsNonVisualOrMetaActorClass(const UClass* NativeClass, const FString& ClassPath)
		{
			if (NativeClass != nullptr)
			{
				if (NativeClass->IsChildOf(AWorldPartitionHLOD::StaticClass())
					|| NativeClass->IsChildOf(AWorldDataLayers::StaticClass())
					|| NativeClass->IsChildOf(AWorldPartitionMiniMap::StaticClass())
					|| NativeClass->IsChildOf(ABrush::StaticClass())
					|| NativeClass->IsChildOf(AVolume::StaticClass())
					|| NativeClass->IsChildOf(AInfo::StaticClass())
					|| NativeClass->IsChildOf(ALight::StaticClass()))
				{
					return true;
				}
			}
			return ClassPath.Contains(TEXT("WorldPartitionHLOD"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("WorldDataLayers"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("WorldPartitionMiniMap"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("WorldSettings"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("PlayerStart"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("DirectionalLight"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("PointLight"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("SpotLight"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("RectLight"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("SkyLight"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("SkyAtmosphere"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("ExponentialHeightFog"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("VolumetricCloud"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("PostProcessVolume"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("PhysicsVolume"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("CameraActor"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("GameplayDebugger"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("ChaosDebugDraw"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("ReflectionCapture"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("NavData"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("RecastNavMesh"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("LevelBounds"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("Brush"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("Volume"), ESearchCase::IgnoreCase)
				|| ClassPath.Contains(TEXT("Trigger"), ESearchCase::IgnoreCase);
		}

		struct FGridCellMetric
		{
			int32 CellSize = 25600;
			FVector Origin = FVector::ZeroVector;
			bool bIs2D = true;
		};

		void ExtractGridMetricsFromWpJson(
			const TSharedRef<FJsonObject>& WpJson,
			TMap<FString, FGridCellMetric>& OutGrids,
			FGridCellMetric& OutDefault)
		{
			OutGrids.Reset();
			OutDefault = FGridCellMetric();

			const TArray<TSharedPtr<FJsonValue>>* PartArr = nullptr;
			if (WpJson->TryGetArrayField(TEXT("runtimePartitions"), PartArr) && PartArr != nullptr)
			{
				for (int32 i = 0; i < PartArr->Num(); ++i)
				{
					const TSharedPtr<FJsonObject> PartObj = (*PartArr)[i].IsValid() ? (*PartArr)[i]->AsObject() : nullptr;
					if (!PartObj.IsValid()) { continue; }
					FString Name;
					PartObj->TryGetStringField(TEXT("name"), Name);
					FGridCellMetric M;
					const TSharedPtr<FJsonObject>* MainLayer = nullptr;
					if (PartObj->TryGetObjectField(TEXT("mainLayer"), MainLayer) && MainLayer != nullptr && MainLayer->IsValid())
					{
						double Cs = 25600.0;
						if ((*MainLayer)->TryGetNumberField(TEXT("cellSize"), Cs))
						{
							M.CellSize = FMath::Max(100, static_cast<int32>(Cs));
						}
						const TSharedPtr<FJsonObject>* Orig = nullptr;
						if ((*MainLayer)->TryGetObjectField(TEXT("origin"), Orig) && Orig != nullptr && Orig->IsValid())
						{
							FString Ign;
							ParseVectorJson(*Orig, M.Origin, Ign);
						}
						(*MainLayer)->TryGetBoolField(TEXT("is2D"), M.bIs2D);
					}
					if (i == 0) { OutDefault = M; }
					if (!Name.IsEmpty()) { OutGrids.Add(Name, M); }
				}
			}
			else if (WpJson->TryGetArrayField(TEXT("grids"), PartArr) && PartArr != nullptr)
			{
				for (int32 i = 0; i < PartArr->Num(); ++i)
				{
					const TSharedPtr<FJsonObject> GridObj = (*PartArr)[i].IsValid() ? (*PartArr)[i]->AsObject() : nullptr;
					if (!GridObj.IsValid()) { continue; }
					FString Name;
					GridObj->TryGetStringField(TEXT("gridName"), Name);
					FGridCellMetric M;
					double Cs = 25600.0;
					if (GridObj->TryGetNumberField(TEXT("cellSize"), Cs))
					{
						M.CellSize = FMath::Max(100, static_cast<int32>(Cs));
					}
					M.bIs2D = true;
					if (i == 0) { OutDefault = M; }
					if (!Name.IsEmpty()) { OutGrids.Add(Name, M); }
				}
			}
		}

		FIntVector ComputeCellCoords(const FVector& Point, const FGridCellMetric& Metric)
		{
			const double Inv = 1.0 / static_cast<double>(FMath::Max(100, Metric.CellSize));
			const FVector Rel = Point - Metric.Origin;
			return FIntVector(
				FMath::FloorToInt(Rel.X * Inv),
				FMath::FloorToInt(Rel.Y * Inv),
				Metric.bIs2D ? 0 : FMath::FloorToInt(Rel.Z * Inv));
		}

		FString NormalizeGridLookupName(const FString& RawGrid)
		{
			FString Name = RawGrid;
			int32 ColonIdx = INDEX_NONE;
			if (Name.FindChar(TEXT(':'), ColonIdx))
			{
				Name = Name.Left(ColonIdx);
			}
			return Name;
		}

		int64 GetPackageDiskSizeBytes(const FString& PackageName)
		{
			if (PackageName.IsEmpty())
			{
				return 0;
			}
			FString Filename;
			if (FPackageName::TryConvertLongPackageNameToFilename(PackageName, Filename, FPackageName::GetAssetPackageExtension()))
			{
				const int64 Size = IFileManager::Get().FileSize(*Filename);
				if (Size >= 0)
				{
					return Size;
				}
			}
			return 0;
		}

		void AddStageDiagnostic(
			TMap<FString, TArray<TSharedPtr<FJsonValue>>>& StageMap,
			const FString& Stage,
			const TCHAR* Severity,
			const TCHAR* Code,
			const FString& Message,
			const FString& ActorOrAssetPath = FString())
		{
			TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
			Item->SetStringField(TEXT("severity"), Severity);
			Item->SetStringField(TEXT("code"), Code);
			Item->SetStringField(TEXT("message"), Message);
			if (!ActorOrAssetPath.IsEmpty())
			{
				Item->SetStringField(TEXT("target"), ActorOrAssetPath);
			}
			StageMap.FindOrAdd(Stage).Add(MakeShared<FJsonValueObject>(Item));
		}

		struct FSourceActorInfo
		{
			FGuid Guid;
			FString Name;
			FString Label;
			FString ActorPath;
			FString ClassPath;
			FString PackageName;
			FString RuntimeGrid;
			FString ExplicitHLODLayer;
			FString EffectiveHLODLayer;
			TArray<FString> DataLayers;
			FBox Bounds = FBox(ForceInit);
			bool bLoaded = false;
			bool bSpatiallyLoaded = false;
			bool bIncludeInHLOD = true;
			bool bIsLevelInstance = false;
			FString LevelInstanceWorldAsset;
			FString LevelInstanceMode;
		};

		struct FHLODActorAnalysis
		{
			FGuid Guid;
			FString Name;
			FString Label;
			FString ActorPath;
			FString PackageName;
			FString SourceHLODLayer;
			FString RuntimeGrid;
			FGuid SourceCellGuid;
			uint32 LODLevel = 0;
			double MinVisibleDistance = 0.0;
			TArray<FString> DataLayers;
			TArray<FGuid> ChildHLODGuids;
			FBox Bounds = FBox(ForceInit);
			bool bWasLoaded = false;
			bool bInspectedActorObject = false;

			// Source mappings
			FString SourceActorsType;
			FString SourceLevelPath;
			TArray<FGuid> SourceActorGuids;
			TArray<FString> SourceActorPaths;
			TSet<FString> SourceContainerPackages;
			TSet<FString> SourceRuntimeGrids;
			TArray<FString> StaleSourceRefs;

			// Mesh / Material / Texture / Size stats
			int64 VertexCount = 0;
			int64 TriangleCount = 0;
			int64 NaniteTriangleCount = 0;
			int64 InstanceCount = 0;
			int32 StaticMeshComponentCount = 0;
			int32 ValidMeshCount = 0;
			int32 MaterialCount = 0;
			int32 TextureCount = 0;
			int64 MeshMemoryBytes = 0;
			int64 TextureMemoryBytes = 0;
			int64 DiskSizeBytes = 0;
			int64 BuildTimeTotalMs = 0;
			TArray<FString> MeshPaths;
			TArray<FString> MaterialPaths;
			TArray<FString> MissingMeshOrMaterialRefs;
			TMap<FString, int64> RawStats;

			// Anomaly flags
			bool bIsEmptyShell = false;
			FString EmptyShellReason;
			bool bInvalidHLODLayer = false;
			bool bCrossCellMerge = false;
			FString CrossCellReason;
			int32 SpannedCellCount = 0;
		};
	}

	bool HandleAnalyzeHLOD(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		FString MapPath;
		FString FilterHLODLayer;
		FString FilterDataLayer;
		bool bInspectActorObjects = true;
		bool bIncludeSourceMappings = true;
		bool bIncludeCoverage = true;
		bool bIncludeResourceStats = true;
		double CrossCellThreshold = 1.5;
		int32 MaxInspectLoadCount = 128;
		int32 Offset = 0;
		int32 Limit = DefaultInspectLimit;

		if (Params.IsValid())
		{
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			Params->TryGetStringField(TEXT("hlodLayer"), FilterHLODLayer);
			Params->TryGetStringField(TEXT("dataLayer"), FilterDataLayer);
			Params->TryGetBoolField(TEXT("inspectActorObjects"), bInspectActorObjects);
			Params->TryGetBoolField(TEXT("includeSourceMappings"), bIncludeSourceMappings);
			Params->TryGetBoolField(TEXT("includeCoverage"), bIncludeCoverage);
			Params->TryGetBoolField(TEXT("includeResourceStats"), bIncludeResourceStats);
			double Tmp = 0.0;
			if (Params->TryGetNumberField(TEXT("crossCellThreshold"), Tmp) && Tmp >= 1.0 && Tmp <= 16.0)
			{
				CrossCellThreshold = Tmp;
			}
			if (Params->TryGetNumberField(TEXT("maxInspectLoadCount"), Tmp))
			{
				MaxInspectLoadCount = FMath::Clamp(static_cast<int32>(Tmp), 0, 500);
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

		TMap<FString, TArray<TSharedPtr<FJsonValue>>> StageDiagnostics;
		StageDiagnostics.Add(TEXT("Setup"), {});
		StageDiagnostics.Add(TEXT("Load"), {});
		StageDiagnostics.Add(TEXT("Gather"), {});
		StageDiagnostics.Add(TEXT("Filter"), {});
		StageDiagnostics.Add(TEXT("Build"), {});

		TSharedRef<FJsonObject> WpJson = DescribeWorldPartition(World);
		TMap<FString, FGridCellMetric> GridMetrics;
		FGridCellMetric DefaultGridMetric;
		ExtractGridMetricsFromWpJson(WpJson, GridMetrics, DefaultGridMetric);

		UWorldPartition* WP = World->GetWorldPartition();
		const bool bIsPartitioned = (WP != nullptr);
		FString DefaultHLODLayerPath;
		bool bStreamingEnabled = false;
		bool bSupportsHLODs = false;

		if (!bIsPartitioned)
		{
			AddStageDiagnostic(
				StageDiagnostics,
				TEXT("Setup"),
				TEXT("error"),
				TEXT("hlod-world-not-partitioned"),
				TEXT("Target map does not use World Partition; World Partition HLODs are unavailable."),
				World->GetPathName());
		}
		else
		{
			WpJson->TryGetBoolField(TEXT("enableStreaming"), bStreamingEnabled);
			WpJson->TryGetBoolField(TEXT("supportsHLODs"), bSupportsHLODs);
			WpJson->TryGetStringField(TEXT("defaultHLODLayer"), DefaultHLODLayerPath);

			if (!bSupportsHLODs)
			{
				AddStageDiagnostic(
					StageDiagnostics,
					TEXT("Setup"),
					TEXT("error"),
					TEXT("hlod-not-supported-by-hash"),
					TEXT("Active World Partition RuntimeHash reports SupportsHLODs=false."),
					World->GetPathName());
			}
			if (!bStreamingEnabled)
			{
				AddStageDiagnostic(
					StageDiagnostics,
					TEXT("Setup"),
					TEXT("warning"),
					TEXT("hlod-streaming-disabled"),
					TEXT("World Partition EnableStreaming is false; runtime HLOD streaming will not activate unless streaming is enabled."),
					World->GetPathName());
			}
			if (DefaultHLODLayerPath.IsEmpty())
			{
				AddStageDiagnostic(
					StageDiagnostics,
					TEXT("Setup"),
					TEXT("warning"),
					TEXT("hlod-no-default-layer"),
					TEXT("World Partition DefaultHLODLayer is unset; actors without an explicit HLODLayer override will not be gathered into HLODs."),
					World->GetPathName());
			}
			else
			{
				const UHLODLayer* DefLayer = LoadObject<UHLODLayer>(nullptr, *DefaultHLODLayerPath);
				if (DefLayer == nullptr)
				{
					AddStageDiagnostic(
						StageDiagnostics,
						TEXT("Setup"),
						TEXT("error"),
						TEXT("hlod-default-layer-missing"),
						FString::Printf(TEXT("Configured DefaultHLODLayer cannot be loaded: %s"), *DefaultHLODLayerPath),
						DefaultHLODLayerPath);
				}
				else
				{
					// Check parent chain for cycles and missing builder settings.
					TSet<const UHLODLayer*> SeenChain;
					const UHLODLayer* Cur = DefLayer;
					int32 Guard = 0;
					while (Cur != nullptr && Guard++ < 16)
					{
						if (SeenChain.Contains(Cur))
						{
							AddStageDiagnostic(
								StageDiagnostics,
								TEXT("Setup"),
								TEXT("error"),
								TEXT("hlod-parent-cycle"),
								FString::Printf(TEXT("Cyclic ParentLayer reference detected at %s."), *Cur->GetPathName()),
								Cur->GetPathName());
							break;
						}
						SeenChain.Add(Cur);
#if WITH_EDITOR
						if (Cur->GetHLODBuilderSettings() == nullptr)
						{
							AddStageDiagnostic(
								StageDiagnostics,
								TEXT("Setup"),
								TEXT("warning"),
								TEXT("hlod-missing-builder-settings"),
								FString::Printf(TEXT("HLODLayer '%s' has null HLODBuilderSettings."), *Cur->GetPathName()),
								Cur->GetPathName());
						}
						Cur = Cur->GetParentLayer();
#else
						Cur = nullptr;
#endif
					}
				}
			}

			// Verify HLODSetups on RuntimeHashSet
			const TArray<TSharedPtr<FJsonValue>>* PartArr = nullptr;
			if (WpJson->TryGetArrayField(TEXT("runtimePartitions"), PartArr) && PartArr != nullptr)
			{
				int32 TotalHlodSetups = 0;
				for (const TSharedPtr<FJsonValue>& V : *PartArr)
				{
					const TSharedPtr<FJsonObject> PObj = V.IsValid() ? V->AsObject() : nullptr;
					const TArray<TSharedPtr<FJsonValue>>* Setups = nullptr;
					if (PObj.IsValid() && PObj->TryGetArrayField(TEXT("hlodSetups"), Setups) && Setups != nullptr)
					{
						TotalHlodSetups += Setups->Num();
					}
				}
				if (TotalHlodSetups == 0)
				{
					AddStageDiagnostic(
						StageDiagnostics,
						TEXT("Setup"),
						TEXT("warning"),
						TEXT("hlod-no-runtime-partition-setups"),
						TEXT("RuntimeHashSet has 0 HLODSetups configured across RuntimePartitions."),
						World->GetPathName());
				}
			}
		}

		// =========================================================================
		// 1. Gather all source actors & all HLOD actors (loaded + unloaded WP descs)
		// =========================================================================
		TMap<FGuid, FSourceActorInfo> SourceActorsByGuid;
		TMap<FString, FGuid> SourceGuidByPath;
		TArray<FHLODActorAnalysis> HLODEntries;
		TSet<FGuid> SeenHLODGuids;
		TSet<FGuid> SeenSourceGuids;

		int32 TotalNonSpatialSourceActors = 0;
		int32 TotalHlodExcludedLoadedActors = 0;
		int32 StandaloneLevelInstanceCount = 0;

		auto RegisterLoadedSourceActor = [&](AActor* Actor)
		{
			if (Actor == nullptr || !IsValid(Actor)) { return; }
			if (Actor->IsA<AWorldPartitionHLOD>()) { return; }
#if WITH_EDITOR
			const FGuid Guid = Actor->GetActorGuid();
			if (Guid.IsValid() && SeenSourceGuids.Contains(Guid)) { return; }
			if (Guid.IsValid()) { SeenSourceGuids.Add(Guid); }
#else
			const FGuid Guid;
#endif
			const FString ClassPath = Actor->GetClass()->GetPathName();
			if (IsNonVisualOrMetaActorClass(Actor->GetClass(), ClassPath)) { return; }

			FSourceActorInfo Info;
			Info.Guid = Guid;
			Info.Name = Actor->GetName();
			Info.ActorPath = Actor->GetPathName();
			Info.ClassPath = ClassPath;
			Info.PackageName = Actor->GetPackage() ? Actor->GetPackage()->GetName() : FString();
			Info.Bounds = Actor->GetComponentsBoundingBox(true);
			Info.bLoaded = true;
#if WITH_EDITOR
			Info.Label = Actor->GetActorLabel(false);
			Info.RuntimeGrid = Actor->GetRuntimeGrid().ToString();
			Info.bSpatiallyLoaded = Actor->GetIsSpatiallyLoaded();
			Info.bIncludeInHLOD = (Actor->bEnableAutoLODGeneration != 0);
			if (const UHLODLayer* H = Actor->GetHLODLayer())
			{
				Info.ExplicitHLODLayer = H->GetPathName();
			}
			for (const UDataLayerInstance* Inst : Actor->GetDataLayerInstancesForLevel())
			{
				if (Inst != nullptr)
				{
					Info.DataLayers.AddUnique(Inst->GetDataLayerShortName());
				}
			}
#endif
			Info.EffectiveHLODLayer = !Info.ExplicitHLODLayer.IsEmpty() ? Info.ExplicitHLODLayer : DefaultHLODLayerPath;

			if (const ALevelInstance* LI = Cast<ALevelInstance>(Actor))
			{
				Info.bIsLevelInstance = true;
				Info.LevelInstanceWorldAsset = LI->GetWorldAsset().ToSoftObjectPath().ToString();
				if (const FEnumProperty* BehProp = FindFProperty<FEnumProperty>(ALevelInstance::StaticClass(), TEXT("DesiredRuntimeBehavior")))
				{
					const int64 RawVal = BehProp->GetUnderlyingProperty()->GetSignedIntPropertyValue(BehProp->ContainerPtrToValuePtr<void>(LI));
					const ELevelInstanceRuntimeBehavior Beh = static_cast<ELevelInstanceRuntimeBehavior>(RawVal);
					Info.LevelInstanceMode = (Beh == ELevelInstanceRuntimeBehavior::LevelStreaming) ? TEXT("Standalone") : TEXT("Embedded");
					if (Beh == ELevelInstanceRuntimeBehavior::LevelStreaming)
					{
						++StandaloneLevelInstanceCount;
					}
				}
			}

			if (!Info.bSpatiallyLoaded) { ++TotalNonSpatialSourceActors; }
			if (!Info.bIncludeInHLOD) { ++TotalHlodExcludedLoadedActors; }

			if (Guid.IsValid())
			{
				SourceActorsByGuid.Add(Guid, Info);
				SourceGuidByPath.Add(Info.ActorPath.ToLower(), Guid);
			}
		};

		auto RegisterLoadedHLODActor = [&](AWorldPartitionHLOD* HLODActor, const FHLODActorDesc* HLODDesc, const FWorldPartitionActorDescInstance* DescInst)
		{
			if (HLODActor == nullptr && DescInst == nullptr) { return; }
#if WITH_EDITOR
			const FGuid Guid = (HLODActor != nullptr) ? HLODActor->GetActorGuid() : DescInst->GetGuid();
#else
			const FGuid Guid;
#endif
			if (Guid.IsValid() && SeenHLODGuids.Contains(Guid)) { return; }
			if (Guid.IsValid()) { SeenHLODGuids.Add(Guid); }

			FHLODActorAnalysis Entry;
			Entry.Guid = Guid;
			Entry.bWasLoaded = (HLODActor != nullptr);

			if (DescInst != nullptr)
			{
				Entry.Name = DescInst->GetActorNameString();
				Entry.Label = DescInst->GetActorLabelString();
				Entry.ActorPath = DescInst->GetActorSoftPath().ToString();
				Entry.PackageName = DescInst->GetActorPackage().ToString();
				Entry.RuntimeGrid = DescInst->GetRuntimeGrid().ToString();
				Entry.Bounds = DescInst->GetRuntimeBounds();
				for (const FName& DlName : DescInst->GetDataLayers())
				{
					Entry.DataLayers.AddUnique(DlName.ToString());
				}
			}
			if (HLODDesc != nullptr)
			{
				Entry.SourceHLODLayer = HLODDesc->GetSourceHLODLayer().ToString();
				Entry.ChildHLODGuids = HLODDesc->GetChildHLODActors();
				for (const TPair<FName, int64>& StatPair : HLODDesc->GetStats())
				{
					Entry.RawStats.Add(StatPair.Key.ToString(), StatPair.Value);
				}
			}
			if (HLODActor != nullptr)
			{
				Entry.Name = HLODActor->GetName();
				Entry.ActorPath = HLODActor->GetPathName();
				if (HLODActor->GetPackage() != nullptr)
				{
					Entry.PackageName = HLODActor->GetPackage()->GetName();
				}
#if WITH_EDITOR
				Entry.Label = HLODActor->GetActorLabel(false);
				Entry.RuntimeGrid = HLODActor->GetRuntimeGrid().ToString();
				Entry.SourceCellGuid = HLODActor->GetSourceCellGuid();
				Entry.LODLevel = HLODActor->GetLODLevel();
				Entry.MinVisibleDistance = HLODActor->GetMinVisibleDistance();
				const FBox HlodB = HLODActor->GetHLODBounds();
				if (HlodB.IsValid)
				{
					Entry.Bounds = HlodB;
				}
				else if (!Entry.Bounds.IsValid)
				{
					Entry.Bounds = HLODActor->GetComponentsBoundingBox(true);
				}
				if (const UWorldPartitionHLODSourceActors* SrcActors = HLODActor->GetSourceActors())
				{
					if (const UHLODLayer* SrcLayer = SrcActors->GetHLODLayer())
					{
						Entry.SourceHLODLayer = SrcLayer->GetPathName();
					}
				}
				for (const UDataLayerInstance* Inst : HLODActor->GetDataLayerInstancesForLevel())
				{
					if (Inst != nullptr)
					{
						Entry.DataLayers.AddUnique(Inst->GetDataLayerShortName());
					}
				}
#endif
			}

			// Apply optional layer / datalayer filters
			if (!FilterHLODLayer.IsEmpty()
				&& !Entry.SourceHLODLayer.Contains(FilterHLODLayer, ESearchCase::IgnoreCase))
			{
				return;
			}
			if (!FilterDataLayer.IsEmpty())
			{
				bool bDlMatch = false;
				for (const FString& D : Entry.DataLayers)
				{
					if (D.Contains(FilterDataLayer, ESearchCase::IgnoreCase))
					{
						bDlMatch = true;
						break;
					}
				}
				if (!bDlMatch) { return; }
			}

			HLODEntries.Add(MoveTemp(Entry));
		};

		// Pass A: Loaded actors in PersistentLevel + streaming levels
		for (ULevel* Level : World->GetLevels())
		{
			if (Level == nullptr) { continue; }
			for (AActor* Actor : Level->Actors)
			{
				if (Actor == nullptr || !IsValid(Actor)) { continue; }
				if (AWorldPartitionHLOD* HLODActor = Cast<AWorldPartitionHLOD>(Actor))
				{
					const FWorldPartitionActorDescInstance* DescInst = nullptr;
					const FHLODActorDesc* HLODDesc = nullptr;
#if WITH_EDITOR
					if (WP != nullptr && WP->IsInitialized() && HLODActor->GetActorGuid().IsValid())
					{
						DescInst = WP->GetActorDescInstance(HLODActor->GetActorGuid());
						if (DescInst != nullptr && DescInst->GetActorDesc() != nullptr)
						{
							HLODDesc = static_cast<const FHLODActorDesc*>(DescInst->GetActorDesc());
						}
					}
#endif
					RegisterLoadedHLODActor(HLODActor, HLODDesc, DescInst);
				}
				else
				{
					RegisterLoadedSourceActor(Actor);
				}
			}
		}

		// Pass B: Unloaded WP ActorDescInstances (both HLOD actors and source actors)
#if WITH_EDITOR
		if (WP != nullptr && WP->IsInitialized())
		{
			FWorldPartitionHelpers::ForEachActorDescInstance<AActor>(WP, [&](const FWorldPartitionActorDescInstance* Desc)
			{
				if (Desc == nullptr) { return true; }
				const UClass* NativeClass = Desc->GetActorNativeClass();
				const FString ClassPath = Desc->GetBaseClass().IsValid()
					? Desc->GetBaseClass().ToString()
					: (NativeClass != nullptr ? NativeClass->GetPathName() : FString());

				if (NativeClass != nullptr && NativeClass->IsChildOf(AWorldPartitionHLOD::StaticClass()))
				{
					const FHLODActorDesc* HLODDesc = static_cast<const FHLODActorDesc*>(Desc->GetActorDesc());
					AWorldPartitionHLOD* LoadedHlod = Cast<AWorldPartitionHLOD>(Desc->GetActor());
					RegisterLoadedHLODActor(LoadedHlod, HLODDesc, Desc);
					return true;
				}

				if (SeenSourceGuids.Contains(Desc->GetGuid())) { return true; }
				if (IsNonVisualOrMetaActorClass(NativeClass, ClassPath)) { return true; }

				SeenSourceGuids.Add(Desc->GetGuid());
				FSourceActorInfo Info;
				Info.Guid = Desc->GetGuid();
				Info.Name = Desc->GetActorNameString();
				Info.Label = Desc->GetActorLabelString();
				Info.ActorPath = Desc->GetActorSoftPath().ToString();
				Info.ClassPath = ClassPath;
				Info.PackageName = Desc->GetActorPackage().ToString();
				Info.RuntimeGrid = Desc->GetRuntimeGrid().ToString();
				Info.ExplicitHLODLayer = Desc->GetHLODLayer().ToString();
				Info.EffectiveHLODLayer = !Info.ExplicitHLODLayer.IsEmpty() ? Info.ExplicitHLODLayer : DefaultHLODLayerPath;
				Info.Bounds = Desc->GetRuntimeBounds();
				Info.bLoaded = Desc->IsLoaded(false);
				Info.bSpatiallyLoaded = Desc->GetIsSpatiallyLoaded();
				Info.bIncludeInHLOD = (Desc->GetActorDesc() != nullptr) ? Desc->GetActorDesc()->GetActorIsHLODRelevant() : true;
				for (const FName& DlN : Desc->GetDataLayers())
				{
					Info.DataLayers.AddUnique(DlN.ToString());
				}
				if (NativeClass != nullptr && NativeClass->IsChildOf(ALevelInstance::StaticClass()))
				{
					Info.bIsLevelInstance = true;
					const FLevelInstanceActorDesc* LIDesc = static_cast<const FLevelInstanceActorDesc*>(Desc->GetActorDesc());
					if (LIDesc != nullptr)
					{
						Info.LevelInstanceWorldAsset = LIDesc->GetChildContainerPackage().ToString();
						Info.LevelInstanceMode = (LIDesc->GetDesiredRuntimeBehavior() == ELevelInstanceRuntimeBehavior::LevelStreaming)
							? TEXT("Standalone")
							: TEXT("Embedded");
						if (LIDesc->GetDesiredRuntimeBehavior() == ELevelInstanceRuntimeBehavior::LevelStreaming)
						{
							++StandaloneLevelInstanceCount;
						}
					}
				}
				if (!Info.bSpatiallyLoaded) { ++TotalNonSpatialSourceActors; }
				SourceActorsByGuid.Add(Info.Guid, Info);
				SourceGuidByPath.Add(Info.ActorPath.ToLower(), Info.Guid);
				return true;
			});

			// Pass B2: Recursively index Embedded (Partitioned) LevelInstance child container actors so
			// container HLOD source mappings resolve cleanly by combined FActorContainerID::GetActorGuid.
			TFunction<void(const UActorDescContainerInstance*, int32)> IndexEmbeddedChildContainers;
			IndexEmbeddedChildContainers = [&](const UActorDescContainerInstance* ParentContainerInst, int32 Depth)
			{
				if (ParentContainerInst == nullptr || Depth >= 8)
				{
					return;
				}
				for (const TPair<FGuid, TObjectPtr<UActorDescContainerInstance>>& ChildPair : ParentContainerInst->GetChildContainerInstances())
				{
					const UActorDescContainerInstance* ChildContainerInst = ChildPair.Value.Get();
					if (ChildContainerInst == nullptr)
					{
						continue;
					}
					// Skip Standalone (LevelStreaming) LevelInstances; they build their own HLODs inside the child map.
					if (const FWorldPartitionActorDescInstance* OwnerDesc = ParentContainerInst->GetActorDescInstance(ChildPair.Key))
					{
						if (const FLevelInstanceActorDesc* OwnerLIDesc = static_cast<const FLevelInstanceActorDesc*>(OwnerDesc->GetActorDesc()))
						{
							if (OwnerDesc->GetActorNativeClass() != nullptr
								&& OwnerDesc->GetActorNativeClass()->IsChildOf(ALevelInstance::StaticClass())
								&& OwnerLIDesc->GetDesiredRuntimeBehavior() == ELevelInstanceRuntimeBehavior::LevelStreaming)
							{
								continue;
							}
						}
					}

					const FActorContainerID& ChildContainerID = ChildContainerInst->GetContainerID();
					const FTransform& ChildTransform = ChildContainerInst->GetTransform();
					for (UActorDescContainerInstance::TConstIterator<AActor> It(ChildContainerInst); It; ++It)
					{
						const FWorldPartitionActorDescInstance* ChildDesc = *It;
						if (ChildDesc == nullptr)
						{
							continue;
						}
						const UClass* ChildNativeClass = ChildDesc->GetActorNativeClass();
						if (ChildNativeClass != nullptr && ChildNativeClass->IsChildOf(AWorldPartitionHLOD::StaticClass()))
						{
							continue;
						}
						const FString ChildClassPath = ChildDesc->GetBaseClass().IsValid()
							? ChildDesc->GetBaseClass().ToString()
							: (ChildNativeClass != nullptr ? ChildNativeClass->GetPathName() : FString());
						if (IsNonVisualOrMetaActorClass(ChildNativeClass, ChildClassPath))
						{
							continue;
						}

						const FGuid CombinedGuid = ChildContainerID.GetActorGuid(ChildDesc->GetGuid());
						if (!CombinedGuid.IsValid() || SeenSourceGuids.Contains(CombinedGuid))
						{
							continue;
						}
						SeenSourceGuids.Add(CombinedGuid);

						FSourceActorInfo Info;
						Info.Guid = CombinedGuid;
						Info.Name = ChildDesc->GetActorNameString();
						Info.Label = ChildDesc->GetActorLabelString();
						Info.ActorPath = ChildDesc->GetActorSoftPath().ToString();
						Info.ClassPath = ChildClassPath;
						Info.PackageName = ChildDesc->GetActorPackage().ToString();
						Info.RuntimeGrid = ChildDesc->GetRuntimeGrid().ToString();
						Info.ExplicitHLODLayer = ChildDesc->GetHLODLayer().ToString();
						Info.EffectiveHLODLayer = !Info.ExplicitHLODLayer.IsEmpty() ? Info.ExplicitHLODLayer : DefaultHLODLayerPath;
						const FBox LocalBounds = ChildDesc->GetRuntimeBounds();
						Info.Bounds = LocalBounds.IsValid ? LocalBounds.TransformBy(ChildTransform) : LocalBounds;
						Info.bLoaded = ChildDesc->IsLoaded(false);
						Info.bSpatiallyLoaded = ChildDesc->GetIsSpatiallyLoaded();
						Info.bIncludeInHLOD = (ChildDesc->GetActorDesc() != nullptr) ? ChildDesc->GetActorDesc()->GetActorIsHLODRelevant() : true;
						for (const FName& DlN : ChildDesc->GetDataLayers())
						{
							Info.DataLayers.AddUnique(DlN.ToString());
						}
						if (ChildNativeClass != nullptr && ChildNativeClass->IsChildOf(ALevelInstance::StaticClass()))
						{
							Info.bIsLevelInstance = true;
							if (const FLevelInstanceActorDesc* SubLI = static_cast<const FLevelInstanceActorDesc*>(ChildDesc->GetActorDesc()))
							{
								Info.LevelInstanceWorldAsset = SubLI->GetChildContainerPackage().ToString();
								Info.LevelInstanceMode = (SubLI->GetDesiredRuntimeBehavior() == ELevelInstanceRuntimeBehavior::LevelStreaming)
									? TEXT("Standalone")
									: TEXT("Embedded");
							}
						}
						if (!Info.bSpatiallyLoaded) { ++TotalNonSpatialSourceActors; }
						SourceActorsByGuid.Add(Info.Guid, Info);
						if (!Info.ActorPath.IsEmpty())
						{
							SourceGuidByPath.FindOrAdd(Info.ActorPath.ToLower()) = Info.Guid;
						}
					}

					IndexEmbeddedChildContainers(ChildContainerInst, Depth + 1);
				}
			};
			IndexEmbeddedChildContainers(WP->GetActorDescContainerInstance(), 0);
		}
#endif

		// =========================================================================
		// 2. Deep per-HLOD inspection (source mappings, meshes, materials, textures, anomalies)
		// =========================================================================
		TSet<FGuid> CoveredSourceGuids;
		TSet<FString> UniqueMaterials;
		TSet<FString> UniqueTextures;
		TMap<FString, TArray<int32>> DuplicateKeyToIndices; // key = SourceCellGuid + "|" + SourceHLODLayer

		int64 AggregateVertices = 0;
		int64 AggregateTriangles = 0;
		int64 AggregateNaniteTriangles = 0;
		int64 AggregateMeshMemoryBytes = 0;
		int64 AggregateTextureMemoryBytes = 0;
		int64 AggregateDiskSizeBytes = 0;
		int32 LoadedForInspectionCount = 0;

		for (int32 EntryIdx = 0; EntryIdx < HLODEntries.Num(); ++EntryIdx)
		{
			FHLODActorAnalysis& Entry = HLODEntries[EntryIdx];

			// Populate baseline metrics from FHLODActorDesc::GetStats()
			auto GetStatVal = [&](const FName& Key) -> int64
			{
				const int64* Found = Entry.RawStats.Find(Key.ToString());
				return Found != nullptr ? *Found : 0;
			};
			Entry.VertexCount = GetStatVal(FWorldPartitionHLODStats::MeshVertexCount);
			Entry.TriangleCount = GetStatVal(FWorldPartitionHLODStats::MeshTriangleCount);
			Entry.NaniteTriangleCount = GetStatVal(FWorldPartitionHLODStats::MeshNaniteTriangleCount);
			Entry.InstanceCount = GetStatVal(FWorldPartitionHLODStats::MeshInstanceCount);
			Entry.MeshMemoryBytes = GetStatVal(FWorldPartitionHLODStats::MemoryMeshResourceSizeBytes);
			Entry.TextureMemoryBytes = GetStatVal(FWorldPartitionHLODStats::MemoryTexturesResourceSizeBytes);
			Entry.DiskSizeBytes = GetStatVal(FWorldPartitionHLODStats::MemoryDiskSizeBytes);
			Entry.BuildTimeTotalMs = GetStatVal(FWorldPartitionHLODStats::BuildTimeTotalMilliseconds);
			if (Entry.DiskSizeBytes == 0)
			{
				Entry.DiskSizeBytes = GetPackageDiskSizeBytes(Entry.PackageName);
			}

			// Validate SourceHLODLayer reference
			if (!Entry.SourceHLODLayer.IsEmpty())
			{
				if (LoadObject<UHLODLayer>(nullptr, *Entry.SourceHLODLayer) == nullptr)
				{
					Entry.bInvalidHLODLayer = true;
				}
			}

			// Optional read-only temporary load of AWorldPartitionHLOD for full source actor & mesh inspection
			AWorldPartitionHLOD* LiveHlod = nullptr;
			FWorldPartitionReference TempRef;
			if (Entry.bWasLoaded)
			{
				for (ULevel* Lvl : World->GetLevels())
				{
					if (Lvl == nullptr) { continue; }
					for (AActor* A : Lvl->Actors)
					{
						if (AWorldPartitionHLOD* H = Cast<AWorldPartitionHLOD>(A))
						{
#if WITH_EDITOR
							if (H->GetActorGuid() == Entry.Guid || H->GetPathName() == Entry.ActorPath)
							{
								LiveHlod = H;
								break;
							}
#endif
						}
					}
					if (LiveHlod != nullptr) { break; }
				}
			}
#if WITH_EDITOR
			else if (bInspectActorObjects && WP != nullptr && WP->IsInitialized()
				&& Entry.Guid.IsValid() && LoadedForInspectionCount < MaxInspectLoadCount)
			{
				TempRef = FWorldPartitionReference(WP, Entry.Guid);
				if (TempRef.IsValid())
				{
					LiveHlod = Cast<AWorldPartitionHLOD>(TempRef.GetActor());
					if (LiveHlod != nullptr)
					{
						++LoadedForInspectionCount;
					}
				}
				else
				{
					AddStageDiagnostic(
						StageDiagnostics,
						TEXT("Load"),
						TEXT("error"),
						TEXT("hlod-actor-load-failed"),
						FString::Printf(TEXT("Failed to load HLOD actor '%s' (%s) via FWorldPartitionReference."), *Entry.Label, *Entry.PackageName),
						Entry.ActorPath);
				}
			}
#endif

			if (LiveHlod != nullptr)
			{
				Entry.bInspectedActorObject = true;
#if WITH_EDITOR
				Entry.SourceCellGuid = LiveHlod->GetSourceCellGuid();
				Entry.LODLevel = LiveHlod->GetLODLevel();
				Entry.MinVisibleDistance = LiveHlod->GetMinVisibleDistance();
				if (LiveHlod->GetHLODBounds().IsValid)
				{
					Entry.Bounds = LiveHlod->GetHLODBounds();
				}

				// Inspect SourceActors mapping
				if (const UWorldPartitionHLODSourceActors* SrcActors = LiveHlod->GetSourceActors())
				{
					Entry.SourceActorsType = SrcActors->GetClass()->GetName();
					if (const UHLODLayer* SrcLayer = SrcActors->GetHLODLayer())
					{
						Entry.SourceHLODLayer = SrcLayer->GetPathName();
					}
					if (const UWorldPartitionHLODSourceActorsFromCell* FromCell = Cast<UWorldPartitionHLODSourceActorsFromCell>(SrcActors))
					{
						for (const FWorldPartitionRuntimeCellObjectMapping& Mapping : FromCell->GetActors())
						{
							const FGuid SrcGuid = Mapping.ActorInstanceGuid;
							const FString SrcPath = Mapping.Path.ToString();
							const FSourceActorInfo* FoundSrc = nullptr;
							FGuid ResolvedGuid = SrcGuid;

							if (SrcGuid.IsValid())
							{
								Entry.SourceActorGuids.AddUnique(SrcGuid);
								FoundSrc = SourceActorsByGuid.Find(SrcGuid);
								if (FoundSrc == nullptr && !Mapping.ContainerID.IsMainContainer())
								{
									const FGuid CombinedGuid = Mapping.ContainerID.GetActorGuid(SrcGuid);
									if (const FSourceActorInfo* ByCombined = SourceActorsByGuid.Find(CombinedGuid))
									{
										FoundSrc = ByCombined;
										ResolvedGuid = CombinedGuid;
									}
								}
							}
							if (FoundSrc == nullptr && !SrcPath.IsEmpty())
							{
								Entry.SourceActorPaths.AddUnique(SrcPath);
								if (const FGuid* ByPathGuid = SourceGuidByPath.Find(SrcPath.ToLower()))
								{
									FoundSrc = SourceActorsByGuid.Find(*ByPathGuid);
									if (FoundSrc != nullptr)
									{
										ResolvedGuid = *ByPathGuid;
									}
								}
							}

							if (FoundSrc != nullptr)
							{
								if (ResolvedGuid.IsValid())
								{
									CoveredSourceGuids.Add(ResolvedGuid);
								}
								if (!FoundSrc->RuntimeGrid.IsEmpty())
								{
									Entry.SourceRuntimeGrids.Add(FoundSrc->RuntimeGrid);
								}
							}
							else if (SrcGuid.IsValid() && SeenHLODGuids.Contains(SrcGuid))
							{
								// Multi-tier HLOD (e.g. L1 referencing L0 HLOD actors, or L2 referencing L1):
								// child HLOD actors are valid lower-tier inputs, not stale source references.
								Entry.ChildHLODGuids.AddUnique(SrcGuid);
							}
							else if (SrcGuid.IsValid())
							{
								CoveredSourceGuids.Add(SrcGuid);
								Entry.StaleSourceRefs.AddUnique(FString::Printf(TEXT("%s (%s)"), *SrcPath, *SrcGuid.ToString(EGuidFormats::DigitsWithHyphensLower)));
							}

							if (!Mapping.ContainerPackage.IsNone())
							{
								Entry.SourceContainerPackages.Add(Mapping.ContainerPackage.ToString());
							}
						}
					}
					else if (const UWorldPartitionHLODSourceActorsFromLevel* FromLevel = Cast<UWorldPartitionHLODSourceActorsFromLevel>(SrcActors))
					{
						Entry.SourceLevelPath = FromLevel->GetSourceLevel().ToSoftObjectPath().ToString();
					}
				}
#endif

				// Inspect generated StaticMeshComponents, materials & textures
				TArray<UStaticMeshComponent*> SmComps;
				LiveHlod->GetComponents(SmComps);
				Entry.StaticMeshComponentCount = SmComps.Num();

				int64 InspectedVerts = 0;
				int64 InspectedTris = 0;
				int64 InspectedInsts = 0;
				TSet<FString> EntryMaterials;
				TSet<FString> EntryTextures;
				int64 EntryTexMem = 0;
				int64 EntryMeshMem = 0;

				for (UStaticMeshComponent* SmComp : SmComps)
				{
					if (SmComp == nullptr) { continue; }
					UStaticMesh* Mesh = SmComp->GetStaticMesh();
					if (Mesh == nullptr)
					{
						Entry.MissingMeshOrMaterialRefs.Add(FString::Printf(TEXT("Component '%s' has null StaticMesh"), *SmComp->GetName()));
						continue;
					}
					++Entry.ValidMeshCount;
					Entry.MeshPaths.AddUnique(Mesh->GetPathName());

					int32 InstMul = 1;
					if (const UInstancedStaticMeshComponent* Ism = Cast<UInstancedStaticMeshComponent>(SmComp))
					{
						InstMul = FMath::Max(1, Ism->GetInstanceCount());
						InspectedInsts += Ism->GetInstanceCount();
					}

					if (const FStaticMeshRenderData* RD = Mesh->GetRenderData())
					{
						if (RD->LODResources.Num() > 0)
						{
							InspectedVerts += static_cast<int64>(RD->LODResources[0].GetNumVertices()) * InstMul;
							InspectedTris += static_cast<int64>(RD->LODResources[0].GetNumTriangles()) * InstMul;
						}
					}
					EntryMeshMem += Mesh->GetResourceSizeBytes(EResourceSizeMode::Exclusive);

					const int32 NumMats = SmComp->GetNumMaterials();
					for (int32 Slot = 0; Slot < NumMats; ++Slot)
					{
						UMaterialInterface* Mat = SmComp->GetMaterial(Slot);
						if (Mat == nullptr)
						{
							Entry.MissingMeshOrMaterialRefs.Add(FString::Printf(TEXT("Component '%s' slot %d has null Material"), *SmComp->GetName(), Slot));
							continue;
						}
						const FString MatPath = Mat->GetPathName();
						EntryMaterials.Add(MatPath);
						Entry.MaterialPaths.AddUnique(MatPath);
						UniqueMaterials.Add(MatPath);

						if (bIncludeResourceStats)
						{
							TArray<UTexture*> UsedTextures;
#if ENGINE_MAJOR_VERSION > 5 || (ENGINE_MAJOR_VERSION == 5 && ENGINE_MINOR_VERSION >= 7)
							Mat->GetUsedTextures(UsedTextures);
#else
							Mat->GetUsedTextures(UsedTextures, EMaterialQualityLevel::Num, true, ERHIFeatureLevel::Num, true);
#endif
							for (UTexture* Tex : UsedTextures)
							{
								if (Tex == nullptr) { continue; }
								const FString TexPath = Tex->GetPathName();
								if (!EntryTextures.Contains(TexPath))
								{
									EntryTextures.Add(TexPath);
									UniqueTextures.Add(TexPath);
									EntryTexMem += Tex->GetResourceSizeBytes(EResourceSizeMode::Exclusive);
								}
							}
						}
					}
				}

				if (Entry.VertexCount == 0 && InspectedVerts > 0) { Entry.VertexCount = InspectedVerts; }
				if (Entry.TriangleCount == 0 && InspectedTris > 0) { Entry.TriangleCount = InspectedTris; }
				if (Entry.InstanceCount == 0 && InspectedInsts > 0) { Entry.InstanceCount = InspectedInsts; }
				if (Entry.MeshMemoryBytes == 0 && EntryMeshMem > 0) { Entry.MeshMemoryBytes = EntryMeshMem; }
				if (Entry.TextureMemoryBytes == 0 && EntryTexMem > 0) { Entry.TextureMemoryBytes = EntryTexMem; }
				Entry.MaterialCount = EntryMaterials.Num();
				Entry.TextureCount = EntryTextures.Num();
			}

			// Empty shell detection
			const int64 EffectiveGeo = Entry.TriangleCount + Entry.NaniteTriangleCount + Entry.VertexCount;
			if (Entry.bInspectedActorObject)
			{
				if (Entry.ValidMeshCount == 0 && EffectiveGeo == 0)
				{
					Entry.bIsEmptyShell = true;
					Entry.EmptyShellReason = (Entry.StaticMeshComponentCount == 0)
						? TEXT("HLOD actor has 0 StaticMeshComponents and 0 triangles")
						: TEXT("HLOD actor components have null StaticMesh and 0 triangles");
				}
			}
			else if (EffectiveGeo == 0 && Entry.InstanceCount == 0 && Entry.RawStats.Num() > 0)
			{
				Entry.bIsEmptyShell = true;
				Entry.EmptyShellReason = TEXT("HLOD descriptor stats report 0 triangles, 0 vertices, and 0 instances");
			}

			// Duplicate proxy key
			if (Entry.SourceCellGuid.IsValid())
			{
				const FString DupKey = FString::Printf(TEXT("%s|%s"), *Entry.SourceCellGuid.ToString(EGuidFormats::DigitsWithHyphensLower), *Entry.SourceHLODLayer);
				DuplicateKeyToIndices.FindOrAdd(DupKey).Add(EntryIdx);
			}

			// Cross-cell / cross-tile merge detection
			const FString LookupGrid = NormalizeGridLookupName(Entry.RuntimeGrid);
			const FGridCellMetric* MetricPtr = GridMetrics.Find(LookupGrid);
			const FGridCellMetric& Metric = MetricPtr != nullptr ? *MetricPtr : DefaultGridMetric;
			if (Entry.Bounds.IsValid)
			{
				const FVector Size = Entry.Bounds.GetSize();
				const double MaxAllowed = static_cast<double>(Metric.CellSize) * CrossCellThreshold;
				const FIntVector MinC = ComputeCellCoords(Entry.Bounds.Min, Metric);
				const FIntVector MaxC = ComputeCellCoords(Entry.Bounds.Max, Metric);
				const int32 SpanX = FMath::Max(1, MaxC.X - MinC.X + 1);
				const int32 SpanY = FMath::Max(1, MaxC.Y - MinC.Y + 1);
				const int32 SpanZ = Metric.bIs2D ? 1 : FMath::Max(1, MaxC.Z - MinC.Z + 1);
				Entry.SpannedCellCount = SpanX * SpanY * SpanZ;

				if (Size.X > MaxAllowed || Size.Y > MaxAllowed)
				{
					Entry.bCrossCellMerge = true;
					Entry.CrossCellReason = FString::Printf(
						TEXT("HLOD bounds size (%.0f x %.0f) exceeds %.2fx cellSize (%d), spanning %d cell(s)."),
						Size.X,
						Size.Y,
						CrossCellThreshold,
						Metric.CellSize,
						Entry.SpannedCellCount);
				}
			}
			if (Entry.SourceContainerPackages.Num() > 1)
			{
				Entry.bCrossCellMerge = true;
				if (!Entry.CrossCellReason.IsEmpty()) { Entry.CrossCellReason += TEXT(" "); }
				Entry.CrossCellReason += FString::Printf(TEXT("Merges actors across %d LevelInstance/Container packages."), Entry.SourceContainerPackages.Num());
			}
			if (Entry.SourceRuntimeGrids.Num() > 1)
			{
				Entry.bCrossCellMerge = true;
				if (!Entry.CrossCellReason.IsEmpty()) { Entry.CrossCellReason += TEXT(" "); }
				Entry.CrossCellReason += FString::Printf(TEXT("Merges actors from %d distinct RuntimeGrids."), Entry.SourceRuntimeGrids.Num());
			}

			AggregateVertices += Entry.VertexCount;
			AggregateTriangles += Entry.TriangleCount;
			AggregateNaniteTriangles += Entry.NaniteTriangleCount;
			AggregateMeshMemoryBytes += Entry.MeshMemoryBytes;
			AggregateTextureMemoryBytes += Entry.TextureMemoryBytes;
			AggregateDiskSizeBytes += Entry.DiskSizeBytes;
		}

		// =========================================================================
		// 3. Collect anomalies & spatial coverage / missing regions
		// =========================================================================
		TArray<TSharedPtr<FJsonValue>> EmptyShellsJson;
		TArray<TSharedPtr<FJsonValue>> InvalidRefsJson;
		TArray<TSharedPtr<FJsonValue>> DuplicateProxiesJson;
		TArray<TSharedPtr<FJsonValue>> CrossCellMergesJson;

		for (const FHLODActorAnalysis& E : HLODEntries)
		{
			if (E.bIsEmptyShell)
			{
				TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
				Obj->SetStringField(TEXT("guid"), E.Guid.ToString(EGuidFormats::DigitsWithHyphensLower));
				Obj->SetStringField(TEXT("label"), E.Label);
				Obj->SetStringField(TEXT("actorPath"), E.ActorPath);
				Obj->SetStringField(TEXT("hlodLayer"), E.SourceHLODLayer);
				Obj->SetStringField(TEXT("reason"), E.EmptyShellReason);
				EmptyShellsJson.Add(MakeShared<FJsonValueObject>(Obj));
				AddStageDiagnostic(StageDiagnostics, TEXT("Build"), TEXT("warning"), TEXT("hlod-empty-shell"), E.EmptyShellReason, E.ActorPath);
			}
			if (E.bInvalidHLODLayer || !E.StaleSourceRefs.IsEmpty() || !E.MissingMeshOrMaterialRefs.IsEmpty())
			{
				TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
				Obj->SetStringField(TEXT("guid"), E.Guid.ToString(EGuidFormats::DigitsWithHyphensLower));
				Obj->SetStringField(TEXT("label"), E.Label);
				Obj->SetStringField(TEXT("actorPath"), E.ActorPath);
				Obj->SetBoolField(TEXT("invalidHLODLayer"), E.bInvalidHLODLayer);
				Obj->SetStringField(TEXT("hlodLayer"), E.SourceHLODLayer);
				TArray<TSharedPtr<FJsonValue>> StaleArr, MissingResArr;
				for (const FString& S : E.StaleSourceRefs) { StaleArr.Add(MakeShared<FJsonValueString>(S)); }
				for (const FString& M : E.MissingMeshOrMaterialRefs) { MissingResArr.Add(MakeShared<FJsonValueString>(M)); }
				Obj->SetArrayField(TEXT("staleSourceRefs"), StaleArr);
				Obj->SetArrayField(TEXT("missingMeshOrMaterialRefs"), MissingResArr);
				InvalidRefsJson.Add(MakeShared<FJsonValueObject>(Obj));
				AddStageDiagnostic(
					StageDiagnostics,
					TEXT("Build"),
					TEXT("error"),
					TEXT("hlod-invalid-references"),
					FString::Printf(TEXT("HLOD '%s' has invalid layer (%s), %d stale source ref(s), %d missing mesh/material ref(s)."),
						*E.Label, E.bInvalidHLODLayer ? TEXT("yes") : TEXT("no"), E.StaleSourceRefs.Num(), E.MissingMeshOrMaterialRefs.Num()),
					E.ActorPath);
			}
			if (E.bCrossCellMerge)
			{
				TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
				Obj->SetStringField(TEXT("guid"), E.Guid.ToString(EGuidFormats::DigitsWithHyphensLower));
				Obj->SetStringField(TEXT("label"), E.Label);
				Obj->SetStringField(TEXT("actorPath"), E.ActorPath);
				Obj->SetStringField(TEXT("hlodLayer"), E.SourceHLODLayer);
				Obj->SetNumberField(TEXT("spannedCellCount"), E.SpannedCellCount);
				Obj->SetStringField(TEXT("reason"), E.CrossCellReason);
				Obj->SetObjectField(TEXT("bounds"), ExportBoxJson(E.Bounds));
				CrossCellMergesJson.Add(MakeShared<FJsonValueObject>(Obj));
				AddStageDiagnostic(StageDiagnostics, TEXT("Build"), TEXT("warning"), TEXT("hlod-cross-cell-merge"), E.CrossCellReason, E.ActorPath);
			}
		}

		// Duplicate proxies: same (SourceCellGuid, SourceHLODLayer) OR near-identical bounds + same layer
		TSet<TPair<int32, int32>> ReportedDupPairs;
		for (const TPair<FString, TArray<int32>>& Pair : DuplicateKeyToIndices)
		{
			if (Pair.Value.Num() > 1)
			{
				TSharedRef<FJsonObject> DupObj = MakeShared<FJsonObject>();
				DupObj->SetStringField(TEXT("reason"), TEXT("Multiple HLOD actors share identical SourceCellGuid and SourceHLODLayer."));
				DupObj->SetStringField(TEXT("key"), Pair.Key);
				TArray<TSharedPtr<FJsonValue>> ActorsArr;
				for (int32 Idx : Pair.Value)
				{
					ActorsArr.Add(MakeShared<FJsonValueString>(HLODEntries[Idx].ActorPath));
				}
				DupObj->SetArrayField(TEXT("hlodActors"), ActorsArr);
				DuplicateProxiesJson.Add(MakeShared<FJsonValueObject>(DupObj));
				AddStageDiagnostic(
					StageDiagnostics,
					TEXT("Build"),
					TEXT("warning"),
					TEXT("hlod-duplicate-proxy"),
					FString::Printf(TEXT("%d HLOD actors share SourceCellGuid+Layer (%s)."), Pair.Value.Num(), *Pair.Key),
					HLODEntries[Pair.Value[0]].ActorPath);
			}
		}
		// Bounds overlap fallback when SourceCellGuid wasn't populated
		const int32 BoundsCheckCap = FMath::Min(HLODEntries.Num(), 256);
		for (int32 i = 0; i < BoundsCheckCap; ++i)
		{
			if (!HLODEntries[i].Bounds.IsValid || HLODEntries[i].SourceCellGuid.IsValid()) { continue; }
			for (int32 j = i + 1; j < BoundsCheckCap; ++j)
			{
				if (!HLODEntries[j].Bounds.IsValid || HLODEntries[j].SourceCellGuid.IsValid()) { continue; }
				if (!HLODEntries[i].SourceHLODLayer.Equals(HLODEntries[j].SourceHLODLayer, ESearchCase::IgnoreCase)) { continue; }
				if (HLODEntries[i].Bounds.Min.Equals(HLODEntries[j].Bounds.Min, 10.0)
					&& HLODEntries[i].Bounds.Max.Equals(HLODEntries[j].Bounds.Max, 10.0))
				{
					TSharedRef<FJsonObject> DupObj = MakeShared<FJsonObject>();
					DupObj->SetStringField(TEXT("reason"), TEXT("Multiple HLOD actors share identical bounds and SourceHLODLayer."));
					TArray<TSharedPtr<FJsonValue>> ActorsArr;
					ActorsArr.Add(MakeShared<FJsonValueString>(HLODEntries[i].ActorPath));
					ActorsArr.Add(MakeShared<FJsonValueString>(HLODEntries[j].ActorPath));
					DupObj->SetArrayField(TEXT("hlodActors"), ActorsArr);
					DuplicateProxiesJson.Add(MakeShared<FJsonValueObject>(DupObj));
				}
			}
		}

		// Coverage & missing regions calculation
		int32 ExpectedSourceCount = 0;
		int32 CoveredSourceCount = 0;
		int32 UncoveredNoLayerCount = 0;
		TArray<TSharedPtr<FJsonValue>> UncoveredActorsJson;
		struct FMissingRegionBucket
		{
			FString GridName;
			FIntVector Coords = FIntVector::ZeroValue;
			FBox Bounds = FBox(ForceInit);
			int32 UncoveredCount = 0;
			TArray<FString> SampleActors;
		};
		TMap<FString, FMissingRegionBucket> MissingRegions;

		if (bIncludeCoverage)
		{
			for (const TPair<FGuid, FSourceActorInfo>& Pair : SourceActorsByGuid)
			{
				const FSourceActorInfo& Src = Pair.Value;
				if (!Src.bSpatiallyLoaded || !Src.bIncludeInHLOD || Src.bIsLevelInstance)
				{
					continue;
				}
				if (!FilterDataLayer.IsEmpty())
				{
					bool bDlOk = false;
					for (const FString& D : Src.DataLayers)
					{
						if (D.Contains(FilterDataLayer, ESearchCase::IgnoreCase)) { bDlOk = true; break; }
					}
					if (!bDlOk) { continue; }
				}

				++ExpectedSourceCount;
				bool bIsCovered = CoveredSourceGuids.Contains(Src.Guid);
				if (!bIsCovered && HLODEntries.Num() > 0 && Src.Bounds.IsValid)
				{
					// Secondary spatial+layer fallback ONLY for HLOD actors that were NOT inspected in memory.
					for (const FHLODActorAnalysis& H : HLODEntries)
					{
						if (H.bInspectedActorObject || H.bIsEmptyShell) { continue; }
						if (H.Bounds.IsValid && H.Bounds.Intersect(Src.Bounds)
							&& (Src.EffectiveHLODLayer.IsEmpty() || H.SourceHLODLayer.Equals(Src.EffectiveHLODLayer, ESearchCase::IgnoreCase)))
						{
							bIsCovered = true;
							break;
						}
					}
				}

				if (bIsCovered)
				{
					++CoveredSourceCount;
				}
				else
				{
					FString Reason;
					if (Src.EffectiveHLODLayer.IsEmpty())
					{
						Reason = TEXT("missing-default-and-actor-hlod-layer");
						++UncoveredNoLayerCount;
					}
					else if (HLODEntries.IsEmpty())
					{
						Reason = TEXT("no-hlod-actors-built");
					}
					else
					{
						Reason = TEXT("source-actor-not-referenced-by-any-hlod");
					}

					if (UncoveredActorsJson.Num() < 200)
					{
						TSharedRef<FJsonObject> UObj = MakeShared<FJsonObject>();
						UObj->SetStringField(TEXT("guid"), Src.Guid.ToString(EGuidFormats::DigitsWithHyphensLower));
						UObj->SetStringField(TEXT("label"), Src.Label);
						UObj->SetStringField(TEXT("actorPath"), Src.ActorPath);
						UObj->SetStringField(TEXT("classPath"), Src.ClassPath);
						UObj->SetStringField(TEXT("runtimeGrid"), Src.RuntimeGrid);
						UObj->SetStringField(TEXT("effectiveHLODLayer"), Src.EffectiveHLODLayer);
						UObj->SetStringField(TEXT("reason"), Reason);
						UObj->SetObjectField(TEXT("bounds"), ExportBoxJson(Src.Bounds));
						UncoveredActorsJson.Add(MakeShared<FJsonValueObject>(UObj));
					}

					const FString LookupGrid = NormalizeGridLookupName(Src.RuntimeGrid);
					const FGridCellMetric* MPtr = GridMetrics.Find(LookupGrid);
					const FGridCellMetric& M = MPtr != nullptr ? *MPtr : DefaultGridMetric;
					const FVector Center = Src.Bounds.IsValid ? Src.Bounds.GetCenter() : FVector::ZeroVector;
					const FIntVector C = ComputeCellCoords(Center, M);
					const FString Key = FString::Printf(TEXT("%s|%d,%d,%d"), *LookupGrid, C.X, C.Y, C.Z);
					FMissingRegionBucket& B = MissingRegions.FindOrAdd(Key);
					if (B.UncoveredCount == 0)
					{
						B.GridName = LookupGrid.IsEmpty() || LookupGrid == TEXT("None") ? TEXT("MainGrid") : LookupGrid;
						B.Coords = C;
					}
					++B.UncoveredCount;
					if (Src.Bounds.IsValid) { B.Bounds += Src.Bounds; }
					if (B.SampleActors.Num() < 6) { B.SampleActors.Add(!Src.Label.IsEmpty() ? Src.Label : Src.Name); }
				}
			}
		}

		// Gather / Filter stage diagnostics
		if (UncoveredNoLayerCount > 0)
		{
			AddStageDiagnostic(
				StageDiagnostics,
				TEXT("Gather"),
				TEXT("warning"),
				TEXT("hlod-sources-without-layer"),
				FString::Printf(TEXT("%d spatially-loaded source actor(s) have neither an explicit HLODLayer nor a map DefaultHLODLayer."), UncoveredNoLayerCount));
		}
		if (StandaloneLevelInstanceCount > 0)
		{
			AddStageDiagnostic(
				StageDiagnostics,
				TEXT("Gather"),
				TEXT("info"),
				TEXT("hlod-standalone-level-instances"),
				FString::Printf(TEXT("Map contains %d Standalone LevelInstance(s); their HLODs must be built inside each child map rather than the parent container."), StandaloneLevelInstanceCount));
		}
		if (TotalHlodExcludedLoadedActors > 0)
		{
			AddStageDiagnostic(
				StageDiagnostics,
				TEXT("Filter"),
				TEXT("info"),
				TEXT("hlod-excluded-actors"),
				FString::Printf(TEXT("%d loaded source actor(s) have bEnableAutoLODGeneration=false (excluded from HLOD)."), TotalHlodExcludedLoadedActors));
		}
		if (TotalNonSpatialSourceActors > 0)
		{
			AddStageDiagnostic(
				StageDiagnostics,
				TEXT("Filter"),
				TEXT("info"),
				TEXT("hlod-non-spatially-loaded-actors"),
				FString::Printf(TEXT("%d source actor(s) have IsSpatiallyLoaded=false and remain always loaded (not replaced by HLOD cells)."), TotalNonSpatialSourceActors));
		}
		if (bIsPartitioned && HLODEntries.IsEmpty() && ExpectedSourceCount > 0)
		{
			AddStageDiagnostic(
				StageDiagnostics,
				TEXT("Build"),
				TEXT("warning"),
				TEXT("hlod-not-built"),
				FString::Printf(TEXT("0 AWorldPartitionHLOD actors found despite %d HLOD-eligible source actor(s). Run SetupHLODs + BuildHLODs."), ExpectedSourceCount),
				World->GetPathName());
		}

		// =========================================================================
		// 4. Assemble JSON response (bounded pagination for HLOD actors & missing regions)
		// =========================================================================
		TArray<TSharedPtr<FJsonValue>> HlodActorsJson;
		const int32 EndIdx = FMath::Min(HLODEntries.Num(), Offset + Limit);
		for (int32 i = Offset; i < EndIdx; ++i)
		{
			const FHLODActorAnalysis& E = HLODEntries[i];
			TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
			Item->SetStringField(TEXT("guid"), E.Guid.ToString(EGuidFormats::DigitsWithHyphensLower));
			Item->SetStringField(TEXT("name"), E.Name);
			Item->SetStringField(TEXT("label"), E.Label);
			Item->SetStringField(TEXT("actorPath"), E.ActorPath);
			Item->SetStringField(TEXT("packageName"), E.PackageName);
			Item->SetStringField(TEXT("hlodLayer"), E.SourceHLODLayer);
			Item->SetStringField(TEXT("runtimeGrid"), E.RuntimeGrid);
			Item->SetStringField(TEXT("sourceCellGuid"), E.SourceCellGuid.IsValid() ? E.SourceCellGuid.ToString(EGuidFormats::DigitsWithHyphensLower) : FString());
			Item->SetNumberField(TEXT("lodLevel"), static_cast<double>(E.LODLevel));
			Item->SetNumberField(TEXT("minVisibleDistance"), E.MinVisibleDistance);
			Item->SetBoolField(TEXT("wasLoaded"), E.bWasLoaded);
			Item->SetBoolField(TEXT("inspectedActorObject"), E.bInspectedActorObject);
			Item->SetObjectField(TEXT("bounds"), ExportBoxJson(E.Bounds));

			TArray<TSharedPtr<FJsonValue>> DlArr, ChildArr;
			for (const FString& D : E.DataLayers) { DlArr.Add(MakeShared<FJsonValueString>(D)); }
			for (const FGuid& CG : E.ChildHLODGuids) { ChildArr.Add(MakeShared<FJsonValueString>(CG.ToString(EGuidFormats::DigitsWithHyphensLower))); }
			Item->SetArrayField(TEXT("dataLayers"), DlArr);
			Item->SetArrayField(TEXT("childHLODGuids"), ChildArr);

			if (bIncludeSourceMappings)
			{
				Item->SetStringField(TEXT("sourceActorsType"), E.SourceActorsType);
				if (!E.SourceLevelPath.IsEmpty())
				{
					Item->SetStringField(TEXT("sourceLevelPath"), E.SourceLevelPath);
				}
				Item->SetNumberField(TEXT("sourceActorCount"), E.SourceActorGuids.Num() + E.SourceActorPaths.Num());
				TArray<TSharedPtr<FJsonValue>> SrcGuidsArr;
				const int32 MaxEmitSrc = FMath::Min(E.SourceActorGuids.Num(), 64);
				for (int32 s = 0; s < MaxEmitSrc; ++s)
				{
					SrcGuidsArr.Add(MakeShared<FJsonValueString>(E.SourceActorGuids[s].ToString(EGuidFormats::DigitsWithHyphensLower)));
				}
				Item->SetArrayField(TEXT("sourceActorGuids"), SrcGuidsArr);
				Item->SetBoolField(TEXT("sourceActorsTruncated"), E.SourceActorGuids.Num() > MaxEmitSrc);
			}

			if (bIncludeResourceStats)
			{
				TSharedRef<FJsonObject> ResObj = MakeShared<FJsonObject>();
				ResObj->SetNumberField(TEXT("vertexCount"), static_cast<double>(E.VertexCount));
				ResObj->SetNumberField(TEXT("triangleCount"), static_cast<double>(E.TriangleCount));
				ResObj->SetNumberField(TEXT("naniteTriangleCount"), static_cast<double>(E.NaniteTriangleCount));
				ResObj->SetNumberField(TEXT("instanceCount"), static_cast<double>(E.InstanceCount));
				ResObj->SetNumberField(TEXT("staticMeshComponentCount"), E.StaticMeshComponentCount);
				ResObj->SetNumberField(TEXT("validMeshCount"), E.ValidMeshCount);
				ResObj->SetNumberField(TEXT("materialCount"), E.MaterialCount);
				ResObj->SetNumberField(TEXT("textureCount"), E.TextureCount);
				ResObj->SetNumberField(TEXT("meshMemoryBytes"), static_cast<double>(E.MeshMemoryBytes));
				ResObj->SetNumberField(TEXT("textureMemoryBytes"), static_cast<double>(E.TextureMemoryBytes));
				ResObj->SetNumberField(TEXT("diskSizeBytes"), static_cast<double>(E.DiskSizeBytes));
				ResObj->SetNumberField(TEXT("buildTimeTotalMs"), static_cast<double>(E.BuildTimeTotalMs));
				Item->SetObjectField(TEXT("resources"), ResObj);
			}

			Item->SetBoolField(TEXT("isEmptyShell"), E.bIsEmptyShell);
			Item->SetBoolField(TEXT("hasInvalidReferences"), E.bInvalidHLODLayer || !E.StaleSourceRefs.IsEmpty() || !E.MissingMeshOrMaterialRefs.IsEmpty());
			Item->SetBoolField(TEXT("isCrossCellMerge"), E.bCrossCellMerge);
			HlodActorsJson.Add(MakeShared<FJsonValueObject>(Item));
		}

		TArray<TSharedPtr<FJsonValue>> MissingRegionsJson;
		for (const TPair<FString, FMissingRegionBucket>& Pair : MissingRegions)
		{
			if (MissingRegionsJson.Num() >= 100) { break; }
			const FMissingRegionBucket& B = Pair.Value;
			TSharedRef<FJsonObject> RegObj = MakeShared<FJsonObject>();
			RegObj->SetStringField(TEXT("gridName"), B.GridName);
			TSharedRef<FJsonObject> CoordObj = MakeShared<FJsonObject>();
			CoordObj->SetNumberField(TEXT("x"), B.Coords.X);
			CoordObj->SetNumberField(TEXT("y"), B.Coords.Y);
			CoordObj->SetNumberField(TEXT("z"), B.Coords.Z);
			RegObj->SetObjectField(TEXT("cellCoords"), CoordObj);
			RegObj->SetNumberField(TEXT("uncoveredActorCount"), B.UncoveredCount);
			RegObj->SetObjectField(TEXT("bounds"), ExportBoxJson(B.Bounds));
			TArray<TSharedPtr<FJsonValue>> Samples;
			for (const FString& S : B.SampleActors) { Samples.Add(MakeShared<FJsonValueString>(S)); }
			RegObj->SetArrayField(TEXT("sampleActors"), Samples);
			MissingRegionsJson.Add(MakeShared<FJsonValueObject>(RegObj));
		}

		TSharedRef<FJsonObject> CoverageObj = MakeShared<FJsonObject>();
		CoverageObj->SetNumberField(TEXT("expectedSourceActorCount"), ExpectedSourceCount);
		CoverageObj->SetNumberField(TEXT("coveredSourceActorCount"), CoveredSourceCount);
		CoverageObj->SetNumberField(TEXT("uncoveredSourceActorCount"), ExpectedSourceCount - CoveredSourceCount);
		CoverageObj->SetNumberField(
			TEXT("coverageRatio"),
			ExpectedSourceCount > 0 ? static_cast<double>(CoveredSourceCount) / static_cast<double>(ExpectedSourceCount) : 1.0);
		CoverageObj->SetNumberField(TEXT("missingRegionCount"), MissingRegions.Num());
		CoverageObj->SetArrayField(TEXT("missingRegions"), MissingRegionsJson);
		CoverageObj->SetArrayField(TEXT("uncoveredSourceActors"), UncoveredActorsJson);

		TSharedRef<FJsonObject> AnomaliesObj = MakeShared<FJsonObject>();
		AnomaliesObj->SetNumberField(TEXT("emptyShellCount"), EmptyShellsJson.Num());
		AnomaliesObj->SetArrayField(TEXT("emptyShells"), EmptyShellsJson);
		AnomaliesObj->SetNumberField(TEXT("invalidReferenceCount"), InvalidRefsJson.Num());
		AnomaliesObj->SetArrayField(TEXT("invalidReferences"), InvalidRefsJson);
		AnomaliesObj->SetNumberField(TEXT("duplicateProxyCount"), DuplicateProxiesJson.Num());
		AnomaliesObj->SetArrayField(TEXT("duplicateProxies"), DuplicateProxiesJson);
		AnomaliesObj->SetNumberField(TEXT("crossCellMergeCount"), CrossCellMergesJson.Num());
		AnomaliesObj->SetArrayField(TEXT("crossCellMerges"), CrossCellMergesJson);

		TSharedRef<FJsonObject> ResourceTotals = MakeShared<FJsonObject>();
		ResourceTotals->SetNumberField(TEXT("totalVertexCount"), static_cast<double>(AggregateVertices));
		ResourceTotals->SetNumberField(TEXT("totalTriangleCount"), static_cast<double>(AggregateTriangles));
		ResourceTotals->SetNumberField(TEXT("totalNaniteTriangleCount"), static_cast<double>(AggregateNaniteTriangles));
		ResourceTotals->SetNumberField(TEXT("uniqueMaterialCount"), UniqueMaterials.Num());
		ResourceTotals->SetNumberField(TEXT("uniqueTextureCount"), UniqueTextures.Num());
		ResourceTotals->SetNumberField(TEXT("totalMeshMemoryBytes"), static_cast<double>(AggregateMeshMemoryBytes));
		ResourceTotals->SetNumberField(TEXT("totalTextureMemoryBytes"), static_cast<double>(AggregateTextureMemoryBytes));
		ResourceTotals->SetNumberField(TEXT("totalDiskSizeBytes"), static_cast<double>(AggregateDiskSizeBytes));

		TSharedRef<FJsonObject> StageObj = MakeShared<FJsonObject>();
		for (const TPair<FString, TArray<TSharedPtr<FJsonValue>>>& Pair : StageDiagnostics)
		{
			StageObj->SetArrayField(Pair.Key, Pair.Value);
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("action"), TEXT("analyze_hlod"));
		Result->SetStringField(TEXT("worldPath"), World->GetPathName());
		Result->SetBoolField(TEXT("isCurrentEditorWorld"), bIsCurrent);
		Result->SetBoolField(TEXT("isPartitioned"), bIsPartitioned);
		Result->SetStringField(TEXT("defaultHLODLayer"), DefaultHLODLayerPath);
		Result->SetNumberField(TEXT("hlodActorCount"), HLODEntries.Num());
		Result->SetNumberField(TEXT("offset"), Offset);
		Result->SetNumberField(TEXT("limit"), Limit);
		Result->SetBoolField(TEXT("truncated"), EndIdx < HLODEntries.Num());
		Result->SetArrayField(TEXT("hlodActors"), HlodActorsJson);
		Result->SetObjectField(TEXT("coverage"), CoverageObj);
		Result->SetObjectField(TEXT("anomalies"), AnomaliesObj);
		Result->SetObjectField(TEXT("resourceTotals"), ResourceTotals);
		Result->SetObjectField(TEXT("stageDiagnostics"), StageObj);

		OutResult = Result;
		return true;
	}
}
