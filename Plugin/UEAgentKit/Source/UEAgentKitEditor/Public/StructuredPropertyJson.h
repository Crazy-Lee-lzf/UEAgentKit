#pragma once

#include "CoreMinimal.h"
#include "Dom/JsonValue.h"
#include "UObject/UnrealType.h"

namespace UEAgentKit::StructuredPropertyJson
{
	constexpr int32 MaxDepth = 8;
	constexpr int32 MaxContainerEntries = 4096;
	constexpr int32 MaxDiffEntries = 1024;

	enum class EKind : uint8
	{
		Invalid,
		Struct,
		Array,
		Set,
		Map
	};

	UEAGENTKITEDITOR_API EKind GetKind(const FProperty* Property);
	UEAGENTKITEDITOR_API FString KindName(EKind Kind);

	UEAGENTKITEDITOR_API bool BuildSchema(
		const FProperty* Property,
		TSharedPtr<FJsonValue>& OutSchema,
		FString& OutError);

	UEAGENTKITEDITOR_API bool ExportValue(
		const FProperty* Property,
		const void* ValueAddress,
		TSharedPtr<FJsonValue>& OutValue,
		FString& OutError);

	UEAGENTKITEDITOR_API bool ImportValue(
		const FProperty* Property,
		void* ValueAddress,
		const TSharedPtr<FJsonValue>& JsonValue,
		FString& OutError);

	UEAGENTKITEDITOR_API FString CanonicalJson(const TSharedPtr<FJsonValue>& Value);
	UEAGENTKITEDITOR_API bool JsonEqual(const TSharedPtr<FJsonValue>& Left, const TSharedPtr<FJsonValue>& Right);

	UEAGENTKITEDITOR_API void BuildDiff(
		const TSharedPtr<FJsonValue>& Before,
		const TSharedPtr<FJsonValue>& After,
		TArray<TSharedPtr<FJsonValue>>& OutDiff,
		bool& bOutTruncated);
}
