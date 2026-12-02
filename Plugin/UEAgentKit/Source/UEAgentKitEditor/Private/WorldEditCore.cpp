#include "WorldEditCore.h"

#include "StructuredPropertyJson.h"

#include "AssetRegistry/AssetRegistryModule.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Editor.h"
#include "Engine/Level.h"
#include "Engine/World.h"
#include "FileHelpers.h"
#include "GameFramework/Actor.h"
#include "GameFramework/WorldSettings.h"
#include "HAL/FileManager.h"
#include "Misc/ConfigCacheIni.h"
#include "Misc/PackageName.h"
#include "Modules/ModuleManager.h"
#include "UObject/EnumProperty.h"
#include "UObject/Package.h"
#include "UObject/SoftObjectPath.h"
#include "UObject/SoftObjectPtr.h"
#include "UObject/TextProperty.h"
#include "UObject/UObjectGlobals.h"
#include "UObject/UObjectIterator.h"
#include "UObject/UnrealType.h"
#include "WorldPartition/HLOD/HLODLayer.h"
#include "WorldPartition/RuntimeHashSet/RuntimePartition.h"
#include "WorldPartition/RuntimeHashSet/RuntimePartitionLHGrid.h"
#include "WorldPartition/RuntimeHashSet/WorldPartitionRuntimeHashSet.h"
#include "WorldPartition/WorldPartition.h"
#include "WorldPartition/WorldPartitionRuntimeHash.h"
#include "WorldPartition/WorldPartitionRuntimeSpatialHash.h"

DEFINE_LOG_CATEGORY_STATIC(LogUEAgentKitWorldEditCore, Log, All);

namespace UEAgentKitWorldEdit
{
	namespace
	{
		bool bTestOverrideSet = false;
		bool bTestOverrideValue = false;

		constexpr double MaxSafeJsonInteger = 9007199254740991.0;

		bool IsSkippedProperty(const FProperty* Property)
		{
			const EPropertyFlags SkipFlags =
				CPF_Transient | CPF_DuplicateTransient | CPF_NonPIEDuplicateTransient | CPF_Deprecated;
			return Property == nullptr || Property->HasAnyPropertyFlags(SkipFlags) || Property->ArrayDim != 1;
		}

		bool IsSafeReferencePath(const FString& Path)
		{
			if (Path.IsEmpty() || Path.Len() > MaxAssetPathLength)
			{
				return false;
			}
			if (Path.Contains(TEXT("\\")) || Path.Contains(TEXT("..")))
			{
				return false;
			}
			for (const TCHAR Ch : Path)
			{
				if (Ch < 32 || Ch == 127)
				{
					return false;
				}
			}
			return Path.StartsWith(TEXT("/Game/"))
				|| Path.StartsWith(TEXT("/Script/"))
				|| Path.StartsWith(TEXT("/Engine/"));
		}

		bool ResolveEnumValue(const UEnum* Enum, const TSharedPtr<FJsonValue>& JsonValue, int64& OutValue, FString& OutError)
		{
			if (Enum == nullptr || !JsonValue.IsValid())
			{
				OutError = TEXT("Enum or JSON value is invalid.");
				return false;
			}
			if (JsonValue->Type == EJson::Number)
			{
				const double Num = JsonValue->AsNumber();
				const int64 IntVal = static_cast<int64>(Num);
				if (!FMath::IsNearlyEqual(Num, static_cast<double>(IntVal)) || !Enum->IsValidEnumValue(IntVal))
				{
					OutError = FString::Printf(TEXT("Numeric value %.17g is not valid for enum %s."), Num, *Enum->GetName());
					return false;
				}
				OutValue = IntVal;
				return true;
			}
			if (JsonValue->Type == EJson::String)
			{
				const FString Token = JsonValue->AsString().TrimStartAndEnd();
				if (Token.IsEmpty())
				{
					OutError = FString::Printf(TEXT("Enum token for %s must not be empty."), *Enum->GetName());
					return false;
				}
				// Match exact full name or short name first.
				const int64 ByName = Enum->GetValueByNameString(Token);
				if (ByName != INDEX_NONE)
				{
					OutValue = ByName;
					return true;
				}
				// Also match case-insensitive short name or DisplayName (e.g. "Embedded" / "Standalone").
				const int32 NumEnums = Enum->NumEnums();
				for (int32 Index = 0; Index < NumEnums; ++Index)
				{
					const FString NameOnly = Enum->GetNameStringByIndex(Index);
					if (NameOnly.Equals(Token, ESearchCase::IgnoreCase))
					{
						OutValue = Enum->GetValueByIndex(Index);
						return true;
					}
#if WITH_EDITOR
					const FString DisplayName = Enum->GetDisplayNameTextByIndex(Index).ToString();
					if (!DisplayName.IsEmpty() && DisplayName.Equals(Token, ESearchCase::IgnoreCase))
					{
						OutValue = Enum->GetValueByIndex(Index);
						return true;
					}
#endif
				}
				OutError = FString::Printf(TEXT("Unknown enum value '%s' for %s."), *Token, *Enum->GetName());
				return false;
			}
			OutError = FString::Printf(TEXT("Expected string or integer for enum %s."), *Enum->GetName());
			return false;
		}

		TSharedRef<FJsonObject> MakeEnumJson(const UEnum* Enum, const int64 RawValue)
		{
			TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
			const int32 EnumIndex = Enum != nullptr ? Enum->GetIndexByValue(RawValue) : INDEX_NONE;
			Obj->SetStringField(TEXT("name"), Enum != nullptr && EnumIndex != INDEX_NONE ? Enum->GetNameStringByIndex(EnumIndex) : FString());
#if WITH_EDITOR
			Obj->SetStringField(
				TEXT("displayName"),
				Enum != nullptr && EnumIndex != INDEX_NONE ? Enum->GetDisplayNameTextByIndex(EnumIndex).ToString() : FString());
#else
			Obj->SetStringField(TEXT("displayName"), Enum != nullptr && EnumIndex != INDEX_NONE ? Enum->GetNameStringByIndex(EnumIndex) : FString());
#endif
			Obj->SetNumberField(TEXT("value"), static_cast<double>(RawValue));
			return Obj;
		}

		bool ExtractReferenceString(const TSharedPtr<FJsonValue>& JsonValue, bool& bOutIsNull, FString& OutPath, FString& OutError)
		{
			bOutIsNull = false;
			OutPath.Reset();
			if (!JsonValue.IsValid() || JsonValue->Type == EJson::Null)
			{
				bOutIsNull = true;
				return true;
			}
			if (JsonValue->Type == EJson::String)
			{
				OutPath = JsonValue->AsString().TrimStartAndEnd();
				if (OutPath.IsEmpty() || OutPath.Equals(TEXT("None"), ESearchCase::IgnoreCase))
				{
					bOutIsNull = true;
					OutPath.Reset();
				}
				return true;
			}
			if (JsonValue->Type == EJson::Object)
			{
				const TSharedPtr<FJsonObject> Obj = JsonValue->AsObject();
				if (Obj.IsValid() && Obj->TryGetStringField(TEXT("path"), OutPath))
				{
					OutPath = OutPath.TrimStartAndEnd();
					if (OutPath.IsEmpty() || OutPath.Equals(TEXT("None"), ESearchCase::IgnoreCase))
					{
						bOutIsNull = true;
						OutPath.Reset();
					}
					return true;
				}
			}
			OutError = TEXT("Asset/class reference must be null, a path string, or an object with a 'path' string.");
			return false;
		}

		bool ResolveAssetOrClassReference(
			const FProperty* Property,
			const FString& RawPath,
			UObject*& OutLoadedObject,
			UClass*& OutLoadedClass,
			FSoftObjectPath& OutSoftPath,
			FString& OutError)
		{
			OutLoadedObject = nullptr;
			OutLoadedClass = nullptr;
			OutSoftPath.Reset();

			FString CanonicalPath = RawPath;
			if (CanonicalPath.StartsWith(TEXT("/Game/")))
			{
				FString Pkg, ObjPath, Name;
				if (NormalizeGameAssetPath(CanonicalPath, Pkg, ObjPath, Name))
				{
					CanonicalPath = ObjPath;
				}
			}
			if (!IsSafeReferencePath(CanonicalPath))
			{
				OutError = FString::Printf(TEXT("Reference path '%s' is invalid or outside allowed roots."), *RawPath);
				return false;
			}

			OutSoftPath = FSoftObjectPath(CanonicalPath);
			if (!OutSoftPath.IsValid())
			{
				OutError = FString::Printf(TEXT("Reference path '%s' is not a valid FSoftObjectPath."), *CanonicalPath);
				return false;
			}

			if (const FSoftClassProperty* SoftClassProp = CastField<FSoftClassProperty>(Property))
			{
				UClass* FoundClass = LoadObject<UClass>(nullptr, *CanonicalPath);
				if (FoundClass == nullptr || (SoftClassProp->MetaClass != nullptr && !FoundClass->IsChildOf(SoftClassProp->MetaClass)))
				{
					OutError = FString::Printf(
						TEXT("Class '%s' could not be loaded or is not a child of %s."),
						*CanonicalPath,
						SoftClassProp->MetaClass != nullptr ? *SoftClassProp->MetaClass->GetName() : TEXT("UObject"));
					return false;
				}
				OutLoadedClass = FoundClass;
				return true;
			}
			if (const FClassProperty* ClassProp = CastField<FClassProperty>(Property))
			{
				UClass* FoundClass = LoadObject<UClass>(nullptr, *CanonicalPath);
				if (FoundClass == nullptr || (ClassProp->MetaClass != nullptr && !FoundClass->IsChildOf(ClassProp->MetaClass)))
				{
					OutError = FString::Printf(
						TEXT("Class '%s' could not be loaded or is not a child of %s."),
						*CanonicalPath,
						ClassProp->MetaClass != nullptr ? *ClassProp->MetaClass->GetName() : TEXT("UObject"));
					return false;
				}
				OutLoadedClass = FoundClass;
				return true;
			}
			if (const FSoftObjectProperty* SoftObjProp = CastField<FSoftObjectProperty>(Property))
			{
				UClass* Constraint = SoftObjProp->PropertyClass != nullptr ? SoftObjProp->PropertyClass.Get() : UObject::StaticClass();
				UObject* FoundObj = StaticLoadObject(Constraint, nullptr, *CanonicalPath);
				if (FoundObj == nullptr)
				{
					OutError = FString::Printf(
						TEXT("Object '%s' could not be loaded as %s."),
						*CanonicalPath,
						*Constraint->GetName());
					return false;
				}
				OutLoadedObject = FoundObj;
				return true;
			}
			if (const FObjectPropertyBase* ObjProp = CastField<FObjectPropertyBase>(Property))
			{
				UClass* Constraint = ObjProp->PropertyClass != nullptr ? ObjProp->PropertyClass.Get() : UObject::StaticClass();
				UObject* FoundObj = StaticLoadObject(Constraint, nullptr, *CanonicalPath);
				if (FoundObj == nullptr)
				{
					OutError = FString::Printf(
						TEXT("Object '%s' could not be loaded as %s."),
						*CanonicalPath,
						*Constraint->GetName());
					return false;
				}
				OutLoadedObject = FoundObj;
				return true;
			}
			OutError = TEXT("Property is not an object or class reference.");
			return false;
		}

		TSharedRef<FJsonObject> VectorToJson(const FVector& V)
		{
			TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
			Obj->SetNumberField(TEXT("x"), V.X);
			Obj->SetNumberField(TEXT("y"), V.Y);
			Obj->SetNumberField(TEXT("z"), V.Z);
			return Obj;
		}

		TSharedRef<FJsonObject> Vector2DToJson(const FVector2D& V)
		{
			TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
			Obj->SetNumberField(TEXT("x"), V.X);
			Obj->SetNumberField(TEXT("y"), V.Y);
			return Obj;
		}

		TSharedRef<FJsonObject> DescribeRuntimePartition(const URuntimePartition* Partition)
		{
			TSharedRef<FJsonObject> Json = MakeShared<FJsonObject>();
			if (Partition == nullptr)
			{
				Json->SetBoolField(TEXT("available"), false);
				return Json;
			}
			Json->SetBoolField(TEXT("available"), true);
			Json->SetStringField(TEXT("name"), Partition->Name.ToString());
			Json->SetStringField(TEXT("classPath"), Partition->GetClass()->GetPathName());
			Json->SetNumberField(TEXT("loadingRange"), static_cast<double>(Partition->LoadingRange));
			Json->SetNumberField(TEXT("priority"), static_cast<double>(Partition->Priority));
			Json->SetBoolField(TEXT("blockOnSlowStreaming"), Partition->bBlockOnSlowStreaming);
			Json->SetBoolField(TEXT("clientOnlyVisible"), Partition->bClientOnlyVisible);
			Json->SetNumberField(TEXT("hlodIndex"), static_cast<double>(Partition->HLODIndex));
			if (const UEnum* BoundsEnum = StaticEnum<ERuntimePartitionCellBoundsMethod>())
			{
				Json->SetObjectField(TEXT("boundsMethod"), MakeEnumJson(BoundsEnum, static_cast<int64>(Partition->BoundsMethod)));
			}
			if (const URuntimePartitionLHGrid* Grid = Cast<URuntimePartitionLHGrid>(Partition))
			{
#if WITH_EDITOR
				Json->SetNumberField(TEXT("cellSize"), static_cast<double>(Grid->GetCellSize()));
#endif
				if (const FStructProperty* OriginProp = FindFProperty<FStructProperty>(URuntimePartitionLHGrid::StaticClass(), TEXT("Origin")))
				{
					const FVector* OriginPtr = OriginProp->ContainerPtrToValuePtr<FVector>(Grid);
					if (OriginPtr != nullptr)
					{
						Json->SetObjectField(TEXT("origin"), VectorToJson(*OriginPtr));
					}
				}
				if (const FBoolProperty* Is2DProp = FindFProperty<FBoolProperty>(URuntimePartitionLHGrid::StaticClass(), TEXT("bIs2D")))
				{
					Json->SetBoolField(TEXT("is2D"), Is2DProp->GetPropertyValue_InContainer(Grid));
				}
			}
			return Json;
		}
	}

	bool IsWorldEditAvailable()
	{
		if (bTestOverrideSet)
		{
			return bTestOverrideValue;
		}
		bool bEnabled = false;
		if (GConfig != nullptr)
		{
			GConfig->GetBool(TEXT("UEAgentKit"), TEXT("WorldStructuralEdit"), bEnabled, GEngineIni);
		}
		return bEnabled;
	}

	void SetWorldEditEnabledForTest(const bool bEnabled)
	{
		bTestOverrideSet = true;
		bTestOverrideValue = bEnabled;
	}

	void ClearWorldEditEnabledForTest()
	{
		bTestOverrideSet = false;
		bTestOverrideValue = false;
	}

	bool IsSafeGamePath(const FString& Path)
	{
		if (Path.IsEmpty() || Path.Len() > MaxAssetPathLength)
		{
			return false;
		}
		if (!Path.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive))
		{
			return false;
		}
		if (Path.Contains(TEXT("\\")) || Path.Contains(TEXT("..")) || Path.Contains(TEXT(":")))
		{
			return false;
		}
		for (const TCHAR Ch : Path)
		{
			if (Ch < 32 || Ch == 127)
			{
				return false;
			}
		}
		return true;
	}

	bool NormalizeGameAssetPath(
		const FString& RawPath,
		FString& OutPackageName,
		FString& OutObjectPath,
		FString& OutAssetName)
	{
		OutPackageName.Reset();
		OutObjectPath.Reset();
		OutAssetName.Reset();

		const FString Trimmed = RawPath.TrimStartAndEnd();
		if (!IsSafeGamePath(Trimmed))
		{
			return false;
		}

		int32 LastSlash = INDEX_NONE;
		if (!Trimmed.FindLastChar(TEXT('/'), LastSlash) || LastSlash >= Trimmed.Len() - 1)
		{
			return false;
		}

		int32 DotIndex = INDEX_NONE;
		if (Trimmed.FindLastChar(TEXT('.'), DotIndex) && DotIndex > LastSlash)
		{
			OutPackageName = Trimmed.Left(DotIndex);
			OutAssetName = Trimmed.Mid(DotIndex + 1);
			if (OutAssetName.IsEmpty() || OutAssetName.Contains(TEXT(".")))
			{
				return false;
			}
			OutObjectPath = OutPackageName + TEXT(".") + OutAssetName;
		}
		else
		{
			OutPackageName = Trimmed;
			OutAssetName = Trimmed.Mid(LastSlash + 1);
			if (OutAssetName.IsEmpty())
			{
				return false;
			}
			OutObjectPath = OutPackageName + TEXT(".") + OutAssetName;
		}

		return FPackageName::IsValidLongPackageName(OutPackageName);
	}

	bool ResolveTargetWorld(
		const FString& MapPath,
		UWorld*& OutWorld,
		bool& bOutIsCurrentEditorWorld,
		bool& bOutLoadedByRequest,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		OutWorld = nullptr;
		bOutIsCurrentEditorWorld = false;
		bOutLoadedByRequest = false;

		UWorld* EditorWorld = nullptr;
		if (GEditor != nullptr)
		{
			EditorWorld = GEditor->GetEditorWorldContext().World();
		}

		const FString Trimmed = MapPath.TrimStartAndEnd();
		if (Trimmed.IsEmpty())
		{
			if (EditorWorld == nullptr)
			{
				OutErrorCode = TEXT("world-unavailable");
				OutErrorMessage = TEXT("No active Editor World is available and mapPath was omitted.");
				return false;
			}
			OutWorld = EditorWorld;
			bOutIsCurrentEditorWorld = true;
			return true;
		}

		FString PackageName;
		FString ObjectPath;
		FString AssetName;
		if (!NormalizeGameAssetPath(Trimmed, PackageName, ObjectPath, AssetName))
		{
			OutErrorCode = TEXT("world-invalid-map-path");
			OutErrorMessage = FString::Printf(
				TEXT("mapPath must be an authorized /Game/ map path (got '%s')."),
				*Trimmed);
			return false;
		}

		if (EditorWorld != nullptr && EditorWorld->GetOutermost() != nullptr
			&& EditorWorld->GetOutermost()->GetName().Equals(PackageName, ESearchCase::CaseSensitive))
		{
			OutWorld = EditorWorld;
			bOutIsCurrentEditorWorld = true;
			return true;
		}

		UWorld* LoadedWorld = Cast<UWorld>(StaticFindObject(UWorld::StaticClass(), nullptr, *ObjectPath));
		if (LoadedWorld != nullptr)
		{
			OutWorld = LoadedWorld;
			bOutIsCurrentEditorWorld = (EditorWorld == LoadedWorld);
			return true;
		}

		if (!FPackageName::DoesPackageExist(PackageName))
		{
			OutErrorCode = TEXT("world-map-not-found");
			OutErrorMessage = FString::Printf(TEXT("Map package does not exist: %s"), *PackageName);
			return false;
		}

		LoadedWorld = Cast<UWorld>(StaticLoadObject(UWorld::StaticClass(), nullptr, *ObjectPath));
		if (LoadedWorld == nullptr)
		{
			OutErrorCode = TEXT("world-map-load-failed");
			OutErrorMessage = FString::Printf(TEXT("Failed to load UWorld asset: %s"), *ObjectPath);
			return false;
		}

		OutWorld = LoadedWorld;
		bOutIsCurrentEditorWorld = (EditorWorld == LoadedWorld);
		bOutLoadedByRequest = true;
		return true;
	}

	bool ResolveObjectPropertyPath(
		UObject* RootObject,
		const FString& PropertyPath,
		FResolvedPropertyTarget& OutTarget,
		FString& OutError)
	{
		OutTarget = FResolvedPropertyTarget{};
		if (RootObject == nullptr)
		{
			OutError = TEXT("Root object is null.");
			return false;
		}
		const FString Trimmed = PropertyPath.TrimStartAndEnd();
		if (Trimmed.IsEmpty() || Trimmed.Len() > 256)
		{
			OutError = TEXT("Property path must be a non-empty string of at most 256 characters.");
			return false;
		}

		TArray<FString> Segments;
		Trimmed.ParseIntoArray(Segments, TEXT("."), false);
		if (Segments.IsEmpty() || Segments.Num() > 8)
		{
			OutError = TEXT("Property path must have 1 to 8 dot-separated segments.");
			return false;
		}

		UObject* CurrentOwner = RootObject;
		const UStruct* CurrentStruct = RootObject->GetClass();
		void* CurrentContainer = RootObject;
		TArray<FString> CanonicalSegments;

		for (int32 Index = 0; Index < Segments.Num(); ++Index)
		{
			const FString& Segment = Segments[Index];
			if (Segment.IsEmpty())
			{
				OutError = FString::Printf(TEXT("Empty segment in property path '%s'."), *Trimmed);
				return false;
			}

			FProperty* Property = CurrentStruct != nullptr ? CurrentStruct->FindPropertyByName(FName(*Segment)) : nullptr;
			if (Property == nullptr && CurrentStruct != nullptr)
			{
				// Case-insensitive fallback (also matches without 'b' prefix for bools if needed).
				for (TFieldIterator<FProperty> It(CurrentStruct, EFieldIterationFlags::IncludeSuper); It; ++It)
				{
					if (It->GetName().Equals(Segment, ESearchCase::IgnoreCase))
					{
						Property = *It;
						break;
					}
				}
			}
			if (Property == nullptr)
			{
				OutError = FString::Printf(
					TEXT("Property '%s' not found on %s (full path '%s')."),
					*Segment,
					CurrentStruct != nullptr ? *CurrentStruct->GetName() : TEXT("null"),
					*Trimmed);
				return false;
			}
			if (IsSkippedProperty(Property))
			{
				OutError = FString::Printf(
					TEXT("Property '%s' is transient, deprecated, or fixed-array and cannot be accessed."),
					*Property->GetName());
				return false;
			}

			void* FieldAddr = Property->ContainerPtrToValuePtr<void>(CurrentContainer);
			CanonicalSegments.Add(Property->GetName());

			const bool bIsLast = (Index == Segments.Num() - 1);
			if (bIsLast)
			{
				OutTarget.OwnerObject = CurrentOwner;
				OutTarget.Property = Property;
				OutTarget.ValueAddress = FieldAddr;
				OutTarget.CanonicalPath = FString::Join(CanonicalSegments, TEXT("."));
				return true;
			}

			// Intermediate segment: traverse into struct or subobject pointer.
			if (const FStructProperty* StructProp = CastField<FStructProperty>(Property))
			{
				CurrentStruct = StructProp->Struct;
				CurrentContainer = FieldAddr;
				continue;
			}
			if (const FObjectPropertyBase* ObjProp = CastField<FObjectPropertyBase>(Property))
			{
				if (CastField<FClassProperty>(Property) || CastField<FSoftClassProperty>(Property)
					|| CastField<FSoftObjectProperty>(Property) || CastField<FWeakObjectProperty>(Property)
					|| CastField<FLazyObjectProperty>(Property))
				{
					OutError = FString::Printf(TEXT("Cannot traverse through non-direct object reference '%s'."), *Property->GetName());
					return false;
				}
				UObject* SubObject = ObjProp->GetObjectPropertyValue(FieldAddr);
				if (SubObject == nullptr)
				{
					OutError = FString::Printf(TEXT("Subobject '%s' is null (full path '%s')."), *Property->GetName(), *Trimmed);
					return false;
				}
				CurrentOwner = SubObject;
				CurrentStruct = SubObject->GetClass();
				CurrentContainer = SubObject;
				continue;
			}

			OutError = FString::Printf(
				TEXT("Segment '%s' is neither a struct nor an object subobject and cannot be traversed."),
				*Property->GetName());
			return false;
		}

		OutError = TEXT("Failed to resolve property path.");
		return false;
	}

	bool ExportReflectedPropertyValue(
		const FProperty* Property,
		const void* ValueAddress,
		TSharedPtr<FJsonValue>& OutValue,
		FString& OutError)
	{
		OutValue.Reset();
		if (Property == nullptr || ValueAddress == nullptr)
		{
			OutError = TEXT("Property or value address is null.");
			return false;
		}

		if (const FBoolProperty* BoolProp = CastField<FBoolProperty>(Property))
		{
			OutValue = MakeShared<FJsonValueBoolean>(BoolProp->GetPropertyValue(ValueAddress));
			return true;
		}
		if (const FEnumProperty* EnumProp = CastField<FEnumProperty>(Property))
		{
			const int64 RawVal = EnumProp->GetUnderlyingProperty()->GetSignedIntPropertyValue(ValueAddress);
			OutValue = MakeShared<FJsonValueObject>(MakeEnumJson(EnumProp->GetEnum(), RawVal));
			return true;
		}
		if (const FByteProperty* ByteProp = CastField<FByteProperty>(Property))
		{
			const uint8 RawVal = ByteProp->GetPropertyValue(ValueAddress);
			if (ByteProp->Enum != nullptr)
			{
				OutValue = MakeShared<FJsonValueObject>(MakeEnumJson(ByteProp->Enum, static_cast<int64>(RawVal)));
			}
			else
			{
				OutValue = MakeShared<FJsonValueNumber>(static_cast<double>(RawVal));
			}
			return true;
		}
		if (const FNumericProperty* NumProp = CastField<FNumericProperty>(Property))
		{
			if (NumProp->IsFloatingPoint())
			{
				OutValue = MakeShared<FJsonValueNumber>(NumProp->GetFloatingPointPropertyValue(ValueAddress));
				return true;
			}
			if (NumProp->IsInteger())
			{
				if (CastField<FUInt64Property>(Property) || CastField<FUInt32Property>(Property) || CastField<FUInt16Property>(Property))
				{
					OutValue = MakeShared<FJsonValueNumber>(static_cast<double>(NumProp->GetUnsignedIntPropertyValue(ValueAddress)));
				}
				else
				{
					OutValue = MakeShared<FJsonValueNumber>(static_cast<double>(NumProp->GetSignedIntPropertyValue(ValueAddress)));
				}
				return true;
			}
		}
		if (const FStrProperty* StrProp = CastField<FStrProperty>(Property))
		{
			OutValue = MakeShared<FJsonValueString>(StrProp->GetPropertyValue(ValueAddress));
			return true;
		}
		if (const FNameProperty* NameProp = CastField<FNameProperty>(Property))
		{
			OutValue = MakeShared<FJsonValueString>(NameProp->GetPropertyValue(ValueAddress).ToString());
			return true;
		}
		if (const FTextProperty* TextProp = CastField<FTextProperty>(Property))
		{
			OutValue = MakeShared<FJsonValueString>(TextProp->GetPropertyValue(ValueAddress).ToString());
			return true;
		}
		if (const FSoftObjectProperty* SoftObjProp = CastField<FSoftObjectProperty>(Property))
		{
			const FSoftObjectPtr SoftPtr = SoftObjProp->GetPropertyValue(ValueAddress);
			const FString PathStr = SoftPtr.ToSoftObjectPath().ToString();
			OutValue = PathStr.IsEmpty() ? MakeShared<FJsonValueNull>() : static_cast<TSharedPtr<FJsonValue>>(MakeShared<FJsonValueString>(PathStr));
			return true;
		}
		if (const FObjectPropertyBase* ObjProp = CastField<FObjectPropertyBase>(Property))
		{
			const UObject* Obj = ObjProp->GetObjectPropertyValue(ValueAddress);
			OutValue = Obj != nullptr ? static_cast<TSharedPtr<FJsonValue>>(MakeShared<FJsonValueString>(Obj->GetPathName())) : MakeShared<FJsonValueNull>();
			return true;
		}

		// Delegate structs / arrays / sets / maps to StructuredPropertyJson.
		if (UEAgentKit::StructuredPropertyJson::GetKind(Property) != UEAgentKit::StructuredPropertyJson::EKind::Invalid)
		{
			return UEAgentKit::StructuredPropertyJson::ExportValue(Property, ValueAddress, OutValue, OutError);
		}

		OutError = FString::Printf(TEXT("Unsupported property type '%s' for export."), *Property->GetClass()->GetName());
		return false;
	}

	bool ImportReflectedPropertyValue(
		FProperty* Property,
		void* ValueAddress,
		const TSharedPtr<FJsonValue>& JsonValue,
		FString& OutError)
	{
		if (Property == nullptr || ValueAddress == nullptr || !JsonValue.IsValid())
		{
			OutError = TEXT("Property, address, or JSON value is null.");
			return false;
		}

		if (FBoolProperty* BoolProp = CastField<FBoolProperty>(Property))
		{
			if (JsonValue->Type != EJson::Boolean)
			{
				OutError = FString::Printf(TEXT("Expected boolean for %s."), *Property->GetName());
				return false;
			}
			BoolProp->SetPropertyValue(ValueAddress, JsonValue->AsBool());
			return true;
		}
		if (FEnumProperty* EnumProp = CastField<FEnumProperty>(Property))
		{
			int64 RawVal = 0;
			if (!ResolveEnumValue(EnumProp->GetEnum(), JsonValue, RawVal, OutError))
			{
				return false;
			}
			EnumProp->GetUnderlyingProperty()->SetIntPropertyValue(ValueAddress, RawVal);
			return true;
		}
		if (FByteProperty* ByteProp = CastField<FByteProperty>(Property))
		{
			if (ByteProp->Enum != nullptr)
			{
				int64 RawVal = 0;
				if (!ResolveEnumValue(ByteProp->Enum, JsonValue, RawVal, OutError))
				{
					return false;
				}
				ByteProp->SetPropertyValue(ValueAddress, static_cast<uint8>(RawVal));
				return true;
			}
			if (JsonValue->Type != EJson::Number)
			{
				OutError = FString::Printf(TEXT("Expected integer for %s."), *Property->GetName());
				return false;
			}
			const double Num = JsonValue->AsNumber();
			if (Num < 0.0 || Num > 255.0 || !FMath::IsNearlyEqual(Num, FMath::RoundToDouble(Num)))
			{
				OutError = FString::Printf(TEXT("Value %.17g out of uint8 range for %s."), Num, *Property->GetName());
				return false;
			}
			ByteProp->SetPropertyValue(ValueAddress, static_cast<uint8>(Num));
			return true;
		}
		if (FNumericProperty* NumProp = CastField<FNumericProperty>(Property))
		{
			if (JsonValue->Type != EJson::Number)
			{
				OutError = FString::Printf(TEXT("Expected number for %s."), *Property->GetName());
				return false;
			}
			const double Num = JsonValue->AsNumber();
			if (!FMath::IsFinite(Num))
			{
				OutError = FString::Printf(TEXT("Non-finite number for %s."), *Property->GetName());
				return false;
			}
			if (NumProp->IsFloatingPoint())
			{
				NumProp->SetFloatingPointPropertyValue(ValueAddress, Num);
				return true;
			}
			if (FMath::Abs(Num) > MaxSafeJsonInteger || !FMath::IsNearlyEqual(Num, FMath::RoundToDouble(Num)))
			{
				OutError = FString::Printf(TEXT("Expected exact integer for %s."), *Property->GetName());
				return false;
			}
			if (CastField<FUInt64Property>(Property) || CastField<FUInt32Property>(Property) || CastField<FUInt16Property>(Property))
			{
				if (Num < 0.0)
				{
					OutError = FString::Printf(TEXT("Expected non-negative integer for unsigned property %s."), *Property->GetName());
					return false;
				}
				NumProp->SetIntPropertyValue(ValueAddress, static_cast<uint64>(Num));
			}
			else
			{
				NumProp->SetIntPropertyValue(ValueAddress, static_cast<int64>(Num));
			}
			return true;
		}
		if (FStrProperty* StrProp = CastField<FStrProperty>(Property))
		{
			if (JsonValue->Type != EJson::String)
			{
				OutError = FString::Printf(TEXT("Expected string for %s."), *Property->GetName());
				return false;
			}
			StrProp->SetPropertyValue(ValueAddress, JsonValue->AsString());
			return true;
		}
		if (FNameProperty* NameProp = CastField<FNameProperty>(Property))
		{
			if (JsonValue->Type != EJson::String)
			{
				OutError = FString::Printf(TEXT("Expected string for FName property %s."), *Property->GetName());
				return false;
			}
			NameProp->SetPropertyValue(ValueAddress, FName(*JsonValue->AsString()));
			return true;
		}
		if (FTextProperty* TextProp = CastField<FTextProperty>(Property))
		{
			if (JsonValue->Type != EJson::String)
			{
				OutError = FString::Printf(TEXT("Expected string for FText property %s."), *Property->GetName());
				return false;
			}
			TextProp->SetPropertyValue(ValueAddress, FText::FromString(JsonValue->AsString()));
			return true;
		}
		if (CastField<FSoftObjectProperty>(Property) || CastField<FObjectPropertyBase>(Property))
		{
			if (CastField<FWeakObjectProperty>(Property) || CastField<FLazyObjectProperty>(Property))
			{
				OutError = FString::Printf(TEXT("Weak/Lazy object property %s is not supported."), *Property->GetName());
				return false;
			}
			bool bIsNull = false;
			FString RefPath;
			if (!ExtractReferenceString(JsonValue, bIsNull, RefPath, OutError))
			{
				return false;
			}
			if (bIsNull)
			{
				if (FSoftObjectProperty* SoftProp = CastField<FSoftObjectProperty>(Property))
				{
					SoftProp->SetPropertyValue(ValueAddress, FSoftObjectPtr());
				}
				else if (FObjectPropertyBase* ObjProp = CastField<FObjectPropertyBase>(Property))
				{
					ObjProp->SetObjectPropertyValue(ValueAddress, nullptr);
				}
				return true;
			}
			UObject* LoadedObj = nullptr;
			UClass* LoadedClass = nullptr;
			FSoftObjectPath SoftPath;
			if (!ResolveAssetOrClassReference(Property, RefPath, LoadedObj, LoadedClass, SoftPath, OutError))
			{
				return false;
			}
			if (FSoftClassProperty* SoftClassProp = CastField<FSoftClassProperty>(Property))
			{
				SoftClassProp->SetPropertyValue(ValueAddress, FSoftObjectPtr(SoftPath));
				return true;
			}
			if (FSoftObjectProperty* SoftObjProp = CastField<FSoftObjectProperty>(Property))
			{
				SoftObjProp->SetPropertyValue(ValueAddress, FSoftObjectPtr(SoftPath));
				return true;
			}
			if (FClassProperty* ClassProp = CastField<FClassProperty>(Property))
			{
				ClassProp->SetObjectPropertyValue(ValueAddress, LoadedClass);
				return true;
			}
			if (FObjectPropertyBase* ObjProp = CastField<FObjectPropertyBase>(Property))
			{
				ObjProp->SetObjectPropertyValue(ValueAddress, LoadedObj);
				return true;
			}
		}

		if (UEAgentKit::StructuredPropertyJson::GetKind(Property) != UEAgentKit::StructuredPropertyJson::EKind::Invalid)
		{
			return UEAgentKit::StructuredPropertyJson::ImportValue(Property, ValueAddress, JsonValue, OutError);
		}

		OutError = FString::Printf(TEXT("Unsupported property type '%s' for import."), *Property->GetClass()->GetName());
		return false;
	}

	bool ValidateReflectedPropertyValue(
		FProperty* Property,
		const TSharedPtr<FJsonValue>& JsonValue,
		FString& OutError)
	{
		if (Property == nullptr || !JsonValue.IsValid())
		{
			OutError = TEXT("Property or JSON value is null.");
			return false;
		}
		TArray<uint8> TempBuffer;
		TempBuffer.SetNumZeroed(Property->GetSize());
		Property->InitializeValue(TempBuffer.GetData());
		const bool bOk = ImportReflectedPropertyValue(Property, TempBuffer.GetData(), JsonValue, OutError);
		Property->DestroyValue(TempBuffer.GetData());
		return bOk;
	}

	TSharedRef<FJsonObject> ExportObjectProperties(
		const UObject* Object,
		const TArray<FString>& RequestedPropertyNames,
		const bool bIncludeAllEditable,
		const int32 MaxProperties)
	{
		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		if (Object == nullptr)
		{
			return Result;
		}

		int32 Count = 0;
		if (!RequestedPropertyNames.IsEmpty())
		{
			for (const FString& Path : RequestedPropertyNames)
			{
				if (Count >= MaxProperties)
				{
					break;
				}
				FResolvedPropertyTarget Target;
				FString ResolveErr;
				if (!ResolveObjectPropertyPath(const_cast<UObject*>(Object), Path, Target, ResolveErr))
				{
					continue;
				}
				TSharedPtr<FJsonValue> Exported;
				FString ExportErr;
				if (ExportReflectedPropertyValue(Target.Property, Target.ValueAddress, Exported, ExportErr) && Exported.IsValid())
				{
					Result->SetField(Target.CanonicalPath, Exported);
					++Count;
				}
			}
			return Result;
		}

		for (TFieldIterator<FProperty> It(Object->GetClass(), EFieldIterationFlags::IncludeSuper); It; ++It)
		{
			if (Count >= MaxProperties)
			{
				break;
			}
			const FProperty* Prop = *It;
			if (IsSkippedProperty(Prop))
			{
				continue;
			}
			if (bIncludeAllEditable && !Prop->HasAnyPropertyFlags(CPF_Edit))
			{
				continue;
			}
			// Skip AActor boilerplate properties when dumping AWorldSettings unless explicitly asked.
			if (Object->IsA<AWorldSettings>() && Prop->GetOwnerClass() == AActor::StaticClass())
			{
				continue;
			}
			TSharedPtr<FJsonValue> Exported;
			FString ExportErr;
			const void* ValueAddr = Prop->ContainerPtrToValuePtr<void>(Object);
			if (ExportReflectedPropertyValue(Prop, ValueAddr, Exported, ExportErr) && Exported.IsValid())
			{
				Result->SetField(Prop->GetName(), Exported);
				++Count;
			}
		}
		return Result;
	}

	TSharedRef<FJsonObject> DescribeWorldPartition(UWorld* World)
	{
		TSharedRef<FJsonObject> Json = MakeShared<FJsonObject>();
		UWorldPartition* WorldPartition = World != nullptr ? World->GetWorldPartition() : nullptr;
		Json->SetBoolField(TEXT("available"), WorldPartition != nullptr);
		Json->SetBoolField(TEXT("isPartitioned"), WorldPartition != nullptr);
		if (WorldPartition == nullptr)
		{
			Json->SetStringField(TEXT("hashType"), TEXT("None"));
			return Json;
		}

		Json->SetStringField(TEXT("objectPath"), WorldPartition->GetPathName());
		Json->SetBoolField(TEXT("supportsStreaming"), WorldPartition->SupportsStreaming());
		Json->SetBoolField(TEXT("enableStreaming"), WorldPartition->IsStreamingEnabled());
		Json->SetBoolField(TEXT("canStream"), WorldPartition->CanStream());
#if WITH_EDITOR
		const UHLODLayer* DefaultHLOD = WorldPartition->GetDefaultHLODLayer();
		Json->SetStringField(TEXT("defaultHLODLayer"), DefaultHLOD != nullptr ? DefaultHLOD->GetPathName() : FString());
		Json->SetStringField(TEXT("defaultHLODLayerName"), DefaultHLOD != nullptr ? DefaultHLOD->GetName() : FString());
#endif
		if (const UEnum* ServerModeEnum = StaticEnum<EWorldPartitionServerStreamingMode>())
		{
			Json->SetObjectField(TEXT("serverStreamingMode"), MakeEnumJson(ServerModeEnum, static_cast<int64>(WorldPartition->ServerStreamingMode)));
		}
		if (const UEnum* ServerOutEnum = StaticEnum<EWorldPartitionServerStreamingOutMode>())
		{
			Json->SetObjectField(TEXT("serverStreamingOutMode"), MakeEnumJson(ServerOutEnum, static_cast<int64>(WorldPartition->ServerStreamingOutMode)));
		}
		if (const FProperty* LogicOpProp = UWorldPartition::StaticClass()->FindPropertyByName(TEXT("DataLayersLogicOperator")))
		{
			TSharedPtr<FJsonValue> Val;
			FString Err;
			if (ExportReflectedPropertyValue(LogicOpProp, LogicOpProp->ContainerPtrToValuePtr<void>(WorldPartition), Val, Err) && Val.IsValid())
			{
				Json->SetField(TEXT("dataLayersLogicOperator"), Val);
			}
		}
		if (const FBoolProperty* AllowHLODProp = FindFProperty<FBoolProperty>(UWorldPartition::StaticClass(), TEXT("bAllowShowingHLODsInEditor")))
		{
			Json->SetBoolField(TEXT("allowShowingHLODsInEditor"), AllowHLODProp->GetPropertyValue_InContainer(WorldPartition));
		}

		UWorldPartitionRuntimeHash* RuntimeHash = WorldPartition->RuntimeHash;
		Json->SetStringField(TEXT("runtimeHashClassPath"), RuntimeHash != nullptr ? RuntimeHash->GetClass()->GetPathName() : FString());
		Json->SetBoolField(TEXT("supportsHLODs"), RuntimeHash != nullptr && RuntimeHash->SupportsHLODs());

		if (UWorldPartitionRuntimeHashSet* HashSet = Cast<UWorldPartitionRuntimeHashSet>(RuntimeHash))
		{
			Json->SetStringField(TEXT("hashType"), TEXT("RuntimeHashSet"));
			TArray<TSharedPtr<FJsonValue>> PartitionValues;
			if (const FArrayProperty* PartsProp = FindFProperty<FArrayProperty>(UWorldPartitionRuntimeHashSet::StaticClass(), TEXT("RuntimePartitions")))
			{
				const TArray<FRuntimePartitionDesc>* Partitions = PartsProp->ContainerPtrToValuePtr<TArray<FRuntimePartitionDesc>>(HashSet);
				if (Partitions != nullptr)
				{
					for (const FRuntimePartitionDesc& Desc : *Partitions)
					{
						TSharedRef<FJsonObject> PartObj = MakeShared<FJsonObject>();
						PartObj->SetStringField(TEXT("name"), Desc.Name.ToString());
						PartObj->SetStringField(TEXT("classPath"), Desc.MainLayer != nullptr ? Desc.MainLayer->GetClass()->GetPathName() : FString());
						PartObj->SetObjectField(TEXT("mainLayer"), DescribeRuntimePartition(Desc.MainLayer));
						TArray<TSharedPtr<FJsonValue>> HlodSetupValues;
						for (const FRuntimePartitionHLODSetup& Setup : Desc.HLODSetups)
						{
							TSharedRef<FJsonObject> SetupObj = MakeShared<FJsonObject>();
							SetupObj->SetStringField(TEXT("name"), Setup.Name.ToString());
							SetupObj->SetBoolField(TEXT("isSpatiallyLoaded"), Setup.bIsSpatiallyLoaded);
							SetupObj->SetObjectField(TEXT("partitionLayer"), DescribeRuntimePartition(Setup.PartitionLayer));
							TArray<TSharedPtr<FJsonValue>> LayerPaths;
#if WITH_EDITORONLY_DATA
							for (const TObjectPtr<const UHLODLayer>& Layer : Setup.HLODLayers)
							{
								if (Layer != nullptr)
								{
									LayerPaths.Add(MakeShared<FJsonValueString>(Layer->GetPathName()));
								}
							}
#endif
							SetupObj->SetArrayField(TEXT("hlodLayers"), LayerPaths);
							HlodSetupValues.Add(MakeShared<FJsonValueObject>(SetupObj));
						}
						PartObj->SetArrayField(TEXT("hlodSetups"), HlodSetupValues);
						PartitionValues.Add(MakeShared<FJsonValueObject>(PartObj));
					}
				}
			}
			Json->SetNumberField(TEXT("runtimePartitionCount"), PartitionValues.Num());
			Json->SetArrayField(TEXT("runtimePartitions"), PartitionValues);
		}
		else if (UWorldPartitionRuntimeSpatialHash* SpatialHash = Cast<UWorldPartitionRuntimeSpatialHash>(RuntimeHash))
		{
			Json->SetStringField(TEXT("hashType"), TEXT("RuntimeSpatialHash"));
			TArray<TSharedPtr<FJsonValue>> GridValues;
#if WITH_EDITORONLY_DATA
			if (const FArrayProperty* GridsProp = FindFProperty<FArrayProperty>(UWorldPartitionRuntimeSpatialHash::StaticClass(), TEXT("Grids")))
			{
				const TArray<FSpatialHashRuntimeGrid>* Grids = GridsProp->ContainerPtrToValuePtr<TArray<FSpatialHashRuntimeGrid>>(SpatialHash);
				if (Grids != nullptr)
				{
					for (const FSpatialHashRuntimeGrid& Grid : *Grids)
					{
						TSharedRef<FJsonObject> GridObj = MakeShared<FJsonObject>();
						GridObj->SetStringField(TEXT("name"), Grid.GridName.ToString());
						GridObj->SetNumberField(TEXT("cellSize"), static_cast<double>(Grid.CellSize));
						GridObj->SetNumberField(TEXT("loadingRange"), static_cast<double>(Grid.LoadingRange));
						GridObj->SetNumberField(TEXT("priority"), static_cast<double>(Grid.Priority));
						GridObj->SetBoolField(TEXT("blockOnSlowStreaming"), Grid.bBlockOnSlowStreaming);
						GridObj->SetBoolField(TEXT("clientOnlyVisible"), Grid.bClientOnlyVisible);
						GridObj->SetObjectField(TEXT("origin"), Vector2DToJson(Grid.Origin));
						GridObj->SetStringField(TEXT("hlodLayer"), Grid.HLODLayer != nullptr ? Grid.HLODLayer->GetPathName() : FString());
						GridValues.Add(MakeShared<FJsonValueObject>(GridObj));
					}
				}
			}
#endif
			Json->SetNumberField(TEXT("gridCount"), GridValues.Num());
			Json->SetArrayField(TEXT("grids"), GridValues);
		}
		else
		{
			Json->SetStringField(TEXT("hashType"), RuntimeHash != nullptr ? TEXT("Other") : TEXT("None"));
		}

		return Json;
	}

	void CollectTargetWorldDirtyPackages(
		UWorld* World,
		const bool bIncludeWorldPackage,
		const bool bIncludeExternalActors,
		const TSet<FGuid>& FilterActorGuids,
		TArray<UPackage*>& OutPackages)
	{
		OutPackages.Reset();
		if (World == nullptr)
		{
			return;
		}
		TSet<UPackage*> Seen;

		UPackage* WorldPackage = World->GetOutermost();
		if (bIncludeWorldPackage && WorldPackage != nullptr && WorldPackage->IsDirty()
			&& WorldPackage->GetName().StartsWith(TEXT("/Game/")))
		{
			Seen.Add(WorldPackage);
			OutPackages.Add(WorldPackage);
		}

		if (!bIncludeExternalActors || World->PersistentLevel == nullptr)
		{
			return;
		}

		// Collect dirty external packages for loaded actors in PersistentLevel.
		for (const TObjectPtr<AActor>& Actor : World->PersistentLevel->Actors)
		{
			if (Actor == nullptr)
			{
				continue;
			}
#if WITH_EDITOR
			if (!FilterActorGuids.IsEmpty() && !FilterActorGuids.Contains(Actor->GetActorGuid()))
			{
				continue;
			}
#endif
			UPackage* ActorPkg = Actor->GetExternalPackage();
			if (ActorPkg != nullptr && ActorPkg->IsDirty()
				&& ActorPkg->GetName().StartsWith(TEXT("/Game/"))
				&& !Seen.Contains(ActorPkg))
			{
				Seen.Add(ActorPkg);
				OutPackages.Add(ActorPkg);
			}
		}

		// Also scan dirty packages under this level's ExternalActors / ExternalObjects folders
		// when no specific ActorGuid filter was given.
		if (FilterActorGuids.IsEmpty() && WorldPackage != nullptr)
		{
			TArray<FString> ExternalPrefixes;
			ExternalPrefixes.Add(ULevel::GetExternalActorsPath(WorldPackage->GetName()) + TEXT("/"));
			for (const FString& ExtObjPath : ULevel::GetExternalObjectsPaths(WorldPackage->GetName()))
			{
				if (!ExtObjPath.IsEmpty())
				{
					ExternalPrefixes.Add(ExtObjPath + TEXT("/"));
				}
			}
			for (TObjectIterator<UPackage> It; It; ++It)
			{
				UPackage* Pkg = *It;
				if (Pkg == nullptr || !Pkg->IsDirty() || Seen.Contains(Pkg))
				{
					continue;
				}
				const FString PkgName = Pkg->GetName();
				bool bMatchedExternal = false;
				for (const FString& Prefix : ExternalPrefixes)
				{
					if (PkgName.StartsWith(Prefix, ESearchCase::CaseSensitive))
					{
						bMatchedExternal = true;
						break;
					}
				}
				if (bMatchedExternal)
				{
					Seen.Add(Pkg);
					OutPackages.Add(Pkg);
				}
			}
		}

		OutPackages.Sort([](const UPackage& A, const UPackage& B)
		{
			return A.GetName() < B.GetName();
		});
	}

	bool TrySaveWorldPackages(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		if (!IsWorldEditAvailable())
		{
			OutErrorCode = TEXT("world-edit-disabled");
			OutErrorMessage = TEXT("World structural editing is not opted in ([UEAgentKit] WorldStructuralEdit=True).");
			return false;
		}
		if (GEditor == nullptr)
		{
			OutErrorCode = TEXT("live-editor-unavailable");
			OutErrorMessage = TEXT("Unreal Editor is unavailable.");
			return false;
		}
		if (GEditor->PlayWorld != nullptr)
		{
			OutErrorCode = TEXT("live-editor-pie-active");
			OutErrorMessage = TEXT("World save is unavailable while PIE or SIE is active.");
			return false;
		}

		FString MapPath;
		bool bDryRun = false;
		bool bIncludeWorldPackage = true;
		bool bIncludeExternalActors = true;
		TSet<FGuid> FilterActorGuids;
		TArray<FString> ExtraAssetPaths;
		TArray<FString> ExplicitMapPaths;

		if (Params.IsValid())
		{
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			Params->TryGetBoolField(TEXT("dryRun"), bDryRun);
			Params->TryGetBoolField(TEXT("includeWorldPackage"), bIncludeWorldPackage);
			Params->TryGetBoolField(TEXT("includeExternalActors"), bIncludeExternalActors);

			const TArray<TSharedPtr<FJsonValue>>* GuidArray = nullptr;
			if (Params->TryGetArrayField(TEXT("actorGuids"), GuidArray) && GuidArray != nullptr)
			{
				for (const TSharedPtr<FJsonValue>& Val : *GuidArray)
				{
					FGuid Parsed;
					if (!Val.IsValid() || Val->Type != EJson::String || !FGuid::Parse(Val->AsString(), Parsed))
					{
						OutErrorCode = TEXT("world-invalid-parameters");
						OutErrorMessage = TEXT("actorGuids entries must be valid GUID strings.");
						return false;
					}
					FilterActorGuids.Add(Parsed);
				}
			}

			const TArray<TSharedPtr<FJsonValue>>* AssetArray = nullptr;
			if (Params->TryGetArrayField(TEXT("assetPaths"), AssetArray) && AssetArray != nullptr)
			{
				if (AssetArray->Num() > MaxBatchMaps)
				{
					OutErrorCode = TEXT("world-limit-exceeded");
					OutErrorMessage = FString::Printf(TEXT("assetPaths supports at most %d entries."), MaxBatchMaps);
					return false;
				}
				for (const TSharedPtr<FJsonValue>& Val : *AssetArray)
				{
					if (!Val.IsValid() || Val->Type != EJson::String)
					{
						OutErrorCode = TEXT("world-invalid-parameters");
						OutErrorMessage = TEXT("assetPaths entries must be /Game/ path strings.");
						return false;
					}
					ExtraAssetPaths.Add(Val->AsString());
				}
			}

			const TArray<TSharedPtr<FJsonValue>>* MapArray = nullptr;
			if (Params->TryGetArrayField(TEXT("mapPaths"), MapArray) && MapArray != nullptr)
			{
				if (MapArray->Num() > MaxBatchMaps)
				{
					OutErrorCode = TEXT("world-limit-exceeded");
					OutErrorMessage = FString::Printf(TEXT("mapPaths supports at most %d entries."), MaxBatchMaps);
					return false;
				}
				for (const TSharedPtr<FJsonValue>& Val : *MapArray)
				{
					if (!Val.IsValid() || Val->Type != EJson::String)
					{
						OutErrorCode = TEXT("world-invalid-parameters");
						OutErrorMessage = TEXT("mapPaths entries must be /Game/ path strings.");
						return false;
					}
					ExplicitMapPaths.Add(Val->AsString());
				}
			}
		}

		TArray<UPackage*> PackagesToSave;
		TSet<UPackage*> SeenPackages;

		auto AddWorldPackages = [&](const FString& InMapPath) -> bool
		{
			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoaded = false;
			if (!ResolveTargetWorld(InMapPath, World, bIsCurrent, bLoaded, OutErrorCode, OutErrorMessage))
			{
				return false;
			}
			TArray<UPackage*> WorldPkgs;
			CollectTargetWorldDirtyPackages(World, bIncludeWorldPackage, bIncludeExternalActors, FilterActorGuids, WorldPkgs);
			for (UPackage* Pkg : WorldPkgs)
			{
				if (Pkg != nullptr && !SeenPackages.Contains(Pkg))
				{
					SeenPackages.Add(Pkg);
					PackagesToSave.Add(Pkg);
				}
			}
			return true;
		};

		if (!ExplicitMapPaths.IsEmpty())
		{
			for (const FString& Path : ExplicitMapPaths)
			{
				if (!AddWorldPackages(Path))
				{
					return false;
				}
			}
		}
		else if (!MapPath.IsEmpty() || ExtraAssetPaths.IsEmpty())
		{
			if (!AddWorldPackages(MapPath))
			{
				return false;
			}
		}

		for (const FString& ExtraPath : ExtraAssetPaths)
		{
			FString PkgName, ObjPath, AssetName;
			if (!NormalizeGameAssetPath(ExtraPath, PkgName, ObjPath, AssetName))
			{
				OutErrorCode = TEXT("world-invalid-parameters");
				OutErrorMessage = FString::Printf(TEXT("Extra assetPath is invalid or outside /Game/: %s"), *ExtraPath);
				return false;
			}
			UPackage* Pkg = FindPackage(nullptr, *PkgName);
			if (Pkg != nullptr && Pkg->IsDirty() && !SeenPackages.Contains(Pkg))
			{
				SeenPackages.Add(Pkg);
				PackagesToSave.Add(Pkg);
			}
		}

		PackagesToSave.Sort([](const UPackage& A, const UPackage& B)
		{
			return A.GetName() < B.GetName();
		});

		TArray<TSharedPtr<FJsonValue>> PackageReports;
		if (bDryRun)
		{
			for (UPackage* Pkg : PackagesToSave)
			{
				TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
				Entry->SetStringField(TEXT("packageName"), Pkg->GetName());
				Entry->SetBoolField(TEXT("containsMap"), Pkg->ContainsMap());
				Entry->SetBoolField(TEXT("isExternalPackage"), Pkg->GetName().Contains(TEXT("__ExternalActors__")) || Pkg->GetName().Contains(TEXT("__ExternalObjects__")));
				Entry->SetBoolField(TEXT("dirtyBefore"), Pkg->IsDirty());
				const FString Ext = Pkg->ContainsMap() ? FPackageName::GetMapPackageExtension() : FPackageName::GetAssetPackageExtension();
				const FString Filename = FPackageName::LongPackageNameToFilename(Pkg->GetName(), Ext);
				Entry->SetStringField(TEXT("filename"), Filename);
				Entry->SetBoolField(TEXT("fileExists"), IFileManager::Get().FileExists(*Filename));
				PackageReports.Add(MakeShared<FJsonValueObject>(Entry));
			}
			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("save-world-packages"));
			Result->SetBoolField(TEXT("dryRun"), true);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetNumberField(TEXT("dirtyPackageCount"), PackagesToSave.Num());
			Result->SetArrayField(TEXT("packages"), PackageReports);
			OutResult = Result;
			return true;
		}

		bool bSaveOk = true;
		if (!PackagesToSave.IsEmpty())
		{
			bSaveOk = UEditorLoadingAndSavingUtils::SavePackages(PackagesToSave, /*bOnlyDirty=*/ true);
		}

		int32 SavedCount = 0;
		int32 StillDirtyCount = 0;
		for (UPackage* Pkg : PackagesToSave)
		{
			const bool bDirtyAfter = Pkg->IsDirty();
			if (bDirtyAfter)
			{
				++StillDirtyCount;
			}
			else
			{
				++SavedCount;
			}
			const FString Ext = Pkg->ContainsMap() ? FPackageName::GetMapPackageExtension() : FPackageName::GetAssetPackageExtension();
			const FString Filename = FPackageName::LongPackageNameToFilename(Pkg->GetName(), Ext);
			const int64 SizeAfter = IFileManager::Get().FileSize(*Filename);

			TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
			Entry->SetStringField(TEXT("packageName"), Pkg->GetName());
			Entry->SetBoolField(TEXT("containsMap"), Pkg->ContainsMap());
			Entry->SetBoolField(TEXT("dirtyAfter"), bDirtyAfter);
			Entry->SetBoolField(TEXT("saved"), !bDirtyAfter);
			Entry->SetNumberField(TEXT("fileSizeAfter"), static_cast<double>(SizeAfter));
			PackageReports.Add(MakeShared<FJsonValueObject>(Entry));
		}

		if (!bSaveOk || StillDirtyCount > 0)
		{
			OutErrorCode = TEXT("world-save-failed");
			OutErrorMessage = FString::Printf(
				TEXT("Failed to save %d of %d dirty package(s)."),
				StillDirtyCount,
				PackagesToSave.Num());
			return false;
		}

		TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
		Result->SetStringField(TEXT("action"), TEXT("save-world-packages"));
		Result->SetBoolField(TEXT("dryRun"), false);
		Result->SetBoolField(TEXT("saved"), true);
		Result->SetNumberField(TEXT("savedPackageCount"), SavedCount);
		Result->SetArrayField(TEXT("packages"), PackageReports);
		OutResult = Result;
		return true;
	}
}
