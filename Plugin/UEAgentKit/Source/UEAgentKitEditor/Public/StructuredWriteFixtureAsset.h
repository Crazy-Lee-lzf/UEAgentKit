#pragma once

#include "Engine/DataAsset.h"
#include "UObject/SoftObjectPtr.h"
#include "StructuredWriteFixtureAsset.generated.h"

USTRUCT(BlueprintType)
struct UEAGENTKITEDITOR_API FUEAgentKitStructuredFixtureRecord
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, Category = "Structured")
	int32 Count = 0;

	UPROPERTY(EditAnywhere, Category = "Structured")
	FString Label;

	UPROPERTY(EditAnywhere, Category = "Structured")
	bool bEnabled = false;
};

/**
 * Structured-value fixture for object references: a struct may carry a reference
 * to an object that already exists, but it never carries an Instanced sub-object.
 * Kept separate from FUEAgentKitStructuredFixtureRecord so adding reference
 * coverage does not invalidate every existing structured-value fixture plan.
 */
USTRUCT(BlueprintType)
struct UEAGENTKITEDITOR_API FUEAgentKitStructuredReferenceRecord
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, Category = "Structured")
	TObjectPtr<UObject> ObjectValue = nullptr;

	UPROPERTY(EditAnywhere, Category = "Structured")
	TSubclassOf<UObject> ClassValue;

	UPROPERTY(EditAnywhere, Category = "Structured")
	TSoftObjectPtr<UObject> SoftObjectValue;

	UPROPERTY(EditAnywhere, Category = "Structured")
	TSoftClassPtr<UObject> SoftClassValue;
};

UCLASS(BlueprintType)
class UEAGENTKITEDITOR_API UUEAgentKitStructuredWriteFixtureAsset : public UDataAsset
{
	GENERATED_BODY()

public:
	UUEAgentKitStructuredWriteFixtureAsset();

	UPROPERTY(EditAnywhere, Category = "Structured")
	FUEAgentKitStructuredFixtureRecord StructValue;

	UPROPERTY(EditAnywhere, Category = "Structured")
	TArray<int32> ArrayValue;

	UPROPERTY(EditAnywhere, Category = "Structured")
	TSet<FName> SetValue;

	UPROPERTY(EditAnywhere, Category = "Structured")
	TMap<FName, FUEAgentKitStructuredFixtureRecord> MapValue;

	UPROPERTY(EditAnywhere, Category = "Structured")
	int32 FixedArrayValue[3] = {0, 0, 0};

	UPROPERTY(EditAnywhere, Category = "Structured")
	FUEAgentKitStructuredReferenceRecord ReferenceValue;
};
