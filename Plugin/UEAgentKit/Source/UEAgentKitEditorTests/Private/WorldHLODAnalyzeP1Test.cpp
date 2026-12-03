#if WITH_DEV_AUTOMATION_TESTS

#include "WorldEdit.h"
#include "WorldEditCore.h"
#include "WorldInspect.h"

#include "Components/StaticMeshComponent.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Editor.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "HAL/FileManager.h"
#include "Misc/AutomationTest.h"
#include "Misc/PackageName.h"
#include "Misc/ScopeExit.h"
#include "WorldPartition/HLOD/HLODActor.h"
#include "WorldPartition/HLOD/HLODLayer.h"
#include "WorldPartition/HLOD/HLODSourceActorsFromCell.h"
#include "WorldPartition/WorldPartitionRuntimeCell.h"

namespace UEAgentKitWorldHLODP1TestPrivate
{
	const FString TestRootGamePath = TEXT("/Game/UEAgentKitWorldTestsP1");

	void CleanupTestFolder()
	{
		UEAgentKitWorldEdit::ClearAllPinnedExternalActors();
		if (GEditor != nullptr)
		{
			GEditor->NewMap(/*bIsPartitionedWorld=*/ false);
		}
		const FString DiskDir = FPackageName::LongPackageNameToFilename(TestRootGamePath + TEXT("/"));
		if (IFileManager::Get().DirectoryExists(*DiskDir))
		{
			IFileManager::Get().DeleteDirectory(*DiskDir, false, true);
		}
		const FString ExtActorsDir = FPackageName::LongPackageNameToFilename(TEXT("/Game/__ExternalActors__/UEAgentKitWorldTestsP1/"));
		if (IFileManager::Get().DirectoryExists(*ExtActorsDir))
		{
			IFileManager::Get().DeleteDirectory(*ExtActorsDir, false, true);
		}
		const FString ExtObjectsDir = FPackageName::LongPackageNameToFilename(TEXT("/Game/__ExternalObjects__/UEAgentKitWorldTestsP1/"));
		if (IFileManager::Get().DirectoryExists(*ExtObjectsDir))
		{
			IFileManager::Get().DeleteDirectory(*ExtObjectsDir, false, true);
		}
	}

	TSharedRef<FJsonObject> MakeTransform(double X, double Y, double Z)
	{
		TSharedRef<FJsonObject> Loc = MakeShared<FJsonObject>();
		Loc->SetNumberField(TEXT("x"), X);
		Loc->SetNumberField(TEXT("y"), Y);
		Loc->SetNumberField(TEXT("z"), Z);
		TSharedRef<FJsonObject> Tf = MakeShared<FJsonObject>();
		Tf->SetObjectField(TEXT("location"), Loc);
		return Tf;
	}
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitWorldHLODAnalyzeP1Test,
	"UEAgentKit.WorldEdit.P1.AnalyzeHLODDiagnostics",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FUEAgentKitWorldHLODAnalyzeP1Test::RunTest(const FString& Parameters)
{
	using namespace UEAgentKitWorldEdit;
	using namespace UEAgentKitWorldInspect;
	using namespace UEAgentKitWorldHLODP1TestPrivate;

	CleanupTestFolder();
	SetWorldEditEnabledForTest(true);
	ON_SCOPE_EXIT
	{
		ClearWorldEditEnabledForTest();
		CleanupTestFolder();
	};

	const FString HlodMap = TestRootGamePath + TEXT("/HLODAnalyzeMap");
	const FString HlodLayerPath = TestRootGamePath + TEXT("/HLOD_L0");

	TSharedPtr<FJsonObject> Res;
	FString ErrCode, ErrMsg;

	// 1. Create WP map + HLOD_L0 and set DefaultHLODLayer
	{
		TSharedRef<FJsonObject> CreateMapP = MakeShared<FJsonObject>();
		CreateMapP->SetStringField(TEXT("action"), TEXT("create_map"));
		CreateMapP->SetStringField(TEXT("mapPath"), HlodMap);
		CreateMapP->SetBoolField(TEXT("worldPartition"), true);
		CreateMapP->SetBoolField(TEXT("allowDiscardCurrentUnsaved"), true);
		TestTrue(TEXT("create HLODAnalyzeMap"), TryApplyWorldEdit(CreateMapP, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> CreateLayerP = MakeShared<FJsonObject>();
		CreateLayerP->SetStringField(TEXT("action"), TEXT("manage_hlod_layer"));
		CreateLayerP->SetStringField(TEXT("mode"), TEXT("create"));
		CreateLayerP->SetStringField(TEXT("assetPath"), HlodLayerPath);
		CreateLayerP->SetStringField(TEXT("layerType"), TEXT("Instancing"));
		TestTrue(TEXT("create HLOD_L0"), TryApplyWorldEdit(CreateLayerP, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> CfgWpP = MakeShared<FJsonObject>();
		CfgWpP->SetStringField(TEXT("action"), TEXT("configure_world_partition"));
		CfgWpP->SetStringField(TEXT("defaultHLODLayer"), HlodLayerPath);
		TestTrue(TEXT("set DefaultHLODLayer"), TryApplyWorldEdit(CfgWpP, Res, ErrCode, ErrMsg));
	}

	// 2. Spawn 2 spatially-loaded source StaticMeshActors (1 covered, 1 uncovered)
	FGuid CoveredGuid;
	FString CoveredActorPath;
	{
		TSharedRef<FJsonObject> S1 = MakeShared<FJsonObject>();
		S1->SetStringField(TEXT("action"), TEXT("spawn_actor"));
		S1->SetStringField(TEXT("actorClass"), TEXT("StaticMeshActor"));
		S1->SetStringField(TEXT("label"), TEXT("SourceCube_Covered"));
		S1->SetStringField(TEXT("staticMesh"), TEXT("/Engine/BasicShapes/Cube.Cube"));
		S1->SetObjectField(TEXT("transform"), MakeTransform(500.0, 500.0, 0.0));
		S1->SetBoolField(TEXT("isSpatiallyLoaded"), true);
		S1->SetBoolField(TEXT("includeInHLOD"), true);
		TestTrue(TEXT("spawn SourceCube_Covered"), TryApplyWorldEdit(S1, Res, ErrCode, ErrMsg));
		FGuid::Parse(Res->GetStringField(TEXT("guid")), CoveredGuid);
		CoveredActorPath = Res->GetStringField(TEXT("actorPath"));

		TSharedRef<FJsonObject> S2 = MakeShared<FJsonObject>();
		S2->SetStringField(TEXT("action"), TEXT("spawn_actor"));
		S2->SetStringField(TEXT("actorClass"), TEXT("StaticMeshActor"));
		S2->SetStringField(TEXT("label"), TEXT("SourceCube_Missing"));
		S2->SetStringField(TEXT("staticMesh"), TEXT("/Engine/BasicShapes/Cube.Cube"));
		S2->SetObjectField(TEXT("transform"), MakeTransform(40000.0, 40000.0, 0.0));
		S2->SetBoolField(TEXT("isSpatiallyLoaded"), true);
		S2->SetBoolField(TEXT("includeInHLOD"), true);
		TestTrue(TEXT("spawn SourceCube_Missing"), TryApplyWorldEdit(S2, Res, ErrCode, ErrMsg));
	}

	// 3. Spawn 3 synthetic AWorldPartitionHLOD actors exercising all Scenario D anomaly detectors
	UWorld* World = GEditor->GetEditorWorldContext().World();
	TestNotNull(TEXT("active editor world"), World);
	UHLODLayer* LayerObj = LoadObject<UHLODLayer>(nullptr, *(HlodLayerPath + TEXT(".HLOD_L0")));
	TestNotNull(TEXT("HLOD_L0 loaded"), LayerObj);
	UStaticMesh* CubeMesh = LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Cube.Cube"));
	TestNotNull(TEXT("BasicShapes Cube loaded"), CubeMesh);

	const FGuid SharedCellGuid = FGuid::NewGuid();
	const FGuid CrossCellGuid = FGuid::NewGuid();
	const FGuid StaleSourceGuid = FGuid::NewGuid();

	auto MakeSourceActors = [&](AWorldPartitionHLOD* Owner, const TArray<FGuid>& Guids) -> UWorldPartitionHLODSourceActorsFromCell*
	{
		UWorldPartitionHLODSourceActorsFromCell* Src = NewObject<UWorldPartitionHLODSourceActorsFromCell>(Owner);
		Src->SetHLODLayer(LayerObj);
		TArray<FWorldPartitionRuntimeCellObjectMapping> Mappings;
		for (const FGuid& G : Guids)
		{
			FWorldPartitionRuntimeCellObjectMapping M;
			M.ActorInstanceGuid = G;
			M.Path = (G == CoveredGuid) ? FName(*CoveredActorPath) : FName(TEXT("/Game/Missing/StaleActor.StaleActor"));
			Mappings.Add(M);
		}
		Src->SetActors(MoveTemp(Mappings));
		return Src;
	};

	FActorSpawnParameters SP;
	SP.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;

	// (a) Valid mesh HLOD covering SourceCube_Covered + 1 stale source ref
	AWorldPartitionHLOD* ValidHlod = World->SpawnActor<AWorldPartitionHLOD>(AWorldPartitionHLOD::StaticClass(), FTransform::Identity, SP);
	TestNotNull(TEXT("spawn ValidHlod"), ValidHlod);
	ValidHlod->SetActorLabel(TEXT("HLOD_Valid_WithStale"));
	ValidHlod->SetSourceCellGuid(SharedCellGuid);
	ValidHlod->SetHLODBounds(FBox(FVector(0.0, 0.0, -100.0), FVector(1000.0, 1000.0, 500.0)));
	ValidHlod->SetSourceActors(MakeSourceActors(ValidHlod, { CoveredGuid, StaleSourceGuid }));
	UStaticMeshComponent* ValidSm = NewObject<UStaticMeshComponent>(ValidHlod, TEXT("HLODMesh_Valid"));
	ValidSm->SetStaticMesh(CubeMesh);
	ValidHlod->SetHLODComponents({ ValidSm });

	// (b) Empty shell HLOD duplicating SharedCellGuid + HLOD_L0
	AWorldPartitionHLOD* EmptyHlod = World->SpawnActor<AWorldPartitionHLOD>(AWorldPartitionHLOD::StaticClass(), FTransform::Identity, SP);
	TestNotNull(TEXT("spawn EmptyHlod"), EmptyHlod);
	EmptyHlod->SetActorLabel(TEXT("HLOD_EmptyShell_Dup"));
	EmptyHlod->SetSourceCellGuid(SharedCellGuid);
	EmptyHlod->SetHLODBounds(FBox(FVector(0.0, 0.0, -100.0), FVector(1000.0, 1000.0, 500.0)));
	EmptyHlod->SetSourceActors(MakeSourceActors(EmptyHlod, {}));

	// (c) Oversized cross-cell HLOD (1000m x 1000m > 1.5x default 256m cellSize) that also references ValidHlod as a child HLOD tier.
	// Referencing another AWorldPartitionHLOD GUID (multi-tier L1->L0) MUST NOT trigger a false-positive stale source reference!
	AWorldPartitionHLOD* CrossHlod = World->SpawnActor<AWorldPartitionHLOD>(AWorldPartitionHLOD::StaticClass(), FTransform::Identity, SP);
	TestNotNull(TEXT("spawn CrossHlod"), CrossHlod);
	CrossHlod->SetActorLabel(TEXT("HLOD_CrossCell"));
	CrossHlod->SetSourceCellGuid(CrossCellGuid);
	CrossHlod->SetHLODBounds(FBox(FVector(-50000.0, -50000.0, -100.0), FVector(50000.0, 50000.0, 500.0)));
	CrossHlod->SetSourceActors(MakeSourceActors(CrossHlod, { ValidHlod->GetActorGuid() }));
	UStaticMeshComponent* CrossSm = NewObject<UStaticMeshComponent>(CrossHlod, TEXT("HLODMesh_Cross"));
	CrossSm->SetStaticMesh(CubeMesh);
	CrossHlod->SetHLODComponents({ CrossSm });

	// 4. Run analyze_hlod and verify every metric & anomaly
	TSharedRef<FJsonObject> AnalyzeP = MakeShared<FJsonObject>();
	AnalyzeP->SetStringField(TEXT("action"), TEXT("analyze_hlod"));
	AnalyzeP->SetBoolField(TEXT("inspectActorObjects"), true);
	AnalyzeP->SetBoolField(TEXT("includeSourceMappings"), true);
	AnalyzeP->SetBoolField(TEXT("includeCoverage"), true);
	AnalyzeP->SetBoolField(TEXT("includeResourceStats"), true);

	TestTrue(TEXT("analyze_hlod succeeds"), TryInspectWorld(AnalyzeP, Res, ErrCode, ErrMsg));
	TestEqual(TEXT("hlodActorCount == 3"), static_cast<int32>(Res->GetNumberField(TEXT("hlodActorCount"))), 3);

	const TSharedPtr<FJsonObject> Cov = Res->GetObjectField(TEXT("coverage"));
	// P1-07 regression: DefaultPhysicsVolume / Brush / non-visual engine actors MUST NOT appear in uncoveredActors!
	TestTrue(TEXT("expectedSourceActorCount >= 2"), Cov->GetNumberField(TEXT("expectedSourceActorCount")) >= 2.0);
	TestEqual(TEXT("coveredSourceActorCount == 1"), static_cast<int32>(Cov->GetNumberField(TEXT("coveredSourceActorCount"))), 1);
	TestTrue(TEXT("uncoveredSourceActorCount >= 1"), Cov->GetNumberField(TEXT("uncoveredSourceActorCount")) >= 1.0);
	const TArray<TSharedPtr<FJsonValue>>* UncovArr = nullptr;
	if (TestTrue(TEXT("uncoveredSourceActors array present"), Cov->TryGetArrayField(TEXT("uncoveredSourceActors"), UncovArr) && UncovArr != nullptr))
	{
		for (const TSharedPtr<FJsonValue>& Val : *UncovArr)
		{
			const TSharedPtr<FJsonObject> UObj = Val.IsValid() ? Val->AsObject() : nullptr;
			if (!UObj.IsValid()) { continue; }
			const FString Cls = UObj->GetStringField(TEXT("classPath"));
			TestFalse(*FString::Printf(TEXT("no PhysicsVolume/Brush in uncoveredSourceActors (%s)"), *Cls),
				Cls.Contains(TEXT("PhysicsVolume")) || Cls.Contains(TEXT("Brush")) || Cls.Contains(TEXT("GameplayDebugger")) || Cls.Contains(TEXT("ChaosDebugDraw")));
		}
	}
	TestTrue(TEXT("missingRegionCount >= 1"), Cov->GetNumberField(TEXT("missingRegionCount")) >= 1.0);

	const TSharedPtr<FJsonObject> Anom = Res->GetObjectField(TEXT("anomalies"));
	TestEqual(TEXT("emptyShellCount == 1"), static_cast<int32>(Anom->GetNumberField(TEXT("emptyShellCount"))), 1);
	TestEqual(TEXT("invalidReferenceCount == 1 (only StaleSourceGuid, NOT child HLOD ref)"), static_cast<int32>(Anom->GetNumberField(TEXT("invalidReferenceCount"))), 1);
	TestEqual(TEXT("duplicateProxyCount == 1"), static_cast<int32>(Anom->GetNumberField(TEXT("duplicateProxyCount"))), 1);
	TestEqual(TEXT("crossCellMergeCount == 1"), static_cast<int32>(Anom->GetNumberField(TEXT("crossCellMergeCount"))), 1);

	const TSharedPtr<FJsonObject> Totals = Res->GetObjectField(TEXT("resourceTotals"));
	TestTrue(TEXT("totalTriangleCount > 0"), Totals->GetNumberField(TEXT("totalTriangleCount")) > 0.0);
	TestTrue(TEXT("totalVertexCount > 0"), Totals->GetNumberField(TEXT("totalVertexCount")) > 0.0);

	const TSharedPtr<FJsonObject> Stages = Res->GetObjectField(TEXT("stageDiagnostics"));
	TestTrue(TEXT("stageDiagnostics has Setup"), Stages->HasField(TEXT("Setup")));
	TestTrue(TEXT("stageDiagnostics has Load"), Stages->HasField(TEXT("Load")));
	TestTrue(TEXT("stageDiagnostics has Gather"), Stages->HasField(TEXT("Gather")));
	TestTrue(TEXT("stageDiagnostics has Filter"), Stages->HasField(TEXT("Filter")));
	TestTrue(TEXT("stageDiagnostics has Build"), Stages->HasField(TEXT("Build")));

	return true;
}

#endif
