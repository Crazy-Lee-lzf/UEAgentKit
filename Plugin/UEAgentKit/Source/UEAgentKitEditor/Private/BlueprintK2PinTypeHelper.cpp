#include "BlueprintK2PinTypeHelper.h"

#include "EdGraphSchema_K2.h"
#include "Engine/Blueprint.h"
#include "Engine/UserDefinedEnum.h"
#include "Engine/UserDefinedStruct.h"
#include "UObject/Class.h"
#include "UObject/UObjectGlobals.h"

namespace
{
	constexpr int32 MaxDefaultStringLength = 1024;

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

	bool IsSafeTypeObjectPath(const FString& Path)
	{
		if (Path.IsEmpty() || Path.Len() > 512)
		{
			return false;
		}
		if (!Path.StartsWith(TEXT("/Script/"), ESearchCase::CaseSensitive)
			&& !Path.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive))
		{
			return false;
		}
		for (const TCHAR Ch : Path)
		{
			if (Ch < 0x21 || Ch > 0x7E || Ch == TEXT('<') || Ch == TEXT('>') || Ch == TEXT(','))
			{
				return false;
			}
		}
		return true;
	}

	bool ResolveStructByPath(const FString& Path, UScriptStruct*& OutStruct)
	{
		OutStruct = nullptr;
		if (!IsSafeTypeObjectPath(Path))
		{
			return false;
		}
		OutStruct = FindObject<UScriptStruct>(nullptr, *Path);
		if (OutStruct == nullptr)
		{
			OutStruct = LoadObject<UScriptStruct>(nullptr, *Path);
		}
		return OutStruct != nullptr;
	}

	bool ResolveEnumByPath(const FString& Path, UEnum*& OutEnum)
	{
		OutEnum = nullptr;
		if (!IsSafeTypeObjectPath(Path))
		{
			return false;
		}
		OutEnum = FindObject<UEnum>(nullptr, *Path);
		if (OutEnum == nullptr)
		{
			OutEnum = LoadObject<UEnum>(nullptr, *Path);
		}
		return OutEnum != nullptr;
	}

	bool ResolveClassByPath(const FString& Path, UClass*& OutClass)
	{
		OutClass = nullptr;
		if (!IsSafeTypeObjectPath(Path))
		{
			return false;
		}
		OutClass = FindObject<UClass>(nullptr, *Path);
		if (OutClass == nullptr)
		{
			OutClass = LoadObject<UClass>(nullptr, *Path);
		}
		if (OutClass == nullptr && Path.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive))
		{
			// Support passing a Blueprint asset path (/Game/Foo/BP_Bar.BP_Bar) directly.
			if (UBlueprint* Blueprint = LoadObject<UBlueprint>(nullptr, *Path))
			{
				OutClass = Blueprint->GeneratedClass != nullptr
					? Blueprint->GeneratedClass.Get()
					: Blueprint->SkeletonGeneratedClass.Get();
			}
		}
		if (OutClass == nullptr && Path.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive)
			&& !Path.EndsWith(TEXT("_C"), ESearchCase::CaseSensitive))
		{
			const FString GeneratedPath = Path + TEXT("_C");
			OutClass = LoadObject<UClass>(nullptr, *GeneratedPath);
		}
		return OutClass != nullptr;
	}

	bool ParseBaseToken(
		const FString& RawToken,
		FName& OutCategory,
		FName& OutSubCategory,
		UObject*& OutSubCategoryObject,
		FString& OutCanonicalToken,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		OutCategory = NAME_None;
		OutSubCategory = NAME_None;
		OutSubCategoryObject = nullptr;
		OutCanonicalToken.Reset();

		const FString Token = RawToken.TrimStartAndEnd();
		if (Token.IsEmpty())
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-type-not-allowed"),
				TEXT("Type token must be a non-empty K2 type string."));
		}

		if (Token.Equals(TEXT("bool"), ESearchCase::CaseSensitive))
		{
			OutCategory = UEdGraphSchema_K2::PC_Boolean;
			OutCanonicalToken = TEXT("bool");
			return true;
		}
		if (Token.Equals(TEXT("byte"), ESearchCase::CaseSensitive))
		{
			OutCategory = UEdGraphSchema_K2::PC_Byte;
			OutCanonicalToken = TEXT("byte");
			return true;
		}
		if (Token.Equals(TEXT("int"), ESearchCase::CaseSensitive))
		{
			OutCategory = UEdGraphSchema_K2::PC_Int;
			OutCanonicalToken = TEXT("int");
			return true;
		}
		if (Token.Equals(TEXT("int64"), ESearchCase::CaseSensitive))
		{
			OutCategory = UEdGraphSchema_K2::PC_Int64;
			OutCanonicalToken = TEXT("int64");
			return true;
		}
		if (Token.Equals(TEXT("float"), ESearchCase::CaseSensitive))
		{
			OutCategory = UEdGraphSchema_K2::PC_Real;
			OutSubCategory = UEdGraphSchema_K2::PC_Float;
			OutCanonicalToken = TEXT("float");
			return true;
		}
		if (Token.Equals(TEXT("double"), ESearchCase::CaseSensitive))
		{
			OutCategory = UEdGraphSchema_K2::PC_Real;
			OutSubCategory = UEdGraphSchema_K2::PC_Double;
			OutCanonicalToken = TEXT("double");
			return true;
		}
		if (Token.Equals(TEXT("string"), ESearchCase::CaseSensitive))
		{
			OutCategory = UEdGraphSchema_K2::PC_String;
			OutCanonicalToken = TEXT("string");
			return true;
		}
		if (Token.Equals(TEXT("name"), ESearchCase::CaseSensitive))
		{
			OutCategory = UEdGraphSchema_K2::PC_Name;
			OutCanonicalToken = TEXT("name");
			return true;
		}
		if (Token.Equals(TEXT("text"), ESearchCase::CaseSensitive))
		{
			OutCategory = UEdGraphSchema_K2::PC_Text;
			OutCanonicalToken = TEXT("text");
			return true;
		}

		// Friendly CoreUObject struct aliases normalize to canonical struct:<path>.
		FString StructPath;
		if (Token.Equals(TEXT("vector"), ESearchCase::IgnoreCase))
		{
			StructPath = TEXT("/Script/CoreUObject.Vector");
		}
		else if (Token.Equals(TEXT("vector2d"), ESearchCase::IgnoreCase))
		{
			StructPath = TEXT("/Script/CoreUObject.Vector2D");
		}
		else if (Token.Equals(TEXT("rotator"), ESearchCase::IgnoreCase))
		{
			StructPath = TEXT("/Script/CoreUObject.Rotator");
		}
		else if (Token.Equals(TEXT("transform"), ESearchCase::IgnoreCase))
		{
			StructPath = TEXT("/Script/CoreUObject.Transform");
		}
		else if (Token.Equals(TEXT("linearcolor"), ESearchCase::IgnoreCase))
		{
			StructPath = TEXT("/Script/CoreUObject.LinearColor");
		}
		else if (Token.Equals(TEXT("color"), ESearchCase::IgnoreCase))
		{
			StructPath = TEXT("/Script/CoreUObject.Color");
		}
		else if (Token.StartsWith(TEXT("struct:"), ESearchCase::CaseSensitive))
		{
			StructPath = Token.Mid(7);
		}
		if (!StructPath.IsEmpty())
		{
			UScriptStruct* ScriptStruct = nullptr;
			if (!ResolveStructByPath(StructPath, ScriptStruct))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-variable-type-not-allowed"),
					FString::Printf(TEXT("Could not resolve UScriptStruct at '%s'."), *StructPath));
			}
			OutCategory = UEdGraphSchema_K2::PC_Struct;
			OutSubCategoryObject = ScriptStruct;
			OutCanonicalToken = FString::Printf(TEXT("struct:%s"), *ScriptStruct->GetPathName());
			return true;
		}

		if (Token.StartsWith(TEXT("enum:"), ESearchCase::CaseSensitive))
		{
			const FString EnumPath = Token.Mid(5);
			UEnum* EnumObj = nullptr;
			if (!ResolveEnumByPath(EnumPath, EnumObj))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-variable-type-not-allowed"),
					FString::Printf(TEXT("Could not resolve UEnum at '%s'."), *EnumPath));
			}
			OutCategory = UEdGraphSchema_K2::PC_Byte;
			OutSubCategoryObject = EnumObj;
			OutCanonicalToken = FString::Printf(TEXT("enum:%s"), *EnumObj->GetPathName());
			return true;
		}

		auto ParseClassKind = [&](
			const TCHAR* Prefix,
			const int32 PrefixLen,
			const FName Category,
			const bool bRequireInterface) -> bool
		{
			const FString ClassPath = Token.Mid(PrefixLen);
			UClass* ClassObj = nullptr;
			if (!ResolveClassByPath(ClassPath, ClassObj))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-variable-type-not-allowed"),
					FString::Printf(TEXT("Could not resolve UClass at '%s'."), *ClassPath));
			}
			if (bRequireInterface && !ClassObj->HasAnyClassFlags(CLASS_Interface))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("blueprint-variable-type-not-allowed"),
					FString::Printf(TEXT("Class '%s' is not a UInterface."), *ClassObj->GetPathName()));
			}
			OutCategory = Category;
			OutSubCategoryObject = ClassObj;
			OutCanonicalToken = FString::Printf(TEXT("%s%s"), Prefix, *ClassObj->GetPathName());
			return true;
		};

		if (Token.StartsWith(TEXT("object:"), ESearchCase::CaseSensitive))
		{
			return ParseClassKind(TEXT("object:"), 7, UEdGraphSchema_K2::PC_Object, false);
		}
		if (Token.StartsWith(TEXT("class:"), ESearchCase::CaseSensitive))
		{
			return ParseClassKind(TEXT("class:"), 6, UEdGraphSchema_K2::PC_Class, false);
		}
		if (Token.StartsWith(TEXT("softobject:"), ESearchCase::CaseSensitive))
		{
			return ParseClassKind(TEXT("softobject:"), 11, UEdGraphSchema_K2::PC_SoftObject, false);
		}
		if (Token.StartsWith(TEXT("softclass:"), ESearchCase::CaseSensitive))
		{
			return ParseClassKind(TEXT("softclass:"), 10, UEdGraphSchema_K2::PC_SoftClass, false);
		}
		if (Token.StartsWith(TEXT("interface:"), ESearchCase::CaseSensitive))
		{
			return ParseClassKind(TEXT("interface:"), 10, UEdGraphSchema_K2::PC_Interface, true);
		}

		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-type-not-allowed"),
			FString::Printf(
				TEXT("Unsupported K2 type token '%s'. Supported: bool, byte, int, int64, float, double, string, name, text, vector/rotator/transform/linearcolor/color, struct:<path>, enum:<path>, object:<path>, class:<path>, softobject:<path>, softclass:<path>, interface:<path>, and array<T>/set<T>/map<K,V>."),
				*Token));
	}

	bool FormatBaseToken(
		const FName Category,
		const FName SubCategory,
		const UObject* SubCategoryObject,
		FString& OutToken)
	{
		if (Category == UEdGraphSchema_K2::PC_Boolean)
		{
			OutToken = TEXT("bool");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Byte)
		{
			if (SubCategoryObject != nullptr)
			{
				OutToken = FString::Printf(TEXT("enum:%s"), *SubCategoryObject->GetPathName());
				return true;
			}
			OutToken = TEXT("byte");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Int)
		{
			OutToken = TEXT("int");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Int64)
		{
			OutToken = TEXT("int64");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Real)
		{
			OutToken = SubCategory == UEdGraphSchema_K2::PC_Float ? TEXT("float") : TEXT("double");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Float)
		{
			OutToken = TEXT("float");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Double)
		{
			OutToken = TEXT("double");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_String)
		{
			OutToken = TEXT("string");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Name)
		{
			OutToken = TEXT("name");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Text)
		{
			OutToken = TEXT("text");
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Struct && SubCategoryObject != nullptr)
		{
			OutToken = FString::Printf(TEXT("struct:%s"), *SubCategoryObject->GetPathName());
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Enum && SubCategoryObject != nullptr)
		{
			OutToken = FString::Printf(TEXT("enum:%s"), *SubCategoryObject->GetPathName());
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Object && SubCategoryObject != nullptr)
		{
			OutToken = FString::Printf(TEXT("object:%s"), *SubCategoryObject->GetPathName());
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Class && SubCategoryObject != nullptr)
		{
			OutToken = FString::Printf(TEXT("class:%s"), *SubCategoryObject->GetPathName());
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_SoftObject && SubCategoryObject != nullptr)
		{
			OutToken = FString::Printf(TEXT("softobject:%s"), *SubCategoryObject->GetPathName());
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_SoftClass && SubCategoryObject != nullptr)
		{
			OutToken = FString::Printf(TEXT("softclass:%s"), *SubCategoryObject->GetPathName());
			return true;
		}
		if (Category == UEdGraphSchema_K2::PC_Interface && SubCategoryObject != nullptr)
		{
			OutToken = FString::Printf(TEXT("interface:%s"), *SubCategoryObject->GetPathName());
			return true;
		}
		return false;
	}

	bool IsCanonicalInteger(const FString& Value, const int64 MinVal, const int64 MaxVal)
	{
		if (Value.IsEmpty() || Value.Equals(TEXT("-0"), ESearchCase::CaseSensitive))
		{
			return false;
		}
		int32 Index = 0;
		if (Value[0] == TEXT('-'))
		{
			if (MinVal >= 0)
			{
				return false;
			}
			Index = 1;
		}
		if (Index >= Value.Len())
		{
			return false;
		}
		if (Value[Index] == TEXT('0') && Value.Len() > Index + 1)
		{
			return false;
		}
		for (int32 Cursor = Index; Cursor < Value.Len(); ++Cursor)
		{
			const TCHAR Ch = Value[Cursor];
			if (Ch < TEXT('0') || Ch > TEXT('9'))
			{
				return false;
			}
		}
		// Reject values longer than signed 64-bit decimal range.
		if (Value.Len() > 20)
		{
			return false;
		}
		const int64 Parsed = FCString::Atoi64(*Value);
		return Parsed >= MinVal && Parsed <= MaxVal;
	}

	bool IsCanonicalDecimal(const FString& Value)
	{
		if (Value.IsEmpty())
		{
			return false;
		}
		int32 Index = 0;
		if (Value[0] == TEXT('-'))
		{
			Index = 1;
		}
		if (Index >= Value.Len())
		{
			return false;
		}
		const int32 IntStart = Index;
		while (Index < Value.Len() && Value[Index] >= TEXT('0') && Value[Index] <= TEXT('9'))
		{
			++Index;
		}
		const int32 IntLen = Index - IntStart;
		if (IntLen <= 0 || (Value[IntStart] == TEXT('0') && IntLen > 1))
		{
			return false;
		}
		if (Index < Value.Len())
		{
			if (Value[Index] != TEXT('.'))
			{
				return false;
			}
			++Index;
			const int32 FracStart = Index;
			while (Index < Value.Len() && Value[Index] >= TEXT('0') && Value[Index] <= TEXT('9'))
			{
				++Index;
			}
			if (Index == FracStart || Index != Value.Len())
			{
				return false;
			}
		}
		const double Parsed = FCString::Atod(*Value);
		if (!FMath::IsFinite(Parsed) || (Parsed == 0.0 && Value[0] == TEXT('-')))
		{
			return false;
		}
		return true;
	}

	bool IsSafeDefaultText(const FString& Value)
	{
		if (Value.Len() > MaxDefaultStringLength)
		{
			return false;
		}
		for (const TCHAR Ch : Value)
		{
			if (Ch < 0x20 || Ch == 0x7F)
			{
				return false;
			}
		}
		return true;
	}
}

bool UEAgentKitK2PinType::ComposeContainerToken(
	const FString& BaseTypeToken,
	const FString& ContainerType,
	const FString& ValueTypeToken,
	FString& OutComposedToken,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	OutComposedToken.Reset();
	if (ContainerType.IsEmpty() || ContainerType.Equals(TEXT("None"), ESearchCase::IgnoreCase))
	{
		if (!ValueTypeToken.IsEmpty())
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				TEXT("valueType is only allowed when containerType is Map."));
		}
		OutComposedToken = BaseTypeToken;
		return true;
	}
	if (BaseTypeToken.StartsWith(TEXT("array<"), ESearchCase::CaseSensitive)
		|| BaseTypeToken.StartsWith(TEXT("set<"), ESearchCase::CaseSensitive)
		|| BaseTypeToken.StartsWith(TEXT("map<"), ESearchCase::CaseSensitive))
	{
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-type-not-allowed"),
			TEXT("Nested containers are not supported in Unreal Blueprints."));
	}
	if (ContainerType.Equals(TEXT("Array"), ESearchCase::IgnoreCase))
	{
		if (!ValueTypeToken.IsEmpty())
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				TEXT("valueType is only allowed when containerType is Map."));
		}
		OutComposedToken = FString::Printf(TEXT("array<%s>"), *BaseTypeToken);
		return true;
	}
	if (ContainerType.Equals(TEXT("Set"), ESearchCase::IgnoreCase))
	{
		if (!ValueTypeToken.IsEmpty())
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				TEXT("valueType is only allowed when containerType is Map."));
		}
		OutComposedToken = FString::Printf(TEXT("set<%s>"), *BaseTypeToken);
		return true;
	}
	if (ContainerType.Equals(TEXT("Map"), ESearchCase::IgnoreCase))
	{
		if (ValueTypeToken.IsEmpty())
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-invalid-parameters"),
				TEXT("Map containerType requires a non-empty valueType."));
		}
		OutComposedToken = FString::Printf(TEXT("map<%s,%s>"), *BaseTypeToken, *ValueTypeToken);
		return true;
	}
	return Fail(
		OutErrorCode,
		OutErrorMessage,
		TEXT("blueprint-variable-invalid-parameters"),
		FString::Printf(
			TEXT("Unsupported containerType '%s'; expected None, Array, Set or Map."),
			*ContainerType));
}

bool UEAgentKitK2PinType::ParsePinTypeToken(
	const FString& TypeToken,
	FEdGraphPinType& OutPinType,
	FString& OutCanonicalToken,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	OutPinType = FEdGraphPinType();
	OutCanonicalToken.Reset();

	const FString Trimmed = TypeToken.TrimStartAndEnd();
	if (Trimmed.StartsWith(TEXT("array<"), ESearchCase::CaseSensitive)
		&& Trimmed.EndsWith(TEXT(">"), ESearchCase::CaseSensitive))
	{
		const FString Inner = Trimmed.Mid(6, Trimmed.Len() - 7);
		FName Cat;
		FName SubCat;
		UObject* SubObj = nullptr;
		FString CanonInner;
		if (!ParseBaseToken(Inner, Cat, SubCat, SubObj, CanonInner, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		OutPinType.PinCategory = Cat;
		OutPinType.PinSubCategory = SubCat;
		OutPinType.PinSubCategoryObject = SubObj;
		OutPinType.ContainerType = EPinContainerType::Array;
		OutCanonicalToken = FString::Printf(TEXT("array<%s>"), *CanonInner);
		return true;
	}
	if (Trimmed.StartsWith(TEXT("set<"), ESearchCase::CaseSensitive)
		&& Trimmed.EndsWith(TEXT(">"), ESearchCase::CaseSensitive))
	{
		const FString Inner = Trimmed.Mid(4, Trimmed.Len() - 5);
		FName Cat;
		FName SubCat;
		UObject* SubObj = nullptr;
		FString CanonInner;
		if (!ParseBaseToken(Inner, Cat, SubCat, SubObj, CanonInner, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		OutPinType.PinCategory = Cat;
		OutPinType.PinSubCategory = SubCat;
		OutPinType.PinSubCategoryObject = SubObj;
		OutPinType.ContainerType = EPinContainerType::Set;
		OutCanonicalToken = FString::Printf(TEXT("set<%s>"), *CanonInner);
		return true;
	}
	if (Trimmed.StartsWith(TEXT("map<"), ESearchCase::CaseSensitive)
		&& Trimmed.EndsWith(TEXT(">"), ESearchCase::CaseSensitive))
	{
		const FString Inner = Trimmed.Mid(4, Trimmed.Len() - 5);
		FString KeyRaw;
		FString ValRaw;
		if (!Inner.Split(TEXT(","), &KeyRaw, &ValRaw))
		{
			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("blueprint-variable-type-not-allowed"),
				TEXT("Map type token must have the form map<KeyType,ValueType>."));
		}
		FName KeyCat;
		FName KeySubCat;
		UObject* KeySubObj = nullptr;
		FString CanonKey;
		if (!ParseBaseToken(KeyRaw, KeyCat, KeySubCat, KeySubObj, CanonKey, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		FName ValCat;
		FName ValSubCat;
		UObject* ValSubObj = nullptr;
		FString CanonVal;
		if (!ParseBaseToken(ValRaw, ValCat, ValSubCat, ValSubObj, CanonVal, OutErrorCode, OutErrorMessage))
		{
			return false;
		}
		OutPinType.PinCategory = KeyCat;
		OutPinType.PinSubCategory = KeySubCat;
		OutPinType.PinSubCategoryObject = KeySubObj;
		OutPinType.ContainerType = EPinContainerType::Map;
		OutPinType.PinValueType.TerminalCategory = ValCat;
		OutPinType.PinValueType.TerminalSubCategory = ValSubCat;
		OutPinType.PinValueType.TerminalSubCategoryObject = ValSubObj;
		OutCanonicalToken = FString::Printf(TEXT("map<%s,%s>"), *CanonKey, *CanonVal);
		return true;
	}

	FName Cat;
	FName SubCat;
	UObject* SubObj = nullptr;
	if (!ParseBaseToken(Trimmed, Cat, SubCat, SubObj, OutCanonicalToken, OutErrorCode, OutErrorMessage))
	{
		return false;
	}
	OutPinType.PinCategory = Cat;
	OutPinType.PinSubCategory = SubCat;
	OutPinType.PinSubCategoryObject = SubObj;
	OutPinType.ContainerType = EPinContainerType::None;
	return true;
}

bool UEAgentKitK2PinType::FormatPinTypeToken(
	const FEdGraphPinType& PinType,
	FString& OutToken)
{
	OutToken.Reset();
	if (PinType.bIsWeakPointer)
	{
		return false;
	}
	FString Base;
	if (!FormatBaseToken(
			PinType.PinCategory,
			PinType.PinSubCategory,
			PinType.PinSubCategoryObject.Get(),
			Base))
	{
		return false;
	}
	if (PinType.ContainerType == EPinContainerType::None)
	{
		OutToken = Base;
		return true;
	}
	if (PinType.ContainerType == EPinContainerType::Array)
	{
		OutToken = FString::Printf(TEXT("array<%s>"), *Base);
		return true;
	}
	if (PinType.ContainerType == EPinContainerType::Set)
	{
		OutToken = FString::Printf(TEXT("set<%s>"), *Base);
		return true;
	}
	if (PinType.ContainerType == EPinContainerType::Map)
	{
		FString ValueToken;
		if (!FormatBaseToken(
				PinType.PinValueType.TerminalCategory,
				PinType.PinValueType.TerminalSubCategory,
				PinType.PinValueType.TerminalSubCategoryObject.Get(),
				ValueToken))
		{
			return false;
		}
		OutToken = FString::Printf(TEXT("map<%s,%s>"), *Base, *ValueToken);
		return true;
	}
	return false;
}

bool UEAgentKitK2PinType::PinTypeMatchesToken(
	const FEdGraphPinType& PinType,
	const FString& CanonicalToken)
{
	FString Actual;
	if (!FormatPinTypeToken(PinType, Actual))
	{
		return false;
	}
	return Actual.Equals(CanonicalToken, ESearchCase::CaseSensitive);
}

bool UEAgentKitK2PinType::ValidateDefaultValueForToken(
	const FString& CanonicalToken,
	const FString& Value,
	FString& OutErrorCode,
	FString& OutErrorMessage)
{
	if (CanonicalToken.Equals(TEXT("bool"), ESearchCase::CaseSensitive))
	{
		if (Value.Equals(TEXT("true"), ESearchCase::CaseSensitive)
			|| Value.Equals(TEXT("false"), ESearchCase::CaseSensitive))
		{
			return true;
		}
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-value-invalid"),
			TEXT("Boolean default must be exactly 'true' or 'false'."));
	}
	if (CanonicalToken.Equals(TEXT("byte"), ESearchCase::CaseSensitive))
	{
		if (Value.IsEmpty() || IsCanonicalInteger(Value, 0, 255))
		{
			return true;
		}
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-value-invalid"),
			TEXT("Byte default must be empty or an integer between 0 and 255."));
	}
	if (CanonicalToken.Equals(TEXT("int"), ESearchCase::CaseSensitive))
	{
		if (IsCanonicalInteger(Value, MIN_int32, MAX_int32))
		{
			return true;
		}
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-value-invalid"),
			TEXT("Integer default must be canonical signed 32-bit decimal."));
	}
	if (CanonicalToken.Equals(TEXT("int64"), ESearchCase::CaseSensitive))
	{
		if (Value.IsEmpty() || IsCanonicalInteger(Value, MIN_int64, MAX_int64))
		{
			return true;
		}
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-value-invalid"),
			TEXT("Int64 default must be empty or canonical signed 64-bit decimal."));
	}
	if (CanonicalToken.Equals(TEXT("float"), ESearchCase::CaseSensitive)
		|| CanonicalToken.Equals(TEXT("double"), ESearchCase::CaseSensitive))
	{
		if (IsCanonicalDecimal(Value))
		{
			return true;
		}
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-value-invalid"),
			TEXT("Float/Double default must be canonical finite decimal without exponent or negative zero."));
	}
	if (CanonicalToken.Equals(TEXT("string"), ESearchCase::CaseSensitive)
		|| CanonicalToken.Equals(TEXT("name"), ESearchCase::CaseSensitive)
		|| CanonicalToken.Equals(TEXT("text"), ESearchCase::CaseSensitive))
	{
		if (IsSafeDefaultText(Value))
		{
			return true;
		}
		return Fail(
			OutErrorCode,
			OutErrorMessage,
			TEXT("blueprint-variable-value-invalid"),
			TEXT("String/Name/Text default must be at most 1024 characters without control characters."));
	}
	// Complex types (struct/enum/object/class/soft/interface/containers): accept
	// empty string (engine default) or bounded safe UE export-text string.
	if (IsSafeDefaultText(Value))
	{
		return true;
	}
	return Fail(
		OutErrorCode,
		OutErrorMessage,
		TEXT("blueprint-variable-value-invalid"),
		TEXT("Variable default value must be at most 1024 characters without control characters."));
}
