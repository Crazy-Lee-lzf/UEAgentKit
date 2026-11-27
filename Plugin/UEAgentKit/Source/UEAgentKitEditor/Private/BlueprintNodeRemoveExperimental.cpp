#include "BlueprintNodeRemoveExperimental.h"

#include "BlueprintContextSha256.h"
#include "BlueprintGraphLayoutApply.h"

#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraph/EdGraphPin.h"
#include "EdGraphNode_Comment.h"
#include "EdGraphSchema_K2.h"
#include "Editor.h"
#include "Engine/Blueprint.h"
#include "HAL/FileManager.h"
#include "HAL/PlatformProcess.h"
#include "K2Node.h"
#include "K2Node_CallFunction.h"
#include "K2Node_Composite.h"
#include "K2Node_FunctionEntry.h"
#include "K2Node_FunctionResult.h"
#include "K2Node_IfThenElse.h"
#include "K2Node_Tunnel.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Misc/ConfigCacheIni.h"
#include "Misc/DateTime.h"
#include "Misc/PackageName.h"
#include "ScopedTransaction.h"
#include "Serialization/JsonSerializer.h"
#include "UObject/Package.h"
#include "UObject/SavePackage.h"

DEFINE_LOG_CATEGORY_STATIC(LogUEAgentKitBlueprintNodeRemoveExperimental, Log, All);

namespace
{
	const TCHAR* const PreviewSchemaVersion = TEXT("ueak.blueprint-node-remove-preview/1.0");
	const TCHAR* const ApplySchemaVersion = TEXT("ueak.blueprint-node-remove-apply/1.0");
	const TCHAR* const SaveSchemaVersion = TEXT("ueak.blueprint-node-remove-save/1.0");
	const TCHAR* const PlanFingerprintVersion = TEXT("ueak.blueprint-node-remove/1.0");
	const TCHAR* const EdgeSetVersion = TEXT("ueak.blueprint-node-remove-edge-set/1.0");
	const TCHAR* const UntouchedEdgeSetVersion =
		TEXT("ueak.blueprint-node-remove-untouched-edge-set/1.0");
	const TCHAR* const PinIdentityVersion =
		TEXT("ueak.blueprint-node-remove-pin-identity/1.0");
	const TCHAR* const NodeIdentityVersion =
		TEXT("ueak.blueprint-node-remove-node-identity/1.0");
	const TCHAR* const DirectionInput = TEXT("input");
	const TCHAR* const DirectionOutput = TEXT("output");
	const TCHAR* const CallFunctionClassPath = TEXT("/Script/BlueprintGraph.K2Node_CallFunction");
	const TCHAR* const BranchClassPath = TEXT("/Script/BlueprintGraph.K2Node_IfThenElse");
	const int32 MaxNodesPerPlan =
		UEAgentKitBlueprintNodeRemoveExperimental::MaxNodesPerPlan;
	const int32 MaxIncidentEdges =
		UEAgentKitBlueprintNodeRemoveExperimental::MaxIncidentEdgesPerNode;


	struct FPinRef
	{
		UEdGraphNode* Node = nullptr;
		UEdGraphPin* Pin = nullptr;
		FGuid NodeGuid;
		FGuid PinGuid;
		FString PinName;
		FString Kind;
	};

	struct FEdgeRef
	{
		FPinRef From;
		FPinRef To;
	};

	struct FRemovePlan
	{
		FString AssetPath;
		FString GraphGuid;
		FString NodeGuid;
		FString NodeClass;
		FString NodeTitle;
		FString PackageRevision;
		FString GraphFingerprint;
		FString EdgeSetHashBefore;
		FString EdgeSetHashAfter;
		FString UntouchedEdgesHash;
		FString PinIdentityHashBefore;
		FString PinIdentityHashAfter;
		FString NodeIdentityHashBefore;
		FString NodeIdentityHashAfter;
		TArray<FEdgeRef> RemovedEdges;
		int32 NodeCountBefore = 0;
		int32 NodeCountAfter = 0;
		int32 LinkCountBefore = 0;
		int32 LinkCountAfter = 0;
		int32 DeletedNodePinCount = 0;
		FString PlanId;
		TSharedPtr<FJsonObject> Preview;
	};

	struct FPlanContext
	{
		UBlueprint* Blueprint = nullptr;
		UEdGraph* Graph = nullptr;
		const UEdGraphSchema_K2* Schema = nullptr;
	};

	struct FRemoveReceipt
	{
		FString AssetPath;
		FString GraphGuid;
		FString NodeGuid;
		FString NodeClass;
		FString PackageRevision;
		FString GraphFingerprint;
		FString EdgeSetHashBefore;
		FString EdgeSetHashAfter;
		FString PinIdentityHashAfter;
		FString NodeIdentityHashAfter;
		TArray<FString> RemovedEdgeKeys;
		int32 NodeCountBefore = 0;
		int32 NodeCountAfter = 0;
		int32 LinkCountBefore = 0;
		int32 LinkCountAfter = 0;
	};

	TMap<FString, FRemoveReceipt> RecentRemoves;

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

	FString GuidLower(const FGuid& Guid)
	{
		return Guid.ToString(EGuidFormats::DigitsWithHyphensLower);
	}

	bool IsCanonicalGuid(const FString& Value, FGuid& OutGuid)
	{
		if (Value.Len() != 36 || !FGuid::Parse(Value, OutGuid))
		{
			return false;
		}
		return GuidLower(OutGuid).Equals(Value, ESearchCase::CaseSensitive);
	}

	bool IsSha1(const FString& Value)
	{
		if (!Value.StartsWith(TEXT("sha1:"), ESearchCase::CaseSensitive) || Value.Len() != 45)
		{
			return false;
		}
		for (int32 Index = 5; Index < Value.Len(); ++Index)
		{
			if (!FChar::IsHexDigit(Value[Index]))
			{
				return false;
			}
		}
		return true;
	}

	bool IsSha256(const FString& Value)
	{
		if (!Value.StartsWith(TEXT("sha256:"), ESearchCase::CaseSensitive) || Value.Len() != 71)
		{
			return false;
		}
		for (int32 Index = 7; Index < Value.Len(); ++Index)
		{
			if (!FChar::IsHexDigit(Value[Index]))
			{
				return false;
			}
		}
		return true;
	}

	bool IsSafePinName(const FString& Value)
	{
		if (Value.IsEmpty() || Value.Len() > 128)
		{
			return false;
		}
		for (const TCHAR Character : Value)
		{
			if (Character == TEXT('|') || Character == TEXT('>') || Character == TEXT('\n')
				|| Character == TEXT('\r') || Character == TEXT('\t') || Character < 0x20)
			{
				return false;
			}
		}
		return true;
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
				TEXT("graph-remove-invalid-parameters"),
				TEXT("Node-removal parameters must be one JSON object."));
		}
		for (const TPair<FString, TSharedPtr<FJsonValue>>& Pair : Params->Values)
		{
			if (!Allowed.Contains(Pair.Key))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("graph-remove-unknown-parameter"),
					FString::Printf(TEXT("Unknown node-removal parameter: %s"), *Pair.Key));
			}
		}
		return true;
	}

	bool ReadString(
		const TSharedPtr<FJsonObject>& Object,
		const TCHAR* Key,
		FString& OutValue,
		FString& OutErrorCode,
		FString& OutErrorMessage,
		bool bAllowEmpty = false)
	{
		if (!Object.IsValid() || !Object->TryGetStringField(Key, OutValue)
			|| (!bAllowEmpty && OutValue.IsEmpty()))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-invalid-parameters"),
				FString::Printf(
					TEXT("%s must be a%s string."),
					Key,
					bAllowEmpty ? TEXT("") : TEXT(" non-empty")));
		}
		return true;
	}

	bool ClassifyPinToken(const UEdGraphPin* Pin, FString& OutKind, FString& OutReason)
	{
		OutKind.Reset();
		if (Pin == nullptr)
		{
			OutReason = TEXT("missing-pin");
			return false;
		}
		if (Pin->bHidden)
		{
			OutReason = TEXT("hidden");
			return false;
		}
		if (Pin->bNotConnectable)
		{
			OutReason = TEXT("not-connectable");
			return false;
		}
		if (Pin->bOrphanedPin)
		{
			OutReason = TEXT("orphaned");
			return false;
		}
		if (Pin->ParentPin != nullptr || Pin->SubPins.Num() > 0)
		{
			OutReason = TEXT("split-pin");
			return false;
		}

		const FName Category = Pin->PinType.PinCategory;
		if (Category == UEdGraphSchema_K2::PC_Exec)
		{
			OutKind = TEXT("exec");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Boolean)
		{
			OutKind = TEXT("bool");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Int)
		{
			OutKind = TEXT("int");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Int64)
		{
			OutKind = TEXT("int64");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Byte)
		{
			OutKind = Pin->PinType.PinSubCategoryObject.IsValid() ? TEXT("enum") : TEXT("byte");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Real)
		{
			OutKind = Pin->PinType.PinSubCategory == UEdGraphSchema_K2::PC_Float
				? TEXT("float")
				: TEXT("double");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Float)
		{
			OutKind = TEXT("float");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Double)
		{
			OutKind = TEXT("double");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_String)
		{
			OutKind = TEXT("string");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Name)
		{
			OutKind = TEXT("name");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Text)
		{
			OutKind = TEXT("text");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Struct)
		{
			OutKind = TEXT("struct");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Object)
		{
			OutKind = TEXT("object");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Class)
		{
			OutKind = TEXT("class");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_SoftObject)
		{
			OutKind = TEXT("softobject");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_SoftClass)
		{
			OutKind = TEXT("softclass");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Interface)
		{
			OutKind = TEXT("interface");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Enum)
		{
			OutKind = TEXT("enum");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Delegate)
		{
			OutKind = TEXT("delegate");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_MCDelegate)
		{
			OutKind = TEXT("mcdelegate");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Wildcard)
		{
			OutKind = TEXT("wildcard");
			return true;
		}
		const FString RawCategory = Category.ToString().ToLower();
		if (RawCategory.IsEmpty())
		{
			OutReason = TEXT("empty-category");
			return false;
		}
		OutKind = RawCategory;
		return true;
	}

	bool MakePinRef(UEdGraphPin* Pin, FPinRef& OutRef, FString& OutReason)
	{
		if (Pin == nullptr || Pin->GetOwningNode() == nullptr)
		{
			OutReason = TEXT("missing-pin");
			return false;
		}
		FString Kind;
		if (!ClassifyPinToken(Pin, Kind, OutReason))
		{
			return false;
		}
		OutRef.Node = Pin->GetOwningNode();
		OutRef.Pin = Pin;
		OutRef.NodeGuid = OutRef.Node->NodeGuid;
		OutRef.PinGuid = Pin->PinId;
		OutRef.PinName = Pin->PinName.ToString();
		OutRef.Kind = Kind;
		return true;
	}

	FString MakeEdgeKey(const UEdGraphPin* From, const UEdGraphPin* To)
	{
		return GuidLower(From->GetOwningNode()->NodeGuid) + TEXT("|")
			+ From->PinName.ToString().ToLower() + TEXT("|") + GuidLower(From->PinId) + TEXT(">")
			+ GuidLower(To->GetOwningNode()->NodeGuid) + TEXT("|")
			+ To->PinName.ToString().ToLower() + TEXT("|") + GuidLower(To->PinId);
	}

	void BuildEdgeKeys(const UEdGraph* Graph, TArray<FString>& OutKeys)
	{
		OutKeys.Reset();
		if (Graph == nullptr)
		{
			return;
		}
		for (const UEdGraphNode* Node : Graph->Nodes)
		{
			if (Node == nullptr)
			{
				continue;
			}
			for (const UEdGraphPin* Pin : Node->Pins)
			{
				if (Pin == nullptr || Pin->Direction != EGPD_Output)
				{
					continue;
				}
				for (const UEdGraphPin* Linked : Pin->LinkedTo)
				{
					if (Linked != nullptr && Linked->GetOwningNode() != nullptr)
					{
						OutKeys.Add(MakeEdgeKey(Pin, Linked));
					}
				}
			}
		}
		OutKeys.Sort();
	}

	void BuildPinIdentityKeys(const UEdGraph* Graph, TArray<FString>& OutKeys)
	{
		OutKeys.Reset();
		if (Graph == nullptr)
		{
			return;
		}
		for (const UEdGraphNode* Node : Graph->Nodes)
		{
			if (Node == nullptr)
			{
				continue;
			}
			const FString NodeGuid = GuidLower(Node->NodeGuid);
			TArray<const UEdGraphPin*> Pins;
			for (const UEdGraphPin* Pin : Node->Pins)
			{
				if (Pin != nullptr)
				{
					Pins.Add(Pin);
				}
			}
			Pins.Sort([](const UEdGraphPin& Left, const UEdGraphPin& Right)
			{
				if (Left.PinName != Right.PinName)
				{
					return Left.PinName.LexicalLess(Right.PinName);
				}
				return Left.PinId.ToString(EGuidFormats::Digits)
					< Right.PinId.ToString(EGuidFormats::Digits);
			});
			for (const UEdGraphPin* Pin : Pins)
			{
				OutKeys.Add(
					NodeGuid + TEXT("|") + Pin->PinName.ToString().ToLower() + TEXT("|")
					+ GuidLower(Pin->PinId) + TEXT("|")
					+ (Pin->Direction == EGPD_Input ? DirectionInput : DirectionOutput));
			}
		}
		OutKeys.Sort();
	}

	void BuildNodeIdentityKeys(const UEdGraph* Graph, TArray<FString>& OutKeys)
	{
		OutKeys.Reset();
		if (Graph == nullptr)
		{
			return;
		}
		for (const UEdGraphNode* Node : Graph->Nodes)
		{
			if (Node != nullptr)
			{
				OutKeys.Add(
					GuidLower(Node->NodeGuid) + TEXT("|")
					+ (Node->GetClass() != nullptr ? Node->GetClass()->GetPathName() : FString()));
			}
		}
		OutKeys.Sort();
	}

	bool HashKeys(
		const TCHAR* Version,
		const TArray<FString>& Keys,
		FString& OutHash)
	{
		TArray<FString> Sorted = Keys;
		Sorted.Sort();
		FString Canonical = FString(Version) + TEXT("\n");
		for (const FString& Key : Sorted)
		{
			Canonical += Key + TEXT("\n");
		}
		FString Digest;
		if (!FBlueprintContextSha256::HashText(Canonical, Digest))
		{
			return false;
		}
		OutHash = FString(TEXT("sha256:")) + Digest.ToLower();
		return true;
	}

	void AppendField(FString& Out, const FString& Value)
	{
		Out += FString::Printf(TEXT("%d:%s"), Value.Len(), *Value);
	}

	UEdGraphNode* FindNode(UEdGraph* Graph, const FGuid& NodeGuid)
	{
		for (UEdGraphNode* Node : Graph->Nodes)
		{
			if (Node != nullptr && Node->NodeGuid == NodeGuid)
			{
				return Node;
			}
		}
		return nullptr;
	}

	UEdGraphPin* FindPinByGuid(UEdGraphNode* Node, const FGuid& PinGuid)
	{
		for (UEdGraphPin* Pin : Node->Pins)
		{
			if (Pin != nullptr && Pin->PinId == PinGuid)
			{
				return Pin;
			}
		}
		return nullptr;
	}

	bool IsEditableK2Graph(UBlueprint* Blueprint, UEdGraph* Graph)
	{
		if (Blueprint == nullptr || Graph == nullptr)
		{
			return false;
		}
		for (const TObjectPtr<UEdGraph>& Page : Blueprint->UbergraphPages)
		{
			if (Page.Get() == Graph)
			{
				return true;
			}
		}
		for (const TObjectPtr<UEdGraph>& FunctionGraph : Blueprint->FunctionGraphs)
		{
			if (FunctionGraph.Get() == Graph)
			{
				return true;
			}
		}
		return false;
	}

	/**
	 * Generalized K2 node removability rule (Phase B1):
	 * any user-deletable UK2Node or UEdGraphNode_Comment is removable, while
	 * structural entry/exit/tunnel/composite nodes always fail closed.
	 */
	bool IsRemovableNode(UEdGraphNode* Node, FString& OutClassPath, FString& OutReason)
	{
		OutClassPath = Node->GetClass() != nullptr ? Node->GetClass()->GetPathName() : FString();
		if (Cast<UK2Node_FunctionEntry>(Node) != nullptr
			|| Cast<UK2Node_FunctionResult>(Node) != nullptr
			|| Cast<UK2Node_Tunnel>(Node) != nullptr
			|| Cast<UK2Node_Composite>(Node) != nullptr)
		{
			OutReason = TEXT("protected-structural-node");
			return false;
		}
		if (Cast<UK2Node>(Node) == nullptr && Cast<UEdGraphNode_Comment>(Node) == nullptr)
		{
			OutReason = TEXT("class-not-removable");
			return false;
		}
		if (!Node->CanUserDeleteNode())
		{
			OutReason = TEXT("node-not-deletable");
			return false;
		}
		return true;
	}

	bool GatherIncidentEdges(
		UEdGraphNode* Node,
		TArray<FEdgeRef>& OutEdges,
		FString& OutReason)
	{
		OutEdges.Reset();
		for (UEdGraphPin* Pin : Node->Pins)
		{
			if (Pin == nullptr)
			{
				continue;
			}
			for (UEdGraphPin* Linked : Pin->LinkedTo)
			{
				if (Linked == nullptr || Linked->GetOwningNode() == nullptr)
				{
					continue;
				}
				FEdgeRef Edge;
				if (Pin->Direction == EGPD_Output)
				{
					FString FromReason;
					FString ToReason;
					if (!MakePinRef(Pin, Edge.From, FromReason)
						|| !MakePinRef(Linked, Edge.To, ToReason))
					{
						OutReason = TEXT("incident-edge-unsupported-pin");
						return false;
					}
				}
				else
				{
					FString FromReason;
					FString ToReason;
					if (!MakePinRef(Linked, Edge.From, FromReason)
						|| !MakePinRef(Pin, Edge.To, ToReason))
					{
						OutReason = TEXT("incident-edge-unsupported-pin");
						return false;
					}
				}
				OutEdges.Add(Edge);
			}
		}
		return true;
	}

	FString JoinKeys(const TArray<FString>& Keys)
	{
		TArray<FString> Sorted = Keys;
		Sorted.Sort();
		return FString::Join(Sorted, TEXT(", "));
	}

	bool MakeAtomicEdgeKey(
		const UEAgentKitBlueprintNodeRemoveExperimental::FAtomicRemovedEdge& Edge,
		FString& OutKey,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		FGuid Parsed;
		if (!IsCanonicalGuid(Edge.FromNodeGuid, Parsed)
			|| !IsCanonicalGuid(Edge.FromPinGuid, Parsed)
			|| !IsCanonicalGuid(Edge.ToNodeGuid, Parsed)
			|| !IsCanonicalGuid(Edge.ToPinGuid, Parsed)
			|| !IsSafePinName(Edge.FromPinName)
			|| !IsSafePinName(Edge.ToPinName))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-removed-edges-invalid"),
				TEXT("Each removedEdges entry needs canonical from/to node and pin GUIDs and safe pin names."));
		}
		OutKey = Edge.FromNodeGuid + TEXT("|") + Edge.FromPinName + TEXT("|") + Edge.FromPinGuid
			+ TEXT(">") + Edge.ToNodeGuid + TEXT("|") + Edge.ToPinName + TEXT("|")
			+ Edge.ToPinGuid;
		return true;
	}

	/** Resolve one declared edge's two live pins by node GUID + pin GUID + name. */
	bool FindAtomicEdgePins(
		UEdGraph* Graph,
		const UEAgentKitBlueprintNodeRemoveExperimental::FAtomicRemovedEdge& Edge,
		UEdGraphPin*& OutFromPin,
		UEdGraphPin*& OutToPin)
	{
		OutFromPin = nullptr;
		OutToPin = nullptr;
		FGuid FromNodeGuid;
		FGuid FromPinGuid;
		FGuid ToNodeGuid;
		FGuid ToPinGuid;
		if (Graph == nullptr
			|| !IsCanonicalGuid(Edge.FromNodeGuid, FromNodeGuid)
			|| !IsCanonicalGuid(Edge.FromPinGuid, FromPinGuid)
			|| !IsCanonicalGuid(Edge.ToNodeGuid, ToNodeGuid)
			|| !IsCanonicalGuid(Edge.ToPinGuid, ToPinGuid))
		{
			return false;
		}
		UEdGraphNode* FromNode = FindNode(Graph, FromNodeGuid);
		UEdGraphNode* ToNode = FindNode(Graph, ToNodeGuid);
		if (FromNode == nullptr || ToNode == nullptr)
		{
			return false;
		}
		OutFromPin = FindPinByGuid(FromNode, FromPinGuid);
		OutToPin = FindPinByGuid(ToNode, ToPinGuid);
		if (OutFromPin == nullptr || OutToPin == nullptr)
		{
			return false;
		}
		// Both pins were resolved by GUID above; the names are only cross-checked.
		// FName equality ignores case, and a wildcard node that rebuilt its pins
		// can print "Option 0" where the plan recorded "option 0".
		return OutFromPin->PinName.ToString().Equals(Edge.FromPinName, ESearchCase::IgnoreCase)
			&& OutToPin->PinName.ToString().Equals(Edge.ToPinName, ESearchCase::IgnoreCase);
	}
}

bool UEAgentKitBlueprintNodeRemoveExperimental::TryComputeLiveEdgeSetHash(
	UEdGraph* Graph,
	FString& OutHash)
{
	if (Graph == nullptr)
	{
		return false;
	}
	TArray<FString> Keys;
	BuildEdgeKeys(Graph, Keys);
	return HashKeys(EdgeSetVersion, Keys, OutHash);
}

bool UEAgentKitBlueprintNodeRemoveExperimental::TryResolveAtomicRemoveOperation(
	UBlueprint* Blueprint,
	UEdGraph* Graph,
	FAtomicRemoveOperation& InOutOperation,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	if (Blueprint == nullptr || Graph == nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-invalid-parameters"),
			TEXT("The exact Blueprint graph is unavailable."));
	}
	if (Cast<UEdGraphSchema_K2>(Graph->GetSchema()) == nullptr
		|| !IsEditableK2Graph(Blueprint, Graph))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-node-type-not-allowed"),
			TEXT("The target graph is not an editable K2 EventGraph or FunctionGraph."));
	}
	FGuid NodeGuid;
	if (!IsCanonicalGuid(InOutOperation.NodeGuid, NodeGuid))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-invalid-identifier"),
			TEXT("nodeGuid must be one canonical lower-case GUID."));
	}
	UEdGraphNode* Node = FindNode(Graph, NodeGuid);
	if (Node == nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-node-not-found"),
			FString::Printf(TEXT("Node %s is not in the focused graph."), *InOutOperation.NodeGuid));
	}
	FString ActualClass;
	FString Reason;
	if (!IsRemovableNode(Node, ActualClass, Reason))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-node-type-not-allowed"),
			FString::Printf(
				TEXT("Node %s of class %s is not a removable deterministic node (%s)."),
				*InOutOperation.NodeGuid,
				*ActualClass,
				*Reason));
	}
	if (!ActualClass.Equals(InOutOperation.NodeClass, ESearchCase::CaseSensitive))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-node-class-mismatch"),
			FString::Printf(
				TEXT("Node %s is %s, not the requested %s."),
				*InOutOperation.NodeGuid,
				*ActualClass,
				*InOutOperation.NodeClass));
	}
	for (UEdGraphPin* Pin : Node->Pins)
	{
		if (Pin == nullptr)
		{
			continue;
		}
		// A function-call node carries an unlinked hidden 'self' pin; a hidden or
		// non-connectable pin is harmless only while it has no links.
		if (Pin->bHidden || Pin->bNotConnectable)
		{
			if (Pin->LinkedTo.Num() != 0)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("graph-remove-node-pin-type-not-allowed"),
					FString::Printf(
						TEXT("Node %s carries a linked hidden/non-connectable pin %s."),
						*InOutOperation.NodeGuid,
						*Pin->PinName.ToString()));
			}
			continue;
		}
		FString PinKind;
		FString PinReason;
		if (!ClassifyPinToken(Pin, PinKind, PinReason))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-node-pin-type-not-allowed"),
				FString::Printf(
					TEXT("Node %s carries an unsupported pin %s (%s); the removal would be unverifiable."),
					*InOutOperation.NodeGuid,
					*Pin->PinName.ToString(),
					*PinReason));
		}
	}
	TArray<FEdgeRef> LiveEdges;
	if (!GatherIncidentEdges(Node, LiveEdges, Reason))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-node-pin-type-not-allowed"),
			FString::Printf(
				TEXT("Node %s has an incident edge with an unsupported pin (%s)."),
				*InOutOperation.NodeGuid,
				*Reason));
	}
	if (LiveEdges.Num() > MaxIncidentEdges)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-node-too-many-connections"),
			FString::Printf(
				TEXT("Node %s has %d incident edges; this slice only removes nodes with at most %d planned edge."),
				*InOutOperation.NodeGuid,
				LiveEdges.Num(),
				MaxIncidentEdges));
	}
	// The caller must enumerate every incident edge exactly; the patch verifies
	// that against the live graph instead of trusting the request.
	TSet<FString> RequestedKeys;
	for (const FAtomicRemovedEdge& Edge : InOutOperation.RemovedEdges)
	{
		FString Key;
		if (!MakeAtomicEdgeKey(Edge, Key, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		if (RequestedKeys.Contains(Key))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-removed-edges-invalid"),
				TEXT("removedEdges must not contain duplicate entries."));
		}
		RequestedKeys.Add(Key);
	}
	TSet<FString> LiveKeys;
	for (const FEdgeRef& Edge : LiveEdges)
	{
		LiveKeys.Add(MakeEdgeKey(Edge.From.Pin, Edge.To.Pin));
	}
	if (LiveKeys.Num() != RequestedKeys.Num()
		|| !LiveKeys.Includes(RequestedKeys)
		|| !RequestedKeys.Includes(LiveKeys))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-removed-edges-mismatch"),
			FString::Printf(
				TEXT("removedEdges does not exactly match the node's live incident edges. Live=[%s] requested=[%s]."),
				*JoinKeys(LiveKeys.Array()),
				*JoinKeys(RequestedKeys.Array())));
	}
	// Fill the resolved identity back into the caller's list, in its own order.
	for (FAtomicRemovedEdge& Edge : InOutOperation.RemovedEdges)
	{
		FPinRef FromRef;
		FPinRef ToRef;
		FString PinReason;
		UEdGraphPin* FromPin = nullptr;
		UEdGraphPin* ToPin = nullptr;
		if (!FindAtomicEdgePins(Graph, Edge, FromPin, ToPin)
			|| !MakePinRef(FromPin, FromRef, PinReason)
			|| !MakePinRef(ToPin, ToRef, PinReason))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-removed-edges-mismatch"),
				TEXT("A declared removedEdges entry no longer resolves to its live pins."));
		}
		Edge.FromNodeGuid = GuidLower(FromRef.NodeGuid);
		Edge.FromPinName = FromRef.PinName;
		Edge.FromPinGuid = GuidLower(FromRef.PinGuid);
		Edge.FromKind = FromRef.Kind;
		Edge.ToNodeGuid = GuidLower(ToRef.NodeGuid);
		Edge.ToPinName = ToRef.PinName;
		Edge.ToPinGuid = GuidLower(ToRef.PinGuid);
		Edge.ToKind = ToRef.Kind;
	}
	InOutOperation.NodeClass = ActualClass;
	InOutOperation.NodeTitle = Node->GetNodeTitle(ENodeTitleType::ListView).ToString();
	InOutOperation.NodePinCount = Node->Pins.Num();
	return true;
}

bool UEAgentKitBlueprintNodeRemoveExperimental::TryApplyAtomicRemoveOperation(
	UBlueprint* Blueprint,
	UEdGraph* Graph,
	FAtomicRemoveOperation& InOutOperation,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	if (Blueprint == nullptr || Graph == nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-invalid-parameters"),
			TEXT("The exact Blueprint graph is unavailable."));
	}
	FGuid NodeGuid;
	if (!IsCanonicalGuid(InOutOperation.NodeGuid, NodeGuid))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-invalid-identifier"),
			TEXT("nodeGuid must be one canonical lower-case GUID."));
	}
	UEdGraphNode* Node = FindNode(Graph, NodeGuid);
	if (Node == nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-node-not-found"),
			TEXT("The planned node disappeared before the transaction could remove it."));
	}
	Node->Modify();

	// Re-prove the incident edge set immediately before the break, exactly like
	// the writer's own Apply: same count, and each declared edge must be one of
	// the node's live edges.
	TArray<FEdgeRef> LiveEdges;
	FString Reason;
	if (!GatherIncidentEdges(Node, LiveEdges, Reason)
		|| LiveEdges.Num() != InOutOperation.RemovedEdges.Num())
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-removed-edges-mismatch"),
			TEXT("The planned incident edges changed before the transaction could remove them."));
	}
	for (const FAtomicRemovedEdge& Edge : InOutOperation.RemovedEdges)
	{
		UEdGraphPin* FromPin = nullptr;
		UEdGraphPin* ToPin = nullptr;
		bool bIsLiveEdge = false;
		if (FindAtomicEdgePins(Graph, Edge, FromPin, ToPin))
		{
			for (const FEdgeRef& Live : LiveEdges)
			{
				if (Live.From.Pin == FromPin && Live.To.Pin == ToPin)
				{
					bIsLiveEdge = true;
					break;
				}
			}
		}
		if (!bIsLiveEdge)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-removed-edges-mismatch"),
				TEXT("The planned incident edge set changed before it could be removed."));
		}
	}
	for (const FAtomicRemovedEdge& Edge : InOutOperation.RemovedEdges)
	{
		UEdGraphPin* FromPin = nullptr;
		UEdGraphPin* ToPin = nullptr;
		if (!FindAtomicEdgePins(Graph, Edge, FromPin, ToPin))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-removed-edges-mismatch"),
				TEXT("A planned incident edge no longer resolves to its live pins."));
		}
		FromPin->GetOwningNode()->Modify();
		ToPin->GetOwningNode()->Modify();
		FromPin->BreakLinkTo(ToPin);
		FromPin->GetOwningNode()->PinConnectionListChanged(FromPin);
		ToPin->GetOwningNode()->PinConnectionListChanged(ToPin);
	}
	for (UEdGraphPin* Pin : Node->Pins)
	{
		if (Pin != nullptr && Pin->LinkedTo.Num() != 0)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-break-failed"),
				TEXT("The planned node still has a link that was not enumerated; refusing to delete it."));
		}
	}

	FBlueprintEditorUtils::RemoveNode(Blueprint, Node, true);
	if (FindNode(Graph, NodeGuid) != nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-delete-failed"),
			TEXT("The planned node is still present after RemoveNode."));
	}
	// The object survives (RemoveNode only detaches it) and is what the rollback
	// puts back, so the restored node keeps its exact NodeGuid and pin GUIDs.
	InOutOperation.DetachedNode = Node;
	return true;
}

bool UEAgentKitBlueprintNodeRemoveExperimental::TryCheckAtomicRemoveOperation(
	UEdGraph* Graph,
	const FAtomicRemoveOperation& Operation,
	bool bExpectAfter,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	FGuid NodeGuid;
	if (Graph == nullptr || !IsCanonicalGuid(Operation.NodeGuid, NodeGuid))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-invalid-identifier"),
			TEXT("The exact graph or the canonical nodeGuid is unavailable."));
	}
	UEdGraphNode* Node = FindNode(Graph, NodeGuid);
	if (bExpectAfter)
	{
		if (Node != nullptr)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-post-commit-mismatch"),
				FString::Printf(TEXT("Node %s is still in the graph."), *Operation.NodeGuid));
		}
		for (const FAtomicRemovedEdge& Edge : Operation.RemovedEdges)
		{
			UEdGraphPin* FromPin = nullptr;
			UEdGraphPin* ToPin = nullptr;
			if (FindAtomicEdgePins(Graph, Edge, FromPin, ToPin)
				&& (FromPin->LinkedTo.Contains(ToPin) || ToPin->LinkedTo.Contains(FromPin)))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("graph-remove-post-commit-mismatch"),
					TEXT("A removed node's edge is still present."));
			}
		}
		return true;
	}
	if (Node == nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-post-commit-mismatch"),
			FString::Printf(
				TEXT("Node %s did not come back."),
				*Operation.NodeGuid));
	}
	if (Node->GetClass() == nullptr
		|| !Node->GetClass()->GetPathName().Equals(Operation.NodeClass, ESearchCase::CaseSensitive))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-post-commit-mismatch"),
			FString::Printf(TEXT("Node %s came back with a different class."), *Operation.NodeGuid));
	}
	for (const FAtomicRemovedEdge& Edge : Operation.RemovedEdges)
	{
		UEdGraphPin* FromPin = nullptr;
		UEdGraphPin* ToPin = nullptr;
		if (!FindAtomicEdgePins(Graph, Edge, FromPin, ToPin)
			|| !FromPin->LinkedTo.Contains(ToPin))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-post-commit-mismatch"),
				FString::Printf(
					TEXT("Edge %s.%s -> %s.%s did not come back."),
					*Edge.FromNodeGuid,
					*Edge.FromPinName,
					*Edge.ToNodeGuid,
					*Edge.ToPinName));
		}
	}
	return true;
}

bool UEAgentKitBlueprintNodeRemoveExperimental::TryRestoreAtomicRemoveOperation(
	UBlueprint* Blueprint,
	UEdGraph* Graph,
	FAtomicRemoveOperation& InOutOperation,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	if (Blueprint == nullptr || Graph == nullptr)
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-invalid-parameters"),
			TEXT("The exact Blueprint graph is unavailable."));
	}
	FGuid NodeGuid;
	if (!IsCanonicalGuid(InOutOperation.NodeGuid, NodeGuid))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("graph-remove-invalid-identifier"),
			TEXT("nodeGuid must be one canonical lower-case GUID."));
	}
	UEdGraphNode* Node = FindNode(Graph, NodeGuid);
	if (Node != nullptr)
	{
		// Already back (nothing to detach): keep going so the edges are re-checked.
		InOutOperation.DetachedNode = nullptr;
	}
	else
	{
		Node = InOutOperation.DetachedNode;
		if (!IsValid(Node) || Node->NodeGuid != NodeGuid)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-delete-failed"),
				TEXT("The detached node object is no longer available, so the removal cannot be restored."));
		}
		Node->Modify();
		Graph->AddNode(Node, /*bFromUI=*/false, /*bSelectNewNode=*/false);
		if (FindNode(Graph, NodeGuid) == nullptr)
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-delete-failed"),
				TEXT("The detached node could not be put back into the graph."));
		}
	}
	for (const FAtomicRemovedEdge& Edge : InOutOperation.RemovedEdges)
	{
		UEdGraphPin* FromPin = nullptr;
		UEdGraphPin* ToPin = nullptr;
		if (!FindAtomicEdgePins(Graph, Edge, FromPin, ToPin))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-removed-edges-mismatch"),
				TEXT("A removed edge's pins are missing after the node came back."));
		}
		if (!FromPin->LinkedTo.Contains(ToPin))
		{
			FromPin->MakeLinkTo(ToPin);
		}
		FromPin->GetOwningNode()->PinConnectionListChanged(FromPin);
		ToPin->GetOwningNode()->PinConnectionListChanged(ToPin);
		if (!FromPin->LinkedTo.Contains(ToPin) || !ToPin->LinkedTo.Contains(FromPin))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("graph-remove-removed-edges-mismatch"),
				TEXT("A removed edge could not be re-created."));
		}
	}
	InOutOperation.DetachedNode = nullptr;
	return true;
}
