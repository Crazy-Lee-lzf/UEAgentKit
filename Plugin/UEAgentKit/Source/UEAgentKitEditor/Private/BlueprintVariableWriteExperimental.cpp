#include "BlueprintVariableWriteExperimental.h"

#include "BlueprintContextSha256.h"
#include "BlueprintGraphLayoutApply.h"
#include "BlueprintK2PinTypeHelper.h"

#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraph/EdGraphPin.h"
#include "EdGraphSchema_K2.h"
#include "Editor.h"
#include "Engine/Blueprint.h"
#include "HAL/FileManager.h"
#include "K2Node_Variable.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Misc/PackageName.h"
#include "ScopedTransaction.h"
#include "UObject/Class.h"
#include "UObject/SavePackage.h"
#include "UObject/UnrealType.h"

DEFINE_LOG_CATEGORY_STATIC(LogUEAgentKitBlueprintVariableExperimental, Log, All);

namespace
{
	constexpr int32 MaxVariables = UEAgentKitBlueprintVariableExperimental::MaxVariablesPerApply;
	constexpr int32 MaxVariableName = 64;
	const TCHAR* const PreviewSchemaVersion = TEXT("ueak.blueprint-variable-preview/1.0");
	const TCHAR* const ApplySchemaVersion = TEXT("ueak.blueprint-variable-apply/1.0");
	const TCHAR* const SaveSchemaVersion = TEXT("ueak.blueprint-variable-save/1.0");
	const TCHAR* const VariablesFingerprintVersion = TEXT("ueak.blueprint-variable-state/1");


	struct FVariableTarget
	{
		FString Name;
		FString Type;
		FString DefaultValue;
		FName NameValue;
		FEdGraphPinType PinType;
		FGuid GuidAfter;
	};

	struct FVariablePlan
	{
		FString AssetPath;
		FString GraphGuid;
		FString PackageRevision;
		FString GraphFingerprint;
		FString VariablesFingerprintBefore;
		FString PlanId;
		int32 VariableCountBefore = 0;
		int32 NodeCount = 0;
		int32 LinkCount = 0;
		TArray<FVariableTarget> Targets;
	};

	struct FPlanContext
	{
		UBlueprint* Blueprint = nullptr;
		UEdGraph* Graph = nullptr;
		TSharedPtr<FJsonObject> Preflight;
	};

	struct FVariableReceipt
	{
		FString AssetPath;
		FString PackageRevision;
		FString VariablesFingerprint;
		int32 VariableCount = 0;
		TArray<TPair<FString, FString>> CreatedVariables;
	};

	TMap<FString, FVariableReceipt> RecentVariableApplies;

	bool Fail(
		FString& OutErrorCode,
		FString& OutErrorMessage,
		const TCHAR* Code,
		const FString& Message)
	{
		OutErrorCode = Code;
		OutErrorMessage = Message;
		return false;
	}

	bool RejectUnknownParams(
		const TSharedPtr<FJsonObject>& Params,
		const TSet<FString>& Allowed,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!Params.IsValid())
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				TEXT("Blueprint variable parameters must be one JSON object."));
		}
		TArray<FString> Keys;
		Params->Values.GetKeys(Keys);
		for (const FString& Key : Keys)
		{
			if (!Allowed.Contains(Key))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-variable-unknown-parameter"),
					FString::Printf(TEXT("Unknown blueprint variable parameter: %s"), *Key));
			}
		}
		return true;
	}

	bool ReadString(
		const TSharedPtr<FJsonObject>& Object,
		const TCHAR* Field,
		FString& OutValue,
		FString& OutErrorCode,
		FString& OutErrorMessage,
		const int32 MaxLength,
		const bool bAllowEmpty = false)
	{
		const TSharedPtr<FJsonValue> Value = Object->TryGetField(Field);
		if (!Value.IsValid() || Value->Type != EJson::String)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				FString::Printf(TEXT("%s must be one string."), Field));
		}
		OutValue = Value->AsString();
		if (OutValue.Len() > MaxLength || (!bAllowEmpty && OutValue.IsEmpty()))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				FString::Printf(
					TEXT("%s must be %sstring of at most %d characters."),
					Field,
					bAllowEmpty ? TEXT("a ") : TEXT("a non-empty "),
					MaxLength));
		}
		return true;
	}

	bool ReadCount(
		const TSharedPtr<FJsonObject>& Object,
		const TCHAR* Field,
		int32& OutValue,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		const TSharedPtr<FJsonValue> Value = Object->TryGetField(Field);
		if (!Value.IsValid() || Value->Type != EJson::Number)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				FString::Printf(TEXT("%s must be one number."), Field));
		}
		const double Number = Value->AsNumber();
		if (!FMath::IsFinite(Number) || Number < 0.0 || Number > 100000.0)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				FString::Printf(TEXT("%s must be a bounded non-negative integer."), Field));
		}
		const int32 Casted = static_cast<int32>(Number);
		if (static_cast<double>(Casted) != Number)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				FString::Printf(TEXT("%s must be one integer."), Field));
		}
		OutValue = Casted;
		return true;
	}

	bool IsSha256Text(const FString& Value)
	{
		if (!Value.StartsWith(TEXT("sha256:"), ESearchCase::CaseSensitive) || Value.Len() != 71)
		{
			return false;
		}
		for (int32 Index = 7; Index < Value.Len(); ++Index)
		{
			const TCHAR Character = Value[Index];
			const bool bHex =
				(Character >= TEXT('0') && Character <= TEXT('9'))
				|| (Character >= TEXT('a') && Character <= TEXT('f'));
			if (!bHex)
			{
				return false;
			}
		}
		return true;
	}

	bool IsTypeToken(const FString& Value, const TCHAR* Expected)
	{
		return Value.Equals(Expected, ESearchCase::CaseSensitive);
	}

	bool IsCanonicalVariableName(const FString& Name)
	{
		if (Name.IsEmpty() || Name.Len() > MaxVariableName)
		{
			return false;
		}
		const TCHAR First = Name[0];
		const bool bFirstOk =
			(First >= TEXT('A') && First <= TEXT('Z'))
			|| (First >= TEXT('a') && First <= TEXT('z'))
			|| First == TEXT('_');
		if (!bFirstOk)
		{
			return false;
		}
		for (int32 Index = 1; Index < Name.Len(); ++Index)
		{
			const TCHAR Character = Name[Index];
			const bool bOk =
				(Character >= TEXT('A') && Character <= TEXT('Z'))
				|| (Character >= TEXT('a') && Character <= TEXT('z'))
				|| (Character >= TEXT('0') && Character <= TEXT('9'))
				|| Character == TEXT('_');
			if (!bOk)
			{
				return false;
			}
		}
		return true;
	}

	bool MakePinType(
		const FString& Type,
		FEdGraphPinType& OutType,
		FString& OutCanonicalType,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		return UEAgentKitK2PinType::ParsePinTypeToken(
			Type,
			OutType,
			OutCanonicalType,
			OutErrorCode,
			OutErrorMessage);
	}

	FString DescribePinType(const FEdGraphPinType& Type)
	{
		FString Formatted;
		if (UEAgentKitK2PinType::FormatPinTypeToken(Type, Formatted))
		{
			// Preserve exact pre-B2 spelling for plain bool/int/double/string so
			// existing variable fingerprints stay bit-identical.
			if (Type.ContainerType == EPinContainerType::None
				&& !Type.bIsReference
				&& !Type.bIsConst
				&& !Type.bIsWeakPointer
				&& Type.PinSubCategoryObject == nullptr)
			{
				return Formatted;
			}
			FString Label = Formatted;
			if (Type.bIsReference)
			{
				Label += TEXT("&");
			}
			if (Type.bIsConst)
			{
				Label += TEXT(":const");
			}
			if (Type.bIsWeakPointer)
			{
				Label += TEXT(":weak");
			}
			return Label;
		}
		return FString::Printf(
			TEXT("unsupported:%s:%s"),
			*Type.PinCategory.ToString(),
			*Type.PinSubCategory.ToString());
	}

	bool MatchesDeclaredType(const FEdGraphPinType& Type, const FString& Declared)
	{
		return UEAgentKitK2PinType::PinTypeMatchesToken(Type, Declared);
	}

	bool IsVariableReferencedInGraphs(const UBlueprint* Blueprint, const FName VarName, FString& OutGraphName)
	{
		OutGraphName.Reset();
		if (Blueprint == nullptr)
		{
			return false;
		}
		auto ScanGraphs = [&](const TArray<TObjectPtr<UEdGraph>>& Graphs) -> bool
		{
			for (const TObjectPtr<UEdGraph>& GraphPtr : Graphs)
			{
				const UEdGraph* Graph = GraphPtr.Get();
				if (Graph == nullptr)
				{
					continue;
				}
				for (const UEdGraphNode* Node : Graph->Nodes)
				{
					const UK2Node_Variable* VarNode = Cast<UK2Node_Variable>(Node);
					if (VarNode != nullptr
						&& VarNode->VariableReference.IsSelfContext()
						&& VarNode->GetVarName() == VarName)
					{
						OutGraphName = Graph->GetName();
						return true;
					}
				}
			}
			return false;
		};
		return ScanGraphs(Blueprint->UbergraphPages)
			|| ScanGraphs(Blueprint->FunctionGraphs)
			|| ScanGraphs(Blueprint->MacroGraphs);
	}

	FString AppendField(const FString& Base, const FString& Value)
	{
		return Base + FString::Printf(TEXT("%d:%s|"), Value.Len(), *Value);
	}

	FString HashTextOrEmpty(const FString& Text)
	{
		FString Digest;
		if (!FBlueprintContextSha256::HashText(Text, Digest))
		{
			return FString();
		}
		return TEXT("sha256:") + Digest;
	}

	FString ComputeVariablesFingerprint(const UBlueprint* Blueprint)
	{
		if (Blueprint == nullptr)
		{
			return FString();
		}
		FString Canonical = AppendField(FString(), VariablesFingerprintVersion);
		Canonical = AppendField(Canonical, FString::FromInt(Blueprint->NewVariables.Num()));
		for (const FBPVariableDescription& Variable : Blueprint->NewVariables)
		{
			Canonical = AppendField(
				Canonical,
				Variable.VarGuid.ToString(EGuidFormats::DigitsWithHyphensLower));
			Canonical = AppendField(Canonical, Variable.VarName.ToString());
			Canonical = AppendField(Canonical, DescribePinType(Variable.VarType));
			Canonical = AppendField(Canonical, Variable.DefaultValue);
			Canonical = AppendField(
				Canonical,
				FString::Printf(TEXT("%llu"), Variable.PropertyFlags));
		}
		return HashTextOrEmpty(Canonical);
	}

	TArray<FString> JsonObjectKeys(const TSharedPtr<FJsonObject>& Object)
	{
		TArray<FString> Keys;
		Object->Values.GetKeys(Keys);
		Keys.Sort();
		return Keys;
	}

	void CollectExistingVariableNames(const UBlueprint* Blueprint, TSet<FName>& OutNames)
	{
		if (Blueprint == nullptr)
		{
			return;
		}
		TSet<FName> ClassVariables;
		FBlueprintEditorUtils::GetClassVariableList(Blueprint, ClassVariables, true);
		OutNames.Append(ClassVariables);
		for (const FBPVariableDescription& Variable : Blueprint->NewVariables)
		{
			OutNames.Add(Variable.VarName);
		}
		if (UClass* ParentClass = Blueprint->ParentClass)
		{
			TArray<UBlueprint*> ParentBlueprints;
			UBlueprint::GetBlueprintHierarchyFromClass(ParentClass, ParentBlueprints);
			for (const UBlueprint* Parent : ParentBlueprints)
			{
				if (Parent == nullptr)
				{
					continue;
				}
				for (const FBPVariableDescription& Variable : Parent->NewVariables)
				{
					OutNames.Add(Variable.VarName);
				}
			}
			for (TFieldIterator<FProperty> PropertyIt(ParentClass, EFieldIteratorFlags::IncludeSuper);
				PropertyIt;
				++PropertyIt)
			{
				OutNames.Add(PropertyIt->GetFName());
			}
		}
	}

	int32 FindVariableIndex(const UBlueprint* Blueprint, const FName Name)
	{
		if (Blueprint == nullptr)
		{
			return INDEX_NONE;
		}
		for (int32 Index = 0; Index < Blueprint->NewVariables.Num(); ++Index)
		{
			if (Blueprint->NewVariables[Index].VarName == Name)
			{
				return Index;
			}
		}
		return INDEX_NONE;
	}

	FBPVariableDescription MakeVariableDescription(
		const UEAgentKitBlueprintVariableExperimental::FAtomicVariableOperation& Operation,
		const FEdGraphPinType& PinType)
	{
		FBPVariableDescription Variable;
		Variable.VarName = FName(*Operation.Name);
		Variable.VarGuid = FGuid::NewGuid();
		Variable.VarType = PinType;
		Variable.FriendlyName = FName::NameToDisplayString(
			Operation.Name,
			IsTypeToken(Operation.Type, TEXT("bool")));
		uint64 Flags = CPF_Edit | CPF_BlueprintVisible;
		if (!Operation.bInstanceEditable && !Operation.bExposeOnSpawn)
		{
			Flags |= CPF_DisableEditOnInstance;
		}
		if (Operation.bExposeOnSpawn)
		{
			Flags |= CPF_ExposeOnSpawn;
		}
		Variable.PropertyFlags = Flags;
		Variable.ReplicationCondition = COND_None;
		Variable.Category = Operation.Category.IsEmpty()
			? UEdGraphSchema_K2::VR_DefaultCategory
			: FText::FromString(Operation.Category);
		Variable.DefaultValue = Operation.DefaultValue;
		if (IsTypeToken(Operation.Type, TEXT("string")))
		{
			Variable.SetMetaData(TEXT("MultiLine"), TEXT("true"));
		}
		if (!Operation.Tooltip.IsEmpty())
		{
			Variable.SetMetaData(FBlueprintMetadata::MD_Tooltip, Operation.Tooltip);
		}
		return Variable;
	}
}

bool UEAgentKitBlueprintVariableExperimental::TryResolveAtomicVariableOperation(
	UBlueprint* Blueprint,
	FAtomicVariableOperation& InOutOperation,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	if (Blueprint == nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-asset-not-loaded"),
			TEXT("The exact Blueprint must be loaded before a variable can be resolved."));
	}
	if (!IsCanonicalVariableName(InOutOperation.Name))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-name-invalid"),
			FString::Printf(
				TEXT("name must be 1-%d ASCII letters, digits or '_' and start with a letter or '_'."),
				MaxVariableName));
	}
	const FName NameValue(*InOutOperation.Name);
	if (InOutOperation.bRemove)
	{
		const int32 ExistingIndex = FindVariableIndex(Blueprint, NameValue);
		if (ExistingIndex == INDEX_NONE)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-not-found"),
				FString::Printf(
					TEXT("No member variable named %s exists on the Blueprint."),
					*InOutOperation.Name));
		}
		FString ReferencingGraph;
		if (IsVariableReferencedInGraphs(Blueprint, NameValue, ReferencingGraph))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-in-use"),
				FString::Printf(
					TEXT("Variable %s is still referenced by a variable node in graph %s; remove those nodes first."),
					*InOutOperation.Name,
					*ReferencingGraph));
		}
		const FBPVariableDescription& Existing = Blueprint->NewVariables[ExistingIndex];
		InOutOperation.bExistedBefore = true;
		InOutOperation.Type = DescribePinType(Existing.VarType);
		InOutOperation.DefaultValue = Existing.DefaultValue;
		return true;
	}

	FString ComposedToken;
	if (!UEAgentKitK2PinType::ComposeContainerToken(
			InOutOperation.Type,
			InOutOperation.ContainerType,
			InOutOperation.ValueType,
			ComposedToken,
			OutErrorCode,
			OutErrorMessage))
	{
		return false;
	}
	FEdGraphPinType PinType;
	FString CanonicalType;
	if (!MakePinType(ComposedToken, PinType, CanonicalType, OutErrorCode, OutErrorMessage))
	{
		return false;
	}
	InOutOperation.Type = CanonicalType;
	if (!UEAgentKitK2PinType::ValidateDefaultValueForToken(
			CanonicalType,
			InOutOperation.DefaultValue,
			OutErrorCode,
			OutErrorMessage))
	{
		return false;
	}
	if (InOutOperation.bExposeOnSpawn)
	{
		InOutOperation.bInstanceEditable = true;
	}
	// Same duplicate rule as the single writer's BuildPlan: own variables, class
	// variables, parent Blueprint variables and parent-class properties.
	TSet<FName> ExistingNames;
	CollectExistingVariableNames(Blueprint, ExistingNames);
	InOutOperation.bExistedBefore =
		ExistingNames.Contains(NameValue) || FindVariableIndex(Blueprint, NameValue) != INDEX_NONE;
	if (InOutOperation.bExistedBefore)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-duplicate-name"),
			FString::Printf(
				TEXT("The Blueprint already declares a variable named %s (including parent classes)."),
				*InOutOperation.Name));
	}
	return true;
}

bool UEAgentKitBlueprintVariableExperimental::TryApplyAtomicVariableOperations(
	UBlueprint* Blueprint,
	TArray<FAtomicVariableOperation>& InOutOperations,
	TArray<FGuid>& OutCreatedGuids,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	OutCreatedGuids.Reset();
	if (Blueprint == nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-asset-not-loaded"),
			TEXT("The exact Blueprint must be loaded before a variable can be modified."));
	}
	TArray<int32> AppliedIndices;
	auto RestoreApplied = [&]()
	{
		for (int32 Cursor = AppliedIndices.Num() - 1; Cursor >= 0; --Cursor)
		{
			FAtomicVariableOperation& Op = InOutOperations[AppliedIndices[Cursor]];
			if (Op.bRemove)
			{
				if (Op.bHasRemovedSnapshot && FindVariableIndex(Blueprint, FName(*Op.Name)) == INDEX_NONE)
				{
					const int32 InsertAt = FMath::Clamp(Op.RemovedIndex, 0, Blueprint->NewVariables.Num());
					Blueprint->NewVariables.Insert(Op.RemovedSnapshot, InsertAt);
				}
			}
			else
			{
				const int32 VarIdx = FindVariableIndex(Blueprint, FName(*Op.Name));
				if (VarIdx != INDEX_NONE)
				{
					Blueprint->NewVariables.RemoveAt(VarIdx);
				}
			}
		}
		AppliedIndices.Reset();
		OutCreatedGuids.Reset();
	};

	for (int32 OpIndex = 0; OpIndex < InOutOperations.Num(); ++OpIndex)
	{
		FAtomicVariableOperation& Operation = InOutOperations[OpIndex];
		const FName NameValue(*Operation.Name);
		if (Operation.bRemove)
		{
			const int32 ExistingIndex = FindVariableIndex(Blueprint, NameValue);
			if (ExistingIndex == INDEX_NONE)
			{
				RestoreApplied();
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-variable-not-found"),
					FString::Printf(
						TEXT("Variable %s disappeared before removal."),
						*Operation.Name));
			}
			FString ReferencingGraph;
			if (IsVariableReferencedInGraphs(Blueprint, NameValue, ReferencingGraph))
			{
				RestoreApplied();
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-variable-in-use"),
					FString::Printf(
						TEXT("Variable %s is referenced in graph %s; refusing removal."),
						*Operation.Name,
						*ReferencingGraph));
			}
			Operation.RemovedIndex = ExistingIndex;
			Operation.RemovedSnapshot = Blueprint->NewVariables[ExistingIndex];
			Operation.bHasRemovedSnapshot = true;
			Blueprint->NewVariables.RemoveAt(ExistingIndex);
			AppliedIndices.Add(OpIndex);
			continue;
		}

		if (FindVariableIndex(Blueprint, NameValue) != INDEX_NONE)
		{
			RestoreApplied();
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-duplicate-name"),
				FString::Printf(
					TEXT("The Blueprint already declares a variable named %s."),
					*Operation.Name));
		}
		FEdGraphPinType PinType;
		FString CanonicalType;
		if (!MakePinType(Operation.Type, PinType, CanonicalType, OutErrorCode, OutErrorMessage))
		{
			RestoreApplied();
			return false;
		}
		const FBPVariableDescription Variable = MakeVariableDescription(Operation, PinType);
		Blueprint->NewVariables.Add(Variable);
		AppliedIndices.Add(OpIndex);
		const FBPVariableDescription& Added = Blueprint->NewVariables.Last();
		if (Added.VarName != NameValue
			|| Added.VarGuid != Variable.VarGuid
			|| !MatchesDeclaredType(Added.VarType, CanonicalType)
			|| !Added.DefaultValue.Equals(Operation.DefaultValue, ESearchCase::CaseSensitive))
		{
			RestoreApplied();
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-apply-rejected"),
				FString::Printf(
					TEXT("The Blueprint did not store the requested variable %s."),
					*Operation.Name));
		}
		OutCreatedGuids.Add(Variable.VarGuid);
	}
	FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);
	return true;
}

bool UEAgentKitBlueprintVariableExperimental::TryCheckAtomicVariableOperations(
	UBlueprint* Blueprint,
	const TArray<FAtomicVariableOperation>& Operations,
	bool bExpectAfter,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	if (Blueprint == nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-asset-not-loaded"),
			TEXT("The exact Blueprint must be loaded before a variable can be read back."));
	}
	for (const FAtomicVariableOperation& Operation : Operations)
	{
		const int32 Index = FindVariableIndex(Blueprint, FName(*Operation.Name));
		if (Operation.bRemove)
		{
			if (bExpectAfter)
			{
				if (Index != INDEX_NONE)
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("blueprint-variable-readback-failed"),
						FString::Printf(
							TEXT("Variable %s is still present after removeVariable."),
							*Operation.Name));
				}
			}
			else if (Index == INDEX_NONE)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-variable-readback-failed"),
					FString::Printf(
						TEXT("Removed variable %s did not return on Undo."),
						*Operation.Name));
			}
			continue;
		}
		if (!bExpectAfter)
		{
			if (Operation.bExistedBefore)
			{
				continue;
			}
			if (Index != INDEX_NONE)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-variable-readback-failed"),
					FString::Printf(
						TEXT("Variable %s still exists, but it did not exist before."),
						*Operation.Name));
			}
			continue;
		}
		if (Index == INDEX_NONE)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-readback-failed"),
				FString::Printf(
					TEXT("Variable %s does not exist after the write."),
					*Operation.Name));
		}
		const FBPVariableDescription& Variable = Blueprint->NewVariables[Index];
		if (!MatchesDeclaredType(Variable.VarType, Operation.Type))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-readback-failed"),
				FString::Printf(
					TEXT("Variable %s reads back as %s; expected %s."),
					*Operation.Name,
					*DescribePinType(Variable.VarType),
					*Operation.Type));
		}
		if (!Variable.DefaultValue.Equals(Operation.DefaultValue, ESearchCase::CaseSensitive))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-readback-failed"),
				FString::Printf(
					TEXT("Variable %s reads back with default '%s'; expected '%s'."),
					*Operation.Name,
					*Variable.DefaultValue,
					*Operation.DefaultValue));
		}
		if (IsTypeToken(Operation.Type, TEXT("string"))
			&& Variable.FindMetaDataEntryIndexForKey(TEXT("MultiLine")) == INDEX_NONE)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-readback-failed"),
				FString::Printf(
					TEXT("String variable %s lost its MultiLine metadata."),
					*Operation.Name));
		}
	}
	return true;
}

bool UEAgentKitBlueprintVariableExperimental::TryRestoreAtomicVariableOperations(
	UBlueprint* Blueprint,
	const TArray<FAtomicVariableOperation>& Operations,
	int32 AppliedCount,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	const int32 Count = FMath::Clamp(AppliedCount, 0, Operations.Num());
	if (Blueprint == nullptr || Count == 0)
	{
		return true;
	}
	for (int32 Index = Count - 1; Index >= 0; --Index)
	{
		const FAtomicVariableOperation& Operation = Operations[Index];
		const FName NameValue(*Operation.Name);
		if (Operation.bRemove)
		{
			if (FindVariableIndex(Blueprint, NameValue) == INDEX_NONE)
			{
				if (!Operation.bHasRemovedSnapshot)
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("blueprint-variable-restore-failed"),
						FString::Printf(
							TEXT("No snapshot available to restore removed variable %s."),
							*Operation.Name));
				}
				const int32 InsertAt = FMath::Clamp(Operation.RemovedIndex, 0, Blueprint->NewVariables.Num());
				Blueprint->NewVariables.Insert(Operation.RemovedSnapshot, InsertAt);
			}
			continue;
		}
		if (Operation.bExistedBefore)
		{
			continue;
		}
		const int32 VariableIndex = FindVariableIndex(Blueprint, NameValue);
		if (VariableIndex == INDEX_NONE)
		{
			continue;
		}
		Blueprint->NewVariables.RemoveAt(VariableIndex);
		if (FindVariableIndex(Blueprint, NameValue) != INDEX_NONE)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-restore-failed"),
				FString::Printf(TEXT("Variable %s could not be removed."), *Operation.Name));
		}
	}
	return true;
}

FString UEAgentKitBlueprintVariableExperimental::ComputeAtomicVariableStateFingerprint(
	UBlueprint* Blueprint)
{
	return ComputeVariablesFingerprint(Blueprint);
}
