#include "CoreMinimal.h"

#if WITH_DEV_AUTOMATION_TESTS

#include "Dom/JsonObject.h"
#include "Misc/AutomationTest.h"
#include "Misc/ScopeExit.h"

#include "StructuredPropertyJson.h"
#include "StructuredWriteFixtureAsset.h"

/**
 * Structured values may carry a reference to an object that already exists, but
 * they never create an object and never build an Instanced sub-object. This
 * covers the four kinds (Object / Class / SoftObject / SoftClass) that mirror
 * the live-write reference contract.
 */
namespace UEAgentKitStructuredReferenceTest
{
	TSharedPtr<FJsonValue> MakeReference(const TCHAR* ReferenceType, const TCHAR* Path)
	{
		TSharedRef<FJsonObject> Reference = MakeShared<FJsonObject>();
		Reference->SetStringField(TEXT("referenceType"), ReferenceType);
		Reference->SetStringField(TEXT("path"), Path);
		return MakeShared<FJsonValueObject>(Reference);
	}

	TSharedPtr<FJsonValue> MakeReferenceValue(
		const TSharedPtr<FJsonValue>& ObjectValue,
		const TSharedPtr<FJsonValue>& ClassValue,
		const TSharedPtr<FJsonValue>& SoftObjectValue,
		const TSharedPtr<FJsonValue>& SoftClassValue)
	{
		TSharedRef<FJsonObject> Fields = MakeShared<FJsonObject>();
		Fields->SetField(TEXT("ObjectValue"), ObjectValue);
		Fields->SetField(TEXT("ClassValue"), ClassValue);
		Fields->SetField(TEXT("SoftObjectValue"), SoftObjectValue);
		Fields->SetField(TEXT("SoftClassValue"), SoftClassValue);
		TSharedRef<FJsonObject> Envelope = MakeShared<FJsonObject>();
		Envelope->SetStringField(TEXT("valueType"), TEXT("Struct"));
		Envelope->SetObjectField(TEXT("fields"), Fields);
		return MakeShared<FJsonValueObject>(Envelope);
	}

	TSharedPtr<FJsonValue> MakeNullReferenceValue()
	{
		const TSharedPtr<FJsonValue> Null = MakeShared<FJsonValueNull>();
		return MakeReferenceValue(Null, Null, Null, Null);
	}

	TSharedPtr<FJsonObject> ExportedFields(const TSharedPtr<FJsonValue>& Value)
	{
		if (!Value.IsValid() || Value->Type != EJson::Object)
		{
			return nullptr;
		}
		const TSharedPtr<FJsonObject> Envelope = Value->AsObject();
		const TSharedPtr<FJsonObject>* Fields = nullptr;
		if (!Envelope.IsValid()
			|| !Envelope->TryGetObjectField(TEXT("fields"), Fields)
			|| Fields == nullptr
			|| !Fields->IsValid())
		{
			return nullptr;
		}
		return *Fields;
	}
}

using namespace UEAgentKitStructuredReferenceTest;

IMPLEMENT_SIMPLE_AUTOMATION_TEST(
	FUEAgentKitStructuredObjectReferenceTest,
	"UEAgentKit.Structured.ObjectReference",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter)

bool FUEAgentKitStructuredObjectReferenceTest::RunTest(const FString& Parameters)
{
	using namespace UEAgentKit::StructuredPropertyJson;

	FProperty* FoundProperty = UUEAgentKitStructuredWriteFixtureAsset::StaticClass()->FindPropertyByName(TEXT("ReferenceValue"));
	FStructProperty* StructProperty = CastField<FStructProperty>(FoundProperty);
	if (!TestNotNull(TEXT("ReferenceValue struct property exists"), StructProperty))
	{
		return false;
	}

	// 1. The schema states the reference kind and the class constraint, and the
	//    struct is now a supported structured value at all.
	TSharedPtr<FJsonValue> Schema;
	FString Error;
	if (!TestTrue(TEXT("reference struct schema builds"), BuildSchema(StructProperty, Schema, Error)))
	{
		AddError(Error);
		return false;
	}
	TArray<FString> ScalarTypes;
	TSet<FString> ConstraintPaths;
	{
		const TSharedPtr<FJsonObject> SchemaObject = Schema.IsValid() ? Schema->AsObject() : nullptr;
		const TArray<TSharedPtr<FJsonValue>>* Fields = nullptr;
		if (!TestTrue(TEXT("schema has fields"), SchemaObject.IsValid()
			&& SchemaObject->TryGetArrayField(TEXT("fields"), Fields)
			&& Fields != nullptr
			&& Fields->Num() == 4))
		{
			return false;
		}
		for (const TSharedPtr<FJsonValue>& Field : *Fields)
		{
			const TSharedPtr<FJsonObject> FieldObject = Field.IsValid() ? Field->AsObject() : nullptr;
			const TSharedPtr<FJsonObject>* FieldSchema = nullptr;
			if (!TestTrue(TEXT("field schema is an object"), FieldObject.IsValid()
				&& FieldObject->TryGetObjectField(TEXT("schema"), FieldSchema)
				&& FieldSchema != nullptr
				&& FieldSchema->IsValid()))
			{
				return false;
			}
			FString ScalarType;
			FString ClassPath;
			FString Kind;
			TestTrue(TEXT("field schema has kind Scalar"), (*FieldSchema)->TryGetStringField(TEXT("kind"), Kind) && Kind == TEXT("Scalar"));
			TestTrue(TEXT("field schema has scalarType"), (*FieldSchema)->TryGetStringField(TEXT("scalarType"), ScalarType));
			TestTrue(TEXT("field schema has classPath"), (*FieldSchema)->TryGetStringField(TEXT("classPath"), ClassPath) && !ClassPath.IsEmpty());
			ScalarTypes.Add(ScalarType);
			ConstraintPaths.Add(ClassPath);
		}
	}
	ScalarTypes.Sort();
	TestEqual(TEXT("reference scalar types"), FString::Join(ScalarTypes, TEXT(",")), FString(TEXT("Class,Object,SoftClass,SoftObject")));
	TestEqual(TEXT("one class constraint"), ConstraintPaths.Num(), 1);

	// A reusable value buffer for one struct instance.
	TArray<uint8> Storage;
	Storage.SetNumZeroed(StructProperty->GetSize());
	StructProperty->InitializeValue(Storage.GetData());
	ON_SCOPE_EXIT
	{
		StructProperty->DestroyValue(Storage.GetData());
	};

	auto Import = [&](const TSharedPtr<FJsonValue>& Value, FString& OutError) -> bool
	{
		return ImportValue(StructProperty, Storage.GetData(), Value, OutError);
	};
	auto Export = [&](TSharedPtr<FJsonValue>& OutValue, FString& OutError) -> bool
	{
		return ExportValue(StructProperty, Storage.GetData(), OutValue, OutError);
	};

	// 2. A class reference to an existing script class round-trips.
	{
		Error.Reset();
		const TSharedPtr<FJsonValue> Value = MakeReferenceValue(
			MakeShared<FJsonValueNull>(),
			MakeReference(TEXT("Class"), TEXT("/Script/Engine.Actor")),
			MakeShared<FJsonValueNull>(),
			MakeShared<FJsonValueNull>());
		TestTrue(TEXT("existing class reference imports"), Import(Value, Error));
		if (!Error.IsEmpty())
		{
			AddError(Error);
		}
		TSharedPtr<FJsonValue> Exported;
		TestTrue(TEXT("reference struct exports"), Export(Exported, Error));
		const TSharedPtr<FJsonObject> Fields = ExportedFields(Exported);
		if (!TestNotNull(TEXT("exported fields"), Fields.Get()))
		{
			return false;
		}
		const TSharedPtr<FJsonObject>* ClassField = nullptr;
		TestTrue(TEXT("class field exported as an object"), Fields->TryGetObjectField(TEXT("ClassValue"), ClassField)
			&& ClassField != nullptr
			&& ClassField->IsValid());
		FString ExportedType;
		FString ExportedPath;
		TestTrue(TEXT("class field keeps referenceType"), (*ClassField)->TryGetStringField(TEXT("referenceType"), ExportedType) && ExportedType == TEXT("Class"));
		TestTrue(TEXT("class field keeps path"), (*ClassField)->TryGetStringField(TEXT("path"), ExportedPath) && ExportedPath == TEXT("/Script/Engine.Actor"));
		const TSharedPtr<FJsonValue>* ObjectField = Fields->Values.Find(TEXT("ObjectValue"));
		TestTrue(TEXT("unset object field exports as null"), ObjectField != nullptr && (*ObjectField).IsValid() && (*ObjectField)->Type == EJson::Null);
	}

	// 3. A soft reference to a script class is accepted even though /Script has no
	//    package on disk.
	{
		Error.Reset();
		const TSharedPtr<FJsonValue> Value = MakeReferenceValue(
			MakeShared<FJsonValueNull>(),
			MakeShared<FJsonValueNull>(),
			MakeShared<FJsonValueNull>(),
			MakeReference(TEXT("SoftClass"), TEXT("/Script/Engine.Pawn")));
		TestTrue(TEXT("soft class reference imports"), Import(Value, Error));
		if (!Error.IsEmpty())
		{
			AddError(Error);
		}
	}

	// 4. Null clears a previously written reference.
	{
		Error.Reset();
		TestTrue(TEXT("null struct value imports"), Import(MakeNullReferenceValue(), Error));
		TSharedPtr<FJsonValue> Exported;
		TestTrue(TEXT("cleared struct exports"), Export(Exported, Error));
		const TSharedPtr<FJsonObject> Fields = ExportedFields(Exported);
		if (!TestNotNull(TEXT("cleared fields"), Fields.Get()))
		{
			return false;
		}
		const TSharedPtr<FJsonValue>* ClassField = Fields->Values.Find(TEXT("ClassValue"));
		TestTrue(TEXT("cleared class field is null"), ClassField != nullptr && (*ClassField).IsValid() && (*ClassField)->Type == EJson::Null);
	}

	// 5. Fail-closed cases: wrong kind, missing field, subobject path, unknown
	//    target, and a soft reference to a package that does not exist.
	{
		const TSharedPtr<FJsonValue> Null = MakeShared<FJsonValueNull>();
		struct FCase
		{
			const TCHAR* Label;
			TSharedPtr<FJsonValue> Value;
		};
		const TArray<FCase> Cases = {
			{TEXT("referenceType must match the field type"),
				MakeReferenceValue(MakeReference(TEXT("Class"), TEXT("/Script/Engine.Actor")), Null, Null, Null)},
			{TEXT("reference value needs both fields"),
				MakeReferenceValue(MakeShared<FJsonValueObject>([]()
					{
						TSharedRef<FJsonObject> Partial = MakeShared<FJsonObject>();
						Partial->SetStringField(TEXT("path"), TEXT("/Script/Engine.Actor"));
						return Partial;
					}()),
					Null, Null, Null)},
			{TEXT("subobject path is rejected"),
				MakeReferenceValue(MakeReference(TEXT("Object"), TEXT("/Script/Engine.Actor:Actor")), Null, Null, Null)},
			{TEXT("unknown class target is rejected"),
				MakeReferenceValue(Null, MakeReference(TEXT("Class"), TEXT("/Script/Engine.NotAThing")), Null, Null)},
			{TEXT("soft reference to a missing package is rejected"),
				MakeReferenceValue(Null, Null, MakeReference(TEXT("SoftObject"), TEXT("/Game/NoSuchPackage.NoSuchPackage")), Null)},
		};
		for (const FCase& Case : Cases)
		{
			Error.Reset();
			TestFalse(Case.Label, Import(Case.Value, Error));
			TestFalse(FString::Printf(TEXT("%s reports a reason"), Case.Label), Error.IsEmpty());
		}
	}

	return true;
}

#endif // WITH_DEV_AUTOMATION_TESTS
