#include "Misc/AutomationTest.h"

#if WITH_DEV_AUTOMATION_TESTS

#include "BlueprintPatchExperimental.h"
#include "BlueprintStructEditExperimental.h"

#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Engine/Blueprint.h"
#include "GameFramework/Actor.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "UObject/Package.h"

namespace
{
	TSharedRef<FJsonObject> MakePinJson(const TCHAR* Name, const TCHAR* Type)
	{
		TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
		Obj->SetStringField(TEXT("name"), Name);
		Obj->SetStringField(TEXT("type"), Type);
		return Obj;
	}
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitBlueprintStructFunctionTest,
	"UEAgentKit.BlueprintStruct.FunctionsAndLocals",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FUEAgentKitBlueprintStructFunctionTest::RunTest(const FString& Parameters)
{
	UEAgentKitBlueprintPatchExperimental::SetExperimentalWriteEnabledForTest(true);
	ON_SCOPE_EXIT
	{
		UEAgentKitBlueprintPatchExperimental::ResetExperimentalWriteForTest();
	};

	const FString PackageName = FString::Printf(
		TEXT("/Game/UEAgentKitTemp/BP_StructFuncTest_%s"),
		*FGuid::NewGuid().ToString(EGuidFormats::Digits));
	UPackage* Package = CreatePackage(*PackageName);
	UBlueprint* Blueprint = FKismetEditorUtilities::CreateBlueprint(
		AActor::StaticClass(),
		Package,
		TEXT("BP_StructFuncTest"),
		BPTYPE_Normal,
		UBlueprint::StaticClass(),
		UBlueprintGeneratedClass::StaticClass());
	if (!TestNotNull(TEXT("temp blueprint created"), Blueprint))
	{
		return false;
	}
	const FString AssetPath = Blueprint->GetPathName();

	// 1. createFunction with typed inputs/outputs and Pure flag
	TSharedRef<FJsonObject> CreateFuncParams = MakeShared<FJsonObject>();
	CreateFuncParams->SetStringField(TEXT("operation"), TEXT("createFunction"));
	CreateFuncParams->SetStringField(TEXT("assetPath"), AssetPath);
	CreateFuncParams->SetStringField(TEXT("functionName"), TEXT("ComputeDamage"));
	CreateFuncParams->SetBoolField(TEXT("isPure"), true);
	CreateFuncParams->SetArrayField(TEXT("inputs"), {
		MakeShared<FJsonValueObject>(MakePinJson(TEXT("BaseDamage"), TEXT("float"))),
		MakeShared<FJsonValueObject>(MakePinJson(TEXT("HitPos"), TEXT("vector"))),
	});
	CreateFuncParams->SetArrayField(TEXT("outputs"), {
		MakeShared<FJsonValueObject>(MakePinJson(TEXT("FinalDamage"), TEXT("float"))),
	});

	TSharedPtr<FJsonObject> CreateFuncResult;
	FString ErrorCode;
	FString ErrorMessage;
	if (!TestTrue(
			TEXT("createFunction succeeds"),
			UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(
				CreateFuncParams,
				CreateFuncResult,
				ErrorCode,
				ErrorMessage))
		|| !TestTrue(TEXT("createFunction result valid"), CreateFuncResult.IsValid()))
	{
		AddError(ErrorCode + TEXT(": ") + ErrorMessage);
		return false;
	}
	const FString FuncGraphGuid = CreateFuncResult->GetStringField(TEXT("graphGuid"));
	TestFalse(TEXT("graphGuid is non-empty"), FuncGraphGuid.IsEmpty());
	TestFalse(TEXT("entryNodeGuid is non-empty"), CreateFuncResult->GetStringField(TEXT("entryNodeGuid")).IsEmpty());
	TestFalse(TEXT("resultNodeGuid is non-empty"), CreateFuncResult->GetStringField(TEXT("resultNodeGuid")).IsEmpty());

	// 2. editFunctionSignature: add input & remove output
	TSharedRef<FJsonObject> EditParams = MakeShared<FJsonObject>();
	EditParams->SetStringField(TEXT("operation"), TEXT("editFunctionSignature"));
	EditParams->SetStringField(TEXT("assetPath"), AssetPath);
	EditParams->SetStringField(TEXT("graphGuid"), FuncGraphGuid);
	EditParams->SetArrayField(TEXT("addInputs"), {
		MakeShared<FJsonValueObject>(MakePinJson(TEXT("Multiplier"), TEXT("double"))),
	});
	EditParams->SetArrayField(TEXT("removeInputs"), {
		MakeShared<FJsonValueString>(TEXT("HitPos")),
	});
	TSharedPtr<FJsonObject> EditResult;
	TestTrue(
		TEXT("editFunctionSignature succeeds"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(
			EditParams,
			EditResult,
			ErrorCode,
			ErrorMessage));

	// 3. createLocalVariable & removeLocalVariable
	TSharedRef<FJsonObject> CreateLocalParams = MakeShared<FJsonObject>();
	CreateLocalParams->SetStringField(TEXT("operation"), TEXT("createLocalVariable"));
	CreateLocalParams->SetStringField(TEXT("assetPath"), AssetPath);
	CreateLocalParams->SetStringField(TEXT("graphGuid"), FuncGraphGuid);
	CreateLocalParams->SetStringField(TEXT("name"), TEXT("TempScore"));
	CreateLocalParams->SetStringField(TEXT("type"), TEXT("int"));
	CreateLocalParams->SetStringField(TEXT("defaultValue"), TEXT("10"));
	TSharedPtr<FJsonObject> CreateLocalResult;
	TestTrue(
		TEXT("createLocalVariable succeeds"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(
			CreateLocalParams,
			CreateLocalResult,
			ErrorCode,
			ErrorMessage));
	if (CreateLocalResult.IsValid())
	{
		TestFalse(TEXT("local variableGuid assigned"), CreateLocalResult->GetStringField(TEXT("variableGuid")).IsEmpty());
	}

	TSharedRef<FJsonObject> RemoveLocalParams = MakeShared<FJsonObject>();
	RemoveLocalParams->SetStringField(TEXT("operation"), TEXT("removeLocalVariable"));
	RemoveLocalParams->SetStringField(TEXT("assetPath"), AssetPath);
	RemoveLocalParams->SetStringField(TEXT("graphGuid"), FuncGraphGuid);
	RemoveLocalParams->SetStringField(TEXT("name"), TEXT("TempScore"));
	TSharedPtr<FJsonObject> RemoveLocalResult;
	TestTrue(
		TEXT("removeLocalVariable succeeds"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(
			RemoveLocalParams,
			RemoveLocalResult,
			ErrorCode,
			ErrorMessage));

	// 4. removeFunction
	TSharedRef<FJsonObject> RemoveFuncParams = MakeShared<FJsonObject>();
	RemoveFuncParams->SetStringField(TEXT("operation"), TEXT("removeFunction"));
	RemoveFuncParams->SetStringField(TEXT("assetPath"), AssetPath);
	RemoveFuncParams->SetStringField(TEXT("graphGuid"), FuncGraphGuid);
	TSharedPtr<FJsonObject> RemoveFuncResult;
	TestTrue(
		TEXT("removeFunction succeeds"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(
			RemoveFuncParams,
			RemoveFuncResult,
			ErrorCode,
			ErrorMessage));

	// 5. Reject UserConstructionScript removal
	TSharedRef<FJsonObject> BadRemove = MakeShared<FJsonObject>();
	BadRemove->SetStringField(TEXT("operation"), TEXT("removeFunction"));
	BadRemove->SetStringField(TEXT("assetPath"), AssetPath);
	BadRemove->SetStringField(TEXT("functionName"), TEXT("UserConstructionScript"));
	TSharedPtr<FJsonObject> BadResult;
	TestFalse(
		TEXT("UserConstructionScript cannot be removed"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(
			BadRemove,
			BadResult,
			ErrorCode,
			ErrorMessage));
	TestEqual(TEXT("protected function error code"), ErrorCode, FString(TEXT("blueprint-struct-protected-function")));
	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitBlueprintStructScsAndInterfaceTest,
	"UEAgentKit.BlueprintStruct.ScsAndInterfaces",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FUEAgentKitBlueprintStructScsAndInterfaceTest::RunTest(const FString& Parameters)
{
	UEAgentKitBlueprintPatchExperimental::SetExperimentalWriteEnabledForTest(true);
	ON_SCOPE_EXIT
	{
		UEAgentKitBlueprintPatchExperimental::ResetExperimentalWriteForTest();
	};

	const FString PackageName = FString::Printf(
		TEXT("/Game/UEAgentKitTemp/BP_StructScsTest_%s"),
		*FGuid::NewGuid().ToString(EGuidFormats::Digits));
	UPackage* Package = CreatePackage(*PackageName);
	UBlueprint* Blueprint = FKismetEditorUtilities::CreateBlueprint(
		AActor::StaticClass(),
		Package,
		TEXT("BP_StructScsTest"),
		BPTYPE_Normal,
		UBlueprint::StaticClass(),
		UBlueprintGeneratedClass::StaticClass());
	if (!TestNotNull(TEXT("temp actor blueprint created"), Blueprint))
	{
		return false;
	}
	const FString AssetPath = Blueprint->GetPathName();

	FString ErrorCode;
	FString ErrorMessage;
	TSharedPtr<FJsonObject> Result;

	// 1. addComponent: root SceneComponent + child StaticMeshComponent
	TSharedRef<FJsonObject> AddRoot = MakeShared<FJsonObject>();
	AddRoot->SetStringField(TEXT("operation"), TEXT("addComponent"));
	AddRoot->SetStringField(TEXT("assetPath"), AssetPath);
	AddRoot->SetStringField(TEXT("componentClass"), TEXT("/Script/Engine.SceneComponent"));
	AddRoot->SetStringField(TEXT("componentName"), TEXT("WeaponRoot"));
	AddRoot->SetBoolField(TEXT("isSceneRoot"), true);
	TestTrue(
		TEXT("addComponent root succeeds"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(AddRoot, Result, ErrorCode, ErrorMessage));

	TSharedRef<FJsonObject> AddMesh = MakeShared<FJsonObject>();
	AddMesh->SetStringField(TEXT("operation"), TEXT("addComponent"));
	AddMesh->SetStringField(TEXT("assetPath"), AssetPath);
	AddMesh->SetStringField(TEXT("componentClass"), TEXT("/Script/Engine.StaticMeshComponent"));
	AddMesh->SetStringField(TEXT("componentName"), TEXT("WeaponMesh"));
	AddMesh->SetStringField(TEXT("parentComponentName"), TEXT("WeaponRoot"));
	AddMesh->SetStringField(TEXT("attachSocketName"), TEXT("GripSocket"));
	TestTrue(
		TEXT("addComponent child succeeds"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(AddMesh, Result, ErrorCode, ErrorMessage));

	// 2. reparentComponent cycle refusal (cannot reparent WeaponRoot under its child WeaponMesh)
	TSharedRef<FJsonObject> BadReparent = MakeShared<FJsonObject>();
	BadReparent->SetStringField(TEXT("operation"), TEXT("reparentComponent"));
	BadReparent->SetStringField(TEXT("assetPath"), AssetPath);
	BadReparent->SetStringField(TEXT("componentName"), TEXT("WeaponRoot"));
	BadReparent->SetStringField(TEXT("newParentComponentName"), TEXT("WeaponMesh"));
	TestFalse(
		TEXT("cyclic reparentComponent is refused"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(BadReparent, Result, ErrorCode, ErrorMessage));
	TestEqual(TEXT("cycle error code"), ErrorCode, FString(TEXT("blueprint-struct-component-cycle")));

	// 3. removeComponent refuses deleting parent with children unless promoteChildren=true
	TSharedRef<FJsonObject> BadDelete = MakeShared<FJsonObject>();
	BadDelete->SetStringField(TEXT("operation"), TEXT("removeComponent"));
	BadDelete->SetStringField(TEXT("assetPath"), AssetPath);
	BadDelete->SetStringField(TEXT("componentName"), TEXT("WeaponRoot"));
	TestFalse(
		TEXT("removeComponent with children refused by default"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(BadDelete, Result, ErrorCode, ErrorMessage));
	TestEqual(TEXT("has-children error code"), ErrorCode, FString(TEXT("blueprint-struct-component-has-children")));

	BadDelete->SetBoolField(TEXT("promoteChildren"), true);
	TestTrue(
		TEXT("removeComponent with promoteChildren=true succeeds"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(BadDelete, Result, ErrorCode, ErrorMessage));

	// 4. addInterface & removeInterface (native BlendableInterface)
	TSharedRef<FJsonObject> AddIface = MakeShared<FJsonObject>();
	AddIface->SetStringField(TEXT("operation"), TEXT("addInterface"));
	AddIface->SetStringField(TEXT("assetPath"), AssetPath);
	AddIface->SetStringField(TEXT("interfaceClass"), TEXT("/Script/Engine.BlendableInterface"));
	TestTrue(
		TEXT("addInterface succeeds"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(AddIface, Result, ErrorCode, ErrorMessage));

	TSharedRef<FJsonObject> RemoveIface = MakeShared<FJsonObject>();
	RemoveIface->SetStringField(TEXT("operation"), TEXT("removeInterface"));
	RemoveIface->SetStringField(TEXT("assetPath"), AssetPath);
	RemoveIface->SetStringField(TEXT("interfaceClass"), TEXT("/Script/Engine.BlendableInterface"));
	TestTrue(
		TEXT("removeInterface succeeds"),
		UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(RemoveIface, Result, ErrorCode, ErrorMessage));
	return true;
}

#endif
