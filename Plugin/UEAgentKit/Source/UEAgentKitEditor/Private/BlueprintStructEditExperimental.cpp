#include "BlueprintStructEditExperimental.h"

#include "BlueprintK2PinTypeHelper.h"
#include "BlueprintPatchExperimental.h"

#include "Components/ActorComponent.h"
#include "Components/SceneComponent.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraph/EdGraphPin.h"
#include "EdGraphSchema_K2.h"
#include "Editor.h"
#include "Editor/Transactor.h"
#include "Engine/Blueprint.h"
#include "Engine/SCS_Node.h"
#include "Engine/SimpleConstructionScript.h"
#include "K2Node_CallFunction.h"
#include "K2Node_CustomEvent.h"
#include "K2Node_FunctionEntry.h"
#include "K2Node_FunctionResult.h"
#include "K2Node_Variable.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Misc/PackageName.h"
#include "ScopedTransaction.h"
#include "UObject/Package.h"

DEFINE_LOG_CATEGORY_STATIC(LogUEAgentKitBlueprintStructEdit, Log, All);

namespace
{
	constexpr int32 MaxAssetPathLength = 512;
	constexpr int32 MaxIdentifierLength = 64;
	constexpr int32 MaxSignaturePins = 16;
	constexpr int32 MaxCategoryLength = 128;
	constexpr int32 MaxTooltipLength = 512;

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
		const TSharedPtr<FJsonObject>& Object,
		const TSet<FString>& Allowed,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!Object.IsValid())
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-parameters"),
				TEXT("Parameters must be a JSON object."));
		}
		for (const TPair<FString, TSharedPtr<FJsonValue>>& Pair : Object->Values)
		{
			if (!Allowed.Contains(Pair.Key))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-unknown-parameter"),
					FString::Printf(TEXT("Unknown structural edit parameter: %s"), *Pair.Key));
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
		const TSharedPtr<FJsonValue> Value = Object.IsValid() ? Object->TryGetField(Field) : nullptr;
		if (!Value.IsValid() || Value->Type != EJson::String)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-parameters"),
				FString::Printf(TEXT("%s must be a string."), Field));
		}
		OutValue = Value->AsString();
		if (OutValue.Len() > MaxLength || (!bAllowEmpty && OutValue.IsEmpty()))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-parameters"),
				FString::Printf(
					TEXT("%s must be a%s string of at most %d characters."),
					Field,
					bAllowEmpty ? TEXT("") : TEXT(" non-empty"),
					MaxLength));
		}
		return true;
	}

	bool ReadOptionalBool(
		const TSharedPtr<FJsonObject>& Object,
		const TCHAR* Field,
		bool& OutHasField,
		bool& OutValue,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		OutHasField = false;
		OutValue = false;
		if (!Object.IsValid() || !Object->HasField(Field))
		{
			return true;
		}
		const TSharedPtr<FJsonValue> Value = Object->TryGetField(Field);
		if (!Value.IsValid() || Value->Type != EJson::Boolean)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-parameters"),
				FString::Printf(TEXT("%s must be a boolean."), Field));
		}
		OutHasField = true;
		OutValue = Value->AsBool();
		return true;
	}

	bool IsCanonicalIdentifier(const FString& Name)
	{
		if (Name.IsEmpty() || Name.Len() > MaxIdentifierLength)
		{
			return false;
		}
		const TCHAR First = Name[0];
		if (!((First >= TEXT('A') && First <= TEXT('Z'))
			|| (First >= TEXT('a') && First <= TEXT('z'))
			|| First == TEXT('_')))
		{
			return false;
		}
		for (int32 Index = 1; Index < Name.Len(); ++Index)
		{
			const TCHAR C = Name[Index];
			if (!((C >= TEXT('A') && C <= TEXT('Z'))
				|| (C >= TEXT('a') && C <= TEXT('z'))
				|| (C >= TEXT('0') && C <= TEXT('9'))
				|| C == TEXT('_')))
			{
				return false;
			}
		}
		return true;
	}

	bool IsReservedPinName(const FString& Name)
	{
		return Name.Equals(TEXT("execute"), ESearchCase::IgnoreCase)
			|| Name.Equals(TEXT("then"), ESearchCase::IgnoreCase)
			|| Name.Equals(TEXT("self"), ESearchCase::IgnoreCase)
			|| Name.Equals(TEXT("Output_Get"), ESearchCase::IgnoreCase)
			|| Name.Equals(TEXT("OutputDelegate"), ESearchCase::IgnoreCase);
	}

	bool IsSafeGameBlueprintPath(const FString& AssetPath)
	{
		if (AssetPath.IsEmpty()
			|| AssetPath.Len() > MaxAssetPathLength
			|| !AssetPath.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive)
			|| AssetPath.Contains(TEXT("\\"))
			|| AssetPath.Contains(TEXT(":"))
			|| AssetPath.Contains(TEXT("..")))
		{
			return false;
		}
		for (const TCHAR C : AssetPath)
		{
			if (C < 32 || C == 0x7F)
			{
				return false;
			}
		}
		int32 SlashIndex = INDEX_NONE;
		int32 DotIndex = INDEX_NONE;
		return AssetPath.FindLastChar(TEXT('/'), SlashIndex)
			&& AssetPath.FindLastChar(TEXT('.'), DotIndex)
			&& DotIndex > SlashIndex + 1
			&& DotIndex < AssetPath.Len() - 1;
	}

	bool ResolveAuthorizedBlueprint(
		const FString& AssetPath,
		UBlueprint*& OutBlueprint,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		OutBlueprint = nullptr;
		if (!IsSafeGameBlueprintPath(AssetPath))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-asset-path"),
				FString::Printf(
					TEXT("assetPath '%s' must be an authorized /Game/<Path>/<Name>.<Name> Blueprint path."),
					*AssetPath));
		}
		UBlueprint* Found = FindObject<UBlueprint>(nullptr, *AssetPath);
		if (Found == nullptr)
		{
			Found = LoadObject<UBlueprint>(nullptr, *AssetPath);
		}
		if (Found == nullptr)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-blueprint-not-found"),
				FString::Printf(TEXT("Blueprint '%s' could not be loaded."), *AssetPath));
		}
		UPackage* Package = Found->GetOutermost();
		if (Package == nullptr || !Package->GetName().StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-asset-path"),
				TEXT("Target Blueprint package is outside /Game/."));
		}
		OutBlueprint = Found;
		return true;
	}

	struct FSignaturePinSpec
	{
		FString Name;
		FString CanonicalType;
		FEdGraphPinType PinType;
	};

	bool ParseSignaturePinArray(
		const TSharedPtr<FJsonObject>& Params,
		const TCHAR* Field,
		TArray<FSignaturePinSpec>& OutPins,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		OutPins.Reset();
		if (!Params->HasField(Field))
		{
			return true;
		}
		const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
		if (!Params->TryGetArrayField(Field, Items) || Items == nullptr)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-parameters"),
				FString::Printf(TEXT("%s must be an array of {name, type} objects."), Field));
		}
		if (Items->Num() > MaxSignaturePins)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-pin-limit"),
				FString::Printf(TEXT("%s may contain at most %d parameters."), Field, MaxSignaturePins));
		}
		TSet<FString> SeenNames;
		for (const TSharedPtr<FJsonValue>& ItemVal : *Items)
		{
			const TSharedPtr<FJsonObject> ItemObj = ItemVal.IsValid() ? ItemVal->AsObject() : nullptr;
			if (!ItemObj.IsValid()
				|| !RejectUnknownParams(ItemObj, { TEXT("name"), TEXT("type") }, OutErrorCode, OutErrorMessage))
			{
				return false;
			}
			FString PinName;
			FString TypeToken;
			if (!ReadString(ItemObj, TEXT("name"), PinName, OutErrorCode, OutErrorMessage, MaxIdentifierLength)
				|| !ReadString(ItemObj, TEXT("type"), TypeToken, OutErrorCode, OutErrorMessage, 256))
			{
				return false;
			}
			if (!IsCanonicalIdentifier(PinName) || IsReservedPinName(PinName))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-invalid-pin-name"),
					FString::Printf(TEXT("Parameter name '%s' is invalid or reserved."), *PinName));
			}
			const FString LowerName = PinName.ToLower();
			if (SeenNames.Contains(LowerName))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-duplicate-pin"),
					FString::Printf(TEXT("Duplicate parameter name '%s' in %s."), *PinName, Field));
			}
			SeenNames.Add(LowerName);

			FSignaturePinSpec Spec;
			Spec.Name = PinName;
			if (!UEAgentKitK2PinType::ParsePinTypeToken(
					TypeToken,
					Spec.PinType,
					Spec.CanonicalType,
					OutErrorCode,
					OutErrorMessage))
			{
				return false;
			}
			OutPins.Add(MoveTemp(Spec));
		}
		return true;
	}

	bool ParseStringArray(
		const TSharedPtr<FJsonObject>& Params,
		const TCHAR* Field,
		TArray<FString>& OutItems,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		OutItems.Reset();
		if (!Params->HasField(Field))
		{
			return true;
		}
		const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
		if (!Params->TryGetArrayField(Field, Items) || Items == nullptr)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-parameters"),
				FString::Printf(TEXT("%s must be an array of strings."), Field));
		}
		if (Items->Num() > MaxSignaturePins)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-pin-limit"),
				FString::Printf(TEXT("%s may contain at most %d items."), Field, MaxSignaturePins));
		}
		for (const TSharedPtr<FJsonValue>& ItemVal : *Items)
		{
			if (!ItemVal.IsValid() || ItemVal->Type != EJson::String || ItemVal->AsString().IsEmpty())
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-invalid-parameters"),
					FString::Printf(TEXT("%s entries must be non-empty strings."), Field));
			}
			OutItems.Add(ItemVal->AsString());
		}
		return true;
	}

	bool ParseAccessSpecifier(
		const TSharedPtr<FJsonObject>& Params,
		bool& OutHasAccess,
		uint32& OutAccessFlag,
		FString& OutAccessName,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		OutHasAccess = false;
		OutAccessFlag = FUNC_Public;
		OutAccessName = TEXT("Public");
		if (!Params->HasField(TEXT("accessSpecifier")))
		{
			return true;
		}
		FString Raw;
		if (!ReadString(Params, TEXT("accessSpecifier"), Raw, OutErrorCode, OutErrorMessage, 32))
		{
			return false;
		}
		OutHasAccess = true;
		if (Raw.Equals(TEXT("Public"), ESearchCase::IgnoreCase))
		{
			OutAccessFlag = FUNC_Public;
			OutAccessName = TEXT("Public");
			return true;
		}
		if (Raw.Equals(TEXT("Protected"), ESearchCase::IgnoreCase))
		{
			OutAccessFlag = FUNC_Protected;
			OutAccessName = TEXT("Protected");
			return true;
		}
		if (Raw.Equals(TEXT("Private"), ESearchCase::IgnoreCase))
		{
			OutAccessFlag = FUNC_Private;
			OutAccessName = TEXT("Private");
			return true;
		}
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-struct-invalid-parameters"),
			TEXT("accessSpecifier must be 'Public', 'Protected' or 'Private'."));
	}

	UK2Node_FunctionEntry* FindFunctionEntryNode(UEdGraph* Graph)
	{
		if (Graph == nullptr)
		{
			return nullptr;
		}
		for (UEdGraphNode* Node : Graph->Nodes)
		{
			if (UK2Node_FunctionEntry* Entry = Cast<UK2Node_FunctionEntry>(Node))
			{
				return Entry;
			}
		}
		return nullptr;
	}

	UK2Node_FunctionResult* FindFunctionResultNode(UEdGraph* Graph)
	{
		if (Graph == nullptr)
		{
			return nullptr;
		}
		for (UEdGraphNode* Node : Graph->Nodes)
		{
			if (UK2Node_FunctionResult* Result = Cast<UK2Node_FunctionResult>(Node))
			{
				return Result;
			}
		}
		return nullptr;
	}

	bool FindTargetFunctionGraph(
		UBlueprint* Blueprint,
		const TSharedPtr<FJsonObject>& Params,
		UEdGraph*& OutGraph,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		OutGraph = nullptr;
		FString GraphGuidText;
		FString FunctionName;
		const bool bHasGuid = Params->HasField(TEXT("graphGuid"));
		const bool bHasName = Params->HasField(TEXT("functionName"));
		if (!bHasGuid && !bHasName)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-parameters"),
				TEXT("Either functionName or graphGuid must be specified."));
		}
		if (bHasGuid && !ReadString(Params, TEXT("graphGuid"), GraphGuidText, OutErrorCode, OutErrorMessage, 36))
		{
			return false;
		}
		if (bHasName && !ReadString(Params, TEXT("functionName"), FunctionName, OutErrorCode, OutErrorMessage, MaxIdentifierLength))
		{
			return false;
		}

		FGuid ParsedGuid;
		if (bHasGuid && !FGuid::Parse(GraphGuidText, ParsedGuid))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-parameters"),
				TEXT("graphGuid must be a canonical GUID."));
		}

		for (const TObjectPtr<UEdGraph>& GraphPtr : Blueprint->FunctionGraphs)
		{
			UEdGraph* Candidate = GraphPtr.Get();
			if (Candidate == nullptr)
			{
				continue;
			}
			const bool bGuidMatch = !bHasGuid || Candidate->GraphGuid == ParsedGuid;
			const bool bNameMatch = !bHasName || Candidate->GetName().Equals(FunctionName, ESearchCase::IgnoreCase);
			if (bGuidMatch && bNameMatch)
			{
				OutGraph = Candidate;
				return true;
			}
		}
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-struct-function-not-found"),
			FString::Printf(
				TEXT("Function graph not found (functionName='%s', graphGuid='%s')."),
				*FunctionName,
				*GraphGuidText));
	}

	bool IsProtectedOrInheritedFunctionGraph(UBlueprint* Blueprint, UEdGraph* FuncGraph, UK2Node_FunctionEntry* EntryNode)
	{
		if (Blueprint == nullptr || FuncGraph == nullptr)
		{
			return true;
		}
		if (FuncGraph->GetName().Equals(TEXT("UserConstructionScript"), ESearchCase::IgnoreCase))
		{
			return true;
		}
		for (const FBPInterfaceDescription& InterfaceDesc : Blueprint->ImplementedInterfaces)
		{
			if (InterfaceDesc.Graphs.Contains(FuncGraph))
			{
				return true;
			}
		}
		if (EntryNode != nullptr)
		{
			if (!EntryNode->IsEditable())
			{
				return true;
			}
			const UClass* MemberParent = EntryNode->FunctionReference.GetMemberParentClass();
			if (MemberParent != nullptr
				&& MemberParent != Blueprint->GeneratedClass
				&& MemberParent != Blueprint->SkeletonGeneratedClass)
			{
				return true;
			}
		}
		return false;
	}

	bool HasUserDefinedPin(const UK2Node_EditablePinBase* Node, const FString& Name)
	{
		if (Node == nullptr)
		{
			return false;
		}
		for (const TSharedPtr<FUserPinInfo>& PinInfo : Node->UserDefinedPins)
		{
			if (PinInfo.IsValid() && PinInfo->PinName.ToString().Equals(Name, ESearchCase::IgnoreCase))
			{
				return true;
			}
		}
		return false;
	}

	TArray<TSharedPtr<FJsonValue>> DescribeUserPinsJson(const UK2Node_EditablePinBase* Node)
	{
		TArray<TSharedPtr<FJsonValue>> Pins;
		if (Node == nullptr)
		{
			return Pins;
		}
		for (const TSharedPtr<FUserPinInfo>& PinInfo : Node->UserDefinedPins)
		{
			if (!PinInfo.IsValid())
			{
				continue;
			}
			TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
			Item->SetStringField(TEXT("name"), PinInfo->PinName.ToString());
			FString Token;
			if (UEAgentKitK2PinType::FormatPinTypeToken(PinInfo->PinType, Token))
			{
				Item->SetStringField(TEXT("type"), Token);
			}
			else
			{
				Item->SetStringField(TEXT("type"), PinInfo->PinType.PinCategory.ToString());
			}
			Pins.Add(MakeShared<FJsonValueObject>(Item));
		}
		return Pins;
	}

	FString AccessSpecifierNameFromFlags(const int32 Flags)
	{
		if ((Flags & FUNC_Private) != 0)
		{
			return TEXT("Private");
		}
		if ((Flags & FUNC_Protected) != 0)
		{
			return TEXT("Protected");
		}
		return TEXT("Public");
	}

	bool BlueprintHasNameCollision(const UBlueprint* Blueprint, const FString& Name)
	{
		if (Blueprint == nullptr)
		{
			return false;
		}
		for (const TObjectPtr<UEdGraph>& Graph : Blueprint->FunctionGraphs)
		{
			if (Graph != nullptr && Graph->GetName().Equals(Name, ESearchCase::IgnoreCase))
			{
				return true;
			}
		}
		for (const TObjectPtr<UEdGraph>& Graph : Blueprint->UbergraphPages)
		{
			if (Graph == nullptr)
			{
				continue;
			}
			if (Graph->GetName().Equals(Name, ESearchCase::IgnoreCase))
			{
				return true;
			}
			for (const UEdGraphNode* Node : Graph->Nodes)
			{
				if (const UK2Node_CustomEvent* Custom = Cast<UK2Node_CustomEvent>(Node))
				{
					if (Custom->CustomFunctionName.ToString().Equals(Name, ESearchCase::IgnoreCase))
					{
						return true;
					}
				}
			}
		}
		for (const FBPVariableDescription& Var : Blueprint->NewVariables)
		{
			if (Var.VarName.ToString().Equals(Name, ESearchCase::IgnoreCase))
			{
				return true;
			}
		}
		return false;
	}

	bool IsFunctionCalledInBlueprint(const UBlueprint* Blueprint, const FName FunctionName, FString& OutCallerGraph)
	{
		OutCallerGraph.Reset();
		if (Blueprint == nullptr)
		{
			return false;
		}
		auto Scan = [&](const TArray<TObjectPtr<UEdGraph>>& Graphs) -> bool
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
					const UK2Node_CallFunction* CallNode = Cast<UK2Node_CallFunction>(Node);
					if (CallNode != nullptr
						&& CallNode->FunctionReference.IsSelfContext()
						&& CallNode->FunctionReference.GetMemberName() == FunctionName)
					{
						OutCallerGraph = Graph->GetName();
						return true;
					}
				}
			}
			return false;
		};
		return Scan(Blueprint->UbergraphPages)
			|| Scan(Blueprint->FunctionGraphs)
			|| Scan(Blueprint->MacroGraphs);
	}

	bool IsLocalVariableUsedInGraph(const UEdGraph* Graph, const FName LocalVarName)
	{
		if (Graph == nullptr)
		{
			return false;
		}
		for (const UEdGraphNode* Node : Graph->Nodes)
		{
			const UK2Node_Variable* VarNode = Cast<UK2Node_Variable>(Node);
			if (VarNode != nullptr
				&& VarNode->VariableReference.IsLocalScope()
				&& VarNode->GetVarName() == LocalVarName)
			{
				return true;
			}
		}
		return false;
	}

	bool HandleCreateFunction(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{
					TEXT("operation"),
					TEXT("assetPath"),
					TEXT("functionName"),
					TEXT("inputs"),
					TEXT("outputs"),
					TEXT("isPure"),
					TEXT("isConst"),
					TEXT("accessSpecifier"),
					TEXT("category"),
					TEXT("tooltip"),
				},
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		FString FunctionName;
		if (!ReadString(Params, TEXT("functionName"), FunctionName, OutErrorCode, OutErrorMessage, MaxIdentifierLength))
		{
			return false;
		}
		if (!IsCanonicalIdentifier(FunctionName)
			|| FunctionName.Equals(TEXT("UserConstructionScript"), ESearchCase::IgnoreCase)
			|| FunctionName.Equals(TEXT("EventGraph"), ESearchCase::IgnoreCase))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-name"),
				FString::Printf(TEXT("functionName '%s' is invalid or reserved."), *FunctionName));
		}
		if (BlueprintHasNameCollision(Blueprint, FunctionName))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-duplicate-name"),
				FString::Printf(TEXT("A function, event, or variable named '%s' already exists."), *FunctionName));
		}
		TArray<FSignaturePinSpec> Inputs;
		TArray<FSignaturePinSpec> Outputs;
		if (!ParseSignaturePinArray(Params, TEXT("inputs"), Inputs, OutErrorCode, OutErrorMessage)
			|| !ParseSignaturePinArray(Params, TEXT("outputs"), Outputs, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		bool bHasPure = false;
		bool bIsPure = false;
		bool bHasConst = false;
		bool bIsConst = false;
		if (!ReadOptionalBool(Params, TEXT("isPure"), bHasPure, bIsPure, OutErrorCode, OutErrorMessage)
			|| !ReadOptionalBool(Params, TEXT("isConst"), bHasConst, bIsConst, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		bool bHasAccess = false;
		uint32 AccessFlag = FUNC_Public;
		FString AccessName = TEXT("Public");
		if (!ParseAccessSpecifier(Params, bHasAccess, AccessFlag, AccessName, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		FString Category;
		if (Params->HasField(TEXT("category"))
			&& !ReadString(Params, TEXT("category"), Category, OutErrorCode, OutErrorMessage, MaxCategoryLength, /*bAllowEmpty=*/true))
		{
			return false;
		}
		FString Tooltip;
		if (Params->HasField(TEXT("tooltip"))
			&& !ReadString(Params, TEXT("tooltip"), Tooltip, OutErrorCode, OutErrorMessage, MaxTooltipLength, /*bAllowEmpty=*/true))
		{
			return false;
		}

		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Create Blueprint Function")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();

		UEdGraph* FuncGraph = FBlueprintEditorUtils::CreateNewGraph(
			Blueprint,
			FName(*FunctionName),
			UEdGraph::StaticClass(),
			UEdGraphSchema_K2::StaticClass());
		if (FuncGraph == nullptr)
		{
			Transaction.Cancel();
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-create-failed"), TEXT("Failed to allocate function graph."));
		}
		FBlueprintEditorUtils::AddFunctionGraph(
			Blueprint,
			FuncGraph,
			/*bIsUserCreated=*/true,
			static_cast<UClass*>(nullptr));

		UK2Node_FunctionEntry* EntryNode = FindFunctionEntryNode(FuncGraph);
		if (EntryNode == nullptr)
		{
			FBlueprintEditorUtils::RemoveGraph(Blueprint, FuncGraph, EGraphRemoveFlags::None);
			Transaction.Cancel();
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-create-failed"), TEXT("Created function graph has no FunctionEntry node."));
		}
		EntryNode->Modify();
		int32 ExtraFlags = EntryNode->GetExtraFlags();
		ExtraFlags &= ~(FUNC_Public | FUNC_Protected | FUNC_Private | FUNC_BlueprintPure | FUNC_Const);
		ExtraFlags |= static_cast<int32>(AccessFlag);
		if (bIsPure)
		{
			ExtraFlags |= FUNC_BlueprintPure;
		}
		if (bIsConst)
		{
			ExtraFlags |= FUNC_Const;
		}
		EntryNode->SetExtraFlags(ExtraFlags);
		if (!Category.IsEmpty())
		{
			EntryNode->MetaData.Category = FText::FromString(Category);
		}
		if (!Tooltip.IsEmpty())
		{
			EntryNode->MetaData.ToolTip = FText::FromString(Tooltip);
		}
		for (const FSignaturePinSpec& PinSpec : Inputs)
		{
			if (EntryNode->CreateUserDefinedPin(FName(*PinSpec.Name), PinSpec.PinType, EGPD_Output, /*bUseUniqueName=*/false) == nullptr)
			{
				FBlueprintEditorUtils::RemoveGraph(Blueprint, FuncGraph, EGraphRemoveFlags::None);
				Transaction.Cancel();
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-pin-create-failed"),
					FString::Printf(TEXT("Failed to create input pin '%s' on function '%s'."), *PinSpec.Name, *FunctionName));
			}
		}

		UK2Node_FunctionResult* ResultNode = FindFunctionResultNode(FuncGraph);
		if (!Outputs.IsEmpty())
		{
			if (ResultNode == nullptr)
			{
				ResultNode = NewObject<UK2Node_FunctionResult>(FuncGraph);
				ResultNode->SetFlags(RF_Transactional);
				ResultNode->CreateNewGuid();
				ResultNode->NodePosX = 400;
				ResultNode->NodePosY = 0;
				ResultNode->Modify();
				FuncGraph->AddNode(ResultNode, true, false);
				ResultNode->AllocateDefaultPins();
				ResultNode->PostPlacedNewNode();
			}
			else
			{
				ResultNode->Modify();
			}
			for (const FSignaturePinSpec& PinSpec : Outputs)
			{
				if (ResultNode->CreateUserDefinedPin(FName(*PinSpec.Name), PinSpec.PinType, EGPD_Input, /*bUseUniqueName=*/false) == nullptr)
				{
					FBlueprintEditorUtils::RemoveGraph(Blueprint, FuncGraph, EGraphRemoveFlags::None);
					Transaction.Cancel();
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("blueprint-struct-pin-create-failed"),
						FString::Printf(TEXT("Failed to create output pin '%s' on function '%s'."), *PinSpec.Name, *FunctionName));
				}
			}
			if (!bIsPure)
			{
				UEdGraphPin* ThenPin = EntryNode->FindPin(UEdGraphSchema_K2::PN_Then, EGPD_Output);
				UEdGraphPin* ExecPin = ResultNode->FindPin(UEdGraphSchema_K2::PN_Execute, EGPD_Input);
				if (ThenPin != nullptr && ExecPin != nullptr && ThenPin->LinkedTo.IsEmpty() && ExecPin->LinkedTo.IsEmpty())
				{
					FuncGraph->GetSchema()->TryCreateConnection(ThenPin, ExecPin);
				}
			}
		}

		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("createFunction"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("functionName"), FuncGraph->GetName());
		Result->SetStringField(TEXT("graphGuid"), FuncGraph->GraphGuid.ToString(EGuidFormats::DigitsWithHyphensLower));
		Result->SetStringField(TEXT("entryNodeGuid"), EntryNode->NodeGuid.ToString(EGuidFormats::DigitsWithHyphensLower));
		Result->SetStringField(
			TEXT("resultNodeGuid"),
			ResultNode != nullptr ? ResultNode->NodeGuid.ToString(EGuidFormats::DigitsWithHyphensLower) : FString());
		Result->SetArrayField(TEXT("inputs"), DescribeUserPinsJson(EntryNode));
		Result->SetArrayField(TEXT("outputs"), DescribeUserPinsJson(ResultNode));
		Result->SetBoolField(TEXT("isPure"), (EntryNode->GetExtraFlags() & FUNC_BlueprintPure) != 0);
		Result->SetBoolField(TEXT("isConst"), (EntryNode->GetExtraFlags() & FUNC_Const) != 0);
		Result->SetStringField(TEXT("accessSpecifier"), AccessSpecifierNameFromFlags(EntryNode->GetExtraFlags()));
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}

	bool HandleEditFunctionSignature(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{
					TEXT("operation"),
					TEXT("assetPath"),
					TEXT("functionName"),
					TEXT("graphGuid"),
					TEXT("addInputs"),
					TEXT("removeInputs"),
					TEXT("addOutputs"),
					TEXT("removeOutputs"),
					TEXT("isPure"),
					TEXT("isConst"),
					TEXT("accessSpecifier"),
					TEXT("category"),
					TEXT("tooltip"),
				},
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		UEdGraph* FuncGraph = nullptr;
		if (!FindTargetFunctionGraph(Blueprint, Params, FuncGraph, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		UK2Node_FunctionEntry* EntryNode = FindFunctionEntryNode(FuncGraph);
		if (EntryNode == nullptr || IsProtectedOrInheritedFunctionGraph(Blueprint, FuncGraph, EntryNode))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-protected-function"),
				FString::Printf(TEXT("Function '%s' is protected, inherited, or an interface override and its signature cannot be edited here."), *FuncGraph->GetName()));
		}

		TArray<FSignaturePinSpec> AddInputs;
		TArray<FSignaturePinSpec> AddOutputs;
		TArray<FString> RemoveInputs;
		TArray<FString> RemoveOutputs;
		if (!ParseSignaturePinArray(Params, TEXT("addInputs"), AddInputs, OutErrorCode, OutErrorMessage)
			|| !ParseSignaturePinArray(Params, TEXT("addOutputs"), AddOutputs, OutErrorCode, OutErrorMessage)
			|| !ParseStringArray(Params, TEXT("removeInputs"), RemoveInputs, OutErrorCode, OutErrorMessage)
			|| !ParseStringArray(Params, TEXT("removeOutputs"), RemoveOutputs, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		bool bHasPure = false;
		bool bIsPure = false;
		bool bHasConst = false;
		bool bIsConst = false;
		if (!ReadOptionalBool(Params, TEXT("isPure"), bHasPure, bIsPure, OutErrorCode, OutErrorMessage)
			|| !ReadOptionalBool(Params, TEXT("isConst"), bHasConst, bIsConst, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		bool bHasAccess = false;
		uint32 AccessFlag = FUNC_Public;
		FString AccessName;
		if (!ParseAccessSpecifier(Params, bHasAccess, AccessFlag, AccessName, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		const bool bHasCategory = Params->HasField(TEXT("category"));
		FString Category;
		if (bHasCategory && !ReadString(Params, TEXT("category"), Category, OutErrorCode, OutErrorMessage, MaxCategoryLength, /*bAllowEmpty=*/true))
		{
			return false;
		}
		const bool bHasTooltip = Params->HasField(TEXT("tooltip"));
		FString Tooltip;
		if (bHasTooltip && !ReadString(Params, TEXT("tooltip"), Tooltip, OutErrorCode, OutErrorMessage, MaxTooltipLength, /*bAllowEmpty=*/true))
		{
			return false;
		}

		// Pre-validate removals & duplicate additions before opening transaction.
		UK2Node_FunctionResult* ResultNode = FindFunctionResultNode(FuncGraph);
		TSet<FString> RemoveInputLower;
		for (const FString& Name : RemoveInputs)
		{
			if (!HasUserDefinedPin(EntryNode, Name))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-pin-not-found"),
					FString::Printf(TEXT("Input parameter '%s' does not exist on function '%s'."), *Name, *FuncGraph->GetName()));
			}
			RemoveInputLower.Add(Name.ToLower());
		}
		for (const FSignaturePinSpec& PinSpec : AddInputs)
		{
			if (HasUserDefinedPin(EntryNode, PinSpec.Name) && !RemoveInputLower.Contains(PinSpec.Name.ToLower()))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-duplicate-pin"),
					FString::Printf(TEXT("Input parameter '%s' already exists on function '%s'."), *PinSpec.Name, *FuncGraph->GetName()));
			}
		}
		TSet<FString> RemoveOutputLower;
		for (const FString& Name : RemoveOutputs)
		{
			if (ResultNode == nullptr || !HasUserDefinedPin(ResultNode, Name))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-pin-not-found"),
					FString::Printf(TEXT("Output parameter '%s' does not exist on function '%s'."), *Name, *FuncGraph->GetName()));
			}
			RemoveOutputLower.Add(Name.ToLower());
		}
		for (const FSignaturePinSpec& PinSpec : AddOutputs)
		{
			if (ResultNode != nullptr && HasUserDefinedPin(ResultNode, PinSpec.Name) && !RemoveOutputLower.Contains(PinSpec.Name.ToLower()))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-duplicate-pin"),
					FString::Printf(TEXT("Output parameter '%s' already exists on function '%s'."), *PinSpec.Name, *FuncGraph->GetName()));
			}
		}

		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Edit Blueprint Function Signature")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();
		FuncGraph->Modify();
		EntryNode->Modify();

		for (const FString& Name : RemoveInputs)
		{
			EntryNode->RemoveUserDefinedPinByName(FName(*Name));
		}
		for (const FSignaturePinSpec& PinSpec : AddInputs)
		{
			EntryNode->CreateUserDefinedPin(FName(*PinSpec.Name), PinSpec.PinType, EGPD_Output, /*bUseUniqueName=*/false);
		}

		if (ResultNode != nullptr && !RemoveOutputs.IsEmpty())
		{
			ResultNode->Modify();
			for (const FString& Name : RemoveOutputs)
			{
				ResultNode->RemoveUserDefinedPinByName(FName(*Name));
			}
		}
		if (!AddOutputs.IsEmpty())
		{
			if (ResultNode == nullptr)
			{
				ResultNode = NewObject<UK2Node_FunctionResult>(FuncGraph);
				ResultNode->SetFlags(RF_Transactional);
				ResultNode->CreateNewGuid();
				ResultNode->NodePosX = EntryNode->NodePosX + 400;
				ResultNode->NodePosY = EntryNode->NodePosY;
				ResultNode->Modify();
				FuncGraph->AddNode(ResultNode, true, false);
				ResultNode->AllocateDefaultPins();
				ResultNode->PostPlacedNewNode();
			}
			else
			{
				ResultNode->Modify();
			}
			for (const FSignaturePinSpec& PinSpec : AddOutputs)
			{
				ResultNode->CreateUserDefinedPin(FName(*PinSpec.Name), PinSpec.PinType, EGPD_Input, /*bUseUniqueName=*/false);
			}
		}

		int32 ExtraFlags = EntryNode->GetExtraFlags();
		if (bHasPure)
		{
			if (bIsPure)
			{
				ExtraFlags |= FUNC_BlueprintPure;
			}
			else
			{
				ExtraFlags &= ~FUNC_BlueprintPure;
			}
		}
		if (bHasConst)
		{
			if (bIsConst)
			{
				ExtraFlags |= FUNC_Const;
			}
			else
			{
				ExtraFlags &= ~FUNC_Const;
			}
		}
		if (bHasAccess)
		{
			ExtraFlags &= ~(FUNC_Public | FUNC_Protected | FUNC_Private);
			ExtraFlags |= static_cast<int32>(AccessFlag);
		}
		EntryNode->SetExtraFlags(ExtraFlags);
		if (bHasCategory)
		{
			EntryNode->MetaData.Category = FText::FromString(Category);
		}
		if (bHasTooltip)
		{
			EntryNode->MetaData.ToolTip = FText::FromString(Tooltip);
		}

		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("editFunctionSignature"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("functionName"), FuncGraph->GetName());
		Result->SetStringField(TEXT("graphGuid"), FuncGraph->GraphGuid.ToString(EGuidFormats::DigitsWithHyphensLower));
		Result->SetStringField(TEXT("entryNodeGuid"), EntryNode->NodeGuid.ToString(EGuidFormats::DigitsWithHyphensLower));
		Result->SetStringField(
			TEXT("resultNodeGuid"),
			ResultNode != nullptr ? ResultNode->NodeGuid.ToString(EGuidFormats::DigitsWithHyphensLower) : FString());
		Result->SetArrayField(TEXT("inputs"), DescribeUserPinsJson(EntryNode));
		Result->SetArrayField(TEXT("outputs"), DescribeUserPinsJson(ResultNode));
		Result->SetBoolField(TEXT("isPure"), (EntryNode->GetExtraFlags() & FUNC_BlueprintPure) != 0);
		Result->SetBoolField(TEXT("isConst"), (EntryNode->GetExtraFlags() & FUNC_Const) != 0);
		Result->SetStringField(TEXT("accessSpecifier"), AccessSpecifierNameFromFlags(EntryNode->GetExtraFlags()));
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}

	bool HandleRemoveFunction(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{ TEXT("operation"), TEXT("assetPath"), TEXT("functionName"), TEXT("graphGuid") },
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		UEdGraph* FuncGraph = nullptr;
		if (!FindTargetFunctionGraph(Blueprint, Params, FuncGraph, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		UK2Node_FunctionEntry* EntryNode = FindFunctionEntryNode(FuncGraph);
		if (IsProtectedOrInheritedFunctionGraph(Blueprint, FuncGraph, EntryNode))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-protected-function"),
				FString::Printf(TEXT("Function '%s' is protected, inherited, or an interface override and cannot be removed."), *FuncGraph->GetName()));
		}
		FString CallerGraph;
		if (IsFunctionCalledInBlueprint(Blueprint, FuncGraph->GetFName(), CallerGraph))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-function-in-use"),
				FString::Printf(
					TEXT("Function '%s' is still called in graph '%s'; remove those call nodes first."),
					*FuncGraph->GetName(),
					*CallerGraph));
		}

		const FString RemovedName = FuncGraph->GetName();
		const FString RemovedGuid = FuncGraph->GraphGuid.ToString(EGuidFormats::DigitsWithHyphensLower);

		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Remove Blueprint Function")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();
		FBlueprintEditorUtils::RemoveGraph(Blueprint, FuncGraph, EGraphRemoveFlags::Default);
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("removeFunction"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("functionName"), RemovedName);
		Result->SetStringField(TEXT("graphGuid"), RemovedGuid);
		Result->SetBoolField(TEXT("removed"), true);
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}

	bool HandleCreateLocalVariable(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{
					TEXT("operation"),
					TEXT("assetPath"),
					TEXT("functionName"),
					TEXT("graphGuid"),
					TEXT("name"),
					TEXT("type"),
					TEXT("containerType"),
					TEXT("valueType"),
					TEXT("defaultValue"),
				},
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		UEdGraph* FuncGraph = nullptr;
		if (!FindTargetFunctionGraph(Blueprint, Params, FuncGraph, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		UK2Node_FunctionEntry* EntryNode = FindFunctionEntryNode(FuncGraph);
		if (EntryNode == nullptr)
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-function-not-found"), TEXT("Function graph has no FunctionEntry node."));
		}
		FString VarName;
		FString BaseType;
		if (!ReadString(Params, TEXT("name"), VarName, OutErrorCode, OutErrorMessage, MaxIdentifierLength)
			|| !ReadString(Params, TEXT("type"), BaseType, OutErrorCode, OutErrorMessage, 256))
		{
			return false;
		}
		if (!IsCanonicalIdentifier(VarName) || IsReservedPinName(VarName))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-name"),
				FString::Printf(TEXT("Local variable name '%s' is invalid or reserved."), *VarName));
		}
		for (const FBPVariableDescription& Existing : EntryNode->LocalVariables)
		{
			if (Existing.VarName.ToString().Equals(VarName, ESearchCase::IgnoreCase))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-duplicate-name"),
					FString::Printf(TEXT("Local variable '%s' already exists in function '%s'."), *VarName, *FuncGraph->GetName()));
			}
		}
		if (HasUserDefinedPin(EntryNode, VarName))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-duplicate-name"),
				FString::Printf(TEXT("Local variable '%s' collides with an input parameter of function '%s'."), *VarName, *FuncGraph->GetName()));
		}

		FString ContainerType;
		FString ValueType;
		FString DefaultValue;
		if (Params->HasField(TEXT("containerType"))
			&& !ReadString(Params, TEXT("containerType"), ContainerType, OutErrorCode, OutErrorMessage, 32, /*bAllowEmpty=*/true))
		{
			return false;
		}
		if (Params->HasField(TEXT("valueType"))
			&& !ReadString(Params, TEXT("valueType"), ValueType, OutErrorCode, OutErrorMessage, 256, /*bAllowEmpty=*/true))
		{
			return false;
		}
		if (Params->HasField(TEXT("defaultValue"))
			&& !ReadString(Params, TEXT("defaultValue"), DefaultValue, OutErrorCode, OutErrorMessage, 1024, /*bAllowEmpty=*/true))
		{
			return false;
		}

		FString ComposedToken;
		if (!UEAgentKitK2PinType::ComposeContainerToken(BaseType, ContainerType, ValueType, ComposedToken, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		FEdGraphPinType PinType;
		FString CanonicalType;
		if (!UEAgentKitK2PinType::ParsePinTypeToken(ComposedToken, PinType, CanonicalType, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		if (!DefaultValue.IsEmpty()
			&& !UEAgentKitK2PinType::ValidateDefaultValueForToken(CanonicalType, DefaultValue, OutErrorCode, OutErrorMessage))
		{
			return false;
		}

		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Create Local Variable")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();
		EntryNode->Modify();

		if (!FBlueprintEditorUtils::AddLocalVariable(Blueprint, FuncGraph, FName(*VarName), PinType, DefaultValue))
		{
			Transaction.Cancel();
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-create-failed"),
				FString::Printf(TEXT("Failed to add local variable '%s' to function '%s'."), *VarName, *FuncGraph->GetName()));
		}

		FString CreatedGuid;
		for (const FBPVariableDescription& Desc : EntryNode->LocalVariables)
		{
			if (Desc.VarName.ToString().Equals(VarName, ESearchCase::IgnoreCase))
			{
				CreatedGuid = Desc.VarGuid.ToString(EGuidFormats::DigitsWithHyphensLower);
				break;
			}
		}
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("createLocalVariable"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("functionName"), FuncGraph->GetName());
		Result->SetStringField(TEXT("graphGuid"), FuncGraph->GraphGuid.ToString(EGuidFormats::DigitsWithHyphensLower));
		Result->SetStringField(TEXT("name"), VarName);
		Result->SetStringField(TEXT("type"), CanonicalType);
		Result->SetStringField(TEXT("defaultValue"), DefaultValue);
		Result->SetStringField(TEXT("variableGuid"), CreatedGuid);
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}

	bool HandleRemoveLocalVariable(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{ TEXT("operation"), TEXT("assetPath"), TEXT("functionName"), TEXT("graphGuid"), TEXT("name") },
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		UEdGraph* FuncGraph = nullptr;
		if (!FindTargetFunctionGraph(Blueprint, Params, FuncGraph, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		UK2Node_FunctionEntry* EntryNode = FindFunctionEntryNode(FuncGraph);
		if (EntryNode == nullptr)
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-function-not-found"), TEXT("Function graph has no FunctionEntry node."));
		}
		FString VarName;
		if (!ReadString(Params, TEXT("name"), VarName, OutErrorCode, OutErrorMessage, MaxIdentifierLength))
		{
			return false;
		}

		int32 FoundIndex = INDEX_NONE;
		FName ExactVarName;
		for (int32 Index = 0; Index < EntryNode->LocalVariables.Num(); ++Index)
		{
			if (EntryNode->LocalVariables[Index].VarName.ToString().Equals(VarName, ESearchCase::IgnoreCase))
			{
				FoundIndex = Index;
				ExactVarName = EntryNode->LocalVariables[Index].VarName;
				break;
			}
		}
		if (FoundIndex == INDEX_NONE)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-local-variable-not-found"),
				FString::Printf(TEXT("Local variable '%s' does not exist in function '%s'."), *VarName, *FuncGraph->GetName()));
		}
		if (IsLocalVariableUsedInGraph(FuncGraph, ExactVarName))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-local-variable-in-use"),
				FString::Printf(
					TEXT("Local variable '%s' is still referenced by nodes in function '%s'; remove those nodes first."),
					*ExactVarName.ToString(),
					*FuncGraph->GetName()));
		}

		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Remove Local Variable")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();
		EntryNode->Modify();
		EntryNode->LocalVariables.RemoveAt(FoundIndex);
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("removeLocalVariable"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("functionName"), FuncGraph->GetName());
		Result->SetStringField(TEXT("graphGuid"), FuncGraph->GraphGuid.ToString(EGuidFormats::DigitsWithHyphensLower));
		Result->SetStringField(TEXT("name"), ExactVarName.ToString());
		Result->SetBoolField(TEXT("removed"), true);
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}

	UClass* ResolveSafeClassPath(const FString& ClassPath)
	{
		if (ClassPath.IsEmpty()
			|| ClassPath.Len() > MaxAssetPathLength
			|| ClassPath.Contains(TEXT("\\"))
			|| ClassPath.Contains(TEXT("..")))
		{
			return nullptr;
		}
		const bool bSafeRoot =
			ClassPath.StartsWith(TEXT("/Script/"), ESearchCase::CaseSensitive)
			|| ClassPath.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive);
		if (!bSafeRoot)
		{
			return nullptr;
		}
		if (UClass* Found = FindObject<UClass>(nullptr, *ClassPath))
		{
			return Found;
		}
		if (UClass* Loaded = LoadObject<UClass>(nullptr, *ClassPath))
		{
			return Loaded;
		}
		if (ClassPath.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive))
		{
			if (UBlueprint* BP = LoadObject<UBlueprint>(nullptr, *ClassPath))
			{
				return BP->GeneratedClass;
			}
			// Handle bare package path /Game/Path/BP_Foo -> /Game/Path/BP_Foo.BP_Foo_C
			if (!ClassPath.Contains(TEXT(".")))
			{
				const FString ShortName = FPackageName::GetShortName(ClassPath);
				const FString GeneratedPath = FString::Printf(TEXT("%s.%s_C"), *ClassPath, *ShortName);
				if (UClass* LoadedGenerated = LoadObject<UClass>(nullptr, *GeneratedPath))
				{
					return LoadedGenerated;
				}
			}
		}
		return nullptr;
	}

	bool HandleAddComponent(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{
					TEXT("operation"),
					TEXT("assetPath"),
					TEXT("componentClass"),
					TEXT("componentName"),
					TEXT("parentComponentName"),
					TEXT("attachSocketName"),
					TEXT("isSceneRoot"),
				},
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		USimpleConstructionScript* SCS = Blueprint->SimpleConstructionScript;
		if (SCS == nullptr)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-no-scs"),
				TEXT("This Blueprint does not have a SimpleConstructionScript (only Actor Blueprints support SCS components)."));
		}
		FString ComponentClassPath;
		FString ComponentName;
		if (!ReadString(Params, TEXT("componentClass"), ComponentClassPath, OutErrorCode, OutErrorMessage, MaxAssetPathLength)
			|| !ReadString(Params, TEXT("componentName"), ComponentName, OutErrorCode, OutErrorMessage, MaxIdentifierLength))
		{
			return false;
		}
		if (!IsCanonicalIdentifier(ComponentName) || IsReservedPinName(ComponentName))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-name"),
				FString::Printf(TEXT("componentName '%s' is invalid or reserved."), *ComponentName));
		}
		UClass* CompClass = ResolveSafeClassPath(ComponentClassPath);
		if (CompClass == nullptr
			|| !CompClass->IsChildOf(UActorComponent::StaticClass())
			|| CompClass->HasAnyClassFlags(CLASS_Abstract | CLASS_Deprecated | CLASS_NewerVersionExists))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-component-class"),
				FString::Printf(TEXT("componentClass '%s' is not a concrete UActorComponent subclass."), *ComponentClassPath));
		}
		if (SCS->FindSCSNode(FName(*ComponentName)) != nullptr || BlueprintHasNameCollision(Blueprint, ComponentName))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-duplicate-name"),
				FString::Printf(TEXT("Component or member name '%s' already exists on this Blueprint."), *ComponentName));
		}

		FString ParentComponentName;
		if (Params->HasField(TEXT("parentComponentName"))
			&& !ReadString(Params, TEXT("parentComponentName"), ParentComponentName, OutErrorCode, OutErrorMessage, MaxIdentifierLength, /*bAllowEmpty=*/true))
		{
			return false;
		}
		FString AttachSocketName;
		if (Params->HasField(TEXT("attachSocketName"))
			&& !ReadString(Params, TEXT("attachSocketName"), AttachSocketName, OutErrorCode, OutErrorMessage, MaxIdentifierLength, /*bAllowEmpty=*/true))
		{
			return false;
		}
		bool bHasSceneRoot = false;
		bool bIsSceneRoot = false;
		if (!ReadOptionalBool(Params, TEXT("isSceneRoot"), bHasSceneRoot, bIsSceneRoot, OutErrorCode, OutErrorMessage))
		{
			return false;
		}

		const bool bIsSceneComp = CompClass->IsChildOf(USceneComponent::StaticClass());
		if (bIsSceneRoot && (!bIsSceneComp || !ParentComponentName.IsEmpty()))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-parameters"),
				TEXT("isSceneRoot=true requires a USceneComponent subclass and no parentComponentName."));
		}
		USCS_Node* ParentNode = nullptr;
		if (!ParentComponentName.IsEmpty())
		{
			if (!bIsSceneComp)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-non-scene-attachment"),
					FString::Printf(TEXT("Component '%s' (%s) is not a USceneComponent and cannot be attached to a parent."), *ComponentName, *CompClass->GetName()));
			}
			ParentNode = SCS->FindSCSNode(FName(*ParentComponentName));
			if (ParentNode == nullptr)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-parent-not-found"),
					FString::Printf(TEXT("Parent SCS component '%s' does not exist on this Blueprint."), *ParentComponentName));
			}
			if (ParentNode->ComponentClass == nullptr || !ParentNode->ComponentClass->IsChildOf(USceneComponent::StaticClass()))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-non-scene-attachment"),
					FString::Printf(TEXT("Parent component '%s' is not a USceneComponent."), *ParentComponentName));
			}
		}

		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Add Blueprint Component")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();
		SCS->Modify();

		USCS_Node* NewNode = SCS->CreateNode(CompClass, FName(*ComponentName));
		if (NewNode == nullptr)
		{
			Transaction.Cancel();
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-create-failed"), TEXT("SCS->CreateNode failed."));
		}
		NewNode->Modify();
		if (bIsSceneComp && !AttachSocketName.IsEmpty())
		{
			NewNode->AttachToName = FName(*AttachSocketName);
		}
		if (ParentNode != nullptr)
		{
			ParentNode->Modify();
			ParentNode->AddChildNode(NewNode);
		}
		else if (bIsSceneRoot)
		{
			TArray<USCS_Node*> OldSceneRoots;
			for (USCS_Node* Root : SCS->GetRootNodes())
			{
				if (Root != nullptr
					&& Root != SCS->GetDefaultSceneRootNode()
					&& Root->ComponentClass != nullptr
					&& Root->ComponentClass->IsChildOf(USceneComponent::StaticClass()))
				{
					OldSceneRoots.Add(Root);
				}
			}
			SCS->AddNode(NewNode);
			for (USCS_Node* OldRoot : OldSceneRoots)
			{
				SCS->RemoveNode(OldRoot, /*bValidateSceneRootNodes=*/false);
				NewNode->AddChildNode(OldRoot);
			}
			SCS->ValidateSceneRootNodes();
		}
		else
		{
			SCS->AddNode(NewNode);
		}

		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		USCS_Node* ActualParent = SCS->FindParentNode(NewNode);
		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("addComponent"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("componentName"), NewNode->GetVariableName().ToString());
		Result->SetStringField(TEXT("componentClass"), CompClass->GetPathName());
		Result->SetStringField(TEXT("variableGuid"), NewNode->VariableGuid.ToString(EGuidFormats::DigitsWithHyphensLower));
		Result->SetStringField(TEXT("parentComponentName"), ActualParent != nullptr ? ActualParent->GetVariableName().ToString() : FString());
		Result->SetStringField(TEXT("attachSocketName"), NewNode->AttachToName.IsNone() ? FString() : NewNode->AttachToName.ToString());
		Result->SetBoolField(TEXT("isRoot"), NewNode->IsRootNode());
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}

	bool HandleRemoveComponent(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{
					TEXT("operation"),
					TEXT("assetPath"),
					TEXT("componentName"),
					TEXT("promoteChildren"),
					TEXT("reparentChildrenTo"),
				},
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		USimpleConstructionScript* SCS = Blueprint->SimpleConstructionScript;
		if (SCS == nullptr)
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-no-scs"), TEXT("This Blueprint does not have a SimpleConstructionScript."));
		}
		FString ComponentName;
		if (!ReadString(Params, TEXT("componentName"), ComponentName, OutErrorCode, OutErrorMessage, MaxIdentifierLength))
		{
			return false;
		}
		bool bHasPromote = false;
		bool bPromoteChildren = false;
		if (!ReadOptionalBool(Params, TEXT("promoteChildren"), bHasPromote, bPromoteChildren, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		FString ReparentChildrenTo;
		if (Params->HasField(TEXT("reparentChildrenTo"))
			&& !ReadString(Params, TEXT("reparentChildrenTo"), ReparentChildrenTo, OutErrorCode, OutErrorMessage, MaxIdentifierLength, /*bAllowEmpty=*/true))
		{
			return false;
		}

		USCS_Node* Target = SCS->FindSCSNode(FName(*ComponentName));
		if (Target == nullptr)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-component-not-found"),
				FString::Printf(TEXT("SCS component '%s' does not exist on this Blueprint."), *ComponentName));
		}
		if (Target == SCS->GetDefaultSceneRootNode())
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-protected-component"),
				TEXT("DefaultSceneRoot cannot be removed directly; add a new root SceneComponent instead."));
		}

		USCS_Node* NewParentForChildren = nullptr;
		if (Target->GetChildNodes().Num() > 0)
		{
			if (!ReparentChildrenTo.IsEmpty())
			{
				NewParentForChildren = SCS->FindSCSNode(FName(*ReparentChildrenTo));
				if (NewParentForChildren == nullptr
					|| NewParentForChildren == Target
					|| NewParentForChildren->IsChildOf(Target)
					|| NewParentForChildren->ComponentClass == nullptr
					|| !NewParentForChildren->ComponentClass->IsChildOf(USceneComponent::StaticClass()))
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("blueprint-struct-invalid-parameters"),
						FString::Printf(TEXT("reparentChildrenTo '%s' must be an existing non-descendant USceneComponent."), *ReparentChildrenTo));
				}
			}
			else if (!bPromoteChildren)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-component-has-children"),
					FString::Printf(
						TEXT("Component '%s' has %d child component(s); pass promoteChildren=true or reparentChildrenTo to remove safely."),
						*ComponentName,
						Target->GetChildNodes().Num()));
			}
		}

		const FString RemovedName = Target->GetVariableName().ToString();
		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Remove Blueprint Component")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();
		SCS->Modify();
		Target->SaveToTransactionBuffer();

		if (NewParentForChildren != nullptr)
		{
			NewParentForChildren->Modify();
			NewParentForChildren->MoveChildNodes(Target);
			SCS->RemoveNode(Target);
		}
		else if (bPromoteChildren)
		{
			SCS->RemoveNodeAndPromoteChildren(Target);
		}
		else
		{
			SCS->RemoveNode(Target);
		}
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("removeComponent"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("componentName"), RemovedName);
		Result->SetBoolField(TEXT("removed"), true);
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}

	bool HandleReparentComponent(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{
					TEXT("operation"),
					TEXT("assetPath"),
					TEXT("componentName"),
					TEXT("newParentComponentName"),
					TEXT("attachSocketName"),
				},
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		USimpleConstructionScript* SCS = Blueprint->SimpleConstructionScript;
		if (SCS == nullptr)
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-no-scs"), TEXT("This Blueprint does not have a SimpleConstructionScript."));
		}
		FString ComponentName;
		FString NewParentName;
		if (!ReadString(Params, TEXT("componentName"), ComponentName, OutErrorCode, OutErrorMessage, MaxIdentifierLength)
			|| !ReadString(Params, TEXT("newParentComponentName"), NewParentName, OutErrorCode, OutErrorMessage, MaxIdentifierLength, /*bAllowEmpty=*/true))
		{
			return false;
		}
		const bool bHasSocket = Params->HasField(TEXT("attachSocketName"));
		FString AttachSocketName;
		if (bHasSocket
			&& !ReadString(Params, TEXT("attachSocketName"), AttachSocketName, OutErrorCode, OutErrorMessage, MaxIdentifierLength, /*bAllowEmpty=*/true))
		{
			return false;
		}

		USCS_Node* Target = SCS->FindSCSNode(FName(*ComponentName));
		if (Target == nullptr)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-component-not-found"),
				FString::Printf(TEXT("SCS component '%s' does not exist on this Blueprint."), *ComponentName));
		}
		if (Target == SCS->GetDefaultSceneRootNode())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-protected-component"), TEXT("DefaultSceneRoot cannot be reparented."));
		}
		if (Target->ComponentClass == nullptr || !Target->ComponentClass->IsChildOf(USceneComponent::StaticClass()))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-non-scene-attachment"),
				FString::Printf(TEXT("Component '%s' is not a USceneComponent and cannot be reparented."), *ComponentName));
		}

		USCS_Node* NewParent = nullptr;
		if (!NewParentName.IsEmpty())
		{
			NewParent = SCS->FindSCSNode(FName(*NewParentName));
			if (NewParent == nullptr)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-parent-not-found"),
					FString::Printf(TEXT("New parent component '%s' does not exist."), *NewParentName));
			}
			if (NewParent == Target || NewParent->IsChildOf(Target))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-component-cycle"),
					FString::Printf(TEXT("Cannot reparent '%s' under itself or its descendant '%s'."), *ComponentName, *NewParentName));
			}
			if (NewParent->ComponentClass == nullptr || !NewParent->ComponentClass->IsChildOf(USceneComponent::StaticClass()))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-non-scene-attachment"),
					FString::Printf(TEXT("New parent component '%s' is not a USceneComponent."), *NewParentName));
			}
		}

		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Reparent Blueprint Component")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();
		SCS->Modify();
		Target->SaveToTransactionBuffer();

		SCS->RemoveNode(Target, /*bValidateSceneRootNodes=*/false);
		if (bHasSocket)
		{
			Target->AttachToName = AttachSocketName.IsEmpty() ? NAME_None : FName(*AttachSocketName);
		}
		if (NewParent != nullptr)
		{
			NewParent->Modify();
			NewParent->AddChildNode(Target, /*bAddToAllNodes=*/true);
			SCS->ValidateSceneRootNodes();
		}
		else
		{
			SCS->AddNode(Target);
		}
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		USCS_Node* ActualParent = SCS->FindParentNode(Target);
		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("reparentComponent"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("componentName"), Target->GetVariableName().ToString());
		Result->SetStringField(TEXT("parentComponentName"), ActualParent != nullptr ? ActualParent->GetVariableName().ToString() : FString());
		Result->SetStringField(TEXT("attachSocketName"), Target->AttachToName.IsNone() ? FString() : Target->AttachToName.ToString());
		Result->SetBoolField(TEXT("isRoot"), Target->IsRootNode());
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}

	bool HandleAddInterface(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{ TEXT("operation"), TEXT("assetPath"), TEXT("interfaceClass") },
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		FString InterfaceClassPath;
		if (!ReadString(Params, TEXT("interfaceClass"), InterfaceClassPath, OutErrorCode, OutErrorMessage, MaxAssetPathLength))
		{
			return false;
		}
		UClass* InterfaceClass = ResolveSafeClassPath(InterfaceClassPath);
		if (InterfaceClass == nullptr || !InterfaceClass->HasAnyClassFlags(CLASS_Interface))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-interface"),
				FString::Printf(TEXT("interfaceClass '%s' could not be resolved to a UInterface class."), *InterfaceClassPath));
		}
		for (const FBPInterfaceDescription& Existing : Blueprint->ImplementedInterfaces)
		{
			if (Existing.Interface == InterfaceClass)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-struct-interface-already-implemented"),
					FString::Printf(TEXT("Blueprint already implements interface '%s'."), *InterfaceClass->GetPathName()));
			}
		}

		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Add Blueprint Interface")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();

		if (!FBlueprintEditorUtils::ImplementNewInterface(Blueprint, InterfaceClass->GetClassPathName()))
		{
			Transaction.Cancel();
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-interface-failed"),
				FString::Printf(TEXT("Engine rejected implementing interface '%s'."), *InterfaceClass->GetPathName()));
		}
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		TArray<TSharedPtr<FJsonValue>> InterfaceGraphs;
		for (const FBPInterfaceDescription& Desc : Blueprint->ImplementedInterfaces)
		{
			if (Desc.Interface == InterfaceClass)
			{
				for (const TObjectPtr<UEdGraph>& GraphPtr : Desc.Graphs)
				{
					if (const UEdGraph* Graph = GraphPtr.Get())
					{
						TSharedRef<FJsonObject> GraphObj = MakeShared<FJsonObject>();
						GraphObj->SetStringField(TEXT("name"), Graph->GetName());
						GraphObj->SetStringField(TEXT("graphGuid"), Graph->GraphGuid.ToString(EGuidFormats::DigitsWithHyphensLower));
						InterfaceGraphs.Add(MakeShared<FJsonValueObject>(GraphObj));
					}
				}
				break;
			}
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("addInterface"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("interfaceClass"), InterfaceClass->GetPathName());
		Result->SetArrayField(TEXT("graphs"), InterfaceGraphs);
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}

	bool HandleRemoveInterface(
		UBlueprint* Blueprint,
		const FString& AssetPath,
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!RejectUnknownParams(
				Params,
				{ TEXT("operation"), TEXT("assetPath"), TEXT("interfaceClass"), TEXT("preserveFunctions") },
				OutErrorCode,
				OutErrorMessage))
		{
			return false;
		}
		FString InterfaceClassPath;
		if (!ReadString(Params, TEXT("interfaceClass"), InterfaceClassPath, OutErrorCode, OutErrorMessage, MaxAssetPathLength))
		{
			return false;
		}
		bool bHasPreserve = false;
		bool bPreserveFunctions = false;
		if (!ReadOptionalBool(Params, TEXT("preserveFunctions"), bHasPreserve, bPreserveFunctions, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		UClass* InterfaceClass = ResolveSafeClassPath(InterfaceClassPath);
		if (InterfaceClass == nullptr || !InterfaceClass->HasAnyClassFlags(CLASS_Interface))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-invalid-interface"),
				FString::Printf(TEXT("interfaceClass '%s' could not be resolved to a UInterface class."), *InterfaceClassPath));
		}
		bool bImplemented = false;
		for (const FBPInterfaceDescription& Existing : Blueprint->ImplementedInterfaces)
		{
			if (Existing.Interface == InterfaceClass)
			{
				bImplemented = true;
				break;
			}
		}
		if (!bImplemented)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-struct-interface-not-implemented"),
				FString::Printf(TEXT("Blueprint does not implement interface '%s'."), *InterfaceClass->GetPathName()));
		}

		FScopedTransaction Transaction(FText::FromString(TEXT("UEAgentKit Remove Blueprint Interface")));
		if (!Transaction.IsOutstanding())
		{
			return Fail(OutErrorCode, OutErrorMessage, TEXT("blueprint-struct-transaction-unavailable"), TEXT("Failed to open Editor transaction."));
		}
		Blueprint->Modify();
		FBlueprintEditorUtils::RemoveInterface(Blueprint, InterfaceClass->GetClassPathName(), bPreserveFunctions);
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		if (UPackage* Package = Blueprint->GetOutermost())
		{
			Package->MarkPackageDirty();
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("operation"), TEXT("removeInterface"));
		Result->SetStringField(TEXT("assetPath"), AssetPath);
		Result->SetStringField(TEXT("interfaceClass"), InterfaceClass->GetPathName());
		Result->SetBoolField(TEXT("preserveFunctions"), bPreserveFunctions);
		Result->SetBoolField(TEXT("removed"), true);
		Result->SetBoolField(TEXT("saved"), false);
		Result->SetBoolField(TEXT("autoSave"), false);
		OutResult = Result;
		return true;
	}
}

bool UEAgentKitBlueprintStructEditExperimental::TryApplyStructEdit(
	const TSharedPtr<FJsonObject>& Params,
	TSharedPtr<FJsonObject>& OutResult,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	if (!UEAgentKitBlueprintPatchExperimental::IsExperimentalWriteAvailable())
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-struct-edit-disabled"),
			TEXT("Blueprint structural editing is not opted in for this project ([UEAgentKit] BlueprintStructuralEdit=True)."));
	}
	if (!Params.IsValid())
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-struct-invalid-parameters"),
			TEXT("Parameters must be a JSON object."));
	}
	if (GEditor == nullptr || GEditor->Trans == nullptr || !GEditor->CanTransact())
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-struct-transaction-unavailable"),
			TEXT("The Editor cannot begin a transaction in its current state."));
	}
	if (GEditor->IsPlaySessionInProgress() || GEditor->PlayWorld != nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-struct-pie-active"),
			TEXT("Blueprint structural editing is unavailable while PIE or SIE is active."));
	}
	if (GEditor->Trans->IsActive())
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-struct-transaction-active"),
			TEXT("Another Editor transaction is already active."));
	}

	FString Operation;
	FString AssetPath;
	if (!ReadString(Params, TEXT("operation"), Operation, OutErrorCode, OutErrorMessage, 64)
		|| !ReadString(Params, TEXT("assetPath"), AssetPath, OutErrorCode, OutErrorMessage, MaxAssetPathLength))
	{
		return false;
	}

	UBlueprint* Blueprint = nullptr;
	if (!ResolveAuthorizedBlueprint(AssetPath, Blueprint, OutErrorCode, OutErrorMessage))
	{
		return false;
	}

	if (Operation.Equals(TEXT("createFunction"), ESearchCase::CaseSensitive))
	{
		return HandleCreateFunction(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}
	if (Operation.Equals(TEXT("editFunctionSignature"), ESearchCase::CaseSensitive))
	{
		return HandleEditFunctionSignature(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}
	if (Operation.Equals(TEXT("removeFunction"), ESearchCase::CaseSensitive))
	{
		return HandleRemoveFunction(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}
	if (Operation.Equals(TEXT("createLocalVariable"), ESearchCase::CaseSensitive))
	{
		return HandleCreateLocalVariable(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}
	if (Operation.Equals(TEXT("removeLocalVariable"), ESearchCase::CaseSensitive))
	{
		return HandleRemoveLocalVariable(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}
	if (Operation.Equals(TEXT("addComponent"), ESearchCase::CaseSensitive))
	{
		return HandleAddComponent(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}
	if (Operation.Equals(TEXT("removeComponent"), ESearchCase::CaseSensitive))
	{
		return HandleRemoveComponent(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}
	if (Operation.Equals(TEXT("reparentComponent"), ESearchCase::CaseSensitive))
	{
		return HandleReparentComponent(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}
	if (Operation.Equals(TEXT("addInterface"), ESearchCase::CaseSensitive))
	{
		return HandleAddInterface(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}
	if (Operation.Equals(TEXT("removeInterface"), ESearchCase::CaseSensitive))
	{
		return HandleRemoveInterface(Blueprint, AssetPath, Params, OutResult, OutErrorCode, OutErrorMessage);
	}

	return Fail(
		OutErrorCode,
		OutErrorMessage,
		TEXT("blueprint-struct-operation-not-allowed"),
		FString::Printf(
			TEXT("Unsupported structural edit operation '%s'. Supported: createFunction, editFunctionSignature, removeFunction, createLocalVariable, removeLocalVariable, addComponent, removeComponent, reparentComponent, addInterface, removeInterface."),
			*Operation));
}
