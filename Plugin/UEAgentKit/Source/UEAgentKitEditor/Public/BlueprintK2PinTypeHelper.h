#pragma once

#include "CoreMinimal.h"
#include "EdGraph/EdGraphPin.h"

/**
 * Shared K2 FEdGraphPinType parser, formatter, matcher, and default-value
 * validator used across Phase B2/B3 Blueprint structural editing (variables,
 * custom event parameters, variable accessors, function signatures, and local
 * variables).
 *
 * Canonical token syntax:
 *   Primitives: bool, byte, int, int64, float, double, string, name, text
 *   Struct:     struct:/Script/CoreUObject.Vector  (shorthands: vector, vector2d, rotator, transform, linearcolor, color)
 *   Enum:       enum:/Script/... or enum:/Game/...
 *   Object:     object:/Script/Engine.Actor (or Blueprint path)
 *   Class:      class:/Script/Engine.Actor
 *   SoftObject: softobject:/Script/Engine.Actor
 *   SoftClass:  softclass:/Script/Engine.Actor
 *   Interface:  interface:/Script/...
 *   Containers: array<T>, set<T>, map<K,V> (no nested containers)
 */
namespace UEAgentKitK2PinType
{
	/** Compose an optional containerType ("None"/"Array"/"Set"/"Map") + valueType onto a base token. */
	UEAGENTKITEDITOR_API bool ComposeContainerToken(
		const FString& BaseTypeToken,
		const FString& ContainerType,
		const FString& ValueTypeToken,
		FString& OutComposedToken,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/**
	 * Parse a canonical or shorthand K2 type token into FEdGraphPinType and its
	 * normalized canonical token.  Read-only; may resolve loaded or safe
	 * /Script/ or /Game/ UStruct/UClass/UEnum assets.
	 */
	UEAGENTKITEDITOR_API bool ParsePinTypeToken(
		const FString& TypeToken,
		FEdGraphPinType& OutPinType,
		FString& OutCanonicalToken,
		FString& OutErrorCode,
		FString& OutErrorMessage);

	/** Format an existing FEdGraphPinType into its canonical token. */
	UEAGENTKITEDITOR_API bool FormatPinTypeToken(
		const FEdGraphPinType& PinType,
		FString& OutToken);

	/** True when PinType formats to the exact CanonicalToken (or equivalent real precision). */
	UEAGENTKITEDITOR_API bool PinTypeMatchesToken(
		const FEdGraphPinType& PinType,
		const FString& CanonicalToken);

	/** Validate a default value string against a canonical K2 type token. */
	UEAGENTKITEDITOR_API bool ValidateDefaultValueForToken(
		const FString& CanonicalToken,
		const FString& Value,
		FString& OutErrorCode,
		FString& OutErrorMessage);
}
