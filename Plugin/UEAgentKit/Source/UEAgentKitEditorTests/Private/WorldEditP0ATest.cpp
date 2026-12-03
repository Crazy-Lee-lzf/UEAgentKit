#if WITH_DEV_AUTOMATION_TESTS

#include "WorldEdit.h"
#include "WorldEditCore.h"
#include "WorldInspect.h"

#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Editor.h"
#include "Engine/World.h"
#include "FileHelpers.h"
#include "GameFramework/WorldSettings.h"
#include "HAL/FileManager.h"
#include "LevelEditorSubsystem.h"
#include "LevelInstance/LevelInstanceActor.h"
#include "Misc/AutomationTest.h"
#include "Misc/PackageName.h"
#include "Misc/Paths.h"
#include "Misc/ScopeExit.h"
#include "UObject/Package.h"
#include "WorldPartition/HLOD/HLODLayer.h"
#include "WorldPartition/RuntimeHashSet/RuntimePartition.h"
#include "WorldPartition/RuntimeHashSet/WorldPartitionRuntimeHashSet.h"
#include "WorldPartition/WorldPartition.h"

namespace UEAgentKitWorldEditP0ATestPrivate
{
	const FString TestRootGamePath = TEXT("/Game/UEAgentKitWorldTestsP0A");

	void CleanupTestFolder()
	{
		const FString DiskDir = FPackageName::LongPackageNameToFilename(TestRootGamePath + TEXT("/"));
		if (IFileManager::Get().DirectoryExists(*DiskDir))
		{
			IFileManager::Get().DeleteDirectory(*DiskDir, /*RequireExists=*/ false, /*Tree=*/ true);
		}
		const FString ExtActorsDir = FPackageName::LongPackageNameToFilename(TEXT("/Game/__ExternalActors__/UEAgentKitWorldTestsP0A/"));
		if (IFileManager::Get().DirectoryExists(*ExtActorsDir))
		{
			IFileManager::Get().DeleteDirectory(*ExtActorsDir, false, true);
		}
		const FString ExtObjectsDir = FPackageName::LongPackageNameToFilename(TEXT("/Game/__ExternalObjects__/UEAgentKitWorldTestsP0A/"));
		if (IFileManager::Get().DirectoryExists(*ExtObjectsDir))
		{
			IFileManager::Get().DeleteDirectory(*ExtObjectsDir, false, true);
		}
	}

	bool CreateTestPartitionedMap(const FString& PackagePath, FString& OutError)
	{
		if (GEditor == nullptr)
		{
			OutError = TEXT("GEditor is null.");
			return false;
		}
		ULevelEditorSubsystem* LevelSub = GEditor->GetEditorSubsystem<ULevelEditorSubsystem>();
		if (LevelSub == nullptr)
		{
			OutError = TEXT("ULevelEditorSubsystem is unavailable.");
			return false;
		}
		if (!LevelSub->NewLevel(PackagePath, /*bIsPartitionedWorld=*/ true))
		{
			OutError = FString::Printf(TEXT("NewLevel failed for %s"), *PackagePath);
			return false;
		}
		return true;
	}
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitWorldEditP0AGateAndSettingsTest,
	"UEAgentKit.WorldEdit.P0A.GateAndWorldSettings",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FUEAgentKitWorldEditP0AGateAndSettingsTest::RunTest(const FString& Parameters)
{
	using namespace UEAgentKitWorldEdit;
	using namespace UEAgentKitWorldInspect;
	using namespace UEAgentKitWorldEditP0ATestPrivate;

	ON_SCOPE_EXIT
	{
		ClearWorldEditEnabledForTest();
		CleanupTestFolder();
	};
	CleanupTestFolder();

	// 1. Default-off gate must refuse edits.
	ClearWorldEditEnabledForTest();
	{
		TSharedRef<FJsonObject> Params = MakeShared<FJsonObject>();
		Params->SetStringField(TEXT("action"), TEXT("set_world_settings"));
		TSharedRef<FJsonObject> Props = MakeShared<FJsonObject>();
		Props->SetNumberField(TEXT("KillZ"), -12345.0);
		Params->SetObjectField(TEXT("properties"), Props);

		TSharedPtr<FJsonObject> Result;
		FString Code, Msg;
		TestFalse(TEXT("world edit refused when gate is off"), TryApplyWorldEdit(Params, Result, Code, Msg));
		TestEqual(TEXT("disabled error code"), Code, FString(TEXT("world-edit-disabled")));
	}

	SetWorldEditEnabledForTest(true);

	const FString MapPkg = TestRootGamePath + TEXT("/WP_SettingsTest");
	FString CreateErr;
	if (!TestTrue(TEXT("created temporary WP map"), CreateTestPartitionedMap(MapPkg, CreateErr)))
	{
		AddError(CreateErr);
		return false;
	}

	// 2. Dry-run preview of set_world_settings does not mutate KillZ.
	const double KillZBefore = GEditor->GetEditorWorldContext().World()->GetWorldSettings()->KillZ;
	{
		TSharedRef<FJsonObject> Params = MakeShared<FJsonObject>();
		Params->SetStringField(TEXT("action"), TEXT("set_world_settings"));
		Params->SetStringField(TEXT("mapPath"), MapPkg);
		TSharedRef<FJsonObject> Props = MakeShared<FJsonObject>();
		Props->SetNumberField(TEXT("KillZ"), -7777.0);
		Props->SetNumberField(TEXT("WorldToMeters"), 125.0);
		Params->SetObjectField(TEXT("properties"), Props);

		TSharedPtr<FJsonObject> PreviewResult;
		FString Code, Msg;
		if (!TestTrue(TEXT("preview set_world_settings succeeded"), TryPreviewWorldEdit(Params, PreviewResult, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		TestEqual(TEXT("dry-run kept KillZ unchanged"), static_cast<double>(GEditor->GetEditorWorldContext().World()->GetWorldSettings()->KillZ), KillZBefore);

		TSharedPtr<FJsonObject> ApplyResult;
		if (!TestTrue(TEXT("apply set_world_settings succeeded"), TryApplyWorldEdit(Params, ApplyResult, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		TestEqual(TEXT("KillZ updated in memory"), static_cast<double>(GEditor->GetEditorWorldContext().World()->GetWorldSettings()->KillZ), -7777.0);
		TestEqual(TEXT("WorldToMeters updated in memory"), static_cast<double>(GEditor->GetEditorWorldContext().World()->GetWorldSettings()->WorldToMeters), 125.0);
		TestFalse(TEXT("apply never auto-saves"), ApplyResult->GetBoolField(TEXT("saved")));
	}

	// 3. inspect_world reads back updated WorldSettings.
	{
		TSharedRef<FJsonObject> Params = MakeShared<FJsonObject>();
		Params->SetStringField(TEXT("action"), TEXT("inspect_world"));
		Params->SetStringField(TEXT("mapPath"), MapPkg);
		TSharedPtr<FJsonObject> InspectRes;
		FString Code, Msg;
		if (!TestTrue(TEXT("inspect_world succeeded"), TryInspectWorld(Params, InspectRes, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		const TSharedPtr<FJsonObject> WsObj = InspectRes->GetObjectField(TEXT("worldSettings"));
		TestEqual(TEXT("inspect_world reports updated KillZ"), WsObj->GetNumberField(TEXT("killZ")), -7777.0);
		TestEqual(TEXT("inspect_world reports updated WorldToMeters"), WsObj->GetNumberField(TEXT("worldToMeters")), 125.0);
	}

	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitWorldEditP0AWPAndHLODTest,
	"UEAgentKit.WorldEdit.P0A.WorldPartitionAndHLOD",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FUEAgentKitWorldEditP0AWPAndHLODTest::RunTest(const FString& Parameters)
{
	using namespace UEAgentKitWorldEdit;
	using namespace UEAgentKitWorldInspect;
	using namespace UEAgentKitWorldEditP0ATestPrivate;

	ON_SCOPE_EXIT
	{
		ClearWorldEditEnabledForTest();
		CleanupTestFolder();
	};
	CleanupTestFolder();
	SetWorldEditEnabledForTest(true);

	const FString MapPkg = TestRootGamePath + TEXT("/WP_HashAndHLOD");
	const FString HlodL0Pkg = TestRootGamePath + TEXT("/HLOD_Test_L0");
	const FString HlodL1Pkg = TestRootGamePath + TEXT("/HLOD_Test_L1");
	FString CreateErr;
	if (!TestTrue(TEXT("created WP map"), CreateTestPartitionedMap(MapPkg, CreateErr)))
	{
		AddError(CreateErr);
		return false;
	}

	// 1. Create two HLOD layers (L1 MeshMerge parent, L0 Instancing child).
	{
		TSharedRef<FJsonObject> CreateL1 = MakeShared<FJsonObject>();
		CreateL1->SetStringField(TEXT("action"), TEXT("manage_hlod_layer"));
		CreateL1->SetStringField(TEXT("mode"), TEXT("create"));
		CreateL1->SetStringField(TEXT("assetPath"), HlodL1Pkg);
		CreateL1->SetStringField(TEXT("layerType"), TEXT("MeshMerge"));
		CreateL1->SetBoolField(TEXT("isSpatiallyLoaded"), true);
		CreateL1->SetNumberField(TEXT("cellSize"), 51200);
		CreateL1->SetNumberField(TEXT("loadingRange"), 102400.0);

		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("create HLOD_L1"), TryApplyWorldEdit(CreateL1, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
	}
	{
		TSharedRef<FJsonObject> CreateL0 = MakeShared<FJsonObject>();
		CreateL0->SetStringField(TEXT("action"), TEXT("manage_hlod_layer"));
		CreateL0->SetStringField(TEXT("mode"), TEXT("create"));
		CreateL0->SetStringField(TEXT("assetPath"), HlodL0Pkg);
		CreateL0->SetStringField(TEXT("layerType"), TEXT("Instancing"));
		CreateL0->SetBoolField(TEXT("isSpatiallyLoaded"), true);
		CreateL0->SetNumberField(TEXT("cellSize"), 25600);
		CreateL0->SetNumberField(TEXT("loadingRange"), 51200.0);
		CreateL0->SetStringField(TEXT("parentLayer"), HlodL1Pkg);

		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("create HLOD_L0 with parent L1"), TryApplyWorldEdit(CreateL0, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
	}

	// 2. Configure WorldPartition (EnableStreaming, DefaultHLODLayer, RuntimeHashSet partition + HLODSetup).
	{
		TSharedRef<FJsonObject> Cfg = MakeShared<FJsonObject>();
		Cfg->SetStringField(TEXT("action"), TEXT("configure_world_partition"));
		Cfg->SetStringField(TEXT("mapPath"), MapPkg);
		Cfg->SetBoolField(TEXT("enableStreaming"), true);
		Cfg->SetStringField(TEXT("defaultHLODLayer"), HlodL0Pkg);
		Cfg->SetStringField(TEXT("runtimeHashClass"), TEXT("RuntimeHashSet"));

		TSharedRef<FJsonObject> PartSpec = MakeShared<FJsonObject>();
		PartSpec->SetStringField(TEXT("action"), TEXT("upsert"));
		PartSpec->SetStringField(TEXT("name"), TEXT("GameplayGrid"));
		PartSpec->SetNumberField(TEXT("cellSize"), 12800);
		PartSpec->SetNumberField(TEXT("loadingRange"), 38400);

		TSharedRef<FJsonObject> HlodSetup = MakeShared<FJsonObject>();
		HlodSetup->SetStringField(TEXT("name"), TEXT("HLOD0_Setup"));
		HlodSetup->SetBoolField(TEXT("isSpatiallyLoaded"), true);
		HlodSetup->SetNumberField(TEXT("cellSize"), 25600);
		HlodSetup->SetNumberField(TEXT("loadingRange"), 51200);
		HlodSetup->SetArrayField(TEXT("hlodLayers"), { MakeShared<FJsonValueString>(HlodL0Pkg) });

		PartSpec->SetArrayField(TEXT("hlodSetups"), { MakeShared<FJsonValueObject>(HlodSetup) });
		Cfg->SetArrayField(TEXT("partitions"), { MakeShared<FJsonValueObject>(PartSpec) });

		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("configure RuntimeHashSet partition and DefaultHLODLayer"), TryApplyWorldEdit(Cfg, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}

		const TSharedPtr<FJsonObject> WpObj = Res->GetObjectField(TEXT("worldPartition"));
		TestTrue(TEXT("enableStreaming is true"), WpObj->GetBoolField(TEXT("enableStreaming")));
		TestEqual(TEXT("hashType is RuntimeHashSet"), WpObj->GetStringField(TEXT("hashType")), FString(TEXT("RuntimeHashSet")));
		TestTrue(TEXT("defaultHLODLayer set to HLOD_Test_L0"), WpObj->GetStringField(TEXT("defaultHLODLayer")).Contains(TEXT("HLOD_Test_L0")));

		// P1-03 regression: PartitionLayer->Name MUST match Setup.Name so UE 5.6/5.7 ResolveRuntimePartition("GameplayGrid:HLOD0_Setup") succeeds!
		UWorld* MapWorld = LoadObject<UWorld>(nullptr, *(MapPkg + TEXT(".") + FPackageName::GetShortName(MapPkg)));
		TestNotNull(TEXT("loaded WP_HashAndHLOD world"), MapWorld);
		if (MapWorld != nullptr && MapWorld->GetWorldPartition() != nullptr)
		{
			UWorldPartitionRuntimeHashSet* HashSet = Cast<UWorldPartitionRuntimeHashSet>(MapWorld->GetWorldPartition()->RuntimeHash);
			TestNotNull(TEXT("RuntimeHashSet present"), HashSet);
			if (HashSet != nullptr)
			{
				const FArrayProperty* PartProp = FindFProperty<FArrayProperty>(UWorldPartitionRuntimeHashSet::StaticClass(), TEXT("RuntimePartitions"));
				const TArray<FRuntimePartitionDesc>* Parts = PartProp != nullptr
					? PartProp->ContainerPtrToValuePtr<TArray<FRuntimePartitionDesc>>(HashSet)
					: nullptr;
				const FRuntimePartitionDesc* FoundPart = Parts != nullptr
					? Parts->FindByPredicate([](const FRuntimePartitionDesc& D) { return D.Name == FName(TEXT("GameplayGrid")); })
					: nullptr;
				TestNotNull(TEXT("GameplayGrid partition present"), FoundPart);
				if (FoundPart != nullptr && FoundPart->HLODSetups.Num() > 0)
				{
					TestEqual(TEXT("HLODSetup.Name == HLOD0_Setup"), FoundPart->HLODSetups[0].Name, FName(TEXT("HLOD0_Setup")));
					TestNotNull(TEXT("HLODSetup.PartitionLayer allocated"), FoundPart->HLODSetups[0].PartitionLayer.Get());
					if (FoundPart->HLODSetups[0].PartitionLayer != nullptr)
					{
						TestEqual(
							TEXT("HLODSetup.PartitionLayer->Name synced to Setup.Name"),
							FoundPart->HLODSetups[0].PartitionLayer->Name,
							FName(TEXT("HLOD0_Setup")));
					}
				}
			}
		}
	}

	// 3. Verify inspect_hlod_config follows ParentLayer chain (L0 -> L1), and P0-16 multi-hop cycle is rejected.
	{
		TSharedRef<FJsonObject> Insp = MakeShared<FJsonObject>();
		Insp->SetStringField(TEXT("action"), TEXT("inspect_hlod_config"));
		Insp->SetStringField(TEXT("mapPath"), MapPkg);
		Insp->SetBoolField(TEXT("followParentChain"), true);

		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("inspect_hlod_config succeeded"), TryInspectWorld(Insp, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		TestEqual(TEXT("chain has 2 HLOD layers (L0 + L1)"), static_cast<int32>(Res->GetNumberField(TEXT("hlodLayerCount"))), 2);

		// P0-16 regression: 2-hop cycle L1 -> L0 (when L0 -> L1 already exists) MUST fail with hlod-parent-cycle.
		TSharedRef<FJsonObject> CycleReq = MakeShared<FJsonObject>();
		CycleReq->SetStringField(TEXT("action"), TEXT("manage_hlod_layer"));
		CycleReq->SetStringField(TEXT("mode"), TEXT("configure"));
		CycleReq->SetStringField(TEXT("assetPath"), HlodL1Pkg);
		CycleReq->SetStringField(TEXT("parentLayer"), HlodL0Pkg);
		TSharedPtr<FJsonObject> CycleRes;
		FString CycleCode, CycleMsg;
		TestFalse(TEXT("2-hop HLOD parent cycle rejected"), TryApplyWorldEdit(CycleReq, CycleRes, CycleCode, CycleMsg));
		TestEqual(TEXT("2-hop cycle error code"), CycleCode, FString(TEXT("hlod-parent-cycle")));
	}

	// 4. Verify RuntimeSpatialHash adapter path also works cleanly.
	{
		TSharedRef<FJsonObject> CfgSpatial = MakeShared<FJsonObject>();
		CfgSpatial->SetStringField(TEXT("action"), TEXT("configure_world_partition"));
		CfgSpatial->SetStringField(TEXT("mapPath"), MapPkg);
		CfgSpatial->SetStringField(TEXT("runtimeHashClass"), TEXT("RuntimeSpatialHash"));

		TSharedRef<FJsonObject> GridSpec = MakeShared<FJsonObject>();
		GridSpec->SetStringField(TEXT("action"), TEXT("upsert"));
		GridSpec->SetStringField(TEXT("name"), TEXT("SpatialMainGrid"));
		GridSpec->SetNumberField(TEXT("cellSize"), 12800);
		GridSpec->SetNumberField(TEXT("loadingRange"), 25600);
		GridSpec->SetStringField(TEXT("hlodLayer"), HlodL0Pkg);
		CfgSpatial->SetArrayField(TEXT("partitions"), { MakeShared<FJsonValueObject>(GridSpec) });

		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("configure RuntimeSpatialHash grid"), TryApplyWorldEdit(CfgSpatial, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		const TSharedPtr<FJsonObject> WpObj = Res->GetObjectField(TEXT("worldPartition"));
		TestEqual(TEXT("hashType switched to RuntimeSpatialHash"), WpObj->GetStringField(TEXT("hashType")), FString(TEXT("RuntimeSpatialHash")));
		TestTrue(TEXT("SpatialHash has at least 1 grid"), WpObj->GetNumberField(TEXT("gridCount")) >= 1.0);
	}

	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitWorldEditP0ALevelInstanceBatchAndSaveTest,
	"UEAgentKit.WorldEdit.P0A.LevelInstancesBatchAndSave",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FUEAgentKitWorldEditP0ALevelInstanceBatchAndSaveTest::RunTest(const FString& Parameters)
{
	using namespace UEAgentKitWorldEdit;
	using namespace UEAgentKitWorldInspect;
	using namespace UEAgentKitWorldEditP0ATestPrivate;

	ON_SCOPE_EXIT
	{
		ClearWorldEditEnabledForTest();
		CleanupTestFolder();
	};
	CleanupTestFolder();
	SetWorldEditEnabledForTest(true);

	const FString SubAPkg = TestRootGamePath + TEXT("/WP_SubA");
	const FString SubBPkg = TestRootGamePath + TEXT("/WP_SubB");
	const FString ContainerPkg = TestRootGamePath + TEXT("/WP_Container");
	const FString HlodPkg = TestRootGamePath + TEXT("/HLOD_Batch_L0");

	FString CreateErr;
	if (!TestTrue(TEXT("created SubA"), CreateTestPartitionedMap(SubAPkg, CreateErr))
		|| !TestTrue(TEXT("created SubB"), CreateTestPartitionedMap(SubBPkg, CreateErr))
		|| !TestTrue(TEXT("created Container"), CreateTestPartitionedMap(ContainerPkg, CreateErr)))
	{
		AddError(CreateErr);
		return false;
	}

	// Create HLOD Layer asset.
	{
		TSharedRef<FJsonObject> CreateHlod = MakeShared<FJsonObject>();
		CreateHlod->SetStringField(TEXT("action"), TEXT("manage_hlod_layer"));
		CreateHlod->SetStringField(TEXT("mode"), TEXT("create"));
		CreateHlod->SetStringField(TEXT("assetPath"), HlodPkg);
		CreateHlod->SetStringField(TEXT("layerType"), TEXT("Instancing"));
		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("created batch HLOD layer"), TryApplyWorldEdit(CreateHlod, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
	}

	// Add two Embedded LevelInstances to Container.
	for (const TPair<FString, FString>& Pair : TArray<TPair<FString, FString>>{ { TEXT("LI_SubA"), SubAPkg }, { TEXT("LI_SubB"), SubBPkg } })
	{
		TSharedRef<FJsonObject> AddLI = MakeShared<FJsonObject>();
		AddLI->SetStringField(TEXT("action"), TEXT("add_level_instance"));
		AddLI->SetStringField(TEXT("mapPath"), ContainerPkg);
		AddLI->SetStringField(TEXT("label"), Pair.Key);
		AddLI->SetStringField(TEXT("worldAsset"), Pair.Value);
		AddLI->SetStringField(TEXT("runtimeBehavior"), TEXT("Embedded"));
		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(*FString::Printf(TEXT("added %s"), *Pair.Key), TryApplyWorldEdit(AddLI, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
	}

	// Inspect LevelInstances: 2 Embedded, 0 Standalone.
	{
		TSharedRef<FJsonObject> Insp = MakeShared<FJsonObject>();
		Insp->SetStringField(TEXT("action"), TEXT("inspect_level_instances"));
		Insp->SetStringField(TEXT("mapPath"), ContainerPkg);
		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("inspect_level_instances succeeded"), TryInspectWorld(Insp, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		TestEqual(TEXT("2 embedded initially"), static_cast<int32>(Res->GetNumberField(TEXT("embeddedCount"))), 2);
		TestEqual(TEXT("0 standalone initially"), static_cast<int32>(Res->GetNumberField(TEXT("standaloneCount"))), 0);
	}

	// Batch switch Embedded -> Standalone + assign HLODLayer on all LevelInstances in Container.
	{
		TSharedRef<FJsonObject> BatchLI = MakeShared<FJsonObject>();
		BatchLI->SetStringField(TEXT("action"), TEXT("batch_edit_level_instances"));
		BatchLI->SetStringField(TEXT("mapPath"), ContainerPkg);
		BatchLI->SetStringField(TEXT("currentBehavior"), TEXT("Embedded"));
		BatchLI->SetStringField(TEXT("runtimeBehavior"), TEXT("Standalone"));
		BatchLI->SetStringField(TEXT("hlodLayer"), HlodPkg);

		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("batch switch Embedded -> Standalone"), TryApplyWorldEdit(BatchLI, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		TestEqual(TEXT("matched 2 LevelInstances"), static_cast<int32>(Res->GetNumberField(TEXT("matchedCount"))), 2);
		TestEqual(TEXT("changed 2 LevelInstances"), static_cast<int32>(Res->GetNumberField(TEXT("changedCount"))), 2);
	}

	// Re-inspect: 0 Embedded, 2 Standalone.
	{
		TSharedRef<FJsonObject> Insp = MakeShared<FJsonObject>();
		Insp->SetStringField(TEXT("action"), TEXT("inspect_level_instances"));
		Insp->SetStringField(TEXT("mapPath"), ContainerPkg);
		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("re-inspect level instances"), TryInspectWorld(Insp, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		TestEqual(TEXT("0 embedded after switch"), static_cast<int32>(Res->GetNumberField(TEXT("embeddedCount"))), 0);
		TestEqual(TEXT("2 standalone after switch"), static_cast<int32>(Res->GetNumberField(TEXT("standaloneCount"))), 2);
	}

	// Batch configure all discovered sublevels of Container: enable streaming + set DefaultHLODLayer!
	{
		TSharedRef<FJsonObject> BatchMaps = MakeShared<FJsonObject>();
		BatchMaps->SetStringField(TEXT("action"), TEXT("batch_configure_maps"));
		BatchMaps->SetStringField(TEXT("sourceMapPath"), ContainerPkg);
		BatchMaps->SetBoolField(TEXT("discoverSublevels"), true);
		TSharedRef<FJsonObject> WpRule = MakeShared<FJsonObject>();
		WpRule->SetBoolField(TEXT("enableStreaming"), true);
		WpRule->SetStringField(TEXT("defaultHLODLayer"), HlodPkg);
		BatchMaps->SetObjectField(TEXT("worldPartition"), WpRule);

		TSharedPtr<FJsonObject> Res;
		FString Code, Msg;
		if (!TestTrue(TEXT("batch_configure_maps discovered and configured SubA + SubB"), TryApplyWorldEdit(BatchMaps, Res, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		TestEqual(TEXT("discovered 2 sublevel maps"), static_cast<int32>(Res->GetNumberField(TEXT("targetMapCount"))), 2);
		TestEqual(TEXT("succeeded on 2 sublevel maps"), static_cast<int32>(Res->GetNumberField(TEXT("succeededMapCount"))), 2);
		TestEqual(TEXT("changed 2 sublevel maps"), static_cast<int32>(Res->GetNumberField(TEXT("changedMapCount"))), 2);
	}

	// Explicit R3 save of HLOD layer + Container (incl. OFPA External Actors) + SubA + SubB.
	{
		TSharedRef<FJsonObject> SaveParams = MakeShared<FJsonObject>();
		SaveParams->SetArrayField(TEXT("mapPaths"), {
			MakeShared<FJsonValueString>(ContainerPkg),
			MakeShared<FJsonValueString>(SubAPkg),
			MakeShared<FJsonValueString>(SubBPkg)
		});
		SaveParams->SetArrayField(TEXT("assetPaths"), { MakeShared<FJsonValueString>(HlodPkg) });
		SaveParams->SetBoolField(TEXT("includeWorldPackage"), true);
		SaveParams->SetBoolField(TEXT("includeExternalActors"), true);

		// Dry-run first.
		SaveParams->SetBoolField(TEXT("dryRun"), true);
		TSharedPtr<FJsonObject> PreviewSave;
		FString Code, Msg;
		if (!TestTrue(TEXT("save dryRun succeeded"), TrySaveWorldPackages(SaveParams, PreviewSave, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		TestTrue(TEXT("dryRun found dirty packages to save"), PreviewSave->GetNumberField(TEXT("dirtyPackageCount")) >= 3.0);

		// Real save.
		SaveParams->SetBoolField(TEXT("dryRun"), false);
		TSharedPtr<FJsonObject> RealSave;
		if (!TestTrue(TEXT("explicit R3 world+OFPA save succeeded"), TrySaveWorldPackages(SaveParams, RealSave, Code, Msg)))
		{
			AddError(Code + TEXT(": ") + Msg);
			return false;
		}
		TestTrue(TEXT("save reported saved=true"), RealSave->GetBoolField(TEXT("saved")));
		TestTrue(TEXT("saved >= 3 packages"), RealSave->GetNumberField(TEXT("savedPackageCount")) >= 3.0);
	}

	return true;
}

#endif // WITH_DEV_AUTOMATION_TESTS
