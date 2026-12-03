#include "WorldEdit.h"
#include "WorldEditActorsAndMaps.h"
#include "WorldEditCore.h"

#include "StructuredPropertyJson.h"

#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetRegistry/IAssetRegistry.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Editor.h"
#include "Engine/Level.h"
#include "Engine/LevelStreaming.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"
#include "GameFramework/WorldSettings.h"
#include "LevelInstance/LevelInstanceActor.h"
#include "LevelInstance/LevelInstanceSubsystem.h"
#include "LevelInstance/LevelInstanceTypes.h"
#include "Misc/PackageName.h"
#include "Modules/ModuleManager.h"
#include "ObjectTools.h"
#include "Runtime/Launch/Resources/Version.h"
#include "ScopedTransaction.h"
#include "UObject/Package.h"
#include "UObject/SoftObjectPath.h"
#include "UObject/UObjectGlobals.h"
#include "UObject/UnrealType.h"
#include "WorldPartition/HLOD/HLODLayer.h"
#include "WorldPartition/LevelInstance/LevelInstanceActorDesc.h"
#include "WorldPartition/RuntimeHashSet/RuntimePartition.h"
#include "WorldPartition/RuntimeHashSet/RuntimePartitionLHGrid.h"
#include "WorldPartition/RuntimeHashSet/RuntimePartitionPersistent.h"
#include "WorldPartition/RuntimeHashSet/WorldPartitionRuntimeHashSet.h"
#include "WorldPartition/WorldPartition.h"
#include "WorldPartition/WorldPartitionActorDesc.h"
#include "WorldPartition/WorldPartitionActorDescInstance.h"
#include "WorldPartition/WorldPartitionHandle.h"
#include "WorldPartition/WorldPartitionHelpers.h"
#include "WorldPartition/WorldPartitionRuntimeHash.h"
#include "WorldPartition/WorldPartitionRuntimeSpatialHash.h"

DEFINE_LOG_CATEGORY_STATIC(LogUEAgentKitWorldEdit, Log, All);

namespace UEAgentKitWorldEdit
{
	namespace
	{
		bool Fail(FString& OutCode, FString& OutMessage, const TCHAR* Code, const FString& Message)
		{
			OutCode = Code;
			OutMessage = Message;
			return false;
		}

		bool CheckEditPreconditions(FString& OutErrorCode, FString& OutErrorMessage)
		{
			if (!IsWorldEditAvailable())
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("world-edit-disabled"),
					TEXT("World structural editing is not opted in for this project ([UEAgentKit] WorldStructuralEdit=True)."));
			}
			if (GEditor == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("live-editor-unavailable"), TEXT("Unreal Editor is unavailable."));
			}
			if (GEditor->PlayWorld != nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("live-editor-pie-active"), TEXT("World edits are unavailable while PIE or SIE is active."));
			}
			return true;
		}

		bool ParseRuntimeBehavior(const FString& Token, ELevelInstanceRuntimeBehavior& OutBehavior)
		{
			const FString Trimmed = Token.TrimStartAndEnd();
			if (Trimmed.Equals(TEXT("Embedded"), ESearchCase::IgnoreCase)
				|| Trimmed.Equals(TEXT("Partitioned"), ESearchCase::IgnoreCase))
			{
				OutBehavior = ELevelInstanceRuntimeBehavior::Partitioned;
				return true;
			}
			if (Trimmed.Equals(TEXT("Standalone"), ESearchCase::IgnoreCase)
				|| Trimmed.Equals(TEXT("LevelStreaming"), ESearchCase::IgnoreCase))
			{
				OutBehavior = ELevelInstanceRuntimeBehavior::LevelStreaming;
				return true;
			}
			return false;
		}

		FString BehaviorDisplayName(const ELevelInstanceRuntimeBehavior Behavior)
		{
			switch (Behavior)
			{
			case ELevelInstanceRuntimeBehavior::Partitioned:
				return TEXT("Embedded");
			case ELevelInstanceRuntimeBehavior::LevelStreaming:
				return TEXT("Standalone");
			default:
				return TEXT("None");
			}
		}

		bool ParseHLODLayerType(const FString& Token, EHLODLayerType& OutType)
		{
			const FString Trimmed = Token.TrimStartAndEnd();
			const UEnum* Enum = StaticEnum<EHLODLayerType>();
			if (Enum == nullptr)
			{
				return false;
			}
			for (int32 Idx = 0; Idx < Enum->NumEnums(); ++Idx)
			{
				const FString Name = Enum->GetNameStringByIndex(Idx);
				const FString Display = Enum->GetDisplayNameTextByIndex(Idx).ToString();
				if (Name.Equals(Trimmed, ESearchCase::IgnoreCase)
					|| (!Display.IsEmpty() && Display.Equals(Trimmed, ESearchCase::IgnoreCase)))
				{
					OutType = static_cast<EHLODLayerType>(Enum->GetValueByIndex(Idx));
					return true;
				}
			}
			return false;
		}

		bool ResolveOptionalHLODLayer(
			const TSharedPtr<FJsonValue>& JsonValue,
			UHLODLayer*& OutLayer,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			OutLayer = nullptr;
			if (!JsonValue.IsValid() || JsonValue->Type == EJson::Null)
			{
				return true;
			}
			if (JsonValue->Type != EJson::String)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("HLODLayer value must be a /Game/ asset path string or null."));
			}
			const FString Raw = JsonValue->AsString().TrimStartAndEnd();
			if (Raw.IsEmpty() || Raw.Equals(TEXT("None"), ESearchCase::IgnoreCase))
			{
				return true;
			}
			FString PkgName, ObjPath, AssetName;
			if (!NormalizeGameAssetPath(Raw, PkgName, ObjPath, AssetName))
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("world-invalid-parameters"),
					FString::Printf(TEXT("Invalid /Game/ HLODLayer path: %s"), *Raw));
			}
			UHLODLayer* Layer = LoadObject<UHLODLayer>(nullptr, *ObjPath);
			if (Layer == nullptr)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("hlod-layer-not-found"),
					FString::Printf(TEXT("UHLODLayer could not be loaded: %s"), *ObjPath));
			}
			OutLayer = Layer;
			return true;
		}

		bool ApplyPropertyMapToObject(
			UObject* RootObject,
			const TSharedPtr<FJsonObject>& PropertiesMap,
			const bool bDryRun,
			TArray<TSharedPtr<FJsonValue>>& OutChanges,
			int32& OutChangedCount,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			OutChangedCount = 0;
			if (RootObject == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-target-null"), TEXT("Target object is null."));
			}
			if (!PropertiesMap.IsValid() || PropertiesMap->Values.IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("properties must be a non-empty JSON object."));
			}
			if (PropertiesMap->Values.Num() > MaxPropertyUpdates)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("world-limit-exceeded"),
					FString::Printf(TEXT("At most %d properties may be updated in one call."), MaxPropertyUpdates));
			}

			struct FPlannedPropEdit
			{
				FResolvedPropertyTarget Target;
				TSharedPtr<FJsonValue> Requested;
				TSharedPtr<FJsonValue> Before;
			};
			TArray<FPlannedPropEdit> Planned;
			Planned.Reserve(PropertiesMap->Values.Num());

			// Phase 1: validate ALL properties before mutating anything (fail-closed).
			TArray<FString> Keys;
			PropertiesMap->Values.GetKeys(Keys);
			Keys.Sort();

			for (const FString& Key : Keys)
			{
				const TSharedPtr<FJsonValue>& Val = PropertiesMap->Values[Key];
				FPlannedPropEdit Edit;
				FString Err;
				if (!ResolveObjectPropertyPath(RootObject, Key, Edit.Target, Err))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-property-not-found"), Err);
				}
				if (!ExportReflectedPropertyValue(Edit.Target.Property, Edit.Target.ValueAddress, Edit.Before, Err))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-property-unsupported"), Err);
				}
				if (!ValidateReflectedPropertyValue(Edit.Target.Property, Val, Err))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-property-value-invalid"), Err);
				}
				Edit.Requested = Val;
				Planned.Add(MoveTemp(Edit));
			}

			// Phase 2: apply or preview.
			for (FPlannedPropEdit& Edit : Planned)
			{
				TSharedPtr<FJsonValue> After;
				FString Err;
				if (bDryRun)
				{
					// Simulate into a temporary buffer to compute exact canonical After value.
					TArray<uint8> TempBuf;
					TempBuf.SetNumZeroed(Edit.Target.Property->GetSize());
					Edit.Target.Property->InitializeValue(TempBuf.GetData());
					ImportReflectedPropertyValue(Edit.Target.Property, TempBuf.GetData(), Edit.Requested, Err);
					ExportReflectedPropertyValue(Edit.Target.Property, TempBuf.GetData(), After, Err);
					Edit.Target.Property->DestroyValue(TempBuf.GetData());
				}
				else
				{
					Edit.Target.OwnerObject->Modify();
					Edit.Target.OwnerObject->PreEditChange(Edit.Target.Property);
					if (!ImportReflectedPropertyValue(Edit.Target.Property, Edit.Target.ValueAddress, Edit.Requested, Err))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-property-apply-failed"), Err);
					}
					FPropertyChangedEvent ChangedEvent(Edit.Target.Property, EPropertyChangeType::ValueSet);
					Edit.Target.OwnerObject->PostEditChangeProperty(ChangedEvent);
					Edit.Target.OwnerObject->MarkPackageDirty();
					ExportReflectedPropertyValue(Edit.Target.Property, Edit.Target.ValueAddress, After, Err);
				}

				const bool bChanged = !UEAgentKit::StructuredPropertyJson::JsonEqual(Edit.Before, After);
				if (bChanged)
				{
					++OutChangedCount;
				}
				TSharedRef<FJsonObject> ChangeObj = MakeShared<FJsonObject>();
				ChangeObj->SetStringField(TEXT("propertyPath"), Edit.Target.CanonicalPath);
				ChangeObj->SetStringField(TEXT("ownerObject"), Edit.Target.OwnerObject->GetPathName());
				ChangeObj->SetField(TEXT("before"), Edit.Before.IsValid() ? Edit.Before : MakeShared<FJsonValueNull>());
				ChangeObj->SetField(TEXT("after"), After.IsValid() ? After : MakeShared<FJsonValueNull>());
				ChangeObj->SetBoolField(TEXT("changed"), bChanged);
				OutChanges.Add(MakeShared<FJsonValueObject>(ChangeObj));
			}

			return true;
		}

		bool ApplySetWorldSettingsOnWorld(
			UWorld* World,
			const TSharedPtr<FJsonObject>& PropertiesObj,
			const bool bDryRun,
			TArray<TSharedPtr<FJsonValue>>& OutChanges,
			int32& OutChangedCount,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			AWorldSettings* WorldSettings = World != nullptr ? World->GetWorldSettings(false, false) : nullptr;
			if (WorldSettings == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-settings-unavailable"), TEXT("Target world has no AWorldSettings."));
			}
			return ApplyPropertyMapToObject(WorldSettings, PropertiesObj, bDryRun, OutChanges, OutChangedCount, OutErrorCode, OutErrorMessage);
		}

		bool HandleSetWorldSettings(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			const TSharedPtr<FJsonObject>* PropertiesPtr = nullptr;
			if (!Params->TryGetObjectField(TEXT("properties"), PropertiesPtr) || PropertiesPtr == nullptr || !PropertiesPtr->IsValid())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("properties object is required."));
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TArray<TSharedPtr<FJsonValue>> Changes;
			int32 ChangedCount = 0;
			if (bDryRun)
			{
				if (!ApplySetWorldSettingsOnWorld(World, *PropertiesPtr, true, Changes, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
			}
			else
			{
				FScopedTransaction Transaction(NSLOCTEXT("UEAgentKit", "SetWorldSettings", "UEAgentKit: Set World Settings"));
				if (!ApplySetWorldSettingsOnWorld(World, *PropertiesPtr, false, Changes, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					Transaction.Cancel();
					return false;
				}
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("set_world_settings"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetStringField(TEXT("packageName"), World->GetOutermost() != nullptr ? World->GetOutermost()->GetName() : FString());
			Result->SetBoolField(TEXT("packageDirty"), World->GetOutermost() != nullptr && World->GetOutermost()->IsDirty());
			Result->SetNumberField(TEXT("changedCount"), ChangedCount);
			Result->SetArrayField(TEXT("changes"), Changes);
			OutResult = Result;
			return true;
		}

		bool ConfigureRuntimePartitionObject(
			URuntimePartition* Partition,
			const TSharedPtr<FJsonObject>& Spec,
			const bool bDryRun,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			if (Partition == nullptr || !Spec.IsValid())
			{
				return true;
			}
			double NumVal = 0.0;
			bool BoolVal = false;
			if (!bDryRun)
			{
				Partition->Modify();
			}
			if (Spec->TryGetNumberField(TEXT("loadingRange"), NumVal))
			{
				if (NumVal < 0.0)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("loadingRange must be >= 0."));
				}
				if (!bDryRun)
				{
					Partition->LoadingRange = static_cast<int32>(FMath::RoundToInt(NumVal));
				}
			}
			if (Spec->TryGetNumberField(TEXT("priority"), NumVal))
			{
				if (!bDryRun)
				{
					Partition->Priority = static_cast<int32>(FMath::RoundToInt(NumVal));
				}
			}
			if (Spec->TryGetBoolField(TEXT("blockOnSlowStreaming"), BoolVal))
			{
				if (!bDryRun)
				{
					Partition->bBlockOnSlowStreaming = BoolVal;
				}
			}
			if (Spec->TryGetBoolField(TEXT("clientOnlyVisible"), BoolVal))
			{
				if (!bDryRun)
				{
					Partition->bClientOnlyVisible = BoolVal;
				}
			}
			if (URuntimePartitionLHGrid* Grid = Cast<URuntimePartitionLHGrid>(Partition))
			{
				if (Spec->TryGetNumberField(TEXT("cellSize"), NumVal))
				{
					if (NumVal <= 0.0)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("cellSize must be > 0."));
					}
					if (!bDryRun)
					{
						if (FUInt32Property* CellSizeProp = FindFProperty<FUInt32Property>(URuntimePartitionLHGrid::StaticClass(), TEXT("CellSize")))
						{
							CellSizeProp->SetPropertyValue_InContainer(Grid, static_cast<uint32>(FMath::RoundToInt(NumVal)));
						}
					}
				}
				if (Spec->TryGetBoolField(TEXT("is2D"), BoolVal))
				{
					if (!bDryRun)
					{
						if (FBoolProperty* Is2DProp = FindFProperty<FBoolProperty>(URuntimePartitionLHGrid::StaticClass(), TEXT("bIs2D")))
						{
							Is2DProp->SetPropertyValue_InContainer(Grid, BoolVal);
						}
					}
				}
				const TSharedPtr<FJsonObject>* OriginObj = nullptr;
				if (Spec->TryGetObjectField(TEXT("origin"), OriginObj) && OriginObj != nullptr && OriginObj->IsValid())
				{
					double X = 0.0, Y = 0.0, Z = 0.0;
					(*OriginObj)->TryGetNumberField(TEXT("x"), X);
					(*OriginObj)->TryGetNumberField(TEXT("y"), Y);
					(*OriginObj)->TryGetNumberField(TEXT("z"), Z);
					if (!bDryRun)
					{
						if (FStructProperty* OriginProp = FindFProperty<FStructProperty>(URuntimePartitionLHGrid::StaticClass(), TEXT("Origin")))
						{
							FVector* OriginPtr = OriginProp->ContainerPtrToValuePtr<FVector>(Grid);
							if (OriginPtr != nullptr)
							{
								*OriginPtr = FVector(X, Y, Z);
							}
						}
					}
				}
			}
			return true;
		}

		bool ApplyConfigureWorldPartitionOnWorld(
			UWorld* World,
			const TSharedPtr<FJsonObject>& Config,
			const bool bDryRun,
			TArray<TSharedPtr<FJsonValue>>& OutChanges,
			int32& OutChangedCount,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			OutChangedCount = 0;
			UWorldPartition* WP = World != nullptr ? World->GetWorldPartition() : nullptr;
			if (WP == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-not-partitioned"), TEXT("Target world does not have World Partition enabled."));
			}
			if (!Config.IsValid())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("World Partition config must be a JSON object."));
			}

			auto RecordChange = [&](const TCHAR* Field, const FString& BeforeVal, const FString& AfterVal, const bool bChanged)
			{
				if (bChanged)
				{
					++OutChangedCount;
				}
				TSharedRef<FJsonObject> Change = MakeShared<FJsonObject>();
				Change->SetStringField(TEXT("field"), Field);
				Change->SetStringField(TEXT("before"), BeforeVal);
				Change->SetStringField(TEXT("after"), AfterVal);
				Change->SetBoolField(TEXT("changed"), bChanged);
				OutChanges.Add(MakeShared<FJsonValueObject>(Change));
			};

			// 1. Validate all inputs upfront before mutating anything.
			const bool bHasEnableStreaming = Config->HasField(TEXT("enableStreaming"));
			bool bRequestedStreaming = false;
			if (bHasEnableStreaming && !Config->TryGetBoolField(TEXT("enableStreaming"), bRequestedStreaming))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("enableStreaming must be a boolean."));
			}

			const bool bHasDefaultHLOD = Config->HasField(TEXT("defaultHLODLayer"));
			UHLODLayer* RequestedHLODLayer = nullptr;
			if (bHasDefaultHLOD)
			{
				if (!ResolveOptionalHLODLayer(Config->TryGetField(TEXT("defaultHLODLayer")), RequestedHLODLayer, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
			}

			FString RequestedHashClass;
			UClass* TargetHashClass = nullptr;
			if (Config->TryGetStringField(TEXT("runtimeHashClass"), RequestedHashClass) && !RequestedHashClass.IsEmpty())
			{
				if (RequestedHashClass.Equals(TEXT("RuntimeHashSet"), ESearchCase::IgnoreCase)
					|| RequestedHashClass.Equals(TEXT("WorldPartitionRuntimeHashSet"), ESearchCase::IgnoreCase))
				{
					TargetHashClass = UWorldPartitionRuntimeHashSet::StaticClass();
				}
				else if (RequestedHashClass.Equals(TEXT("RuntimeSpatialHash"), ESearchCase::IgnoreCase)
					|| RequestedHashClass.Equals(TEXT("WorldPartitionRuntimeSpatialHash"), ESearchCase::IgnoreCase))
				{
					TargetHashClass = UWorldPartitionRuntimeSpatialHash::StaticClass();
				}
				else
				{
					TargetHashClass = LoadObject<UClass>(nullptr, *RequestedHashClass);
				}
				if (TargetHashClass == nullptr || !TargetHashClass->IsChildOf<UWorldPartitionRuntimeHash>() || TargetHashClass->HasAnyClassFlags(CLASS_Abstract))
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("world-invalid-parameters"),
						FString::Printf(TEXT("Invalid runtimeHashClass: %s"), *RequestedHashClass));
				}
			}

			const TArray<TSharedPtr<FJsonValue>>* PartitionOps = nullptr;
			const bool bHasPartitions = Config->TryGetArrayField(TEXT("partitions"), PartitionOps) && PartitionOps != nullptr;
			if (bHasPartitions)
			{
				for (const TSharedPtr<FJsonValue>& Val : *PartitionOps)
				{
					if (!Val.IsValid() || Val->Type != EJson::Object)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("Each partitions entry must be an object."));
					}
					const TSharedPtr<FJsonObject> PartObj = Val->AsObject();
					FString Name;
					if (!PartObj->TryGetStringField(TEXT("name"), Name) || Name.TrimStartAndEnd().IsEmpty())
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("Each partitions entry requires a non-empty 'name'."));
					}
					if (PartObj->HasField(TEXT("hlodLayer")))
					{
						UHLODLayer* Unused = nullptr;
						if (!ResolveOptionalHLODLayer(PartObj->TryGetField(TEXT("hlodLayer")), Unused, OutErrorCode, OutErrorMessage))
						{
							return false;
						}
					}
					const TArray<TSharedPtr<FJsonValue>>* HlodSetupsArr = nullptr;
					if (PartObj->TryGetArrayField(TEXT("hlodSetups"), HlodSetupsArr) && HlodSetupsArr != nullptr)
					{
						for (const TSharedPtr<FJsonValue>& SetupVal : *HlodSetupsArr)
						{
							if (!SetupVal.IsValid() || SetupVal->Type != EJson::Object)
							{
								return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("hlodSetups entries must be objects."));
							}
							const TSharedPtr<FJsonObject> SetupObj = SetupVal->AsObject();
							FString SetupName;
							if (!SetupObj->TryGetStringField(TEXT("name"), SetupName) || SetupName.TrimStartAndEnd().IsEmpty())
							{
								return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("hlodSetups entries require a non-empty 'name'."));
							}
							const TArray<TSharedPtr<FJsonValue>>* LayerArr = nullptr;
							if (SetupObj->TryGetArrayField(TEXT("hlodLayers"), LayerArr) && LayerArr != nullptr)
							{
								for (const TSharedPtr<FJsonValue>& LayerVal : *LayerArr)
								{
									UHLODLayer* Unused = nullptr;
									if (!ResolveOptionalHLODLayer(LayerVal, Unused, OutErrorCode, OutErrorMessage))
									{
										return false;
									}
								}
							}
						}
					}
				}
			}

			// 2. Apply or preview enableStreaming.
			if (bHasEnableStreaming)
			{
				const bool bBefore = WP->IsStreamingEnabled();
				const bool bChanged = (bBefore != bRequestedStreaming);
				if (!bDryRun && bChanged)
				{
#if WITH_EDITOR
					if (bRequestedStreaming)
					{
						if (FBoolProperty* WasEnabledProp = FindFProperty<FBoolProperty>(UWorldPartition::StaticClass(), TEXT("bStreamingWasEnabled")))
						{
							WasEnabledProp->SetPropertyValue_InContainer(WP, true);
						}
					}
					WP->SetEnableStreaming(bRequestedStreaming);
					WP->MarkPackageDirty();
#endif
				}
				RecordChange(
					TEXT("enableStreaming"),
					bBefore ? TEXT("true") : TEXT("false"),
					bRequestedStreaming ? TEXT("true") : TEXT("false"),
					bChanged);
			}

			// 3. Apply or preview defaultHLODLayer.
			if (bHasDefaultHLOD)
			{
#if WITH_EDITOR
				const UHLODLayer* BeforeLayer = WP->GetDefaultHLODLayer();
				const FString BeforePath = BeforeLayer != nullptr ? BeforeLayer->GetPathName() : FString();
				const FString AfterPath = RequestedHLODLayer != nullptr ? RequestedHLODLayer->GetPathName() : FString();
				const bool bChanged = !BeforePath.Equals(AfterPath, ESearchCase::CaseSensitive);
				if (!bDryRun && bChanged)
				{
					WP->Modify();
					FProperty* DefaultHLODProp = UWorldPartition::StaticClass()->FindPropertyByName(TEXT("DefaultHLODLayer"));
					if (DefaultHLODProp != nullptr)
					{
						WP->PreEditChange(DefaultHLODProp);
					}
					WP->SetDefaultHLODLayer(RequestedHLODLayer);
					if (DefaultHLODProp != nullptr)
					{
						FPropertyChangedEvent Ev(DefaultHLODProp, EPropertyChangeType::ValueSet);
						WP->PostEditChangeProperty(Ev);
					}
					WP->MarkPackageDirty();
				}
				RecordChange(TEXT("defaultHLODLayer"), BeforePath, AfterPath, bChanged);
#endif
			}

			// 4. Optional RuntimeHash class conversion.
			if (TargetHashClass != nullptr)
			{
				const UClass* BeforeClass = WP->RuntimeHash != nullptr ? WP->RuntimeHash->GetClass() : nullptr;
				const bool bChanged = (BeforeClass != TargetHashClass);
				if (!bDryRun && bChanged)
				{
#if WITH_EDITOR
					WP->Modify();
					WP->RuntimeHash = UWorldPartitionRuntimeHash::ConvertWorldPartitionHash(WP->RuntimeHash, TargetHashClass);
					WP->MarkPackageDirty();
#endif
				}
				RecordChange(
					TEXT("runtimeHashClass"),
					BeforeClass != nullptr ? BeforeClass->GetPathName() : FString(),
					TargetHashClass->GetPathName(),
					bChanged);
			}

			// 5. Optional WP scalar properties (serverStreamingMode, serverStreamingOutMode, dataLayersLogicOperator, allowShowingHLODsInEditor).
			TSharedPtr<FJsonObject> WpExtraProps = MakeShared<FJsonObject>();
			if (Config->HasField(TEXT("serverStreamingMode")))
			{
				WpExtraProps->SetField(TEXT("ServerStreamingMode"), Config->TryGetField(TEXT("serverStreamingMode")));
			}
			if (Config->HasField(TEXT("serverStreamingOutMode")))
			{
				WpExtraProps->SetField(TEXT("ServerStreamingOutMode"), Config->TryGetField(TEXT("serverStreamingOutMode")));
			}
			if (Config->HasField(TEXT("dataLayersLogicOperator")))
			{
				WpExtraProps->SetField(TEXT("DataLayersLogicOperator"), Config->TryGetField(TEXT("dataLayersLogicOperator")));
			}
			if (Config->HasField(TEXT("allowShowingHLODsInEditor")))
			{
				WpExtraProps->SetField(TEXT("bAllowShowingHLODsInEditor"), Config->TryGetField(TEXT("allowShowingHLODsInEditor")));
			}
			if (!WpExtraProps->Values.IsEmpty())
			{
				int32 ExtraChanged = 0;
				if (!ApplyPropertyMapToObject(WP, WpExtraProps, bDryRun, OutChanges, ExtraChanged, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
				OutChangedCount += ExtraChanged;
			}

			// 6. RuntimePartitions (RuntimeHashSet) OR Grids (RuntimeSpatialHash).
			if (bHasPartitions && !PartitionOps->IsEmpty())
			{
				UWorldPartitionRuntimeHash* RuntimeHash = WP->RuntimeHash;
				if (UWorldPartitionRuntimeHashSet* HashSet = Cast<UWorldPartitionRuntimeHashSet>(RuntimeHash))
				{
					FArrayProperty* PartsProp = FindFProperty<FArrayProperty>(UWorldPartitionRuntimeHashSet::StaticClass(), TEXT("RuntimePartitions"));
					TArray<FRuntimePartitionDesc>* Partitions = PartsProp != nullptr
						? PartsProp->ContainerPtrToValuePtr<TArray<FRuntimePartitionDesc>>(HashSet)
						: nullptr;
					if (Partitions == nullptr)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-hash-unsupported"), TEXT("Could not access RuntimePartitions on UWorldPartitionRuntimeHashSet."));
					}

					if (!bDryRun)
					{
						HashSet->Modify();
					}

					for (const TSharedPtr<FJsonValue>& Val : *PartitionOps)
					{
						const TSharedPtr<FJsonObject> PartObj = Val->AsObject();
						FString OpAction = TEXT("upsert");
						PartObj->TryGetStringField(TEXT("action"), OpAction);
						FString PartNameStr;
						PartObj->TryGetStringField(TEXT("name"), PartNameStr);
						const FName PartName(*PartNameStr.TrimStartAndEnd());

						int32 FoundIdx = Partitions->IndexOfByPredicate([&](const FRuntimePartitionDesc& D) { return D.Name == PartName; });
						if (OpAction.Equals(TEXT("remove"), ESearchCase::IgnoreCase))
						{
							if (FoundIdx == INDEX_NONE)
							{
								RecordChange(*FString::Printf(TEXT("partition:%s"), *PartNameStr), TEXT("absent"), TEXT("absent"), false);
								continue;
							}
							if (!bDryRun)
							{
								Partitions->RemoveAt(FoundIdx);
							}
							RecordChange(*FString::Printf(TEXT("partition:%s"), *PartNameStr), TEXT("present"), TEXT("removed"), true);
							continue;
						}

						// Upsert partition.
						const bool bExisted = (FoundIdx != INDEX_NONE);
						if (!bDryRun)
						{
							if (!bExisted)
							{
								FoundIdx = Partitions->AddDefaulted();
								FRuntimePartitionDesc& NewDesc = (*Partitions)[FoundIdx];
								NewDesc.Name = PartName;
								URuntimePartitionLHGrid* NewMain = NewObject<URuntimePartitionLHGrid>(HashSet, NAME_None, RF_Transactional);
#if WITH_EDITOR
								NewMain->SetDefaultValues();
#endif
								NewMain->Name = PartName;
								NewDesc.MainLayer = NewMain;
							}
							FRuntimePartitionDesc& Desc = (*Partitions)[FoundIdx];
							if (Desc.MainLayer == nullptr)
							{
								URuntimePartitionLHGrid* NewMain = NewObject<URuntimePartitionLHGrid>(HashSet, NAME_None, RF_Transactional);
#if WITH_EDITOR
								NewMain->SetDefaultValues();
#endif
								NewMain->Name = PartName;
								Desc.MainLayer = NewMain;
							}
							if (!ConfigureRuntimePartitionObject(Desc.MainLayer, PartObj, false, OutErrorCode, OutErrorMessage))
							{
								return false;
							}

							// Optional HLODSetups configuration on this RuntimePartitionDesc.
							const TArray<TSharedPtr<FJsonValue>>* HlodSetupsArr = nullptr;
							if (PartObj->TryGetArrayField(TEXT("hlodSetups"), HlodSetupsArr) && HlodSetupsArr != nullptr)
							{
								bool bReplaceSetups = false;
								PartObj->TryGetBoolField(TEXT("replaceHlodSetups"), bReplaceSetups);
								if (bReplaceSetups)
								{
									Desc.HLODSetups.Reset();
								}
								for (int32 SetupLoopIdx = 0; SetupLoopIdx < HlodSetupsArr->Num(); ++SetupLoopIdx)
								{
									const TSharedPtr<FJsonObject> SetupObj = (*HlodSetupsArr)[SetupLoopIdx]->AsObject();
									FString SetupNameStr;
									SetupObj->TryGetStringField(TEXT("name"), SetupNameStr);
									const FName SetupName(*SetupNameStr.TrimStartAndEnd());

									int32 SetupIdx = Desc.HLODSetups.IndexOfByPredicate([&](const FRuntimePartitionHLODSetup& S) { return S.Name == SetupName; });
									if (SetupIdx == INDEX_NONE)
									{
										SetupIdx = Desc.HLODSetups.AddDefaulted();
										Desc.HLODSetups[SetupIdx].Name = SetupName;
									}
									FRuntimePartitionHLODSetup& Setup = Desc.HLODSetups[SetupIdx];
									Setup.Name = SetupName;
#if ENGINE_MAJOR_VERSION > 5 || (ENGINE_MAJOR_VERSION == 5 && ENGINE_MINOR_VERSION >= 7)
									Setup.RowDisplayName = SetupName;
#endif
									bool bSpatial = true;
									if (SetupObj->TryGetBoolField(TEXT("isSpatiallyLoaded"), bSpatial))
									{
										Setup.bIsSpatiallyLoaded = bSpatial;
									}
#if WITH_EDITOR
									if (!Setup.bIsSpatiallyLoaded)
									{
										if (Setup.PartitionLayer == nullptr || !Setup.PartitionLayer->IsA<URuntimePartitionPersistent>())
										{
											Setup.PartitionLayer = NewObject<URuntimePartitionPersistent>(HashSet, NAME_None, RF_Transactional);
										}
										if (Setup.PartitionLayer != nullptr)
										{
											Setup.PartitionLayer->Name = Setup.Name;
										}
									}
									else
									{
										if (Setup.PartitionLayer == nullptr || Setup.PartitionLayer->IsA<URuntimePartitionPersistent>())
										{
											if (Desc.MainLayer != nullptr)
											{
												Setup.PartitionLayer = Desc.MainLayer->CreateHLODRuntimePartition(SetupIdx);
												if (Setup.PartitionLayer != nullptr)
												{
													Setup.PartitionLayer->UpdateHLODRuntimePartitionFrom(Desc.MainLayer);
												}
											}
										}
										if (Setup.PartitionLayer != nullptr)
										{
											Setup.PartitionLayer->Name = Setup.Name;
											if (!ConfigureRuntimePartitionObject(Setup.PartitionLayer, SetupObj, false, OutErrorCode, OutErrorMessage))
											{
												return false;
											}
										}
									}
#endif
#if WITH_EDITORONLY_DATA
									const TArray<TSharedPtr<FJsonValue>>* LayerArr = nullptr;
									if (SetupObj->TryGetArrayField(TEXT("hlodLayers"), LayerArr) && LayerArr != nullptr)
									{
										Setup.HLODLayers.Reset();
										for (const TSharedPtr<FJsonValue>& LayerVal : *LayerArr)
										{
											UHLODLayer* LoadedLayer = nullptr;
											if (!ResolveOptionalHLODLayer(LayerVal, LoadedLayer, OutErrorCode, OutErrorMessage))
											{
												return false;
											}
											if (LoadedLayer != nullptr)
											{
												Setup.HLODLayers.Add(LoadedLayer);
											}
										}
									}
#endif
								}
							}
						}
						else
						{
							// Validate numeric fields in dryRun as well.
							if (bExisted && (*Partitions)[FoundIdx].MainLayer != nullptr)
							{
								if (!ConfigureRuntimePartitionObject((*Partitions)[FoundIdx].MainLayer, PartObj, true, OutErrorCode, OutErrorMessage))
								{
									return false;
								}
							}
						}
						RecordChange(
							*FString::Printf(TEXT("partition:%s"), *PartNameStr),
							bExisted ? TEXT("updated") : TEXT("absent"),
							bExisted ? TEXT("updated") : TEXT("created"),
							true);
					}

					if (!bDryRun && PartsProp != nullptr)
					{
#if WITH_EDITOR
						FEditPropertyChain Chain;
						Chain.AddHead(PartsProp);
						Chain.SetActiveMemberPropertyNode(PartsProp);
						Chain.SetActivePropertyNode(PartsProp);
						FPropertyChangedEvent BaseEv(PartsProp, EPropertyChangeType::ValueSet);
						FPropertyChangedChainEvent ChainEv(Chain, BaseEv);
						HashSet->PostEditChangeChainProperty(ChainEv);
						HashSet->MarkPackageDirty();
#endif
					}
				}
				else if (UWorldPartitionRuntimeSpatialHash* SpatialHash = Cast<UWorldPartitionRuntimeSpatialHash>(RuntimeHash))
				{
#if WITH_EDITORONLY_DATA
					FArrayProperty* GridsProp = FindFProperty<FArrayProperty>(UWorldPartitionRuntimeSpatialHash::StaticClass(), TEXT("Grids"));
					TArray<FSpatialHashRuntimeGrid>* Grids = GridsProp != nullptr
						? GridsProp->ContainerPtrToValuePtr<TArray<FSpatialHashRuntimeGrid>>(SpatialHash)
						: nullptr;
					if (Grids == nullptr)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-hash-unsupported"), TEXT("Could not access Grids on UWorldPartitionRuntimeSpatialHash."));
					}
					if (!bDryRun)
					{
						SpatialHash->Modify();
					}
					for (const TSharedPtr<FJsonValue>& Val : *PartitionOps)
					{
						const TSharedPtr<FJsonObject> PartObj = Val->AsObject();
						FString OpAction = TEXT("upsert");
						PartObj->TryGetStringField(TEXT("action"), OpAction);
						FString GridNameStr;
						PartObj->TryGetStringField(TEXT("name"), GridNameStr);
						const FName GridName(*GridNameStr.TrimStartAndEnd());

						int32 FoundIdx = Grids->IndexOfByPredicate([&](const FSpatialHashRuntimeGrid& G) { return G.GridName == GridName; });
						if (OpAction.Equals(TEXT("remove"), ESearchCase::IgnoreCase))
						{
							if (FoundIdx == INDEX_NONE)
							{
								RecordChange(*FString::Printf(TEXT("grid:%s"), *GridNameStr), TEXT("absent"), TEXT("absent"), false);
								continue;
							}
							if (!bDryRun)
							{
								Grids->RemoveAt(FoundIdx);
							}
							RecordChange(*FString::Printf(TEXT("grid:%s"), *GridNameStr), TEXT("present"), TEXT("removed"), true);
							continue;
						}

						const bool bExisted = (FoundIdx != INDEX_NONE);
						double CellSizeNum = 0.0, LoadingRangeNum = 0.0, PriorityNum = 0.0;
						const bool bHasCellSize = PartObj->TryGetNumberField(TEXT("cellSize"), CellSizeNum);
						const bool bHasLoadingRange = PartObj->TryGetNumberField(TEXT("loadingRange"), LoadingRangeNum);
						if ((bHasCellSize && CellSizeNum <= 0.0) || (bHasLoadingRange && LoadingRangeNum < 0.0))
						{
							return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("cellSize must be > 0 and loadingRange must be >= 0."));
						}
						if (!bDryRun)
						{
							if (!bExisted)
							{
								FoundIdx = Grids->AddDefaulted();
								(*Grids)[FoundIdx].GridName = GridName;
							}
							FSpatialHashRuntimeGrid& Grid = (*Grids)[FoundIdx];
							if (bHasCellSize) Grid.CellSize = static_cast<int32>(FMath::RoundToInt(CellSizeNum));
							if (bHasLoadingRange) Grid.LoadingRange = static_cast<float>(LoadingRangeNum);
							if (PartObj->TryGetNumberField(TEXT("priority"), PriorityNum)) Grid.Priority = static_cast<int32>(FMath::RoundToInt(PriorityNum));
							bool BoolVal = false;
							if (PartObj->TryGetBoolField(TEXT("blockOnSlowStreaming"), BoolVal)) Grid.bBlockOnSlowStreaming = BoolVal;
							if (PartObj->TryGetBoolField(TEXT("clientOnlyVisible"), BoolVal)) Grid.bClientOnlyVisible = BoolVal;
							if (PartObj->HasField(TEXT("hlodLayer")))
							{
								UHLODLayer* Layer = nullptr;
								if (!ResolveOptionalHLODLayer(PartObj->TryGetField(TEXT("hlodLayer")), Layer, OutErrorCode, OutErrorMessage))
								{
									return false;
								}
								Grid.HLODLayer = Layer;
							}
						}
						RecordChange(
							*FString::Printf(TEXT("grid:%s"), *GridNameStr),
							bExisted ? TEXT("updated") : TEXT("absent"),
							bExisted ? TEXT("updated") : TEXT("created"),
							true);
					}
					if (!bDryRun && GridsProp != nullptr)
					{
						FPropertyChangedEvent Ev(GridsProp, EPropertyChangeType::ValueSet);
						SpatialHash->PostEditChangeProperty(Ev);
						SpatialHash->MarkPackageDirty();
					}
#endif
				}
				else
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-hash-unsupported"), TEXT("World Partition RuntimeHash type is unsupported for partition edits."));
				}
			}

			return true;
		}

		bool HandleConfigureWorldPartition(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TArray<TSharedPtr<FJsonValue>> Changes;
			int32 ChangedCount = 0;
			if (bDryRun)
			{
				if (!ApplyConfigureWorldPartitionOnWorld(World, Params, true, Changes, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
			}
			else
			{
				FScopedTransaction Transaction(NSLOCTEXT("UEAgentKit", "ConfigureWorldPartition", "UEAgentKit: Configure World Partition"));
				if (!ApplyConfigureWorldPartitionOnWorld(World, Params, false, Changes, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					Transaction.Cancel();
					return false;
				}
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("configure_world_partition"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetBoolField(TEXT("packageDirty"), World->GetOutermost() != nullptr && World->GetOutermost()->IsDirty());
			Result->SetNumberField(TEXT("changedCount"), ChangedCount);
			Result->SetArrayField(TEXT("changes"), Changes);
			Result->SetObjectField(TEXT("worldPartition"), DescribeWorldPartition(World));
			OutResult = Result;
			return true;
		}

		bool ApplyLevelInstanceEditsOnWorld(
			UWorld* World,
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TArray<TSharedPtr<FJsonValue>>& OutActorReports,
			int32& OutMatchedCount,
			int32& OutChangedCount,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			OutMatchedCount = 0;
			OutChangedCount = 0;
			if (World == nullptr || World->PersistentLevel == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-unavailable"), TEXT("Target world or PersistentLevel is unavailable."));
			}

			// Parse filters.
			TSet<FGuid> FilterGuids;
			const TArray<TSharedPtr<FJsonValue>>* GuidArr = nullptr;
			if (Params->TryGetArrayField(TEXT("actorGuids"), GuidArr) && GuidArr != nullptr)
			{
				for (const TSharedPtr<FJsonValue>& V : *GuidArr)
				{
					FGuid G;
					if (!V.IsValid() || V->Type != EJson::String || !FGuid::Parse(V->AsString(), G))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("actorGuids entries must be valid GUIDs."));
					}
					FilterGuids.Add(G);
				}
			}
			FString SingleGuidStr;
			if (Params->TryGetStringField(TEXT("actorGuid"), SingleGuidStr) && !SingleGuidStr.IsEmpty())
			{
				FGuid G;
				if (!FGuid::Parse(SingleGuidStr, G))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("actorGuid must be a valid GUID."));
				}
				FilterGuids.Add(G);
			}

			FString LabelContains;
			FString WorldAssetContains;
			FString CurrentBehaviorFilter;
			Params->TryGetStringField(TEXT("labelContains"), LabelContains);
			Params->TryGetStringField(TEXT("worldAssetContains"), WorldAssetContains);
			Params->TryGetStringField(TEXT("currentBehavior"), CurrentBehaviorFilter);

			// Parse requested mutations.
			const bool bSetBehavior = Params->HasField(TEXT("runtimeBehavior"));
			ELevelInstanceRuntimeBehavior TargetBehavior = ELevelInstanceRuntimeBehavior::Partitioned;
			if (bSetBehavior)
			{
				FString BehaviorStr;
				if (!Params->TryGetStringField(TEXT("runtimeBehavior"), BehaviorStr) || !ParseRuntimeBehavior(BehaviorStr, TargetBehavior))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("runtimeBehavior must be 'Embedded' ('Partitioned') or 'Standalone' ('LevelStreaming')."));
				}
			}

			const bool bSetWorldAsset = Params->HasField(TEXT("worldAsset"));
			FSoftObjectPath TargetWorldAssetPath;
			if (bSetWorldAsset)
			{
				FString RawWorldAsset;
				if (!Params->TryGetStringField(TEXT("worldAsset"), RawWorldAsset) || RawWorldAsset.TrimStartAndEnd().IsEmpty())
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("worldAsset must be a non-empty /Game/ map path."));
				}
				FString Pkg, Obj, Name;
				if (!NormalizeGameAssetPath(RawWorldAsset, Pkg, Obj, Name) || !FPackageName::DoesPackageExist(Pkg))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-map-not-found"), FString::Printf(TEXT("Target worldAsset does not exist: %s"), *RawWorldAsset));
				}
				TargetWorldAssetPath = FSoftObjectPath(Obj);
			}

			const bool bSetHLODLayer = Params->HasField(TEXT("hlodLayer"));
			UHLODLayer* TargetHLODLayer = nullptr;
			if (bSetHLODLayer)
			{
				if (!ResolveOptionalHLODLayer(Params->TryGetField(TEXT("hlodLayer")), TargetHLODLayer, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
			}

			const bool bSetSpatiallyLoaded = Params->HasField(TEXT("isSpatiallyLoaded"));
			bool bTargetSpatiallyLoaded = true;
			if (bSetSpatiallyLoaded && !Params->TryGetBoolField(TEXT("isSpatiallyLoaded"), bTargetSpatiallyLoaded))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("isSpatiallyLoaded must be a boolean."));
			}

			const bool bSetRuntimeGrid = Params->HasField(TEXT("runtimeGrid"));
			FString TargetRuntimeGrid;
			if (bSetRuntimeGrid && !Params->TryGetStringField(TEXT("runtimeGrid"), TargetRuntimeGrid))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("runtimeGrid must be a string."));
			}

			const TSharedPtr<FJsonObject>* ExtraPropsPtr = nullptr;
			const bool bHasExtraProps = Params->TryGetObjectField(TEXT("properties"), ExtraPropsPtr) && ExtraPropsPtr != nullptr && ExtraPropsPtr->IsValid();

			if (!bSetBehavior && !bSetWorldAsset && !bSetHLODLayer && !bSetSpatiallyLoaded && !bSetRuntimeGrid && !bHasExtraProps)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("At least one edit field (runtimeBehavior, worldAsset, hlodLayer, isSpatiallyLoaded, runtimeGrid, or properties) is required."));
			}

			// Gather matched loaded LevelInstances AND unloaded LevelInstance descriptors (via FWorldPartitionReference).
			struct FMatchedLI
			{
				ALevelInstance* Actor = nullptr;
				FGuid Guid;
				FString Label;
				FString WorldAsset;
				ELevelInstanceRuntimeBehavior CurrentBehavior = ELevelInstanceRuntimeBehavior::Partitioned;
				bool bWasUnloaded = false;
#if WITH_EDITOR
				FWorldPartitionReference TempRef;
#endif
			};

			TArray<FMatchedLI> Matches;
			TSet<FGuid> SeenGuids;

			auto MatchesFilter = [&](const FGuid& Guid, const FString& Label, const FString& Name, const FString& WorldAssetStr, const ELevelInstanceRuntimeBehavior Behavior) -> bool
			{
				if (!FilterGuids.IsEmpty() && !FilterGuids.Contains(Guid))
				{
					return false;
				}
				if (!LabelContains.IsEmpty()
					&& !Label.Contains(LabelContains, ESearchCase::IgnoreCase)
					&& !Name.Contains(LabelContains, ESearchCase::IgnoreCase))
				{
					return false;
				}
				if (!WorldAssetContains.IsEmpty() && !WorldAssetStr.Contains(WorldAssetContains, ESearchCase::IgnoreCase))
				{
					return false;
				}
				if (!CurrentBehaviorFilter.IsEmpty())
				{
					ELevelInstanceRuntimeBehavior Expected;
					if (!ParseRuntimeBehavior(CurrentBehaviorFilter, Expected) || Behavior != Expected)
					{
						return false;
					}
				}
				return true;
			};

			for (const TObjectPtr<AActor>& Actor : World->PersistentLevel->Actors)
			{
				ALevelInstance* LI = Cast<ALevelInstance>(Actor.Get());
				if (LI == nullptr)
				{
					continue;
				}
#if WITH_EDITOR
				const FGuid Guid = LI->GetActorGuid();
				const FString Label = LI->GetActorLabel(false);
				const ELevelInstanceRuntimeBehavior Behavior = LI->GetDesiredRuntimeBehavior();
#else
				const FGuid Guid;
				const FString Label = LI->GetName();
				const ELevelInstanceRuntimeBehavior Behavior = ELevelInstanceRuntimeBehavior::Partitioned;
#endif
				const FString WorldAssetStr = LI->GetWorldAsset().ToSoftObjectPath().ToString();
				if (!MatchesFilter(Guid, Label, LI->GetName(), WorldAssetStr, Behavior))
				{
					continue;
				}
				FMatchedLI Entry;
				Entry.Actor = LI;
				Entry.Guid = Guid;
				Entry.Label = Label;
				Entry.WorldAsset = WorldAssetStr;
				Entry.CurrentBehavior = Behavior;
				SeenGuids.Add(Guid);
				Matches.Add(MoveTemp(Entry));
			}

#if WITH_EDITOR
			UWorldPartition* WP = World->GetWorldPartition();
			if (WP != nullptr && WP->IsInitialized())
			{
				FWorldPartitionHelpers::ForEachActorDescInstance<ALevelInstance>(WP, [&](const FWorldPartitionActorDescInstance* DescInst)
				{
					if (DescInst == nullptr || SeenGuids.Contains(DescInst->GetGuid()))
					{
						return true;
					}
					const FLevelInstanceActorDesc* LIDesc = static_cast<const FLevelInstanceActorDesc*>(DescInst->GetActorDesc());
					FString WorldAssetStr;
					ELevelInstanceRuntimeBehavior Behavior = ELevelInstanceRuntimeBehavior::Partitioned;
					if (LIDesc != nullptr)
					{
						const FName ChildPkg = LIDesc->GetChildContainerPackage();
						if (!ChildPkg.IsNone())
						{
							const FString PkgStr = ChildPkg.ToString();
							WorldAssetStr = PkgStr + TEXT(".") + FPackageName::GetShortName(PkgStr);
						}
						Behavior = LIDesc->GetDesiredRuntimeBehavior();
					}
					if (!MatchesFilter(
						DescInst->GetGuid(),
						DescInst->GetActorLabel().ToString(),
						DescInst->GetActorName().ToString(),
						WorldAssetStr,
						Behavior))
					{
						return true;
					}

					FMatchedLI Entry;
					Entry.Guid = DescInst->GetGuid();
					Entry.Label = DescInst->GetActorLabel().ToString();
					Entry.WorldAsset = WorldAssetStr;
					Entry.CurrentBehavior = Behavior;
					Entry.bWasUnloaded = true;
					if (!bDryRun)
					{
						AActor* PinnedActor = nullptr;
						bool bAlreadyLoaded = false;
						FString PinErr;
						if (PinExternalActor(WP, DescInst->GetGuid(), PinnedActor, bAlreadyLoaded, PinErr))
						{
							Entry.Actor = Cast<ALevelInstance>(PinnedActor);
						}
					}
					SeenGuids.Add(Entry.Guid);
					Matches.Add(MoveTemp(Entry));
					return true;
				});
			}
#endif

			OutMatchedCount = Matches.Num();

			for (FMatchedLI& Entry : Matches)
			{
				TSharedRef<FJsonObject> ActorReport = MakeShared<FJsonObject>();
				ActorReport->SetStringField(TEXT("guid"), Entry.Guid.ToString(EGuidFormats::DigitsWithHyphensLower));
				ActorReport->SetStringField(TEXT("label"), Entry.Label);
				ActorReport->SetBoolField(TEXT("wasUnloaded"), Entry.bWasUnloaded);

				if (!bDryRun && Entry.Actor == nullptr)
				{
					ActorReport->SetBoolField(TEXT("changed"), false);
					ActorReport->SetStringField(TEXT("error"), TEXT("Failed to load unloaded LevelInstance actor via FWorldPartitionReference."));
					OutActorReports.Add(MakeShared<FJsonValueObject>(ActorReport));
					continue;
				}

				TArray<TSharedPtr<FJsonValue>> FieldChanges;
				bool bAnyChanged = false;
				auto RecordField = [&](const TCHAR* Name, const FString& Before, const FString& After, const bool bChg)
				{
					if (bChg)
					{
						bAnyChanged = true;
					}
					TSharedRef<FJsonObject> F = MakeShared<FJsonObject>();
					F->SetStringField(TEXT("field"), Name);
					F->SetStringField(TEXT("before"), Before);
					F->SetStringField(TEXT("after"), After);
					F->SetBoolField(TEXT("changed"), bChg);
					FieldChanges.Add(MakeShared<FJsonValueObject>(F));
				};

				if (bSetBehavior)
				{
					const bool bChg = (Entry.CurrentBehavior != TargetBehavior);
#if WITH_EDITOR
					if (!bDryRun && bChg && Entry.Actor != nullptr)
					{
						Entry.Actor->Modify();
						if (FEnumProperty* BehaviorProp = FindFProperty<FEnumProperty>(ALevelInstance::StaticClass(), TEXT("DesiredRuntimeBehavior")))
						{
							Entry.Actor->PreEditChange(BehaviorProp);
							void* ValueAddr = BehaviorProp->ContainerPtrToValuePtr<void>(Entry.Actor);
							BehaviorProp->GetUnderlyingProperty()->SetIntPropertyValue(ValueAddr, static_cast<int64>(TargetBehavior));
							FPropertyChangedEvent Ev(BehaviorProp, EPropertyChangeType::ValueSet);
							Entry.Actor->PostEditChangeProperty(Ev);
						}
						Entry.Actor->MarkPackageDirty();
					}
#endif
					RecordField(TEXT("runtimeBehavior"), BehaviorDisplayName(Entry.CurrentBehavior), BehaviorDisplayName(TargetBehavior), bChg);
				}

				if (bSetWorldAsset)
				{
					const bool bChg = !Entry.WorldAsset.Equals(TargetWorldAssetPath.ToString(), ESearchCase::CaseSensitive);
#if WITH_EDITOR
					if (!bDryRun && bChg && Entry.Actor != nullptr)
					{
						FString RejectReason;
						if (!ULevelInstanceSubsystem::CanUseWorldAsset(Entry.Actor, TSoftObjectPtr<UWorld>(TargetWorldAssetPath), &RejectReason))
						{
							return Fail(
								OutErrorCode,
								OutErrorMessage,
								TEXT("world-level-instance-invalid-world-asset"),
								FString::Printf(TEXT("Cannot assign worldAsset '%s' to '%s': %s"), *TargetWorldAssetPath.ToString(), *Entry.Label, *RejectReason));
						}
						Entry.Actor->Modify();
						Entry.Actor->SetWorldAsset(TSoftObjectPtr<UWorld>(TargetWorldAssetPath));
						Entry.Actor->MarkPackageDirty();
					}
#endif
					RecordField(TEXT("worldAsset"), Entry.WorldAsset, TargetWorldAssetPath.ToString(), bChg);
				}

				if (bSetHLODLayer)
				{
#if WITH_EDITOR
					const FString BeforeHlod = Entry.Actor != nullptr && Entry.Actor->GetHLODLayer() != nullptr
						? Entry.Actor->GetHLODLayer()->GetPathName()
						: FString();
					const FString AfterHlod = TargetHLODLayer != nullptr ? TargetHLODLayer->GetPathName() : FString();
					const bool bChg = !BeforeHlod.Equals(AfterHlod, ESearchCase::CaseSensitive) || Entry.bWasUnloaded;
					if (!bDryRun && Entry.Actor != nullptr)
					{
						Entry.Actor->Modify();
						Entry.Actor->SetHLODLayer(TargetHLODLayer);
						Entry.Actor->MarkPackageDirty();
					}
					RecordField(TEXT("hlodLayer"), BeforeHlod, AfterHlod, bChg);
#endif
				}

				if (bSetSpatiallyLoaded)
				{
					const bool bBefore = Entry.Actor != nullptr ? Entry.Actor->GetIsSpatiallyLoaded() : true;
					const bool bChg = (bBefore != bTargetSpatiallyLoaded) || Entry.bWasUnloaded;
#if WITH_EDITOR
					if (!bDryRun && Entry.Actor != nullptr)
					{
						Entry.Actor->Modify();
						Entry.Actor->SetIsSpatiallyLoaded(bTargetSpatiallyLoaded);
						Entry.Actor->MarkPackageDirty();
					}
#endif
					RecordField(TEXT("isSpatiallyLoaded"), bBefore ? TEXT("true") : TEXT("false"), bTargetSpatiallyLoaded ? TEXT("true") : TEXT("false"), bChg);
				}

				if (bSetRuntimeGrid)
				{
					const FString BeforeGrid = Entry.Actor != nullptr ? Entry.Actor->GetRuntimeGrid().ToString() : FString();
					const bool bChg = !BeforeGrid.Equals(TargetRuntimeGrid, ESearchCase::CaseSensitive) || Entry.bWasUnloaded;
#if WITH_EDITOR
					if (!bDryRun && Entry.Actor != nullptr)
					{
						Entry.Actor->Modify();
						Entry.Actor->SetRuntimeGrid(FName(*TargetRuntimeGrid));
						Entry.Actor->MarkPackageDirty();
					}
#endif
					RecordField(TEXT("runtimeGrid"), BeforeGrid, TargetRuntimeGrid, bChg);
				}

				if (bHasExtraProps && Entry.Actor != nullptr)
				{
					int32 ExtraChanged = 0;
					if (!ApplyPropertyMapToObject(Entry.Actor, *ExtraPropsPtr, bDryRun, FieldChanges, ExtraChanged, OutErrorCode, OutErrorMessage))
					{
						return false;
					}
					if (ExtraChanged > 0)
					{
						bAnyChanged = true;
					}
				}

				if (bAnyChanged)
				{
					++OutChangedCount;
				}
				ActorReport->SetBoolField(TEXT("changed"), bAnyChanged);
				if (Entry.Actor != nullptr && Entry.Actor->GetPackage() != nullptr)
				{
					ActorReport->SetStringField(TEXT("packageName"), Entry.Actor->GetPackage()->GetName());
					ActorReport->SetBoolField(TEXT("packageDirty"), Entry.Actor->GetPackage()->IsDirty());
				}
				ActorReport->SetArrayField(TEXT("changes"), FieldChanges);
				OutActorReports.Add(MakeShared<FJsonValueObject>(ActorReport));
			}

			return true;
		}

		bool HandleEditLevelInstances(
			const FString& ActionName,
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TArray<TSharedPtr<FJsonValue>> Reports;
			int32 MatchedCount = 0;
			int32 ChangedCount = 0;
			if (bDryRun)
			{
				if (!ApplyLevelInstanceEditsOnWorld(World, Params, true, Reports, MatchedCount, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
			}
			else
			{
				FScopedTransaction Transaction(NSLOCTEXT("UEAgentKit", "EditLevelInstances", "UEAgentKit: Edit Level Instances"));
				if (!ApplyLevelInstanceEditsOnWorld(World, Params, false, Reports, MatchedCount, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					Transaction.Cancel();
					return false;
				}
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), ActionName);
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetNumberField(TEXT("matchedCount"), MatchedCount);
			Result->SetNumberField(TEXT("changedCount"), ChangedCount);
			Result->SetArrayField(TEXT("levelInstances"), Reports);
			OutResult = Result;
			return true;
		}

		bool HandleAddLevelInstance(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			FString WorldAssetRaw;
			FString Label;
			FString RuntimeBehaviorStr = TEXT("Embedded");
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			Params->TryGetStringField(TEXT("label"), Label);
			Params->TryGetStringField(TEXT("runtimeBehavior"), RuntimeBehaviorStr);

			if (!Params->TryGetStringField(TEXT("worldAsset"), WorldAssetRaw) || WorldAssetRaw.TrimStartAndEnd().IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("worldAsset is required."));
			}
			FString ChildPkg, ChildObj, ChildName;
			if (!NormalizeGameAssetPath(WorldAssetRaw, ChildPkg, ChildObj, ChildName) || !FPackageName::DoesPackageExist(ChildPkg))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-map-not-found"), FString::Printf(TEXT("worldAsset does not exist: %s"), *WorldAssetRaw));
			}
			ELevelInstanceRuntimeBehavior Behavior = ELevelInstanceRuntimeBehavior::Partitioned;
			if (!ParseRuntimeBehavior(RuntimeBehaviorStr, Behavior))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("runtimeBehavior must be 'Embedded' or 'Standalone'."));
			}
			UHLODLayer* HlodLayer = nullptr;
			if (Params->HasField(TEXT("hlodLayer")))
			{
				if (!ResolveOptionalHLODLayer(Params->TryGetField(TEXT("hlodLayer")), HlodLayer, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
			}

			FVector Location = FVector::ZeroVector;
			FRotator Rotation = FRotator::ZeroRotator;
			const TSharedPtr<FJsonObject>* LocObj = nullptr;
			if (Params->TryGetObjectField(TEXT("location"), LocObj) && LocObj != nullptr && LocObj->IsValid())
			{
				(*LocObj)->TryGetNumberField(TEXT("x"), Location.X);
				(*LocObj)->TryGetNumberField(TEXT("y"), Location.Y);
				(*LocObj)->TryGetNumberField(TEXT("z"), Location.Z);
			}
			const TSharedPtr<FJsonObject>* RotObj = nullptr;
			if (Params->TryGetObjectField(TEXT("rotation"), RotObj) && RotObj != nullptr && RotObj->IsValid())
			{
				(*RotObj)->TryGetNumberField(TEXT("pitch"), Rotation.Pitch);
				(*RotObj)->TryGetNumberField(TEXT("yaw"), Rotation.Yaw);
				(*RotObj)->TryGetNumberField(TEXT("roll"), Rotation.Roll);
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("add_level_instance"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetStringField(TEXT("worldAsset"), ChildObj);
			Result->SetStringField(TEXT("runtimeBehavior"), BehaviorDisplayName(Behavior));

			if (bDryRun)
			{
				Result->SetBoolField(TEXT("wouldCreate"), true);
				OutResult = Result;
				return true;
			}

			FScopedTransaction Transaction(NSLOCTEXT("UEAgentKit", "AddLevelInstance", "UEAgentKit: Add Level Instance"));
			FActorSpawnParameters SpawnParams;
			SpawnParams.OverrideLevel = World->PersistentLevel;
			SpawnParams.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
			ALevelInstance* Spawned = World->SpawnActor<ALevelInstance>(ALevelInstance::StaticClass(), Location, Rotation, SpawnParams);
			if (Spawned == nullptr)
			{
				Transaction.Cancel();
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-spawn-failed"), TEXT("Failed to spawn ALevelInstance."));
			}
#if WITH_EDITOR
			Spawned->Modify();
			if (FEnumProperty* BehaviorProp = FindFProperty<FEnumProperty>(ALevelInstance::StaticClass(), TEXT("DesiredRuntimeBehavior")))
			{
				void* ValueAddr = BehaviorProp->ContainerPtrToValuePtr<void>(Spawned);
				BehaviorProp->GetUnderlyingProperty()->SetIntPropertyValue(ValueAddr, static_cast<int64>(Behavior));
			}
			if (!Label.IsEmpty())
			{
				Spawned->SetActorLabel(Label);
			}
			Spawned->SetWorldAsset(TSoftObjectPtr<UWorld>(FSoftObjectPath(ChildObj)));
			if (Params->HasField(TEXT("hlodLayer")))
			{
				Spawned->SetHLODLayer(HlodLayer);
			}
			bool bSpatial = true;
			if (Params->TryGetBoolField(TEXT("isSpatiallyLoaded"), bSpatial))
			{
				Spawned->SetIsSpatiallyLoaded(bSpatial);
			}
			FString GridName;
			if (Params->TryGetStringField(TEXT("runtimeGrid"), GridName))
			{
				Spawned->SetRuntimeGrid(FName(*GridName));
			}
			Spawned->MarkPackageDirty();
			Result->SetStringField(TEXT("actorGuid"), Spawned->GetActorGuid().ToString(EGuidFormats::DigitsWithHyphensLower));
			Result->SetStringField(TEXT("label"), Spawned->GetActorLabel(false));
#endif
			Result->SetStringField(TEXT("actorPath"), Spawned->GetPathName());
			Result->SetStringField(TEXT("packageName"), Spawned->GetPackage() != nullptr ? Spawned->GetPackage()->GetName() : FString());
			OutResult = Result;
			return true;
		}

		bool HandleRemoveLevelInstance(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			FString GuidStr;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			if (!Params->TryGetStringField(TEXT("actorGuid"), GuidStr))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("actorGuid is required."));
			}
			FGuid TargetGuid;
			if (!FGuid::Parse(GuidStr, TargetGuid))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("actorGuid must be a valid GUID."));
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false;
			bool bLoadedByRequest = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoadedByRequest, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			ALevelInstance* Found = nullptr;
#if WITH_EDITOR
			for (const TObjectPtr<AActor>& Actor : World->PersistentLevel->Actors)
			{
				ALevelInstance* LI = Cast<ALevelInstance>(Actor.Get());
				if (LI != nullptr && LI->GetActorGuid() == TargetGuid)
				{
					Found = LI;
					break;
				}
			}
			FWorldPartitionReference TempRef;
			if (Found == nullptr && World->GetWorldPartition() != nullptr && World->GetWorldPartition()->IsInitialized())
			{
				TempRef = FWorldPartitionReference(World->GetWorldPartition(), TargetGuid);
				Found = Cast<ALevelInstance>(TempRef.GetActor());
			}
#endif
			if (Found == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-actor-not-found"), FString::Printf(TEXT("LevelInstance with GUID %s not found."), *GuidStr));
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("remove_level_instance"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetStringField(TEXT("actorGuid"), GuidStr);
#if WITH_EDITOR
			Result->SetStringField(TEXT("label"), Found->GetActorLabel(false));
#endif
			if (bDryRun)
			{
				Result->SetBoolField(TEXT("wouldRemove"), true);
				OutResult = Result;
				return true;
			}

			FScopedTransaction Transaction(NSLOCTEXT("UEAgentKit", "RemoveLevelInstance", "UEAgentKit: Remove Level Instance"));
			const bool bDestroyed = World->EditorDestroyActor(Found, /*bShouldModifyLevel=*/ true);
			if (!bDestroyed)
			{
				Transaction.Cancel();
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-remove-failed"), TEXT("EditorDestroyActor failed for target LevelInstance."));
			}
			Result->SetBoolField(TEXT("removed"), true);
			OutResult = Result;
			return true;
		}

		bool ConfigureHLODLayerObject(
			UHLODLayer* Layer,
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TArray<TSharedPtr<FJsonValue>>& OutChanges,
			int32& OutChangedCount,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			OutChangedCount = 0;
			if (Layer == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-not-found"), TEXT("UHLODLayer is null."));
			}

			// Validate layerType, parentLayer first.
			const bool bSetLayerType = Params->HasField(TEXT("layerType"));
			EHLODLayerType TargetType = EHLODLayerType::Instancing;
			if (bSetLayerType)
			{
				FString TypeStr;
				if (!Params->TryGetStringField(TEXT("layerType"), TypeStr) || !ParseHLODLayerType(TypeStr, TargetType))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("layerType must be Instancing, MeshMerge, MeshSimplify, MeshApproximate, or Custom."));
				}
			}

			const bool bSetParent = Params->HasField(TEXT("parentLayer"));
			UHLODLayer* TargetParent = nullptr;
			if (bSetParent)
			{
				if (!ResolveOptionalHLODLayer(Params->TryGetField(TEXT("parentLayer")), TargetParent, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
				if (TargetParent == Layer)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-parent-cycle"), TEXT("A UHLODLayer cannot be its own ParentLayer."));
				}
				if (TargetParent != nullptr)
				{
					TSet<const UHLODLayer*> Visited;
					Visited.Add(Layer);
					const UHLODLayer* Ancestor = TargetParent;
					int32 Hop = 0;
					while (Ancestor != nullptr && Hop++ < 64)
					{
						if (Visited.Contains(Ancestor))
						{
							return Fail(
								OutErrorCode,
								OutErrorMessage,
								TEXT("hlod-parent-cycle"),
								FString::Printf(
									TEXT("Setting parentLayer of '%s' to '%s' would create a cyclic ParentLayer chain."),
									*Layer->GetPathName(),
									*TargetParent->GetPathName()));
						}
						Visited.Add(Ancestor);
						Ancestor = Ancestor->GetParentLayer();
					}
				}
			}

#if WITH_EDITOR
			if (bSetLayerType)
			{
				const EHLODLayerType BeforeType = Layer->GetLayerType();
				const bool bChg = (BeforeType != TargetType);
				if (!bDryRun && bChg)
				{
					Layer->Modify();
					FProperty* LayerTypeProp = UHLODLayer::StaticClass()->FindPropertyByName(UHLODLayer::GetLayerTypePropertyName());
					if (LayerTypeProp != nullptr)
					{
						Layer->PreEditChange(LayerTypeProp);
					}
					Layer->SetLayerType(TargetType);
					if (LayerTypeProp != nullptr)
					{
						FPropertyChangedEvent Ev(LayerTypeProp, EPropertyChangeType::ValueSet);
						static_cast<UObject*>(Layer)->PostEditChangeProperty(Ev);
					}
					Layer->MarkPackageDirty();
				}
				if (bChg) ++OutChangedCount;
				TSharedRef<FJsonObject> Chg = MakeShared<FJsonObject>();
				Chg->SetStringField(TEXT("propertyPath"), TEXT("LayerType"));
				Chg->SetNumberField(TEXT("before"), static_cast<double>(BeforeType));
				Chg->SetNumberField(TEXT("after"), static_cast<double>(TargetType));
				Chg->SetBoolField(TEXT("changed"), bChg);
				OutChanges.Add(MakeShared<FJsonValueObject>(Chg));
			}

			// Other direct UHLODLayer properties via unified reflection map.
			TSharedPtr<FJsonObject> LayerProps = MakeShared<FJsonObject>();
			if (Params->HasField(TEXT("isSpatiallyLoaded")))
			{
				LayerProps->SetField(TEXT("bIsSpatiallyLoaded"), Params->TryGetField(TEXT("isSpatiallyLoaded")));
			}
			if (Params->HasField(TEXT("cellSize")))
			{
				LayerProps->SetField(TEXT("CellSize"), Params->TryGetField(TEXT("cellSize")));
			}
			if (Params->HasField(TEXT("loadingRange")))
			{
				LayerProps->SetField(TEXT("LoadingRange"), Params->TryGetField(TEXT("loadingRange")));
			}
			if (Params->HasField(TEXT("hlodBuilderClass")))
			{
				LayerProps->SetField(TEXT("HLODBuilderClass"), Params->TryGetField(TEXT("hlodBuilderClass")));
			}
			if (Params->HasField(TEXT("hlodActorClass")))
			{
				LayerProps->SetField(TEXT("HLODActorClass"), Params->TryGetField(TEXT("hlodActorClass")));
			}
			if (Params->HasField(TEXT("hlodModifierClass")))
			{
				LayerProps->SetField(TEXT("HLODModifierClass"), Params->TryGetField(TEXT("hlodModifierClass")));
			}
			if (!LayerProps->Values.IsEmpty())
			{
				int32 DirectChanged = 0;
				if (!ApplyPropertyMapToObject(Layer, LayerProps, bDryRun, OutChanges, DirectChanged, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
				OutChangedCount += DirectChanged;
			}

			if (bSetParent)
			{
				const UHLODLayer* BeforeParent = Layer->GetParentLayer();
				const FString BeforePath = BeforeParent != nullptr ? BeforeParent->GetPathName() : FString();
				const FString AfterPath = TargetParent != nullptr ? TargetParent->GetPathName() : FString();
				const bool bChg = !BeforePath.Equals(AfterPath, ESearchCase::CaseSensitive);
				if (!bDryRun && bChg)
				{
					Layer->Modify();
					Layer->SetParentLayer(TargetParent);
					if (FProperty* ParentProp = UHLODLayer::StaticClass()->FindPropertyByName(TEXT("ParentLayer")))
					{
						FPropertyChangedEvent Ev(ParentProp, EPropertyChangeType::ValueSet);
						static_cast<UObject*>(Layer)->PostEditChangeProperty(Ev);
					}
					Layer->MarkPackageDirty();
				}
				if (bChg) ++OutChangedCount;
				TSharedRef<FJsonObject> Chg = MakeShared<FJsonObject>();
				Chg->SetStringField(TEXT("propertyPath"), TEXT("ParentLayer"));
				Chg->SetStringField(TEXT("before"), BeforePath);
				Chg->SetStringField(TEXT("after"), AfterPath);
				Chg->SetBoolField(TEXT("changed"), bChg);
				OutChanges.Add(MakeShared<FJsonValueObject>(Chg));
			}

			// Optional HLODBuilderSettings property map (works for Instancing/MeshMerge/MeshSimplify/MeshApproximate/Custom).
			const TSharedPtr<FJsonObject>* BuilderSettingsProps = nullptr;
			if (Params->TryGetObjectField(TEXT("builderSettings"), BuilderSettingsProps)
				&& BuilderSettingsProps != nullptr && BuilderSettingsProps->IsValid() && !(*BuilderSettingsProps)->Values.IsEmpty())
			{
				UHLODBuilderSettings* SettingsObj = const_cast<UHLODBuilderSettings*>(Layer->GetHLODBuilderSettings());
				if (SettingsObj == nullptr)
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("hlod-builder-settings-unavailable"),
						TEXT("HLODLayer currently has no HLODBuilderSettings subobject (ensure LayerType is set and WorldPartitionHLODUtilities is enabled)."));
				}
				int32 BuilderChanged = 0;
				if (!ApplyPropertyMapToObject(SettingsObj, *BuilderSettingsProps, bDryRun, OutChanges, BuilderChanged, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
				OutChangedCount += BuilderChanged;
			}
#endif
			return true;
		}

		bool HandleManageHLODLayer(
			const FString& ActionName,
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString Mode = (ActionName == TEXT("configure_hlod_layer")) ? TEXT("configure") : TEXT("");
			Params->TryGetStringField(TEXT("mode"), Mode);
			if (Mode.IsEmpty())
			{
				Params->TryGetStringField(TEXT("subAction"), Mode);
			}
			if (Mode.IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("mode must be one of create, duplicate, configure, delete."));
			}

			FString AssetPathRaw;
			if (!Params->TryGetStringField(TEXT("assetPath"), AssetPathRaw) || AssetPathRaw.TrimStartAndEnd().IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("assetPath is required."));
			}
			FString PkgName, ObjPath, AssetName;
			if (!NormalizeGameAssetPath(AssetPathRaw, PkgName, ObjPath, AssetName))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ assetPath: %s"), *AssetPathRaw));
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), ActionName);
			Result->SetStringField(TEXT("mode"), Mode);
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("assetPath"), ObjPath);
			Result->SetStringField(TEXT("packageName"), PkgName);

			if (Mode.Equals(TEXT("create"), ESearchCase::IgnoreCase))
			{
				if (FPackageName::DoesPackageExist(PkgName) || StaticFindObject(UHLODLayer::StaticClass(), nullptr, *ObjPath) != nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-already-exists"), FString::Printf(TEXT("HLODLayer already exists: %s"), *ObjPath));
				}
				if (bDryRun)
				{
					Result->SetBoolField(TEXT("wouldCreate"), true);
					OutResult = Result;
					return true;
				}
				FScopedTransaction Transaction(NSLOCTEXT("UEAgentKit", "CreateHLODLayer", "UEAgentKit: Create HLOD Layer"));
				UPackage* NewPkg = CreatePackage(*PkgName);
				if (NewPkg == nullptr)
				{
					Transaction.Cancel();
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-create-package-failed"), FString::Printf(TEXT("Failed to create package: %s"), *PkgName));
				}
				UHLODLayer* NewLayer = NewObject<UHLODLayer>(NewPkg, *AssetName, RF_Public | RF_Standalone | RF_Transactional);
				if (NewLayer == nullptr)
				{
					Transaction.Cancel();
					return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-create-failed"), TEXT("Failed to allocate UHLODLayer."));
				}
				FAssetRegistryModule::AssetCreated(NewLayer);
				NewLayer->MarkPackageDirty();

				TArray<TSharedPtr<FJsonValue>> Changes;
				int32 ChangedCount = 0;
				if (!ConfigureHLODLayerObject(NewLayer, Params, false, Changes, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					Transaction.Cancel();
					return false;
				}
				Result->SetBoolField(TEXT("created"), true);
				Result->SetBoolField(TEXT("packageDirty"), NewPkg->IsDirty());
				Result->SetNumberField(TEXT("changedCount"), ChangedCount);
				Result->SetArrayField(TEXT("changes"), Changes);
				OutResult = Result;
				return true;
			}

			if (Mode.Equals(TEXT("duplicate"), ESearchCase::IgnoreCase))
			{
				FString SourceRaw;
				if (!Params->TryGetStringField(TEXT("sourceAssetPath"), SourceRaw) || SourceRaw.TrimStartAndEnd().IsEmpty())
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("sourceAssetPath is required for duplicate."));
				}
				FString SrcPkg, SrcObj, SrcName;
				if (!NormalizeGameAssetPath(SourceRaw, SrcPkg, SrcObj, SrcName))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ sourceAssetPath: %s"), *SourceRaw));
				}
				UHLODLayer* SrcLayer = LoadObject<UHLODLayer>(nullptr, *SrcObj);
				if (SrcLayer == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-not-found"), FString::Printf(TEXT("Source UHLODLayer not found: %s"), *SrcObj));
				}
				if (FPackageName::DoesPackageExist(PkgName) || StaticFindObject(UHLODLayer::StaticClass(), nullptr, *ObjPath) != nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-already-exists"), FString::Printf(TEXT("Destination HLODLayer already exists: %s"), *ObjPath));
				}
				if (bDryRun)
				{
					Result->SetStringField(TEXT("sourceAssetPath"), SrcObj);
					Result->SetBoolField(TEXT("wouldDuplicate"), true);
					OutResult = Result;
					return true;
				}

				FScopedTransaction Transaction(NSLOCTEXT("UEAgentKit", "DuplicateHLODLayer", "UEAgentKit: Duplicate HLOD Layer"));
				UPackage* NewPkg = CreatePackage(*PkgName);
				UHLODLayer* Duplicated = DuplicateObject<UHLODLayer>(SrcLayer, NewPkg, *AssetName);
				if (Duplicated == nullptr)
				{
					Transaction.Cancel();
					return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-duplicate-failed"), TEXT("Failed to duplicate UHLODLayer."));
				}
				Duplicated->SetFlags(RF_Public | RF_Standalone | RF_Transactional);
				FAssetRegistryModule::AssetCreated(Duplicated);
				Duplicated->MarkPackageDirty();

				TArray<TSharedPtr<FJsonValue>> Changes;
				int32 ChangedCount = 0;
				if (!ConfigureHLODLayerObject(Duplicated, Params, false, Changes, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					Transaction.Cancel();
					return false;
				}
				Result->SetStringField(TEXT("sourceAssetPath"), SrcObj);
				Result->SetBoolField(TEXT("duplicated"), true);
				Result->SetBoolField(TEXT("packageDirty"), NewPkg->IsDirty());
				Result->SetNumberField(TEXT("changedCount"), ChangedCount);
				Result->SetArrayField(TEXT("changes"), Changes);
				OutResult = Result;
				return true;
			}

			if (Mode.Equals(TEXT("configure"), ESearchCase::IgnoreCase))
			{
				UHLODLayer* Layer = LoadObject<UHLODLayer>(nullptr, *ObjPath);
				if (Layer == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-not-found"), FString::Printf(TEXT("UHLODLayer not found: %s"), *ObjPath));
				}
				TArray<TSharedPtr<FJsonValue>> Changes;
				int32 ChangedCount = 0;
				if (bDryRun)
				{
					if (!ConfigureHLODLayerObject(Layer, Params, true, Changes, ChangedCount, OutErrorCode, OutErrorMessage))
					{
						return false;
					}
				}
				else
				{
					FScopedTransaction Transaction(NSLOCTEXT("UEAgentKit", "ConfigureHLODLayer", "UEAgentKit: Configure HLOD Layer"));
					if (!ConfigureHLODLayerObject(Layer, Params, false, Changes, ChangedCount, OutErrorCode, OutErrorMessage))
					{
						Transaction.Cancel();
						return false;
					}
				}
				Result->SetBoolField(TEXT("packageDirty"), Layer->GetOutermost() != nullptr && Layer->GetOutermost()->IsDirty());
				Result->SetNumberField(TEXT("changedCount"), ChangedCount);
				Result->SetArrayField(TEXT("changes"), Changes);
				OutResult = Result;
				return true;
			}

			if (Mode.Equals(TEXT("delete"), ESearchCase::IgnoreCase))
			{
				UHLODLayer* Layer = LoadObject<UHLODLayer>(nullptr, *ObjPath);
				if (Layer == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-not-found"), FString::Printf(TEXT("UHLODLayer not found: %s"), *ObjPath));
				}
				bool bForce = false;
				Params->TryGetBoolField(TEXT("force"), bForce);

				FAssetRegistryModule& ARM = FModuleManager::LoadModuleChecked<FAssetRegistryModule>(TEXT("AssetRegistry"));
				TArray<FName> Referencers;
				ARM.Get().GetReferencers(FName(*PkgName), Referencers, UE::AssetRegistry::EDependencyCategory::Package);
				if (!Referencers.IsEmpty() && !bForce)
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("hlod-layer-referenced"),
						FString::Printf(TEXT("UHLODLayer '%s' has %d referencer(s); pass force=true to override."), *ObjPath, Referencers.Num()));
				}
				if (bDryRun)
				{
					Result->SetBoolField(TEXT("wouldDelete"), true);
					Result->SetNumberField(TEXT("referencerCount"), Referencers.Num());
					OutResult = Result;
					return true;
				}
				TArray<UObject*> ToDelete = { Layer };
				const int32 Deleted = ObjectTools::ForceDeleteObjects(ToDelete, /*ShowConfirmation=*/ false);
				if (Deleted <= 0)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-delete-failed"), FString::Printf(TEXT("Failed to delete UHLODLayer: %s"), *ObjPath));
				}
				Result->SetBoolField(TEXT("deleted"), true);
				OutResult = Result;
				return true;
			}

			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("world-invalid-parameters"),
				FString::Printf(TEXT("Unsupported manage_hlod_layer mode '%s'."), *Mode));
		}

		bool HandleBatchConfigureMaps(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			TArray<FString> TargetMapPaths;
			TSet<FString> SeenNormalizedPkgs;

			auto AddTargetMap = [&](const FString& RawPath) -> bool
			{
				FString Pkg, Obj, Name;
				if (!NormalizeGameAssetPath(RawPath, Pkg, Obj, Name))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-map-path"), FString::Printf(TEXT("Invalid /Game/ map path: %s"), *RawPath));
				}
				if (!SeenNormalizedPkgs.Contains(Pkg))
				{
					SeenNormalizedPkgs.Add(Pkg);
					TargetMapPaths.Add(Obj);
				}
				return true;
			};

			const TArray<TSharedPtr<FJsonValue>>* MapPathsArr = nullptr;
			if (Params->TryGetArrayField(TEXT("mapPaths"), MapPathsArr) && MapPathsArr != nullptr)
			{
				for (const TSharedPtr<FJsonValue>& V : *MapPathsArr)
				{
					if (!V.IsValid() || V->Type != EJson::String || !AddTargetMap(V->AsString()))
					{
						return false;
					}
				}
			}

			bool bDiscoverSublevels = false;
			Params->TryGetBoolField(TEXT("discoverSublevels"), bDiscoverSublevels);
			FString SourceMapPath;
			Params->TryGetStringField(TEXT("sourceMapPath"), SourceMapPath);
			FString PathPrefix;
			Params->TryGetStringField(TEXT("pathPrefix"), PathPrefix);

			if (bDiscoverSublevels)
			{
				UWorld* SourceWorld = nullptr;
				bool bIsCurr = false;
				bool bLoaded = false;
				if (!ResolveTargetWorld(SourceMapPath, SourceWorld, bIsCurr, bLoaded, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
				// Discover streaming sublevels.
				for (const ULevelStreaming* Streaming : SourceWorld->GetStreamingLevels())
				{
					if (Streaming == nullptr)
					{
						continue;
					}
					const FString Pkg = Streaming->GetWorldAssetPackageName();
					if (Pkg.StartsWith(TEXT("/Game/")) && (PathPrefix.IsEmpty() || Pkg.StartsWith(PathPrefix, ESearchCase::IgnoreCase)))
					{
						AddTargetMap(Pkg);
					}
				}
				// Discover loaded LevelInstances.
				if (SourceWorld->PersistentLevel != nullptr)
				{
					for (const TObjectPtr<AActor>& Actor : SourceWorld->PersistentLevel->Actors)
					{
						if (const ALevelInstance* LI = Cast<ALevelInstance>(Actor.Get()))
						{
							const FString ChildPath = LI->GetWorldAsset().ToSoftObjectPath().ToString();
							if (ChildPath.StartsWith(TEXT("/Game/")) && (PathPrefix.IsEmpty() || ChildPath.StartsWith(PathPrefix, ESearchCase::IgnoreCase)))
							{
								AddTargetMap(ChildPath);
							}
						}
					}
				}
				// Discover unloaded LevelInstance descriptors.
#if WITH_EDITOR
				if (UWorldPartition* WP = SourceWorld->GetWorldPartition())
				{
					if (WP->IsInitialized())
					{
						FWorldPartitionHelpers::ForEachActorDescInstance<ALevelInstance>(WP, [&](const FWorldPartitionActorDescInstance* DescInst)
						{
							if (DescInst != nullptr)
							{
								if (const FLevelInstanceActorDesc* LIDesc = static_cast<const FLevelInstanceActorDesc*>(DescInst->GetActorDesc()))
								{
									const FName ChildPkg = LIDesc->GetChildContainerPackage();
									if (!ChildPkg.IsNone())
									{
										const FString PkgStr = ChildPkg.ToString();
										if (PkgStr.StartsWith(TEXT("/Game/")) && (PathPrefix.IsEmpty() || PkgStr.StartsWith(PathPrefix, ESearchCase::IgnoreCase)))
										{
											AddTargetMap(PkgStr);
										}
									}
								}
							}
							return true;
						});
					}
				}
#endif
			}

			if (TargetMapPaths.IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("No target maps specified or discovered for batch_configure_maps."));
			}
			if (TargetMapPaths.Num() > MaxBatchMaps)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("world-limit-exceeded"),
					FString::Printf(TEXT("batch_configure_maps supports at most %d maps per call (matched %d)."), MaxBatchMaps, TargetMapPaths.Num()));
			}

			const TSharedPtr<FJsonObject>* WsProps = nullptr;
			const bool bHasWs = Params->TryGetObjectField(TEXT("worldSettings"), WsProps) && WsProps != nullptr && WsProps->IsValid();
			const TSharedPtr<FJsonObject>* WpCfg = nullptr;
			const bool bHasWp = Params->TryGetObjectField(TEXT("worldPartition"), WpCfg) && WpCfg != nullptr && WpCfg->IsValid();
			const TSharedPtr<FJsonObject>* LiCfg = nullptr;
			const bool bHasLi = Params->TryGetObjectField(TEXT("levelInstances"), LiCfg) && LiCfg != nullptr && LiCfg->IsValid();
			const TSharedPtr<FJsonObject>* LandProps = nullptr;
			const bool bHasLand = Params->TryGetObjectField(TEXT("landscapeHlod"), LandProps) && LandProps != nullptr && LandProps->IsValid();

			if (!bHasWs && !bHasWp && !bHasLi && !bHasLand)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("world-invalid-parameters"),
					TEXT("At least one rule block (worldSettings, worldPartition, levelInstances, or landscapeHlod) is required."));
			}

			bool bStopOnError = false;
			Params->TryGetBoolField(TEXT("stopOnError"), bStopOnError);

			TArray<TSharedPtr<FJsonValue>> MapReports;
			TSet<FString> AggregatedDirtyPackages;
			int32 SucceededMaps = 0;
			int32 ChangedMaps = 0;
			int32 FailedMaps = 0;

			TUniquePtr<FScopedTransaction> BatchTx;
			if (!bDryRun)
			{
				BatchTx = MakeUnique<FScopedTransaction>(NSLOCTEXT("UEAgentKit", "BatchConfigureMaps", "UEAgentKit: Batch Configure Maps"));
			}

			for (const FString& MapObjPath : TargetMapPaths)
			{
				TSharedRef<FJsonObject> MapReport = MakeShared<FJsonObject>();
				MapReport->SetStringField(TEXT("mapPath"), MapObjPath);

				UWorld* World = nullptr;
				bool bIsCurr = false;
				bool bLoaded = false;
				FString ErrCode, ErrMsg;
				if (!ResolveTargetWorld(MapObjPath, World, bIsCurr, bLoaded, ErrCode, ErrMsg))
				{
					++FailedMaps;
					MapReport->SetStringField(TEXT("status"), TEXT("error"));
					MapReport->SetStringField(TEXT("errorCode"), ErrCode);
					MapReport->SetStringField(TEXT("errorMessage"), ErrMsg);
					MapReports.Add(MakeShared<FJsonValueObject>(MapReport));
					if (bStopOnError)
					{
						if (BatchTx.IsValid()) BatchTx->Cancel();
						return Fail(OutErrorCode, OutErrorMessage, *ErrCode, ErrMsg);
					}
					continue;
				}

				TArray<TSharedPtr<FJsonValue>> MapChanges;
				int32 TotalChangesForMap = 0;
				bool bMapFailed = false;

				if (bHasWs && !bMapFailed)
				{
					int32 Chg = 0;
					if (!ApplySetWorldSettingsOnWorld(World, *WsProps, bDryRun, MapChanges, Chg, ErrCode, ErrMsg))
					{
						bMapFailed = true;
					}
					else
					{
						TotalChangesForMap += Chg;
					}
				}
				if (bHasWp && !bMapFailed)
				{
					int32 Chg = 0;
					if (!ApplyConfigureWorldPartitionOnWorld(World, *WpCfg, bDryRun, MapChanges, Chg, ErrCode, ErrMsg))
					{
						bMapFailed = true;
					}
					else
					{
						TotalChangesForMap += Chg;
					}
				}
				if (bHasLi && !bMapFailed)
				{
					TArray<TSharedPtr<FJsonValue>> LiReports;
					int32 Matched = 0, Chg = 0;
					if (!ApplyLevelInstanceEditsOnWorld(World, *LiCfg, bDryRun, LiReports, Matched, Chg, ErrCode, ErrMsg))
					{
						bMapFailed = true;
					}
					else
					{
						TotalChangesForMap += Chg;
						MapReport->SetNumberField(TEXT("levelInstancesMatched"), Matched);
						MapReport->SetNumberField(TEXT("levelInstancesChanged"), Chg);
						MapReport->SetArrayField(TEXT("levelInstanceReports"), LiReports);
					}
				}
				if (bHasLand && !bMapFailed && World->PersistentLevel != nullptr)
				{
					for (const TObjectPtr<AActor>& Actor : World->PersistentLevel->Actors)
					{
						if (Actor == nullptr || !Actor->GetClass()->GetName().Contains(TEXT("Landscape"))
							|| Actor->GetClass()->FindPropertyByName(TEXT("HLODTextureSizePolicy")) == nullptr)
						{
							continue;
						}
						int32 Chg = 0;
						if (!ApplyPropertyMapToObject(Actor.Get(), *LandProps, bDryRun, MapChanges, Chg, ErrCode, ErrMsg))
						{
							bMapFailed = true;
							break;
						}
						TotalChangesForMap += Chg;
					}
				}

				if (bMapFailed)
				{
					++FailedMaps;
					MapReport->SetStringField(TEXT("status"), TEXT("error"));
					MapReport->SetStringField(TEXT("errorCode"), ErrCode);
					MapReport->SetStringField(TEXT("errorMessage"), ErrMsg);
					MapReports.Add(MakeShared<FJsonValueObject>(MapReport));
					if (bStopOnError)
					{
						if (BatchTx.IsValid()) BatchTx->Cancel();
						return Fail(OutErrorCode, OutErrorMessage, *ErrCode, ErrMsg);
					}
					continue;
				}

				++SucceededMaps;
				if (TotalChangesForMap > 0)
				{
					++ChangedMaps;
				}
				MapReport->SetStringField(
					TEXT("status"),
					TotalChangesForMap > 0 ? (bDryRun ? TEXT("would_change") : TEXT("changed")) : TEXT("unchanged"));
				MapReport->SetNumberField(TEXT("changedCount"), TotalChangesForMap);
				MapReport->SetArrayField(TEXT("changes"), MapChanges);

				TArray<UPackage*> DirtyPkgs;
				CollectTargetWorldDirtyPackages(World, true, true, TSet<FGuid>(), DirtyPkgs);
				TArray<TSharedPtr<FJsonValue>> DirtyNames;
				for (UPackage* Pkg : DirtyPkgs)
				{
					DirtyNames.Add(MakeShared<FJsonValueString>(Pkg->GetName()));
					AggregatedDirtyPackages.Add(Pkg->GetName());
				}
				MapReport->SetArrayField(TEXT("dirtyPackages"), DirtyNames);
				MapReports.Add(MakeShared<FJsonValueObject>(MapReport));
			}

			TArray<FString> SortedDirty = AggregatedDirtyPackages.Array();
			SortedDirty.Sort();
			TArray<TSharedPtr<FJsonValue>> AggregatedDirtyValues;
			for (const FString& P : SortedDirty)
			{
				AggregatedDirtyValues.Add(MakeShared<FJsonValueString>(P));
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("batch_configure_maps"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetNumberField(TEXT("targetMapCount"), TargetMapPaths.Num());
			Result->SetNumberField(TEXT("succeededMapCount"), SucceededMaps);
			Result->SetNumberField(TEXT("changedMapCount"), ChangedMaps);
			Result->SetNumberField(TEXT("failedMapCount"), FailedMaps);
			Result->SetArrayField(TEXT("dirtyPackages"), AggregatedDirtyValues);
			Result->SetArrayField(TEXT("maps"), MapReports);
			OutResult = Result;
			return true;
		}

		bool DispatchWorldEdit(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			if (!CheckEditPreconditions(OutErrorCode, OutErrorMessage))
			{
				return false;
			}
			if (!Params.IsValid())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("Params must be a JSON object."));
			}
			FString Action;
			if (!Params->TryGetStringField(TEXT("action"), Action) || Action.IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("action is required."));
			}

			if (Action == TEXT("set_world_settings"))
			{
				return HandleSetWorldSettings(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
			}
			if (Action == TEXT("configure_world_partition"))
			{
				return HandleConfigureWorldPartition(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
			}
			if (Action == TEXT("edit_level_instance") || Action == TEXT("batch_edit_level_instances"))
			{
				return HandleEditLevelInstances(Action, Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
			}
			if (Action == TEXT("add_level_instance"))
			{
				return HandleAddLevelInstance(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
			}
			if (Action == TEXT("remove_level_instance"))
			{
				return HandleRemoveLevelInstance(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
			}
			if (Action == TEXT("manage_hlod_layer") || Action == TEXT("configure_hlod_layer"))
			{
				return HandleManageHLODLayer(Action, Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
			}
			if (Action == TEXT("batch_configure_maps"))
			{
				return HandleBatchConfigureMaps(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
			}

			bool bP0BHandled = false;
			const bool bP0BResult = UEAgentKitWorldEditActorsAndMaps::TryDispatchP0BEdit(
				Action,
				Params,
				bDryRun,
				OutResult,
				OutErrorCode,
				OutErrorMessage,
				bP0BHandled);
			if (bP0BHandled)
			{
				return bP0BResult;
			}

			return Fail(
				OutErrorCode,
				OutErrorMessage,
				TEXT("world-unsupported-action"),
				FString::Printf(TEXT("Unsupported world edit action '%s'."), *Action));
		}
	}

	bool TryPreviewWorldEdit(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		return DispatchWorldEdit(Params, /*bDryRun=*/ true, OutResult, OutErrorCode, OutErrorMessage);
	}

	bool TryApplyWorldEdit(
		const TSharedPtr<FJsonObject>& Params,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage)
	{
		return DispatchWorldEdit(Params, /*bDryRun=*/ false, OutResult, OutErrorCode, OutErrorMessage);
	}
}
