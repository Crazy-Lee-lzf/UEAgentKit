#if WITH_DEV_AUTOMATION_TESTS

#include "WorldEdit.h"
#include "WorldEditCore.h"
#include "WorldInspect.h"

#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Editor.h"
#include "Engine/World.h"
#include "HAL/FileManager.h"
#include "Misc/AutomationTest.h"
#include "Misc/PackageName.h"
#include "Misc/ScopeExit.h"

namespace UEAgentKitWorldEditP0BTestPrivate
{
	const FString TestRootGamePath = TEXT("/Game/UEAgentKitWorldTestsP0B");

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
			IFileManager::Get().DeleteDirectory(*DiskDir, /*RequireExists=*/ false, /*Tree=*/ true);
		}
		const FString ExtActorsDir = FPackageName::LongPackageNameToFilename(TEXT("/Game/__ExternalActors__/UEAgentKitWorldTestsP0B/"));
		if (IFileManager::Get().DirectoryExists(*ExtActorsDir))
		{
			IFileManager::Get().DeleteDirectory(*ExtActorsDir, false, true);
		}
		const FString ExtObjectsDir = FPackageName::LongPackageNameToFilename(TEXT("/Game/__ExternalObjects__/UEAgentKitWorldTestsP0B/"));
		if (IFileManager::Get().DirectoryExists(*ExtObjectsDir))
		{
			IFileManager::Get().DeleteDirectory(*ExtObjectsDir, false, true);
		}
	}

	TSharedRef<FJsonObject> MakeVecObj(double X, double Y, double Z)
	{
		TSharedRef<FJsonObject> V = MakeShared<FJsonObject>();
		V->SetNumberField(TEXT("x"), X);
		V->SetNumberField(TEXT("y"), Y);
		V->SetNumberField(TEXT("z"), Z);
		return V;
	}

	TSharedRef<FJsonObject> MakeTransformObj(double X, double Y, double Z)
	{
		TSharedRef<FJsonObject> Tf = MakeShared<FJsonObject>();
		Tf->SetObjectField(TEXT("location"), MakeVecObj(X, Y, Z));
		return Tf;
	}
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitWorldEditP0BMapLifecycleTest,
	"UEAgentKit.WorldEdit.P0B.MapLifecycleAndSublevels",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FUEAgentKitWorldEditP0BMapLifecycleTest::RunTest(const FString& Parameters)
{
	using namespace UEAgentKitWorldEdit;
	using namespace UEAgentKitWorldInspect;
	using namespace UEAgentKitWorldEditP0BTestPrivate;

	CleanupTestFolder();
	SetWorldEditEnabledForTest(true);
	ON_SCOPE_EXIT
	{
		ClearWorldEditEnabledForTest();
		CleanupTestFolder();
	};

	const FString RegMap = TestRootGamePath + TEXT("/RegMain");
	const FString WpMap = TestRootGamePath + TEXT("/WpSource");
	const FString WpCopy = TestRootGamePath + TEXT("/WpCopy");
	const FString SubClassic = TestRootGamePath + TEXT("/SubClassic");

	TSharedPtr<FJsonObject> Res;
	FString ErrCode, ErrMsg;

	// 1. Preview & Apply create_map (World Partition)
	{
		TSharedRef<FJsonObject> P = MakeShared<FJsonObject>();
		P->SetStringField(TEXT("action"), TEXT("create_map"));
		P->SetStringField(TEXT("mapPath"), WpMap);
		P->SetBoolField(TEXT("worldPartition"), true);
		P->SetBoolField(TEXT("allowDiscardCurrentUnsaved"), true);

		TestTrue(TEXT("preview create_map WP succeeds"), TryPreviewWorldEdit(P, Res, ErrCode, ErrMsg));
		TestFalse(TEXT("preview did not create on disk"), FPackageName::DoesPackageExist(WpMap));

		TestTrue(TEXT("apply create_map WP succeeds"), TryApplyWorldEdit(P, Res, ErrCode, ErrMsg));
		TestTrue(TEXT("WP map exists on disk"), FPackageName::DoesPackageExist(WpMap));
		TestTrue(TEXT("created map is WorldPartition"), Res->GetBoolField(TEXT("isWorldPartition")));
	}

	// 2. Spawn an actor inside WpSource, save it, then duplicate_map -> WpCopy (OFPA copy!)
	{
		TSharedRef<FJsonObject> SpawnP = MakeShared<FJsonObject>();
		SpawnP->SetStringField(TEXT("action"), TEXT("spawn_actor"));
		SpawnP->SetStringField(TEXT("actorClass"), TEXT("StaticMeshActor"));
		SpawnP->SetStringField(TEXT("label"), TEXT("CopySourceCube"));
		SpawnP->SetStringField(TEXT("staticMesh"), TEXT("/Engine/BasicShapes/Cube.Cube"));
		SpawnP->SetObjectField(TEXT("transform"), MakeTransformObj(100.0, 200.0, 50.0));
		TestTrue(TEXT("spawn actor in WpSource"), TryApplyWorldEdit(SpawnP, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> SaveP = MakeShared<FJsonObject>();
		SaveP->SetStringField(TEXT("mapPath"), WpMap);
		TestTrue(TEXT("save WpSource with external actor"), TrySaveWorldPackages(SaveP, Res, ErrCode, ErrMsg));
	}

	{
		TSharedRef<FJsonObject> DupP = MakeShared<FJsonObject>();
		DupP->SetStringField(TEXT("action"), TEXT("duplicate_map"));
		DupP->SetStringField(TEXT("sourceMapPath"), WpMap);
		DupP->SetStringField(TEXT("destMapPath"), WpCopy);
		TestTrue(TEXT("preview duplicate_map"), TryPreviewWorldEdit(DupP, Res, ErrCode, ErrMsg));
		TestTrue(TEXT("apply duplicate_map"), TryApplyWorldEdit(DupP, Res, ErrCode, ErrMsg));
		TestTrue(TEXT("WpCopy exists on disk"), FPackageName::DoesPackageExist(WpCopy));

		// Verify duplicated map actually contains CopySourceCube!
		TSharedRef<FJsonObject> QueryP = MakeShared<FJsonObject>();
		QueryP->SetStringField(TEXT("action"), TEXT("query_actors"));
		QueryP->SetStringField(TEXT("labelContains"), TEXT("CopySourceCube"));
		TestTrue(TEXT("query duplicated actor in WpCopy"), TryInspectWorld(QueryP, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("CopySourceCube duplicated into WpCopy"), static_cast<int32>(Res->GetNumberField(TEXT("totalCount"))), 1);

		// P0-03a regression: querying non-current WP map (WpMap while WpCopy is current) MUST enumerate OFPA actors.
		TSharedRef<FJsonObject> NonCurQ = MakeShared<FJsonObject>();
		NonCurQ->SetStringField(TEXT("action"), TEXT("query_actors"));
		NonCurQ->SetStringField(TEXT("mapPath"), WpMap);
		NonCurQ->SetStringField(TEXT("labelContains"), TEXT("CopySourceCube"));
		NonCurQ->SetBoolField(TEXT("includeUnloaded"), true);
		TestTrue(TEXT("query_actors on non-current WP map succeeds"), TryInspectWorld(NonCurQ, Res, ErrCode, ErrMsg));
		TestTrue(
			TEXT("non-current WP query_actors found CopySourceCube"),
			static_cast<int32>(Res->GetNumberField(TEXT("totalCount"))) >= 1);

		// P0-15 regression: dirtying an inactive non-current world (WpMap while WpCopy is current) MUST be caught by open_map guard,
		// and open_map with allowDiscardCurrentUnsaved=true MUST detach/GC cleanly without crashing.
		TSharedRef<FJsonObject> BgWs = MakeShared<FJsonObject>();
		BgWs->SetStringField(TEXT("action"), TEXT("set_world_settings"));
		BgWs->SetStringField(TEXT("mapPath"), WpMap);
		TSharedRef<FJsonObject> BgProps = MakeShared<FJsonObject>();
		BgProps->SetNumberField(TEXT("KillZ"), -33333.0);
		BgWs->SetObjectField(TEXT("properties"), BgProps);
		TestTrue(TEXT("dirty inactive background WpMap"), TryApplyWorldEdit(BgWs, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> OpenBlocked = MakeShared<FJsonObject>();
		OpenBlocked->SetStringField(TEXT("action"), TEXT("open_map"));
		OpenBlocked->SetStringField(TEXT("mapPath"), WpMap);
		TestFalse(TEXT("open_map refuses when inactive background world is dirty"), TryApplyWorldEdit(OpenBlocked, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("inactive dirty refusal code"), ErrCode, FString(TEXT("world-dirty-unsaved-changes")));

		OpenBlocked->SetBoolField(TEXT("allowDiscardCurrentUnsaved"), true);
		TestTrue(TEXT("open_map detaches dirty inactive world and opens cleanly"), TryApplyWorldEdit(OpenBlocked, Res, ErrCode, ErrMsg));

		// Re-open WpCopy cleanly for the subsequent dirty guard checks.
		TSharedRef<FJsonObject> ReopenCopy = MakeShared<FJsonObject>();
		ReopenCopy->SetStringField(TEXT("action"), TEXT("open_map"));
		ReopenCopy->SetStringField(TEXT("mapPath"), WpCopy);
		ReopenCopy->SetBoolField(TEXT("allowDiscardCurrentUnsaved"), true);
		TestTrue(TEXT("reopen WpCopy cleanly"), TryApplyWorldEdit(ReopenCopy, Res, ErrCode, ErrMsg));
	}

	// 3. Dirty guard check on open_map & close_map
	{
		TSharedRef<FJsonObject> WsP = MakeShared<FJsonObject>();
		WsP->SetStringField(TEXT("action"), TEXT("set_world_settings"));
		TSharedRef<FJsonObject> Props = MakeShared<FJsonObject>();
		Props->SetNumberField(TEXT("KillZ"), -25000.0);
		WsP->SetObjectField(TEXT("properties"), Props);
		TestTrue(TEXT("dirty WpCopy WorldSettings"), TryApplyWorldEdit(WsP, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> OpenP = MakeShared<FJsonObject>();
		OpenP->SetStringField(TEXT("action"), TEXT("open_map"));
		OpenP->SetStringField(TEXT("mapPath"), WpMap);
		TestFalse(TEXT("open_map refuses while dirty"), TryApplyWorldEdit(OpenP, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("dirty refusal code"), ErrCode, FString(TEXT("world-dirty-unsaved-changes")));

		TSharedRef<FJsonObject> CloseP = MakeShared<FJsonObject>();
		CloseP->SetStringField(TEXT("action"), TEXT("close_map"));
		TestFalse(TEXT("close_map refuses while dirty"), TryApplyWorldEdit(CloseP, Res, ErrCode, ErrMsg));

		CloseP->SetBoolField(TEXT("allowDiscardCurrentUnsaved"), true);
		TestTrue(TEXT("close_map succeeds with allowDiscardCurrentUnsaved=true"), TryApplyWorldEdit(CloseP, Res, ErrCode, ErrMsg));
	}

	// 4. Create regular map & test classic manage_sublevel (create, configure, move_actors, remove)
	{
		TSharedRef<FJsonObject> CreateP = MakeShared<FJsonObject>();
		CreateP->SetStringField(TEXT("action"), TEXT("create_map"));
		CreateP->SetStringField(TEXT("mapPath"), RegMap);
		CreateP->SetBoolField(TEXT("worldPartition"), false);
		CreateP->SetBoolField(TEXT("allowDiscardCurrentUnsaved"), true);
		TestTrue(TEXT("create regular map"), TryApplyWorldEdit(CreateP, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> SubCreate = MakeShared<FJsonObject>();
		SubCreate->SetStringField(TEXT("action"), TEXT("manage_sublevel"));
		SubCreate->SetStringField(TEXT("mode"), TEXT("create"));
		SubCreate->SetStringField(TEXT("sublevelPath"), SubClassic);
		SubCreate->SetStringField(TEXT("streamingClass"), TEXT("Dynamic"));
		TestTrue(TEXT("manage_sublevel create"), TryApplyWorldEdit(SubCreate, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> SubCfg = MakeShared<FJsonObject>();
		SubCfg->SetStringField(TEXT("action"), TEXT("manage_sublevel"));
		SubCfg->SetStringField(TEXT("mode"), TEXT("configure"));
		SubCfg->SetStringField(TEXT("sublevelPath"), SubClassic);
		SubCfg->SetStringField(TEXT("streamingClass"), TEXT("AlwaysLoaded"));
		SubCfg->SetObjectField(TEXT("transform"), MakeTransformObj(500.0, 0.0, 0.0));
		TestTrue(TEXT("manage_sublevel configure"), TryApplyWorldEdit(SubCfg, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("streamingClass changed"), Res->GetStringField(TEXT("streamingClass")), FString(TEXT("LevelStreamingAlwaysLoaded")));

		// Spawn actor in PersistentLevel and move into SubClassic
		TSharedRef<FJsonObject> SpawnP = MakeShared<FJsonObject>();
		SpawnP->SetStringField(TEXT("action"), TEXT("spawn_actor"));
		SpawnP->SetStringField(TEXT("actorClass"), TEXT("PointLight"));
		SpawnP->SetStringField(TEXT("label"), TEXT("MoveMeLight"));
		TestTrue(TEXT("spawn light"), TryApplyWorldEdit(SpawnP, Res, ErrCode, ErrMsg));
		const FString LightGuid = Res->GetStringField(TEXT("guid"));

		TSharedRef<FJsonObject> MoveP = MakeShared<FJsonObject>();
		MoveP->SetStringField(TEXT("action"), TEXT("manage_sublevel"));
		MoveP->SetStringField(TEXT("mode"), TEXT("move_actors"));
		MoveP->SetStringField(TEXT("sublevelPath"), SubClassic);
		TArray<TSharedPtr<FJsonValue>> Guids;
		Guids.Add(MakeShared<FJsonValueString>(LightGuid));
		MoveP->SetArrayField(TEXT("actorGuids"), Guids);
		TestTrue(TEXT("manage_sublevel move_actors"), TryApplyWorldEdit(MoveP, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("moved 1 actor"), static_cast<int32>(Res->GetNumberField(TEXT("movedCount"))), 1);

		TSharedRef<FJsonObject> RemP = MakeShared<FJsonObject>();
		RemP->SetStringField(TEXT("action"), TEXT("manage_sublevel"));
		RemP->SetStringField(TEXT("mode"), TEXT("remove"));
		RemP->SetStringField(TEXT("sublevelPath"), SubClassic);
		TestTrue(TEXT("manage_sublevel remove"), TryApplyWorldEdit(RemP, Res, ErrCode, ErrMsg));
		TestTrue(TEXT("sublevel removed"), Res->GetBoolField(TEXT("removed")));
	}

	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitWorldEditP0BActorsAndBatchTest,
	"UEAgentKit.WorldEdit.P0B.ActorsComponentsAndBatch",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FUEAgentKitWorldEditP0BActorsAndBatchTest::RunTest(const FString& Parameters)
{
	using namespace UEAgentKitWorldEdit;
	using namespace UEAgentKitWorldInspect;
	using namespace UEAgentKitWorldEditP0BTestPrivate;

	CleanupTestFolder();
	SetWorldEditEnabledForTest(true);
	ON_SCOPE_EXIT
	{
		ClearWorldEditEnabledForTest();
		CleanupTestFolder();
	};

	const FString ActorMap = TestRootGamePath + TEXT("/ActorMap");
	const FString HlodLayerPath = TestRootGamePath + TEXT("/HLOD_TestLayer");

	TSharedPtr<FJsonObject> Res;
	FString ErrCode, ErrMsg;

	// Create WP map + test HLODLayer
	{
		TSharedRef<FJsonObject> CreateP = MakeShared<FJsonObject>();
		CreateP->SetStringField(TEXT("action"), TEXT("create_map"));
		CreateP->SetStringField(TEXT("mapPath"), ActorMap);
		CreateP->SetBoolField(TEXT("worldPartition"), true);
		CreateP->SetBoolField(TEXT("allowDiscardCurrentUnsaved"), true);
		TestTrue(TEXT("create ActorMap"), TryApplyWorldEdit(CreateP, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> HlodP = MakeShared<FJsonObject>();
		HlodP->SetStringField(TEXT("action"), TEXT("manage_hlod_layer"));
		HlodP->SetStringField(TEXT("mode"), TEXT("create"));
		HlodP->SetStringField(TEXT("assetPath"), HlodLayerPath);
		HlodP->SetStringField(TEXT("layerType"), TEXT("Instancing"));
		TestTrue(TEXT("create HLODLayer"), TryApplyWorldEdit(HlodP, Res, ErrCode, ErrMsg));
	}

	// 1. spawn_actor with StaticMesh, folder, WP/HLOD flags
	FString CubeGuid;
	{
		TSharedRef<FJsonObject> SpawnP = MakeShared<FJsonObject>();
		SpawnP->SetStringField(TEXT("action"), TEXT("spawn_actor"));
		SpawnP->SetStringField(TEXT("actorClass"), TEXT("StaticMeshActor"));
		SpawnP->SetStringField(TEXT("label"), TEXT("HeroCube"));
		SpawnP->SetStringField(TEXT("folderPath"), TEXT("Props/Cubes"));
		SpawnP->SetStringField(TEXT("staticMesh"), TEXT("/Engine/BasicShapes/Cube.Cube"));
		SpawnP->SetObjectField(TEXT("transform"), MakeTransformObj(1000.0, 2000.0, 100.0));
		SpawnP->SetBoolField(TEXT("isSpatiallyLoaded"), true);
		SpawnP->SetBoolField(TEXT("includeInHLOD"), true);
		TestTrue(TEXT("spawn HeroCube"), TryApplyWorldEdit(SpawnP, Res, ErrCode, ErrMsg));
		CubeGuid = Res->GetStringField(TEXT("guid"));
		TestFalse(TEXT("HeroCube has valid guid"), CubeGuid.IsEmpty());
	}

	// 2. duplicate_actor x2
	FString Dup2Guid;
	{
		TSharedRef<FJsonObject> DupP = MakeShared<FJsonObject>();
		DupP->SetStringField(TEXT("action"), TEXT("duplicate_actor"));
		DupP->SetStringField(TEXT("actorGuid"), CubeGuid);
		DupP->SetNumberField(TEXT("count"), 2);
		DupP->SetObjectField(TEXT("offsetStep"), MakeVecObj(500.0, 0.0, 0.0));
		DupP->SetStringField(TEXT("labelPrefix"), TEXT("CubeCopy"));
		DupP->SetStringField(TEXT("folderPath"), TEXT("Props/Cubes"));
		TestTrue(TEXT("duplicate HeroCube x2"), TryApplyWorldEdit(DupP, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("duplicatedCount == 2"), static_cast<int32>(Res->GetNumberField(TEXT("duplicatedCount"))), 2);
		const TArray<TSharedPtr<FJsonValue>>& Created = Res->GetArrayField(TEXT("createdActors"));
		Dup2Guid = Created[1]->AsObject()->GetStringField(TEXT("guid"));
	}

	// 3. query_actors with classFilter + folderPrefix + spatial bounds
	{
		TSharedRef<FJsonObject> QP = MakeShared<FJsonObject>();
		QP->SetStringField(TEXT("action"), TEXT("query_actors"));
		QP->SetStringField(TEXT("classFilter"), TEXT("StaticMeshActor"));
		QP->SetStringField(TEXT("folderPrefix"), TEXT("Props/Cubes"));
		QP->SetObjectField(TEXT("boundsMin"), MakeVecObj(800.0, 1800.0, -200.0));
		QP->SetObjectField(TEXT("boundsMax"), MakeVecObj(1700.0, 2200.0, 400.0));
		TestTrue(TEXT("query_actors spatial filter"), TryInspectWorld(QP, Res, ErrCode, ErrMsg));
		// HeroCube (1000) and CubeCopy_1 (1500) overlap [800, 1700]; CubeCopy_2 (2000) is outside!
		TestEqual(TEXT("spatial box matched 2 cubes"), static_cast<int32>(Res->GetNumberField(TEXT("totalCount"))), 2);
	}

	// 4. inspect_actor + set_actor_properties (componentProperties + HLODLayer + includeInHLOD)
	{
		TSharedRef<FJsonObject> InspP = MakeShared<FJsonObject>();
		InspP->SetStringField(TEXT("action"), TEXT("inspect_actor"));
		InspP->SetStringField(TEXT("actorGuid"), CubeGuid);
		InspP->SetBoolField(TEXT("includeAllProperties"), true);
		TestTrue(TEXT("inspect_actor HeroCube"), TryInspectWorld(InspP, Res, ErrCode, ErrMsg));
		const TSharedPtr<FJsonObject> ActorJson = Res->GetObjectField(TEXT("actor"));
		TestTrue(TEXT("HeroCube has components"), ActorJson->GetNumberField(TEXT("componentCount")) >= 1.0);

		TSharedRef<FJsonObject> SetP = MakeShared<FJsonObject>();
		SetP->SetStringField(TEXT("action"), TEXT("set_actor_properties"));
		SetP->SetStringField(TEXT("actorGuid"), CubeGuid);
		SetP->SetStringField(TEXT("hlodLayer"), HlodLayerPath);
		SetP->SetBoolField(TEXT("includeInHLOD"), false);
		SetP->SetStringField(TEXT("staticMesh"), TEXT("/Engine/BasicShapes/Sphere.Sphere"));
		TestTrue(TEXT("set_actor_properties on HeroCube"), TryApplyWorldEdit(SetP, Res, ErrCode, ErrMsg));
		TestTrue(TEXT("changedFieldCount >= 3"), Res->GetNumberField(TEXT("changedFieldCount")) >= 3.0);

		// Verify via inspect_actor
		TestTrue(TEXT("re-inspect HeroCube"), TryInspectWorld(InspP, Res, ErrCode, ErrMsg));
		const TSharedPtr<FJsonObject> AfterActor = Res->GetObjectField(TEXT("actor"));
		TestFalse(TEXT("includeInHLOD updated to false"), AfterActor->GetBoolField(TEXT("includeInHLOD")));
		TestTrue(TEXT("hlodLayer updated"), AfterActor->GetStringField(TEXT("hlodLayer")).Contains(TEXT("HLOD_TestLayer")));
	}

	// 5. batch_edit_actors across Props/Cubes + delete_actor
	{
		TSharedRef<FJsonObject> BatchP = MakeShared<FJsonObject>();
		BatchP->SetStringField(TEXT("action"), TEXT("batch_edit_actors"));
		BatchP->SetStringField(TEXT("folderPrefix"), TEXT("Props/Cubes"));
		BatchP->SetBoolField(TEXT("includeInHLOD"), true);
		BatchP->SetStringField(TEXT("hlodLayer"), HlodLayerPath);
		TestTrue(TEXT("preview batch_edit_actors"), TryPreviewWorldEdit(BatchP, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("preview matched 3 cubes"), static_cast<int32>(Res->GetNumberField(TEXT("matchedCount"))), 3);

		TestTrue(TEXT("apply batch_edit_actors"), TryApplyWorldEdit(BatchP, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("batch matched 3 cubes"), static_cast<int32>(Res->GetNumberField(TEXT("matchedCount"))), 3);

		TSharedRef<FJsonObject> DelP = MakeShared<FJsonObject>();
		DelP->SetStringField(TEXT("action"), TEXT("delete_actor"));
		DelP->SetStringField(TEXT("actorGuid"), Dup2Guid);
		TestTrue(TEXT("delete CubeCopy_2"), TryApplyWorldEdit(DelP, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("deletedCount == 1"), static_cast<int32>(Res->GetNumberField(TEXT("deletedCount"))), 1);

		TSharedRef<FJsonObject> QP = MakeShared<FJsonObject>();
		QP->SetStringField(TEXT("action"), TEXT("query_actors"));
		QP->SetStringField(TEXT("folderPrefix"), TEXT("Props/Cubes"));
		TestTrue(TEXT("query remaining cubes"), TryInspectWorld(QP, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("2 cubes remain after delete"), static_cast<int32>(Res->GetNumberField(TEXT("totalCount"))), 2);
	}

	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitWorldEditP0BDataLayersAndCellsTest,
	"UEAgentKit.WorldEdit.P0B.DataLayersAndWPCells",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FUEAgentKitWorldEditP0BDataLayersAndCellsTest::RunTest(const FString& Parameters)
{
	using namespace UEAgentKitWorldEdit;
	using namespace UEAgentKitWorldInspect;
	using namespace UEAgentKitWorldEditP0BTestPrivate;

	CleanupTestFolder();
	SetWorldEditEnabledForTest(true);
	ON_SCOPE_EXIT
	{
		ClearWorldEditEnabledForTest();
		CleanupTestFolder();
	};

	const FString DlMap = TestRootGamePath + TEXT("/DataLayerMap");
	const FString ParentDlAsset = TestRootGamePath + TEXT("/DL_Parent");
	const FString ChildDlAsset = TestRootGamePath + TEXT("/DL_Child");

	TSharedPtr<FJsonObject> Res;
	FString ErrCode, ErrMsg;

	// Create WP map
	{
		TSharedRef<FJsonObject> CreateP = MakeShared<FJsonObject>();
		CreateP->SetStringField(TEXT("action"), TEXT("create_map"));
		CreateP->SetStringField(TEXT("mapPath"), DlMap);
		CreateP->SetBoolField(TEXT("worldPartition"), true);
		CreateP->SetBoolField(TEXT("allowDiscardCurrentUnsaved"), true);
		TestTrue(TEXT("create DataLayerMap"), TryApplyWorldEdit(CreateP, Res, ErrCode, ErrMsg));
	}

	// 1. Create parent & child DataLayers + configure InitialRuntimeState
	{
		TSharedRef<FJsonObject> CreateParent = MakeShared<FJsonObject>();
		CreateParent->SetStringField(TEXT("action"), TEXT("manage_data_layer"));
		CreateParent->SetStringField(TEXT("mode"), TEXT("create"));
		CreateParent->SetStringField(TEXT("assetPath"), ParentDlAsset);
		CreateParent->SetStringField(TEXT("dataLayerType"), TEXT("Runtime"));
		CreateParent->SetStringField(TEXT("initialRuntimeState"), TEXT("Loaded"));
		TestTrue(TEXT("create DL_Parent"), TryApplyWorldEdit(CreateParent, Res, ErrCode, ErrMsg));
		TestTrue(TEXT("DL_Parent created"), Res->GetBoolField(TEXT("created")));

		TSharedRef<FJsonObject> CreateChild = MakeShared<FJsonObject>();
		CreateChild->SetStringField(TEXT("action"), TEXT("manage_data_layer"));
		CreateChild->SetStringField(TEXT("mode"), TEXT("create"));
		CreateChild->SetStringField(TEXT("assetPath"), ChildDlAsset);
		CreateChild->SetStringField(TEXT("dataLayerType"), TEXT("Runtime"));
		CreateChild->SetStringField(TEXT("initialRuntimeState"), TEXT("Unloaded"));
		CreateChild->SetStringField(TEXT("parentDataLayer"), ParentDlAsset);
		TestTrue(TEXT("create DL_Child under DL_Parent"), TryApplyWorldEdit(CreateChild, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> CfgChild = MakeShared<FJsonObject>();
		CfgChild->SetStringField(TEXT("action"), TEXT("manage_data_layer"));
		CfgChild->SetStringField(TEXT("mode"), TEXT("configure"));
		CfgChild->SetStringField(TEXT("dataLayer"), ChildDlAsset);
		CfgChild->SetStringField(TEXT("initialRuntimeState"), TEXT("Activated"));
		TestTrue(TEXT("configure DL_Child -> Activated"), TryApplyWorldEdit(CfgChild, Res, ErrCode, ErrMsg));
	}

	// 2. Spawn 2 actors, assign to DL_Child, query by DataLayer, then remove 1
	FString A1Guid, A2Guid;
	{
		TSharedRef<FJsonObject> S1 = MakeShared<FJsonObject>();
		S1->SetStringField(TEXT("action"), TEXT("spawn_actor"));
		S1->SetStringField(TEXT("actorClass"), TEXT("StaticMeshActor"));
		S1->SetStringField(TEXT("label"), TEXT("DL_Actor_1"));
		S1->SetStringField(TEXT("staticMesh"), TEXT("/Engine/BasicShapes/Cube.Cube"));
		S1->SetObjectField(TEXT("transform"), MakeTransformObj(500.0, 500.0, 0.0));
		S1->SetBoolField(TEXT("isSpatiallyLoaded"), true);
		TestTrue(TEXT("spawn DL_Actor_1"), TryApplyWorldEdit(S1, Res, ErrCode, ErrMsg));
		A1Guid = Res->GetStringField(TEXT("guid"));

		TSharedRef<FJsonObject> S2 = MakeShared<FJsonObject>();
		S2->SetStringField(TEXT("action"), TEXT("spawn_actor"));
		S2->SetStringField(TEXT("actorClass"), TEXT("StaticMeshActor"));
		S2->SetStringField(TEXT("label"), TEXT("DL_Actor_2"));
		S2->SetStringField(TEXT("staticMesh"), TEXT("/Engine/BasicShapes/Cube.Cube"));
		S2->SetObjectField(TEXT("transform"), MakeTransformObj(30000.0, 30000.0, 0.0));
		S2->SetBoolField(TEXT("isSpatiallyLoaded"), true);
		TestTrue(TEXT("spawn DL_Actor_2"), TryApplyWorldEdit(S2, Res, ErrCode, ErrMsg));
		A2Guid = Res->GetStringField(TEXT("guid"));

		TSharedRef<FJsonObject> AssignAdd = MakeShared<FJsonObject>();
		AssignAdd->SetStringField(TEXT("action"), TEXT("assign_data_layers"));
		AssignAdd->SetStringField(TEXT("mode"), TEXT("add"));
		TArray<TSharedPtr<FJsonValue>> Dls;
		Dls.Add(MakeShared<FJsonValueString>(ChildDlAsset));
		AssignAdd->SetArrayField(TEXT("dataLayers"), Dls);
		TArray<TSharedPtr<FJsonValue>> Guids;
		Guids.Add(MakeShared<FJsonValueString>(A1Guid));
		Guids.Add(MakeShared<FJsonValueString>(A2Guid));
		AssignAdd->SetArrayField(TEXT("actorGuids"), Guids);
		TestTrue(TEXT("assign_data_layers add x2"), TryApplyWorldEdit(AssignAdd, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("modifiedActorCount == 2"), static_cast<int32>(Res->GetNumberField(TEXT("modifiedActorCount"))), 2);

		TSharedRef<FJsonObject> QDl = MakeShared<FJsonObject>();
		QDl->SetStringField(TEXT("action"), TEXT("query_actors"));
		QDl->SetStringField(TEXT("dataLayer"), ChildDlAsset);
		TestTrue(TEXT("query_actors by DataLayer"), TryInspectWorld(QDl, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("2 actors in DL_Child"), static_cast<int32>(Res->GetNumberField(TEXT("totalCount"))), 2);

		// Remove A2 from DL_Child
		TSharedRef<FJsonObject> AssignRem = MakeShared<FJsonObject>();
		AssignRem->SetStringField(TEXT("action"), TEXT("assign_data_layers"));
		AssignRem->SetStringField(TEXT("mode"), TEXT("remove"));
		AssignRem->SetArrayField(TEXT("dataLayers"), Dls);
		TArray<TSharedPtr<FJsonValue>> OneGuid;
		OneGuid.Add(MakeShared<FJsonValueString>(A2Guid));
		AssignRem->SetArrayField(TEXT("actorGuids"), OneGuid);
		TestTrue(TEXT("assign_data_layers remove x1"), TryApplyWorldEdit(AssignRem, Res, ErrCode, ErrMsg));

		TestTrue(TEXT("re-query DL_Child"), TryInspectWorld(QDl, Res, ErrCode, ErrMsg));
		TestEqual(TEXT("1 actor left in DL_Child"), static_cast<int32>(Res->GetNumberField(TEXT("totalCount"))), 1);
	}

	// 3. Save map & inspect_world_partition with includeCells=true & includeActorDescs=true
	{
		TSharedRef<FJsonObject> SaveP = MakeShared<FJsonObject>();
		SaveP->SetStringField(TEXT("mapPath"), DlMap);
		TArray<TSharedPtr<FJsonValue>> ExtraAssets;
		ExtraAssets.Add(MakeShared<FJsonValueString>(ParentDlAsset));
		ExtraAssets.Add(MakeShared<FJsonValueString>(ChildDlAsset));
		SaveP->SetArrayField(TEXT("assetPaths"), ExtraAssets);
		TestTrue(TEXT("save DataLayerMap and DataLayer assets"), TrySaveWorldPackages(SaveP, Res, ErrCode, ErrMsg));

		TSharedRef<FJsonObject> WpP = MakeShared<FJsonObject>();
		WpP->SetStringField(TEXT("action"), TEXT("inspect_world_partition"));
		WpP->SetBoolField(TEXT("includeCells"), true);
		WpP->SetBoolField(TEXT("includeActorDescs"), true);
		TestTrue(TEXT("inspect_world_partition with cells & actorDescs"), TryInspectWorld(WpP, Res, ErrCode, ErrMsg));
		const TSharedPtr<FJsonObject> WpObj = Res->GetObjectField(TEXT("worldPartition"));
		TestTrue(TEXT("occupiedCellCount >= 2 (actors placed 300m apart)"), WpObj->GetNumberField(TEXT("occupiedCellCount")) >= 2.0);
		TestTrue(TEXT("actorDescs array populated"), WpObj->GetArrayField(TEXT("actorDescs")).Num() >= 2);
	}

	// 4. Delete DL_Child instance
	{
		TSharedRef<FJsonObject> DelDl = MakeShared<FJsonObject>();
		DelDl->SetStringField(TEXT("action"), TEXT("manage_data_layer"));
		DelDl->SetStringField(TEXT("mode"), TEXT("delete"));
		DelDl->SetStringField(TEXT("dataLayer"), ChildDlAsset);
		TestTrue(TEXT("delete DL_Child instance"), TryApplyWorldEdit(DelDl, Res, ErrCode, ErrMsg));
		TestTrue(TEXT("deletedInstance == true"), Res->GetBoolField(TEXT("deletedInstance")));
	}

	return true;
}

#endif
