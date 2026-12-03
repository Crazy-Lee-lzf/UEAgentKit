#include "WorldEditActorsAndMaps.h"
#include "WorldEditCore.h"

#include "AssetRegistry/AssetRegistryModule.h"
#include "Camera/CameraActor.h"
#include "Components/ActorComponent.h"
#include "Components/MeshComponent.h"
#include "Components/PrimitiveComponent.h"
#include "Components/SceneComponent.h"
#include "Components/StaticMeshComponent.h"
#include "DataLayer/DataLayerEditorSubsystem.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Editor.h"
#include "EditorLevelUtils.h"
#include "Engine/DirectionalLight.h"
#include "Engine/Level.h"
#include "Engine/LevelStreaming.h"
#include "Engine/LevelStreamingAlwaysLoaded.h"
#include "Engine/LevelStreamingDynamic.h"
#include "Engine/PointLight.h"
#include "Engine/SpotLight.h"
#include "Engine/StaticMesh.h"
#include "Engine/StaticMeshActor.h"
#include "Engine/TriggerBox.h"
#include "Engine/World.h"
#include "FileHelpers.h"
#include "GameFramework/Actor.h"
#include "GameFramework/PlayerStart.h"
#include "HAL/FileManager.h"
#include "LevelEditorSubsystem.h"
#include "Materials/MaterialInterface.h"
#include "Misc/PackageName.h"
#include "ObjectTools.h"
#include "ScopedTransaction.h"
#include "UObject/Package.h"
#include "UObject/UObjectGlobals.h"
#include "UObject/UObjectIterator.h"
#include "WorldPartition/DataLayer/DataLayerAsset.h"
#include "WorldPartition/DataLayer/DataLayerInstance.h"
#include "WorldPartition/DataLayer/DataLayerInstanceWithAsset.h"
#include "WorldPartition/DataLayer/WorldDataLayers.h"
#include "WorldPartition/HLOD/HLODLayer.h"
#include "WorldPartition/RuntimeHashSet/WorldPartitionRuntimeHashSet.h"
#include "WorldPartition/WorldPartition.h"
#include "WorldPartition/WorldPartitionActorDescInstance.h"
#include "WorldPartition/WorldPartitionHandle.h"
#include "WorldPartition/WorldPartitionHelpers.h"

#define LOCTEXT_NAMESPACE "UEAgentKitWorldEditP0B"

namespace UEAgentKitWorldEditActorsAndMaps
{
	using namespace UEAgentKitWorldEdit;

	namespace
	{
		bool Fail(FString& OutCode, FString& OutMessage, const TCHAR* Code, const FString& Message)
		{
			OutCode = Code;
			OutMessage = Message;
			return false;
		}

		void ReadOptionalStringArray(const TSharedPtr<FJsonObject>& Obj, const TCHAR* FieldName, TArray<FString>& OutValues)
		{
			OutValues.Reset();
			if (!Obj.IsValid())
			{
				return;
			}
			const TArray<TSharedPtr<FJsonValue>>* Arr = nullptr;
			if (!Obj->TryGetArrayField(FieldName, Arr) || Arr == nullptr)
			{
				return;
			}
			for (const TSharedPtr<FJsonValue>& Val : *Arr)
			{
				if (Val.IsValid() && Val->Type == EJson::String)
				{
					const FString Str = Val->AsString().TrimStartAndEnd();
					if (!Str.IsEmpty())
					{
						OutValues.Add(Str);
					}
				}
			}
		}

		bool IsSafeReadableAssetPath(const FString& Path)
		{
			if (Path.IsEmpty() || Path.Len() > MaxAssetPathLength)
			{
				return false;
			}
			const bool bAllowedRoot =
				Path.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive) ||
				Path.StartsWith(TEXT("/Engine/"), ESearchCase::CaseSensitive);
			if (!bAllowedRoot)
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

		FString NormalizeObjectPathFlexible(const FString& RawPath)
		{
			const FString Trimmed = RawPath.TrimStartAndEnd();
			int32 LastSlash = INDEX_NONE;
			if (!Trimmed.FindLastChar(TEXT('/'), LastSlash) || LastSlash >= Trimmed.Len() - 1)
			{
				return Trimmed;
			}
			int32 DotIdx = INDEX_NONE;
			if (Trimmed.FindLastChar(TEXT('.'), DotIdx) && DotIdx > LastSlash)
			{
				return Trimmed;
			}
			const FString AssetName = Trimmed.Mid(LastSlash + 1);
			return Trimmed + TEXT(".") + AssetName;
		}

		int32 CountFilesInDirectories(const TArray<FString>& PackageDirPaths)
		{
			int32 Total = 0;
			for (const FString& PkgDir : PackageDirPaths)
			{
				FString DiskDir;
				if (FPackageName::TryConvertLongPackageNameToFilename(PkgDir, DiskDir) && IFileManager::Get().DirectoryExists(*DiskDir))
				{
					TArray<FString> FoundFiles;
					IFileManager::Get().FindFilesRecursive(FoundFiles, *DiskDir, TEXT("*.*"), /*Files=*/ true, /*Directories=*/ false);
					Total += FoundFiles.Num();
				}
			}
			return Total;
		}

		void CollectActiveEditorWorlds(UWorld* CurrentWorld, TSet<UWorld*>& OutActiveWorlds)
		{
			OutActiveWorlds.Reset();
			if (CurrentWorld == nullptr)
			{
				return;
			}
			OutActiveWorlds.Add(CurrentWorld);
			for (ULevelStreaming* Streaming : CurrentWorld->GetStreamingLevels())
			{
				if (Streaming != nullptr && Streaming->GetLoadedLevel() != nullptr)
				{
					if (UWorld* SubWorld = Cast<UWorld>(Streaming->GetLoadedLevel()->GetOuter()))
					{
						OutActiveWorlds.Add(SubWorld);
					}
				}
			}
		}

		bool CheckCurrentWorldDirtyGuard(
			const bool bAllowDiscardUnsaved,
			TArray<FString>& OutDirtyPackages,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			OutDirtyPackages.Reset();
			if (GEditor == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("live-editor-unavailable"), TEXT("Unreal Editor is unavailable."));
			}
			UWorld* CurrentWorld = GEditor->GetEditorWorldContext().World();
			TSet<UWorld*> ActiveWorlds;
			CollectActiveEditorWorlds(CurrentWorld, ActiveWorlds);

			TArray<FString> CurrentDirty;
			if (CurrentWorld != nullptr)
			{
				HasUnsavedDirtyWorldPackages(CurrentWorld, CurrentDirty);
				OutDirtyPackages.Append(CurrentDirty);
			}

			TArray<FString> InactiveDirtyWorlds;
			for (TObjectIterator<UWorld> It; It; ++It)
			{
				UWorld* Candidate = *It;
				if (Candidate == nullptr || ActiveWorlds.Contains(Candidate) || Candidate->IsTemplate()
					|| Candidate->WorldType == EWorldType::PIE || Candidate->GetPackage() == nullptr)
				{
					continue;
				}
				const FString CandPkg = Candidate->GetPackage()->GetName();
				if (!CandPkg.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive))
				{
					continue;
				}
				TArray<FString> CandDirty;
				if (HasUnsavedDirtyWorldPackages(Candidate, CandDirty))
				{
					InactiveDirtyWorlds.AddUnique(CandPkg);
					for (const FString& D : CandDirty)
					{
						OutDirtyPackages.AddUnique(D);
					}
				}
			}

			if (!OutDirtyPackages.IsEmpty() && !bAllowDiscardUnsaved)
			{
				if (!InactiveDirtyWorlds.IsEmpty() && CurrentDirty.IsEmpty())
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("world-dirty-unsaved-changes"),
						FString::Printf(
							TEXT("Background/inactive world(s) (%s) have %d unsaved dirty package(s) (e.g. %s). Save first via save_map(mapPaths=[...]) or pass allowDiscardCurrentUnsaved=true."),
							*FString::Join(InactiveDirtyWorlds, TEXT(", ")),
							OutDirtyPackages.Num(),
							*OutDirtyPackages[0]));
				}
				if (!InactiveDirtyWorlds.IsEmpty())
				{
					return Fail(
						OutErrorCode,
						OutErrorMessage,
						TEXT("world-dirty-unsaved-changes"),
						FString::Printf(
							TEXT("Current world and background world(s) (%s) have %d unsaved dirty package(s) (e.g. %s). Save first via save_map or pass allowDiscardCurrentUnsaved=true."),
							*FString::Join(InactiveDirtyWorlds, TEXT(", ")),
							OutDirtyPackages.Num(),
							*OutDirtyPackages[0]));
				}
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("world-dirty-unsaved-changes"),
					FString::Printf(
						TEXT("Current world has %d unsaved dirty package(s) (e.g. %s). Save first via save_map or pass allowDiscardCurrentUnsaved=true."),
						OutDirtyPackages.Num(),
						*OutDirtyPackages[0]));
			}
			return true;
		}

		// Detach non-current /Game/ worlds (e.g. loaded via StaticLoadObject with RF_Standalone by batch ops)
		// before a map transition so Unreal's EditorServer LoadMap/NewLevel cleanup never crashes on leaked worlds.
		void PrepareNonCurrentGameWorldsForMapTransition(const bool bAllowDiscardUnsaved)
		{
			if (GEditor == nullptr)
			{
				return;
			}
			UWorld* CurrentWorld = GEditor->GetEditorWorldContext().World();
			TSet<UWorld*> ActiveWorlds;
			CollectActiveEditorWorlds(CurrentWorld, ActiveWorlds);

			bool bDetachedAny = false;
			for (TObjectIterator<UWorld> It; It; ++It)
			{
				UWorld* Candidate = *It;
				if (Candidate == nullptr || ActiveWorlds.Contains(Candidate) || Candidate->IsTemplate()
					|| Candidate->WorldType == EWorldType::PIE || Candidate->GetPackage() == nullptr)
				{
					continue;
				}
				const FString CandPkg = Candidate->GetPackage()->GetName();
				if (!CandPkg.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive))
				{
					continue;
				}

				int32 Rel = 0, Skip = 0, Rem = 0;
				ReleasePinnedExternalActors(CandPkg, TSet<FGuid>(), /*bSkipDirty=*/ !bAllowDiscardUnsaved, Rel, Skip, Rem);

				if (bAllowDiscardUnsaved)
				{
					TArray<UPackage*> DirtyPkgs;
					CollectTargetWorldDirtyPackages(Candidate, true, true, TSet<FGuid>(), DirtyPkgs);
					for (UPackage* DirtyPkg : DirtyPkgs)
					{
						if (DirtyPkg != nullptr)
						{
							DirtyPkg->SetDirtyFlag(false);
						}
					}
				}

				if (Candidate->HasAnyFlags(RF_Standalone)
					|| (Candidate->GetWorldPartition() != nullptr && Candidate->GetWorldPartition()->IsInitialized()))
				{
					DetachInactiveGameWorldForGC(Candidate);
					bDetachedAny = true;
				}
			}

			if (bDetachedAny)
			{
				CollectGarbage(GARBAGE_COLLECTION_KEEPFLAGS);
			}
		}

		UClass* ResolveActorClass(const FString& RawClassSpec, FString& OutError)
		{
			const FString Spec = RawClassSpec.TrimStartAndEnd();
			if (Spec.IsEmpty())
			{
				OutError = TEXT("actorClass is required.");
				return nullptr;
			}

			if (Spec.Equals(TEXT("StaticMeshActor"), ESearchCase::IgnoreCase)) { return AStaticMeshActor::StaticClass(); }
			if (Spec.Equals(TEXT("PointLight"), ESearchCase::IgnoreCase)) { return APointLight::StaticClass(); }
			if (Spec.Equals(TEXT("SpotLight"), ESearchCase::IgnoreCase)) { return ASpotLight::StaticClass(); }
			if (Spec.Equals(TEXT("DirectionalLight"), ESearchCase::IgnoreCase)) { return ADirectionalLight::StaticClass(); }
			if (Spec.Equals(TEXT("PlayerStart"), ESearchCase::IgnoreCase)) { return APlayerStart::StaticClass(); }
			if (Spec.Equals(TEXT("CameraActor"), ESearchCase::IgnoreCase)) { return ACameraActor::StaticClass(); }
			if (Spec.Equals(TEXT("TriggerBox"), ESearchCase::IgnoreCase)) { return ATriggerBox::StaticClass(); }
			if (Spec.Equals(TEXT("Actor"), ESearchCase::IgnoreCase) || Spec.Equals(TEXT("EmptyActor"), ESearchCase::IgnoreCase))
			{
				return AActor::StaticClass();
			}

			UClass* Resolved = nullptr;
			if (Spec.StartsWith(TEXT("/Script/"), ESearchCase::CaseSensitive)
				|| Spec.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive)
				|| Spec.StartsWith(TEXT("/Engine/"), ESearchCase::CaseSensitive))
			{
				if (Spec.Contains(TEXT("\\")) || Spec.Contains(TEXT("..")) || Spec.Contains(TEXT(":")))
				{
					OutError = FString::Printf(TEXT("Invalid actorClass path: %s"), *Spec);
					return nullptr;
				}
				Resolved = FindObject<UClass>(nullptr, *Spec);
				if (Resolved == nullptr)
				{
					Resolved = LoadObject<UClass>(nullptr, *Spec);
				}
				// Also support passing a Blueprint asset path without _C suffix (e.g. /Game/BP_Foo -> /Game/BP_Foo.BP_Foo_C)
				if (Resolved == nullptr && Spec.StartsWith(TEXT("/Game/"), ESearchCase::CaseSensitive) && !Spec.EndsWith(TEXT("_C")))
				{
					FString Pkg, Obj, Name;
					if (NormalizeGameAssetPath(Spec, Pkg, Obj, Name))
					{
						const FString GeneratedClassPath = Obj + TEXT("_C");
						Resolved = LoadObject<UClass>(nullptr, *GeneratedClassPath);
					}
				}
			}
			else
			{
				Resolved = FindFirstObject<UClass>(*Spec, EFindFirstObjectOptions::NativeFirst);
			}

			if (Resolved == nullptr)
			{
				OutError = FString::Printf(TEXT("Actor class '%s' could not be found or loaded."), *Spec);
				return nullptr;
			}
			if (!Resolved->IsChildOf(AActor::StaticClass()))
			{
				OutError = FString::Printf(TEXT("Class '%s' is not an AActor subclass."), *Resolved->GetPathName());
				return nullptr;
			}
			if (Resolved->HasAnyClassFlags(CLASS_Abstract | CLASS_Deprecated | CLASS_NewerVersionExists))
			{
				OutError = FString::Printf(TEXT("Actor class '%s' is abstract or deprecated and cannot be spawned."), *Resolved->GetPathName());
				return nullptr;
			}
			return Resolved;
		}

		bool ApplyPropertyMapToUObject(
			UObject* TargetObj,
			const TSharedPtr<FJsonObject>& PropsMap,
			const bool bDryRun,
			TArray<TSharedPtr<FJsonValue>>& OutChanges,
			int32& OutChangedCount,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			if (TargetObj == nullptr || !PropsMap.IsValid() || PropsMap->Values.IsEmpty())
			{
				return true;
			}
			if (PropsMap->Values.Num() > MaxPropertyUpdates)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-limit-exceeded"), FString::Printf(TEXT("At most %d properties per object update."), MaxPropertyUpdates));
			}

			struct FPendingProp
			{
				FString Path;
				FResolvedPropertyTarget Target;
				TSharedPtr<FJsonValue> NewValue;
				TSharedPtr<FJsonValue> OldValue;
			};
			TArray<FPendingProp> Pending;
			for (const TPair<FString, TSharedPtr<FJsonValue>>& Pair : PropsMap->Values)
			{
				FResolvedPropertyTarget Resolved;
				FString Err;
				if (!ResolveObjectPropertyPath(TargetObj, Pair.Key, Resolved, Err))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-property-not-found"), Err);
				}
				if (!ValidateReflectedPropertyValue(Resolved.Property, Pair.Value, Err))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-property-value"), Err);
				}
				TSharedPtr<FJsonValue> OldVal;
				ExportReflectedPropertyValue(Resolved.Property, Resolved.ValueAddress, OldVal, Err);
				Pending.Add({ Pair.Key, Resolved, Pair.Value, OldVal });
			}

			if (!bDryRun)
			{
				TargetObj->Modify();
			}

			for (FPendingProp& Item : Pending)
			{
				FString Err;
				if (!bDryRun)
				{
					Item.Target.OwnerObject->Modify();
					Item.Target.OwnerObject->PreEditChange(Item.Target.Property);
					if (!ImportReflectedPropertyValue(Item.Target.Property, Item.Target.ValueAddress, Item.NewValue, Err))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-property-apply-failed"), Err);
					}
					FPropertyChangedEvent ChangeEvent(Item.Target.Property, EPropertyChangeType::ValueSet);
					Item.Target.OwnerObject->PostEditChangeProperty(ChangeEvent);
					Item.Target.OwnerObject->MarkPackageDirty();
				}
				++OutChangedCount;

				TSharedRef<FJsonObject> Chg = MakeShared<FJsonObject>();
				Chg->SetStringField(TEXT("object"), TargetObj->GetName());
				Chg->SetStringField(TEXT("propertyPath"), Item.Path);
				if (Item.OldValue.IsValid()) { Chg->SetField(TEXT("before"), Item.OldValue); }
				if (Item.NewValue.IsValid()) { Chg->SetField(TEXT("after"), Item.NewValue); }
				Chg->SetBoolField(TEXT("changed"), true);
				OutChanges.Add(MakeShared<FJsonValueObject>(Chg));
			}

			if (!bDryRun)
			{
				TargetObj->MarkPackageDirty();
			}
			return true;
		}

		bool ParseHLODBatchingPolicy(const FString& PolicyStr, EHLODBatchingPolicy& OutPolicy)
		{
			const UEnum* EnumObj = StaticEnum<EHLODBatchingPolicy>();
			if (EnumObj == nullptr)
			{
				return false;
			}
			const int64 Val = EnumObj->GetValueByNameString(PolicyStr);
			if (Val != INDEX_NONE)
			{
				OutPolicy = static_cast<EHLODBatchingPolicy>(Val);
				return true;
			}
			for (int32 i = 0; i < EnumObj->NumEnums() - 1; ++i)
			{
				if (EnumObj->GetDisplayNameTextByIndex(i).ToString().Equals(PolicyStr, ESearchCase::IgnoreCase))
				{
					OutPolicy = static_cast<EHLODBatchingPolicy>(EnumObj->GetValueByIndex(i));
					return true;
				}
			}
			return false;
		}

		bool ApplyActorEditSpec(
			UWorld* World,
			AActor* Actor,
			const TSharedPtr<FJsonObject>& EditSpec,
			const bool bDryRun,
			TArray<TSharedPtr<FJsonValue>>& OutChanges,
			int32& OutChangedCount,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			if (World == nullptr || Actor == nullptr || !EditSpec.IsValid())
			{
				return true;
			}

			auto RecordChange = [&](const FString& Field, const FString& Before, const FString& After, bool bChanged)
			{
				if (bChanged) { ++OutChangedCount; }
				TSharedRef<FJsonObject> Obj = MakeShared<FJsonObject>();
				Obj->SetStringField(TEXT("field"), Field);
				Obj->SetStringField(TEXT("before"), Before);
				Obj->SetStringField(TEXT("after"), After);
				Obj->SetBoolField(TEXT("changed"), bChanged);
				OutChanges.Add(MakeShared<FJsonValueObject>(Obj));
			};

			// 1. Transform (absolute or partial override) & transformDelta
			const TSharedPtr<FJsonObject>* TransformObj = nullptr;
			if (EditSpec->TryGetObjectField(TEXT("transform"), TransformObj) && TransformObj != nullptr && TransformObj->IsValid())
			{
				const FTransform BeforeTf = Actor->GetActorTransform();
				FTransform NewTf = BeforeTf;
				bool bAnyTf = false;
				FString TfErr;
				if (!ParseTransformJson(*TransformObj, NewTf, bAnyTf, TfErr))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TfErr);
				}
				if (bAnyTf)
				{
					const bool bChanged = !BeforeTf.Equals(NewTf, 1e-3);
					if (!bDryRun && bChanged)
					{
						Actor->Modify();
						if (USceneComponent* Root = Actor->GetRootComponent())
						{
							Root->Modify();
						}
						Actor->SetActorTransform(NewTf, /*bSweep=*/ false, nullptr, ETeleportType::TeleportPhysics);
						Actor->MarkPackageDirty();
					}
					RecordChange(TEXT("transform"), BeforeTf.ToString(), NewTf.ToString(), bChanged);
				}
			}

			const TSharedPtr<FJsonObject>* DeltaObj = nullptr;
			if (EditSpec->TryGetObjectField(TEXT("transformDelta"), DeltaObj) && DeltaObj != nullptr && DeltaObj->IsValid())
			{
				const FTransform BeforeTf = Actor->GetActorTransform();
				FTransform NewTf = BeforeTf;
				bool bAnyDelta = false;
				FString Err;
				const TSharedPtr<FJsonObject>* LocD = nullptr;
				if ((*DeltaObj)->TryGetObjectField(TEXT("location"), LocD) && LocD != nullptr && LocD->IsValid())
				{
					FVector DeltaLoc = FVector::ZeroVector;
					if (!ParseVectorJson(*LocD, DeltaLoc, Err)) { return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), Err); }
					NewTf.AddToTranslation(DeltaLoc);
					bAnyDelta = true;
				}
				const TSharedPtr<FJsonObject>* RotD = nullptr;
				if ((*DeltaObj)->TryGetObjectField(TEXT("rotation"), RotD) && RotD != nullptr && RotD->IsValid())
				{
					double P = 0.0, Y = 0.0, R = 0.0;
					(*RotD)->TryGetNumberField(TEXT("pitch"), P);
					(*RotD)->TryGetNumberField(TEXT("yaw"), Y);
					(*RotD)->TryGetNumberField(TEXT("roll"), R);
					const FRotator NewRot = BeforeTf.Rotator() + FRotator(P, Y, R);
					NewTf.SetRotation(FQuat(NewRot));
					bAnyDelta = true;
				}
				const TSharedPtr<FJsonObject>* ScaleD = nullptr;
				if ((*DeltaObj)->TryGetObjectField(TEXT("scale"), ScaleD) && ScaleD != nullptr && ScaleD->IsValid())
				{
					FVector ScaleMul = FVector::OneVector;
					if (!ParseVectorJson(*ScaleD, ScaleMul, Err)) { return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), Err); }
					NewTf.SetScale3D(BeforeTf.GetScale3D() * ScaleMul);
					bAnyDelta = true;
				}
				if (bAnyDelta)
				{
					const bool bChanged = !BeforeTf.Equals(NewTf, 1e-3);
					if (!bDryRun && bChanged)
					{
						Actor->Modify();
						if (USceneComponent* Root = Actor->GetRootComponent()) { Root->Modify(); }
						Actor->SetActorTransform(NewTf, false, nullptr, ETeleportType::TeleportPhysics);
						Actor->MarkPackageDirty();
					}
					RecordChange(TEXT("transformDelta"), BeforeTf.ToString(), NewTf.ToString(), bChanged);
				}
			}

			// 2. Label, FolderPath, Tags
#if WITH_EDITOR
			FString NewLabel;
			if (EditSpec->TryGetStringField(TEXT("label"), NewLabel) && !NewLabel.IsEmpty())
			{
				const FString BeforeLabel = Actor->GetActorLabel(false);
				const bool bChanged = !BeforeLabel.Equals(NewLabel, ESearchCase::CaseSensitive);
				if (!bDryRun && bChanged)
				{
					Actor->Modify();
					Actor->SetActorLabel(NewLabel);
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("label"), BeforeLabel, NewLabel, bChanged);
			}

			FString NewFolder;
			if (EditSpec->TryGetStringField(TEXT("folderPath"), NewFolder))
			{
				const FString BeforeFolder = Actor->GetFolderPath().ToString();
				const bool bChanged = !BeforeFolder.Equals(NewFolder, ESearchCase::CaseSensitive);
				if (!bDryRun && bChanged)
				{
					Actor->Modify();
					Actor->SetFolderPath(NewFolder.IsEmpty() ? NAME_None : FName(*NewFolder));
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("folderPath"), BeforeFolder, NewFolder, bChanged);
			}
#endif
			const TArray<TSharedPtr<FJsonValue>>* TagsArr = nullptr;
			if (EditSpec->TryGetArrayField(TEXT("tags"), TagsArr) && TagsArr != nullptr)
			{
				TArray<FName> NewTags;
				for (const TSharedPtr<FJsonValue>& V : *TagsArr)
				{
					if (V.IsValid() && V->Type == EJson::String && !V->AsString().IsEmpty())
					{
						NewTags.Add(FName(*V->AsString()));
					}
				}
				const bool bChanged = (Actor->Tags != NewTags);
				if (!bDryRun && bChanged)
				{
					Actor->Modify();
					Actor->Tags = NewTags;
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("tags"), FString::Printf(TEXT("%d tags"), Actor->Tags.Num()), FString::Printf(TEXT("%d tags"), NewTags.Num()), bChanged);
			}

			// 3. StaticMesh & Materials on primary UStaticMeshComponent / UMeshComponent
			if (EditSpec->HasField(TEXT("staticMesh")))
			{
				UStaticMeshComponent* SmComp = Actor->FindComponentByClass<UStaticMeshComponent>();
				if (SmComp == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-component-not-found"), FString::Printf(TEXT("Actor '%s' has no UStaticMeshComponent."), *Actor->GetName()));
				}
				UStaticMesh* TargetMesh = nullptr;
				const TSharedPtr<FJsonValue> MeshVal = EditSpec->TryGetField(TEXT("staticMesh"));
				if (MeshVal.IsValid() && MeshVal->Type == EJson::String && !MeshVal->AsString().TrimStartAndEnd().IsEmpty())
				{
					const FString RawPath = MeshVal->AsString().TrimStartAndEnd();
					if (!IsSafeReadableAssetPath(RawPath))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid staticMesh path: %s"), *RawPath));
					}
					const FString ObjPath = NormalizeObjectPathFlexible(RawPath);
					TargetMesh = LoadObject<UStaticMesh>(nullptr, *ObjPath);
					if (TargetMesh == nullptr)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("asset-not-found"), FString::Printf(TEXT("StaticMesh not found: %s"), *ObjPath));
					}
				}
				const UStaticMesh* BeforeMesh = SmComp->GetStaticMesh();
				const bool bChanged = (BeforeMesh != TargetMesh);
				if (!bDryRun && bChanged)
				{
					Actor->Modify();
					SmComp->Modify();
					SmComp->SetStaticMesh(TargetMesh);
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("staticMesh"), BeforeMesh ? BeforeMesh->GetPathName() : FString(), TargetMesh ? TargetMesh->GetPathName() : FString(), bChanged);
			}

			const TArray<TSharedPtr<FJsonValue>>* MatArr = nullptr;
			if (EditSpec->TryGetArrayField(TEXT("materials"), MatArr) && MatArr != nullptr && !MatArr->IsEmpty())
			{
				UMeshComponent* MeshComp = Actor->FindComponentByClass<UMeshComponent>();
				if (MeshComp == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-component-not-found"), FString::Printf(TEXT("Actor '%s' has no UMeshComponent."), *Actor->GetName()));
				}
				for (const TSharedPtr<FJsonValue>& EntryVal : *MatArr)
				{
					if (!EntryVal.IsValid() || EntryVal->Type != EJson::Object)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("materials entries must be objects with {slotIndex, materialPath}."));
					}
					const TSharedPtr<FJsonObject> MatObj = EntryVal->AsObject();
					double SlotD = 0.0;
					if (!MatObj->TryGetNumberField(TEXT("slotIndex"), SlotD) || SlotD < 0.0 || SlotD > 64.0)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("materials[].slotIndex must be between 0 and 64."));
					}
					const int32 SlotIdx = static_cast<int32>(SlotD);
					UMaterialInterface* TargetMat = nullptr;
					FString RawMatPath;
					if (MatObj->TryGetStringField(TEXT("materialPath"), RawMatPath) && !RawMatPath.TrimStartAndEnd().IsEmpty())
					{
						RawMatPath = RawMatPath.TrimStartAndEnd();
						if (!IsSafeReadableAssetPath(RawMatPath))
						{
							return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid materialPath: %s"), *RawMatPath));
						}
						const FString ObjPath = NormalizeObjectPathFlexible(RawMatPath);
						TargetMat = LoadObject<UMaterialInterface>(nullptr, *ObjPath);
						if (TargetMat == nullptr)
						{
							return Fail(OutErrorCode, OutErrorMessage, TEXT("asset-not-found"), FString::Printf(TEXT("MaterialInterface not found: %s"), *ObjPath));
						}
					}
					const UMaterialInterface* BeforeMat = MeshComp->GetMaterial(SlotIdx);
					const bool bChanged = (BeforeMat != TargetMat);
					if (!bDryRun && bChanged)
					{
						Actor->Modify();
						MeshComp->Modify();
						MeshComp->SetMaterial(SlotIdx, TargetMat);
						Actor->MarkPackageDirty();
					}
					RecordChange(
						FString::Printf(TEXT("materials[%d]"), SlotIdx),
						BeforeMat ? BeforeMat->GetPathName() : FString(),
						TargetMat ? TargetMat->GetPathName() : FString(),
						bChanged);
				}
			}

			// 4. World Partition & HLOD fields
#if WITH_EDITOR
			bool bNewSpatial = false;
			if (EditSpec->TryGetBoolField(TEXT("isSpatiallyLoaded"), bNewSpatial))
			{
				const bool bBefore = Actor->GetIsSpatiallyLoaded();
				const bool bChanged = (bBefore != bNewSpatial);
				if (!bDryRun && bChanged)
				{
					Actor->Modify();
					Actor->SetIsSpatiallyLoaded(bNewSpatial);
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("isSpatiallyLoaded"), bBefore ? TEXT("true") : TEXT("false"), bNewSpatial ? TEXT("true") : TEXT("false"), bChanged);
			}

			FString NewGrid;
			if (EditSpec->TryGetStringField(TEXT("runtimeGrid"), NewGrid))
			{
				const FString BeforeGrid = Actor->GetRuntimeGrid().ToString();
				const FName TargetGrid = (NewGrid.IsEmpty() || NewGrid.Equals(TEXT("None"), ESearchCase::IgnoreCase)) ? NAME_None : FName(*NewGrid);
				const bool bChanged = (Actor->GetRuntimeGrid() != TargetGrid);
				if (!bDryRun && bChanged)
				{
					Actor->Modify();
					Actor->SetRuntimeGrid(TargetGrid);
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("runtimeGrid"), BeforeGrid, TargetGrid.ToString(), bChanged);
			}

			if (EditSpec->HasField(TEXT("hlodLayer")))
			{
				UHLODLayer* TargetLayer = nullptr;
				const TSharedPtr<FJsonValue> HVal = EditSpec->TryGetField(TEXT("hlodLayer"));
				if (HVal.IsValid() && HVal->Type == EJson::String && !HVal->AsString().TrimStartAndEnd().IsEmpty())
				{
					FString Pkg, Obj, Name;
					if (!NormalizeGameAssetPath(HVal->AsString(), Pkg, Obj, Name))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ hlodLayer path: %s"), *HVal->AsString()));
					}
					TargetLayer = LoadObject<UHLODLayer>(nullptr, *Obj);
					if (TargetLayer == nullptr)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("hlod-layer-not-found"), FString::Printf(TEXT("HLODLayer not found: %s"), *Obj));
					}
				}
				const UHLODLayer* BeforeLayer = Actor->GetHLODLayer();
				const bool bChanged = (BeforeLayer != TargetLayer);
				if (!bDryRun && bChanged)
				{
					Actor->Modify();
					Actor->SetHLODLayer(TargetLayer);
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("hlodLayer"), BeforeLayer ? BeforeLayer->GetPathName() : FString(), TargetLayer ? TargetLayer->GetPathName() : FString(), bChanged);
			}

			bool bNewIncludeHlod = false;
			if (EditSpec->TryGetBoolField(TEXT("includeInHLOD"), bNewIncludeHlod))
			{
				bool bApplyToComps = true;
				EditSpec->TryGetBoolField(TEXT("applyHlodToComponents"), bApplyToComps);
				const bool bBefore = (Actor->bEnableAutoLODGeneration != 0);
				bool bChanged = (bBefore != bNewIncludeHlod);
				if (!bDryRun)
				{
					if (bChanged)
					{
						Actor->Modify();
						Actor->bEnableAutoLODGeneration = bNewIncludeHlod ? 1 : 0;
					}
					if (bApplyToComps)
					{
						TArray<UPrimitiveComponent*> PrimComps;
						Actor->GetComponents(PrimComps);
						for (UPrimitiveComponent* PC : PrimComps)
						{
							if (PC != nullptr && (PC->bEnableAutoLODGeneration != 0) != bNewIncludeHlod)
							{
								PC->Modify();
								PC->bEnableAutoLODGeneration = bNewIncludeHlod ? 1 : 0;
								bChanged = true;
							}
						}
					}
					if (bChanged)
					{
						Actor->MarkPackageDirty();
					}
				}
				RecordChange(TEXT("includeInHLOD"), bBefore ? TEXT("true") : TEXT("false"), bNewIncludeHlod ? TEXT("true") : TEXT("false"), bChanged);
			}

			FString PolicyStr;
			if (EditSpec->TryGetStringField(TEXT("hlodBatchingPolicy"), PolicyStr) && !PolicyStr.IsEmpty())
			{
				EHLODBatchingPolicy TargetPolicy = EHLODBatchingPolicy::None;
				if (!ParseHLODBatchingPolicy(PolicyStr, TargetPolicy))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid hlodBatchingPolicy: %s"), *PolicyStr));
				}
				TArray<UPrimitiveComponent*> PrimComps;
				Actor->GetComponents(PrimComps);
				bool bChanged = false;
				for (UPrimitiveComponent* PC : PrimComps)
				{
					if (PC != nullptr && PC->HLODBatchingPolicy != TargetPolicy)
					{
						bChanged = true;
						if (!bDryRun)
						{
							PC->Modify();
							PC->HLODBatchingPolicy = TargetPolicy;
						}
					}
				}
				if (!bDryRun && bChanged)
				{
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("hlodBatchingPolicy"), TEXT("<components>"), PolicyStr, bChanged);
			}

			// 5. DataLayer assignments (addDataLayers / removeDataLayers / dataLayers)
			TArray<FString> AddDls, ExtraDls, RemoveDls;
			ReadOptionalStringArray(EditSpec, TEXT("addDataLayers"), AddDls);
			ReadOptionalStringArray(EditSpec, TEXT("dataLayers"), ExtraDls);
			for (const FString& D : ExtraDls)
			{
				AddDls.AddUnique(D);
			}
			ReadOptionalStringArray(EditSpec, TEXT("removeDataLayers"), RemoveDls);
			for (const FString& DlId : AddDls)
			{
				UDataLayerInstance* Inst = ResolveDataLayerInstance(World, DlId);
				if (Inst == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-not-found"), FString::Printf(TEXT("DataLayer '%s' not found in world."), *DlId));
				}
				const bool bAlready = Actor->GetDataLayerInstancesForLevel().Contains(Inst);
				if (!bDryRun && !bAlready)
				{
					Actor->Modify();
					Actor->AddDataLayer(Inst);
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("addDataLayer"), bAlready ? TEXT("present") : TEXT("absent"), Inst->GetDataLayerShortName(), !bAlready);
			}
			for (const FString& DlId : RemoveDls)
			{
				UDataLayerInstance* Inst = ResolveDataLayerInstance(World, DlId);
				if (Inst == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-not-found"), FString::Printf(TEXT("DataLayer '%s' not found in world."), *DlId));
				}
				const bool bAlready = Actor->GetDataLayerInstancesForLevel().Contains(Inst);
				if (!bDryRun && bAlready)
				{
					Actor->Modify();
					Actor->RemoveDataLayer(Inst);
					Actor->MarkPackageDirty();
				}
				RecordChange(TEXT("removeDataLayer"), bAlready ? TEXT("present") : TEXT("absent"), Inst->GetDataLayerShortName(), bAlready);
			}
#endif

			// 6. Actor reflected properties
			const TSharedPtr<FJsonObject>* ActorProps = nullptr;
			if (EditSpec->TryGetObjectField(TEXT("properties"), ActorProps) && ActorProps != nullptr && ActorProps->IsValid())
			{
				if (!ApplyPropertyMapToUObject(Actor, *ActorProps, bDryRun, OutChanges, OutChangedCount, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
			}

			// 7. Component-specific updates
			const TArray<TSharedPtr<FJsonValue>>* CompEdits = nullptr;
			if (EditSpec->TryGetArrayField(TEXT("componentProperties"), CompEdits) && CompEdits != nullptr)
			{
				TArray<UActorComponent*> AllComps;
				Actor->GetComponents(AllComps);

				for (const TSharedPtr<FJsonValue>& EntryVal : *CompEdits)
				{
					if (!EntryVal.IsValid() || EntryVal->Type != EJson::Object)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("componentProperties entries must be objects with componentName."));
					}
					const TSharedPtr<FJsonObject> CompObj = EntryVal->AsObject();
					FString CompName;
					if (!CompObj->TryGetStringField(TEXT("componentName"), CompName) || CompName.IsEmpty())
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("componentProperties[].componentName is required."));
					}
					UActorComponent* FoundComp = nullptr;
					for (UActorComponent* C : AllComps)
					{
						if (C != nullptr && C->GetName().Equals(CompName, ESearchCase::IgnoreCase))
						{
							FoundComp = C;
							break;
						}
					}
					if (FoundComp == nullptr)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-component-not-found"), FString::Printf(TEXT("Component '%s' not found on actor '%s'."), *CompName, *Actor->GetName()));
					}

					const TSharedPtr<FJsonObject>* RelTfObj = nullptr;
					if (CompObj->TryGetObjectField(TEXT("relativeTransform"), RelTfObj) && RelTfObj != nullptr && RelTfObj->IsValid())
					{
						USceneComponent* SceneComp = Cast<USceneComponent>(FoundComp);
						if (SceneComp == nullptr)
						{
							return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Component '%s' is not a USceneComponent."), *CompName));
						}
						const FTransform BeforeTf = SceneComp->GetRelativeTransform();
						FTransform NewTf = BeforeTf;
						bool bAny = false;
						FString Err;
						if (!ParseTransformJson(*RelTfObj, NewTf, bAny, Err))
						{
							return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), Err);
						}
						if (bAny)
						{
							const bool bChanged = !BeforeTf.Equals(NewTf, 1e-3);
							if (!bDryRun && bChanged)
							{
								SceneComp->Modify();
								SceneComp->SetRelativeTransform(NewTf);
								Actor->MarkPackageDirty();
							}
							RecordChange(CompName + TEXT(".relativeTransform"), BeforeTf.ToString(), NewTf.ToString(), bChanged);
						}
					}

					const TSharedPtr<FJsonObject>* SubProps = nullptr;
					if (CompObj->TryGetObjectField(TEXT("properties"), SubProps) && SubProps != nullptr && SubProps->IsValid())
					{
						if (!ApplyPropertyMapToUObject(FoundComp, *SubProps, bDryRun, OutChanges, OutChangedCount, OutErrorCode, OutErrorMessage))
						{
							return false;
						}
						if (!bDryRun)
						{
							Actor->MarkPackageDirty();
						}
					}
				}
			}

			return true;
		}

		// =========================================================================
		// 1. Map Lifecycle Handlers
		// =========================================================================

		bool HandleCreateMap(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString RawMapPath, TemplateMapPath;
			bool bWorldPartition = false;
			bool bAllowDiscard = false;
			bool bOpenAfterCreate = true;

			if (!Params->TryGetStringField(TEXT("mapPath"), RawMapPath) || RawMapPath.TrimStartAndEnd().IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("mapPath is required."));
			}
			Params->TryGetBoolField(TEXT("worldPartition"), bWorldPartition);
			Params->TryGetStringField(TEXT("templateMapPath"), TemplateMapPath);
			Params->TryGetBoolField(TEXT("allowDiscardCurrentUnsaved"), bAllowDiscard);
			Params->TryGetBoolField(TEXT("openAfterCreate"), bOpenAfterCreate);

			FString DestPkg, DestObj, DestAsset;
			if (!NormalizeGameAssetPath(RawMapPath, DestPkg, DestObj, DestAsset))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ mapPath: %s"), *RawMapPath));
			}

			if (FPackageName::DoesPackageExist(DestPkg))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-already-exists"), FString::Printf(TEXT("Map already exists on disk: %s"), *DestPkg));
			}

			FString TemplateObjPath;
			if (!TemplateMapPath.TrimStartAndEnd().IsEmpty())
			{
				TemplateMapPath = TemplateMapPath.TrimStartAndEnd();
				if (!IsAllowedTemplateMapPath(TemplateMapPath))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("templateMapPath must be under /Game/ or /Engine/Maps/Templates/."));
				}
				TemplateObjPath = NormalizeObjectPathFlexible(TemplateMapPath);
				const FString TemplatePkg = FPackageName::ObjectPathToPackageName(TemplateObjPath);
				if (!FPackageName::DoesPackageExist(TemplatePkg))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-not-found"), FString::Printf(TEXT("Template map does not exist: %s"), *TemplatePkg));
				}
			}

			TArray<FString> CurrentDirty;
			if (!CheckCurrentWorldDirtyGuard(bAllowDiscard, CurrentDirty, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("create_map"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetStringField(TEXT("mapPath"), DestPkg);
			Result->SetStringField(TEXT("objectPath"), DestObj);
			Result->SetBoolField(TEXT("worldPartition"), bWorldPartition);
			Result->SetStringField(TEXT("templateMapPath"), TemplateObjPath);

			if (bDryRun)
			{
				Result->SetBoolField(TEXT("created"), false);
				Result->SetNumberField(TEXT("currentWorldDirtyPackageCount"), CurrentDirty.Num());
				OutResult = Result;
				return true;
			}

			ULevelEditorSubsystem* LevelSub = GEditor->GetEditorSubsystem<ULevelEditorSubsystem>();
			if (LevelSub == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("live-editor-unavailable"), TEXT("ULevelEditorSubsystem is unavailable."));
			}

			FString PrevWorldPkg;
			if (UWorld* PrevWorld = GEditor->GetEditorWorldContext().World())
			{
				if (PrevWorld->GetPackage() != nullptr && PrevWorld->GetPackage()->GetName().StartsWith(TEXT("/Game/")))
				{
					PrevWorldPkg = PrevWorld->GetPackage()->GetName();
				}
			}

			PrepareNonCurrentGameWorldsForMapTransition(bAllowDiscard);

			const bool bOk = !TemplateObjPath.IsEmpty()
				? LevelSub->NewLevelFromTemplate(DestPkg, TemplateObjPath)
				: LevelSub->NewLevel(DestPkg, bWorldPartition);

			if (!bOk)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-create-failed"), FString::Printf(TEXT("Failed to create map '%s'."), *DestPkg));
			}

			UWorld* CreatedWorld = GEditor->GetEditorWorldContext().World();
			const bool bIsActualWP = CreatedWorld != nullptr && CreatedWorld->GetWorldPartition() != nullptr;
			Result->SetBoolField(TEXT("created"), true);
			Result->SetBoolField(TEXT("saved"), true);
			Result->SetBoolField(TEXT("isWorldPartition"), bIsActualWP);
			Result->SetNumberField(TEXT("externalActorFileCount"), CountFilesInDirectories(ULevel::GetExternalActorsPaths(DestPkg)));
			Result->SetNumberField(TEXT("externalObjectFileCount"), CountFilesInDirectories(ULevel::GetExternalObjectsPaths(DestPkg)));

			if (!bOpenAfterCreate && !PrevWorldPkg.IsEmpty())
			{
				LevelSub->LoadLevel(PrevWorldPkg);
				Result->SetStringField(TEXT("restoredPreviousMap"), PrevWorldPkg);
			}

			OutResult = Result;
			return true;
		}

		bool HandleDuplicateMap(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString RawSource, RawDest;
			bool bDuplicateHlodLayers = false;
			bool bAllowDiscard = false;
			bool bOpenAfterDuplicate = true;

			if (!Params->TryGetStringField(TEXT("sourceMapPath"), RawSource) || RawSource.TrimStartAndEnd().IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("sourceMapPath is required."));
			}
			if (!Params->TryGetStringField(TEXT("destMapPath"), RawDest) || RawDest.TrimStartAndEnd().IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("destMapPath is required."));
			}
			Params->TryGetBoolField(TEXT("duplicateHlodLayers"), bDuplicateHlodLayers);
			Params->TryGetBoolField(TEXT("allowDiscardCurrentUnsaved"), bAllowDiscard);
			Params->TryGetBoolField(TEXT("openAfterDuplicate"), bOpenAfterDuplicate);

			FString SrcPkg, SrcObj, SrcAsset;
			if (!NormalizeGameAssetPath(RawSource, SrcPkg, SrcObj, SrcAsset))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ sourceMapPath: %s"), *RawSource));
			}
			FString DestPkg, DestObj, DestAsset;
			if (!NormalizeGameAssetPath(RawDest, DestPkg, DestObj, DestAsset))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ destMapPath: %s"), *RawDest));
			}
			if (SrcPkg.Equals(DestPkg, ESearchCase::IgnoreCase))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("sourceMapPath and destMapPath must be different."));
			}
			if (!FPackageName::DoesPackageExist(SrcPkg))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-not-found"), FString::Printf(TEXT("Source map does not exist on disk: %s"), *SrcPkg));
			}
			if (FPackageName::DoesPackageExist(DestPkg))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-already-exists"), FString::Printf(TEXT("Destination map already exists: %s"), *DestPkg));
			}

			TArray<FString> CurrentDirty;
			if (!CheckCurrentWorldDirtyGuard(bAllowDiscard, CurrentDirty, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			const int32 SourceExtActors = CountFilesInDirectories(ULevel::GetExternalActorsPaths(SrcPkg));
			const int32 SourceExtObjects = CountFilesInDirectories(ULevel::GetExternalObjectsPaths(SrcPkg));

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("duplicate_map"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetStringField(TEXT("sourceMapPath"), SrcPkg);
			Result->SetStringField(TEXT("destMapPath"), DestPkg);
			Result->SetBoolField(TEXT("duplicateHlodLayers"), bDuplicateHlodLayers);
			Result->SetNumberField(TEXT("sourceExternalActorFileCount"), SourceExtActors);
			Result->SetNumberField(TEXT("sourceExternalObjectFileCount"), SourceExtObjects);

			if (bDryRun)
			{
				Result->SetBoolField(TEXT("duplicated"), false);
				OutResult = Result;
				return true;
			}

			ULevelEditorSubsystem* LevelSub = GEditor->GetEditorSubsystem<ULevelEditorSubsystem>();
			if (LevelSub == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("live-editor-unavailable"), TEXT("ULevelEditorSubsystem is unavailable."));
			}

			FString PrevWorldPkg;
			if (UWorld* PrevWorld = GEditor->GetEditorWorldContext().World())
			{
				if (PrevWorld->GetPackage() != nullptr && PrevWorld->GetPackage()->GetName().StartsWith(TEXT("/Game/")))
				{
					PrevWorldPkg = PrevWorld->GetPackage()->GetName();
				}
			}

			// Capture source world HLODLayer configuration before NewLevelFromTemplate so we can enforce
			// duplicateHlodLayers=false (UE 5.7 NewLevelFromTemplate auto-clones HLODLayers in DestFolder)
			// and avoid double-cloning when duplicateHlodLayers=true.
			FString SourceDefaultHlodPath;
			TMap<FName, TMap<FName, TArray<FString>>> SourceSetupHlodPaths;
			const FString DestFolder = FPackageName::GetLongPackagePath(DestPkg);
			TSet<FString> PreExistingDestHlodPackages;
#if WITH_EDITOR
			{
				IAssetRegistry& AR = FModuleManager::LoadModuleChecked<FAssetRegistryModule>(TEXT("AssetRegistry")).Get();
				TArray<FAssetData> ExistingAssets;
				AR.GetAssetsByPath(FName(*DestFolder), ExistingAssets, /*bRecursive=*/ true);
				for (const FAssetData& AD : ExistingAssets)
				{
					if (AD.AssetClassPath == UHLODLayer::StaticClass()->GetClassPathName())
					{
						PreExistingDestHlodPackages.Add(AD.PackageName.ToString());
					}
				}

				UWorld* SrcWorldForRead = nullptr;
				bool bLoadedSrcTemp = false;
				if (UWorld* CurW = GEditor->GetEditorWorldContext().World())
				{
					if (CurW->GetPackage() != nullptr && CurW->GetPackage()->GetName().Equals(SrcPkg, ESearchCase::IgnoreCase))
					{
						SrcWorldForRead = CurW;
					}
				}
				if (SrcWorldForRead == nullptr)
				{
					if (UPackage* ExistingSrcPkg = FindPackage(nullptr, *SrcPkg))
					{
						SrcWorldForRead = UWorld::FindWorldInPackage(ExistingSrcPkg);
					}
				}
				if (SrcWorldForRead == nullptr)
				{
					SrcWorldForRead = LoadObject<UWorld>(nullptr, *SrcObj);
					bLoadedSrcTemp = (SrcWorldForRead != nullptr);
				}
				if (SrcWorldForRead != nullptr && SrcWorldForRead->GetWorldPartition() != nullptr)
				{
					UWorldPartition* SrcWP = SrcWorldForRead->GetWorldPartition();
					if (UHLODLayer* SrcDef = SrcWP->GetDefaultHLODLayer())
					{
						SourceDefaultHlodPath = SrcDef->GetPathName();
					}
					if (UWorldPartitionRuntimeHashSet* SrcHS = Cast<UWorldPartitionRuntimeHashSet>(SrcWP->RuntimeHash))
					{
						if (const FArrayProperty* PartProp = FindFProperty<FArrayProperty>(UWorldPartitionRuntimeHashSet::StaticClass(), TEXT("RuntimePartitions")))
						{
							const TArray<FRuntimePartitionDesc>* SrcParts = PartProp->ContainerPtrToValuePtr<TArray<FRuntimePartitionDesc>>(SrcHS);
							if (SrcParts != nullptr)
							{
								for (const FRuntimePartitionDesc& PartDesc : *SrcParts)
								{
									TMap<FName, TArray<FString>>& SetupMap = SourceSetupHlodPaths.FindOrAdd(PartDesc.Name);
									for (const FRuntimePartitionHLODSetup& Setup : PartDesc.HLODSetups)
									{
										TArray<FString>& LayerList = SetupMap.FindOrAdd(Setup.Name);
										for (const TObjectPtr<const UHLODLayer>& L : Setup.HLODLayers)
										{
											if (L != nullptr)
											{
												LayerList.Add(L->GetPathName());
											}
										}
									}
								}
							}
						}
					}
				}
				if (bLoadedSrcTemp && SrcWorldForRead != nullptr)
				{
					DetachInactiveGameWorldForGC(SrcWorldForRead);
				}
			}
#endif

			PrepareNonCurrentGameWorldsForMapTransition(bAllowDiscard);

			// NewLevelFromTemplate loads Source as template (migrating all OFPA External Actors/Objects) and saves cleanly to DestPkg.
			if (!LevelSub->NewLevelFromTemplate(DestPkg, SrcObj))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-duplicate-failed"), FString::Printf(TEXT("Failed to duplicate map '%s' to '%s'."), *SrcPkg, *DestPkg));
			}

			UWorld* DupWorld = GEditor->GetEditorWorldContext().World();
			FString FinalDefaultHlod;
#if WITH_EDITOR
			if (DupWorld != nullptr && DupWorld->GetWorldPartition() != nullptr)
			{
				UWorldPartition* WP = DupWorld->GetWorldPartition();
				UHLODLayer* CurDefault = WP->GetDefaultHLODLayer();
				if (bDuplicateHlodLayers && CurDefault != nullptr)
				{
					const bool bAlreadyAutoCloned = !SourceDefaultHlodPath.IsEmpty()
						&& !CurDefault->GetPathName().Equals(SourceDefaultHlodPath, ESearchCase::IgnoreCase)
						&& CurDefault->GetPackage() != nullptr
						&& CurDefault->GetPackage()->GetName().StartsWith(DestFolder + TEXT("/"), ESearchCase::IgnoreCase);

					UHLODLayer* TargetCloned = CurDefault;
					if (!bAlreadyAutoCloned)
					{
						UHLODLayer* Cloned = UHLODLayer::DuplicateHLODLayersSetup(CurDefault, DestFolder, DestAsset + TEXT("_"));
						if (Cloned != nullptr)
						{
							WP->SetDefaultHLODLayer(Cloned);
							DupWorld->MarkPackageDirty();
							TargetCloned = Cloned;
						}
					}
					TArray<UPackage*> PkgsToSave;
					PkgsToSave.Add(DupWorld->GetPackage());
					UHLODLayer* Iter = TargetCloned;
					int32 Guard = 0;
					while (Iter != nullptr && Guard++ < 16)
					{
						if (UPackage* LPkg = Iter->GetPackage())
						{
							PkgsToSave.AddUnique(LPkg);
						}
						Iter = Iter->GetParentLayer();
					}
					UEditorLoadingAndSavingUtils::SavePackages(PkgsToSave, /*bOnlyDirty=*/ false);
					CurDefault = TargetCloned;
				}
				else if (!bDuplicateHlodLayers)
				{
					// Restore source HLOD layers if NewLevelFromTemplate auto-cloned them into DestFolder,
					// then clean up any unwanted newly created HLODLayer assets.
					TSet<UHLODLayer*> AutoClonedLayers;
					auto CollectAutoClonedChain = [&](const UHLODLayer* Layer)
					{
						const UHLODLayer* Iter = Layer;
						int32 Guard = 0;
						while (Iter != nullptr && Guard++ < 16)
						{
							UPackage* LPkg = Iter->GetPackage();
							if (LPkg != nullptr)
							{
								const FString LPkgName = LPkg->GetName();
								if (LPkgName.StartsWith(DestFolder + TEXT("/"), ESearchCase::IgnoreCase)
									&& !PreExistingDestHlodPackages.Contains(LPkgName))
								{
									AutoClonedLayers.Add(const_cast<UHLODLayer*>(Iter));
								}
							}
							Iter = Iter->GetParentLayer();
						}
					};

					bool bRestoredAny = false;
					if (!SourceDefaultHlodPath.IsEmpty()
						&& (CurDefault == nullptr || !CurDefault->GetPathName().Equals(SourceDefaultHlodPath, ESearchCase::IgnoreCase)))
					{
						CollectAutoClonedChain(CurDefault);
						if (UHLODLayer* SrcDefLayer = LoadObject<UHLODLayer>(nullptr, *SourceDefaultHlodPath))
						{
							WP->SetDefaultHLODLayer(SrcDefLayer);
							CurDefault = SrcDefLayer;
							bRestoredAny = true;
						}
					}

					if (UWorldPartitionRuntimeHashSet* DupHS = Cast<UWorldPartitionRuntimeHashSet>(WP->RuntimeHash))
					{
						if (FArrayProperty* PartProp = FindFProperty<FArrayProperty>(UWorldPartitionRuntimeHashSet::StaticClass(), TEXT("RuntimePartitions")))
						{
							TArray<FRuntimePartitionDesc>* DupParts = PartProp->ContainerPtrToValuePtr<TArray<FRuntimePartitionDesc>>(DupHS);
							if (DupParts != nullptr)
							{
								for (FRuntimePartitionDesc& PartDesc : *DupParts)
								{
									if (const TMap<FName, TArray<FString>>* SetupMap = SourceSetupHlodPaths.Find(PartDesc.Name))
									{
										for (FRuntimePartitionHLODSetup& Setup : PartDesc.HLODSetups)
										{
											if (const TArray<FString>* SrcLayers = SetupMap->Find(Setup.Name))
											{
												for (const TObjectPtr<const UHLODLayer>& CurL : Setup.HLODLayers)
												{
													CollectAutoClonedChain(CurL);
												}
												TArray<TObjectPtr<const UHLODLayer>> RestoredLayers;
												for (const FString& SrcLPath : *SrcLayers)
												{
													if (UHLODLayer* LoadedL = LoadObject<UHLODLayer>(nullptr, *SrcLPath))
													{
														RestoredLayers.Add(LoadedL);
													}
												}
												if (RestoredLayers.Num() == SrcLayers->Num())
												{
													Setup.HLODLayers = MoveTemp(RestoredLayers);
													bRestoredAny = true;
												}
											}
										}
									}
								}
							}
						}
					}

					if (bRestoredAny)
					{
						DupWorld->MarkPackageDirty();
						TArray<UPackage*> PkgsToSave;
						PkgsToSave.Add(DupWorld->GetPackage());
						UEditorLoadingAndSavingUtils::SavePackages(PkgsToSave, /*bOnlyDirty=*/ false);
					}

					if (!AutoClonedLayers.IsEmpty())
					{
						TArray<UObject*> ObjsToDelete;
						TArray<FString> FilesToDelete;
						for (UHLODLayer* ClonedL : AutoClonedLayers)
						{
							if (ClonedL != nullptr)
							{
								ObjsToDelete.Add(ClonedL);
								if (UPackage* LPkg = ClonedL->GetPackage())
								{
									FString FilePath;
									if (FPackageName::TryConvertLongPackageNameToFilename(LPkg->GetName(), FilePath, FPackageName::GetAssetPackageExtension()))
									{
										FilesToDelete.AddUnique(FilePath);
									}
								}
							}
						}
						ObjectTools::ForceDeleteObjects(ObjsToDelete, /*bShowConfirmation=*/ false);
						for (const FString& F : FilesToDelete)
						{
							if (IFileManager::Get().FileExists(*F))
							{
								IFileManager::Get().Delete(*F, false, true);
							}
						}
					}
				}
				FinalDefaultHlod = CurDefault != nullptr ? CurDefault->GetPathName() : FString();
			}
#endif
			Result->SetBoolField(TEXT("duplicated"), true);
			Result->SetBoolField(TEXT("saved"), true);
			Result->SetStringField(TEXT("defaultHLODLayer"), FinalDefaultHlod);
			Result->SetNumberField(TEXT("destExternalActorFileCount"), CountFilesInDirectories(ULevel::GetExternalActorsPaths(DestPkg)));
			Result->SetNumberField(TEXT("destExternalObjectFileCount"), CountFilesInDirectories(ULevel::GetExternalObjectsPaths(DestPkg)));

			if (!bOpenAfterDuplicate && !PrevWorldPkg.IsEmpty())
			{
				LevelSub->LoadLevel(PrevWorldPkg);
				Result->SetStringField(TEXT("restoredPreviousMap"), PrevWorldPkg);
			}

			OutResult = Result;
			return true;
		}

		bool HandleOpenMap(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString RawMapPath;
			bool bAllowDiscard = false;
			if (!Params->TryGetStringField(TEXT("mapPath"), RawMapPath) || RawMapPath.TrimStartAndEnd().IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("mapPath is required."));
			}
			Params->TryGetBoolField(TEXT("allowDiscardCurrentUnsaved"), bAllowDiscard);

			FString Pkg, Obj, Asset;
			if (!NormalizeGameAssetPath(RawMapPath, Pkg, Obj, Asset))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ mapPath: %s"), *RawMapPath));
			}
			if (!FPackageName::DoesPackageExist(Pkg))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-not-found"), FString::Printf(TEXT("Map does not exist on disk: %s"), *Pkg));
			}

			TArray<FString> CurrentDirty;
			if (!CheckCurrentWorldDirtyGuard(bAllowDiscard, CurrentDirty, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("open_map"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetStringField(TEXT("mapPath"), Pkg);

			if (bDryRun)
			{
				Result->SetBoolField(TEXT("opened"), false);
				Result->SetNumberField(TEXT("currentWorldDirtyPackageCount"), CurrentDirty.Num());
				OutResult = Result;
				return true;
			}

			ULevelEditorSubsystem* LevelSub = GEditor->GetEditorSubsystem<ULevelEditorSubsystem>();
			if (LevelSub == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("live-editor-unavailable"), TEXT("ULevelEditorSubsystem is unavailable."));
			}
			PrepareNonCurrentGameWorldsForMapTransition(bAllowDiscard);
			if (!LevelSub->LoadLevel(Pkg))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-open-failed"), FString::Printf(TEXT("Failed to open map '%s'."), *Pkg));
			}

			UWorld* NewWorld = GEditor->GetEditorWorldContext().World();
			Result->SetBoolField(TEXT("opened"), true);
			Result->SetStringField(TEXT("worldPath"), NewWorld != nullptr ? NewWorld->GetPathName() : FString());
			Result->SetBoolField(TEXT("isWorldPartition"), NewWorld != nullptr && NewWorld->GetWorldPartition() != nullptr);
			OutResult = Result;
			return true;
		}

		bool HandleCloseMap(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString SublevelPath;
			bool bAllowDiscard = false;
			Params->TryGetStringField(TEXT("sublevelPath"), SublevelPath);
			Params->TryGetBoolField(TEXT("allowDiscardCurrentUnsaved"), bAllowDiscard);

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("close_map"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);

			if (!SublevelPath.TrimStartAndEnd().IsEmpty())
			{
				FString SubPkg, SubObj, SubAsset;
				if (!NormalizeGameAssetPath(SublevelPath, SubPkg, SubObj, SubAsset))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ sublevelPath: %s"), *SublevelPath));
				}
				UWorld* World = GEditor->GetEditorWorldContext().World();
				if (World == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("live-editor-unavailable"), TEXT("No active editor world."));
				}
				ULevelStreaming* TargetStreaming = nullptr;
				for (ULevelStreaming* S : World->GetStreamingLevels())
				{
					if (S != nullptr && S->GetWorldAssetPackageName().Equals(SubPkg, ESearchCase::IgnoreCase))
					{
						TargetStreaming = S;
						break;
					}
				}
				if (TargetStreaming == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("sublevel-not-found"), FString::Printf(TEXT("Streaming sublevel '%s' not found in current world."), *SubPkg));
				}
				Result->SetStringField(TEXT("sublevelPath"), SubPkg);
				if (!bDryRun)
				{
					TargetStreaming->SetShouldBeLoaded(false);
					TargetStreaming->SetShouldBeVisible(false);
					World->FlushLevelStreaming();
				}
				Result->SetBoolField(TEXT("unloaded"), !bDryRun);
				OutResult = Result;
				return true;
			}

			TArray<FString> CurrentDirty;
			if (!CheckCurrentWorldDirtyGuard(bAllowDiscard, CurrentDirty, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			UWorld* PrevWorld = GEditor->GetEditorWorldContext().World();
			const FString PrevPkg = (PrevWorld != nullptr && PrevWorld->GetPackage() != nullptr) ? PrevWorld->GetPackage()->GetName() : FString();
			Result->SetStringField(TEXT("previousMapPath"), PrevPkg);

			if (bDryRun)
			{
				Result->SetBoolField(TEXT("closed"), false);
				OutResult = Result;
				return true;
			}

			int32 Rel = 0, Skip = 0, Rem = 0;
			ReleasePinnedExternalActors(PrevPkg, TSet<FGuid>(), /*bSkipDirty=*/ !bAllowDiscard, Rel, Skip, Rem);
			PrepareNonCurrentGameWorldsForMapTransition(bAllowDiscard);
			UWorld* EmptyWorld = GEditor->NewMap(/*bIsPartitionedWorld=*/ false);
			Result->SetBoolField(TEXT("closed"), EmptyWorld != nullptr);
			Result->SetNumberField(TEXT("releasedPinnedActorCount"), Rel);
			Result->SetStringField(TEXT("currentWorldPath"), EmptyWorld != nullptr ? EmptyWorld->GetPathName() : FString());
			OutResult = Result;
			return true;
		}

		bool HandleReleaseExternalActors(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			bool bForceReleaseDirty = false;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			Params->TryGetBoolField(TEXT("forceReleaseDirty"), bForceReleaseDirty);

			TSet<FGuid> FilterGuids;
			TArray<FString> GuidStrings;
			ReadOptionalStringArray(Params, TEXT("actorGuids"), GuidStrings);
			for (const FString& GStr : GuidStrings)
			{
				FGuid G;
				if (!FGuid::Parse(GStr, G))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid actorGuid: %s"), *GStr));
				}
				FilterGuids.Add(G);
			}

			FString WorldPkg;
			if (!MapPath.IsEmpty())
			{
				FString Obj, Asset;
				if (!NormalizeGameAssetPath(MapPath, WorldPkg, Obj, Asset))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid mapPath: %s"), *MapPath));
				}
			}
			else if (UWorld* CurWorld = GEditor->GetEditorWorldContext().World())
			{
				if (CurWorld->GetPackage() != nullptr)
				{
					WorldPkg = CurWorld->GetPackage()->GetName();
				}
			}

			TArray<FGuid> CurrentPinned;
			GetPinnedExternalActorGuids(WorldPkg, CurrentPinned);

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("release_external_actors"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetStringField(TEXT("worldPackage"), WorldPkg);
			Result->SetNumberField(TEXT("pinnedBeforeCount"), CurrentPinned.Num());

			if (bDryRun)
			{
				Result->SetNumberField(TEXT("releasedCount"), 0);
				OutResult = Result;
				return true;
			}

			int32 Released = 0, SkippedDirty = 0, Remaining = 0;
			ReleasePinnedExternalActors(WorldPkg, FilterGuids, /*bSkipDirty=*/ !bForceReleaseDirty, Released, SkippedDirty, Remaining);
			Result->SetNumberField(TEXT("releasedCount"), Released);
			Result->SetNumberField(TEXT("skippedDirtyCount"), SkippedDirty);
			Result->SetNumberField(TEXT("remainingPinnedCount"), Remaining);
			OutResult = Result;
			return true;
		}

		// =========================================================================
		// 2. Actor & Component CRUD / Batch Handlers
		// =========================================================================

		bool HandleSpawnActor(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath, ClassSpec, SublevelPath;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			Params->TryGetStringField(TEXT("actorClass"), ClassSpec);
			Params->TryGetStringField(TEXT("sublevelPath"), SublevelPath);

			FString ClassErr;
			UClass* ActorClass = ResolveActorClass(ClassSpec, ClassErr);
			if (ActorClass == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), ClassErr);
			}

			FTransform SpawnTransform = FTransform::Identity;
			const TSharedPtr<FJsonObject>* TfObj = nullptr;
			if (Params->TryGetObjectField(TEXT("transform"), TfObj) && TfObj != nullptr && TfObj->IsValid())
			{
				bool bAny = false;
				FString TfErr;
				if (!ParseTransformJson(*TfObj, SpawnTransform, bAny, TfErr))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TfErr);
				}
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false, bLoaded = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoaded, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			ULevel* TargetLevel = World->PersistentLevel;
			if (!SublevelPath.TrimStartAndEnd().IsEmpty())
			{
				FString SubPkg, SubObj, SubAsset;
				if (!NormalizeGameAssetPath(SublevelPath, SubPkg, SubObj, SubAsset))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid sublevelPath: %s"), *SublevelPath));
				}
				TargetLevel = nullptr;
				for (ULevelStreaming* S : World->GetStreamingLevels())
				{
					if (S != nullptr && S->GetWorldAssetPackageName().Equals(SubPkg, ESearchCase::IgnoreCase))
					{
						TargetLevel = S->GetLoadedLevel();
						break;
					}
				}
				if (TargetLevel == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("sublevel-not-found"), FString::Printf(TEXT("Loaded streaming sublevel '%s' not found."), *SubPkg));
				}
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("spawn_actor"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetStringField(TEXT("actorClass"), ActorClass->GetPathName());
			Result->SetObjectField(TEXT("transform"), ExportTransformJson(SpawnTransform));

			if (bDryRun)
			{
				Result->SetBoolField(TEXT("spawned"), false);
				OutResult = Result;
				return true;
			}

			FScopedTransaction Transaction(LOCTEXT("SpawnActor", "UEAgentKit: Spawn Actor"));
			FActorSpawnParameters SpawnParams;
			SpawnParams.OverrideLevel = TargetLevel;
			SpawnParams.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
			SpawnParams.ObjectFlags = RF_Transactional;

			AActor* Spawned = World->SpawnActor<AActor>(ActorClass, SpawnTransform, SpawnParams);
			if (Spawned == nullptr)
			{
				Transaction.Cancel();
				return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-spawn-failed"), FString::Printf(TEXT("Failed to spawn actor of class '%s'."), *ActorClass->GetPathName()));
			}

			TArray<TSharedPtr<FJsonValue>> FieldChanges;
			int32 ChangedCount = 0;
			// Create a copy of Params without "transform" (already applied at spawn) to apply remaining fields.
			TSharedPtr<FJsonObject> PostSpawnSpec = MakeShared<FJsonObject>();
			for (const TPair<FString, TSharedPtr<FJsonValue>>& Pair : Params->Values)
			{
				if (Pair.Key != TEXT("transform") && Pair.Key != TEXT("transformDelta"))
				{
					PostSpawnSpec->SetField(Pair.Key, Pair.Value);
				}
			}
			if (!ApplyActorEditSpec(World, Spawned, PostSpawnSpec, /*bDryRun=*/ false, FieldChanges, ChangedCount, OutErrorCode, OutErrorMessage))
			{
				World->EditorDestroyActor(Spawned, true);
				Transaction.Cancel();
				return false;
			}
			Spawned->MarkPackageDirty();

			Result->SetBoolField(TEXT("spawned"), true);
			Result->SetStringField(TEXT("actorPath"), Spawned->GetPathName());
			Result->SetStringField(TEXT("name"), Spawned->GetName());
#if WITH_EDITOR
			Result->SetStringField(TEXT("guid"), Spawned->GetActorGuid().ToString(EGuidFormats::DigitsWithHyphensLower));
			Result->SetStringField(TEXT("label"), Spawned->GetActorLabel(false));
			Result->SetBoolField(TEXT("isExternal"), Spawned->IsPackageExternal());
#endif
			Result->SetStringField(TEXT("packageName"), Spawned->GetPackage() != nullptr ? Spawned->GetPackage()->GetName() : FString());
			Result->SetArrayField(TEXT("changes"), FieldChanges);
			OutResult = Result;
			return true;
		}

		bool HandleDuplicateActor(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath, LabelPrefix;
			int32 Count = 1;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			Params->TryGetStringField(TEXT("labelPrefix"), LabelPrefix);
			double CountD = 1.0;
			if (Params->TryGetNumberField(TEXT("count"), CountD))
			{
				Count = static_cast<int32>(CountD);
			}
			if (Count < 1 || Count > 64)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-limit-exceeded"), TEXT("count must be between 1 and 64."));
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false, bLoaded = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoaded, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			AActor* SourceActor = nullptr;
			const FWorldPartitionActorDescInstance* Desc = nullptr;
			FString Err;
			if (!ResolveActorBySelector(World, Params, SourceActor, Desc, Err))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-not-found"), Err);
			}

			FVector OffsetStep = FVector(200.0, 0.0, 0.0);
			const TSharedPtr<FJsonObject>* OffsetObj = nullptr;
			if (Params->TryGetObjectField(TEXT("offsetStep"), OffsetObj) && OffsetObj != nullptr && OffsetObj->IsValid())
			{
				if (!ParseVectorJson(*OffsetObj, OffsetStep, Err))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), Err);
				}
			}

			TArray<FTransform> ExplicitTransforms;
			const TArray<TSharedPtr<FJsonValue>>* TfArr = nullptr;
			if (Params->TryGetArrayField(TEXT("transforms"), TfArr) && TfArr != nullptr)
			{
				if (TfArr->Num() > 64)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-limit-exceeded"), TEXT("transforms supports at most 64 entries."));
				}
				for (const TSharedPtr<FJsonValue>& V : *TfArr)
				{
					if (!V.IsValid() || V->Type != EJson::Object)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("transforms entries must be transform objects."));
					}
					FTransform Tf = SourceActor != nullptr ? SourceActor->GetActorTransform() : FTransform::Identity;
					bool bAny = false;
					if (!ParseTransformJson(V->AsObject(), Tf, bAny, Err))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), Err);
					}
					ExplicitTransforms.Add(Tf);
				}
				Count = ExplicitTransforms.Num();
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("duplicate_actor"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetNumberField(TEXT("count"), Count);

			if (bDryRun)
			{
				Result->SetNumberField(TEXT("duplicatedCount"), 0);
				OutResult = Result;
				return true;
			}

			FWorldPartitionReference TempSrcRef;
#if WITH_EDITOR
			if (SourceActor == nullptr && Desc != nullptr && World->GetWorldPartition() != nullptr)
			{
				TempSrcRef = FWorldPartitionReference(World->GetWorldPartition(), Desc->GetGuid());
				SourceActor = TempSrcRef.GetActor();
			}
#endif
			if (SourceActor == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-not-found"), TEXT("Source actor could not be loaded for duplication."));
			}

			FScopedTransaction Transaction(LOCTEXT("DuplicateActor", "UEAgentKit: Duplicate Actor"));
			TArray<TSharedPtr<FJsonValue>> CreatedArr;
			const FTransform BaseTf = SourceActor->GetActorTransform();
			const UStaticMeshComponent* SrcSm = SourceActor->FindComponentByClass<UStaticMeshComponent>();

			for (int32 i = 0; i < Count; ++i)
			{
				FTransform NewTf = ExplicitTransforms.IsValidIndex(i)
					? ExplicitTransforms[i]
					: FTransform(BaseTf.GetRotation(), BaseTf.GetLocation() + OffsetStep * static_cast<double>(i + 1), BaseTf.GetScale3D());

				FActorSpawnParameters SpawnParams;
				SpawnParams.Template = SourceActor;
				SpawnParams.Name = NAME_None;
				SpawnParams.OverrideLevel = SourceActor->GetLevel();
				SpawnParams.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
				SpawnParams.ObjectFlags = RF_Transactional;

				AActor* Dup = World->SpawnActor<AActor>(SourceActor->GetClass(), NewTf, SpawnParams);
				if (Dup == nullptr)
				{
					Transaction.Cancel();
					return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-duplicate-failed"), FString::Printf(TEXT("Failed duplicating actor at index %d."), i));
				}
				Dup->SetActorTransform(NewTf, false, nullptr, ETeleportType::TeleportPhysics);

				// Ensure static mesh & override materials are preserved if template spawn reset defaults.
				if (SrcSm != nullptr)
				{
					if (UStaticMeshComponent* DupSm = Dup->FindComponentByClass<UStaticMeshComponent>())
					{
						if (DupSm->GetStaticMesh() != SrcSm->GetStaticMesh())
						{
							DupSm->SetStaticMesh(SrcSm->GetStaticMesh());
						}
						for (int32 Slot = 0; Slot < SrcSm->GetNumMaterials(); ++Slot)
						{
							if (UMaterialInterface* Mat = SrcSm->GetMaterial(Slot))
							{
								DupSm->SetMaterial(Slot, Mat);
							}
						}
					}
				}

#if WITH_EDITOR
				if (!LabelPrefix.IsEmpty())
				{
					Dup->SetActorLabel(FString::Printf(TEXT("%s_%d"), *LabelPrefix, i + 1));
				}
#endif
				TArray<TSharedPtr<FJsonValue>> FieldChanges;
				int32 ChangedCount = 0;
				TSharedPtr<FJsonObject> PostSpec = MakeShared<FJsonObject>();
				for (const TPair<FString, TSharedPtr<FJsonValue>>& Pair : Params->Values)
				{
					if (Pair.Key == TEXT("folderPath") || Pair.Key == TEXT("dataLayers") || Pair.Key == TEXT("addDataLayers")
						|| Pair.Key == TEXT("hlodLayer") || Pair.Key == TEXT("runtimeGrid") || Pair.Key == TEXT("isSpatiallyLoaded")
						|| Pair.Key == TEXT("includeInHLOD") || Pair.Key == TEXT("properties") || Pair.Key == TEXT("componentProperties"))
					{
						PostSpec->SetField(Pair.Key, Pair.Value);
					}
				}
				if (!ApplyActorEditSpec(World, Dup, PostSpec, false, FieldChanges, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					Transaction.Cancel();
					return false;
				}
				Dup->MarkPackageDirty();

				TSharedRef<FJsonObject> Item = MakeShared<FJsonObject>();
				Item->SetStringField(TEXT("name"), Dup->GetName());
				Item->SetStringField(TEXT("actorPath"), Dup->GetPathName());
#if WITH_EDITOR
				Item->SetStringField(TEXT("guid"), Dup->GetActorGuid().ToString(EGuidFormats::DigitsWithHyphensLower));
				Item->SetStringField(TEXT("label"), Dup->GetActorLabel(false));
#endif
				Item->SetObjectField(TEXT("transform"), ExportTransformJson(Dup->GetActorTransform()));
				CreatedArr.Add(MakeShared<FJsonValueObject>(Item));
			}

			Result->SetNumberField(TEXT("duplicatedCount"), CreatedArr.Num());
			Result->SetArrayField(TEXT("createdActors"), CreatedArr);
			OutResult = Result;
			return true;
		}

		bool HandleDeleteActor(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);

			UWorld* World = nullptr;
			bool bIsCurrent = false, bLoaded = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoaded, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TArray<TSharedPtr<FJsonObject>> Selectors;
			TArray<FString> GuidList, PathList, LabelList;
			ReadOptionalStringArray(Params, TEXT("actorGuids"), GuidList);
			ReadOptionalStringArray(Params, TEXT("actorPaths"), PathList);
			ReadOptionalStringArray(Params, TEXT("actorLabels"), LabelList);
			for (const FString& G : GuidList)
			{
				TSharedRef<FJsonObject> S = MakeShared<FJsonObject>();
				S->SetStringField(TEXT("actorGuid"), G);
				Selectors.Add(S);
			}
			for (const FString& P : PathList)
			{
				TSharedRef<FJsonObject> S = MakeShared<FJsonObject>();
				S->SetStringField(TEXT("actorPath"), P);
				Selectors.Add(S);
			}
			for (const FString& L : LabelList)
			{
				TSharedRef<FJsonObject> S = MakeShared<FJsonObject>();
				S->SetStringField(TEXT("actorLabel"), L);
				Selectors.Add(S);
			}
			if (Selectors.IsEmpty())
			{
				Selectors.Add(Params);
			}
			if (Selectors.Num() > 64)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-limit-exceeded"), TEXT("delete_actor supports at most 64 actors per call."));
			}

			struct FDeleteTarget
			{
				AActor* Actor = nullptr;
				FGuid Guid;
				FString Label;
				FString Path;
				bool bWasUnloaded = false;
			};
			TArray<FDeleteTarget> Targets;
			TSet<FString> SeenKeys;

			for (const TSharedPtr<FJsonObject>& Sel : Selectors)
			{
				AActor* LoadedActor = nullptr;
				const FWorldPartitionActorDescInstance* Desc = nullptr;
				FString Err;
				if (!ResolveActorBySelector(World, Sel, LoadedActor, Desc, Err))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-not-found"), Err);
				}
				FDeleteTarget T;
				T.Actor = LoadedActor;
				if (LoadedActor != nullptr)
				{
#if WITH_EDITOR
					T.Guid = LoadedActor->GetActorGuid();
					T.Label = LoadedActor->GetActorLabel(false);
#endif
					T.Path = LoadedActor->GetPathName();
				}
				else if (Desc != nullptr)
				{
					T.Guid = Desc->GetGuid();
					T.Label = Desc->GetActorLabelString();
					T.Path = Desc->GetActorSoftPath().ToString();
					T.bWasUnloaded = true;
				}
				const FString Key = T.Guid.IsValid() ? T.Guid.ToString() : T.Path;
				if (!SeenKeys.Contains(Key))
				{
					SeenKeys.Add(Key);
					Targets.Add(T);
				}
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("delete_actor"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetNumberField(TEXT("matchedCount"), Targets.Num());

			TArray<TSharedPtr<FJsonValue>> TargetReports;
			int32 DeletedCount = 0;

			TUniquePtr<FScopedTransaction> Transaction;
			if (!bDryRun)
			{
				Transaction = MakeUnique<FScopedTransaction>(LOCTEXT("DeleteActors", "UEAgentKit: Delete Actors"));
			}

			for (FDeleteTarget& T : Targets)
			{
				TSharedRef<FJsonObject> Rep = MakeShared<FJsonObject>();
				Rep->SetStringField(TEXT("guid"), T.Guid.IsValid() ? T.Guid.ToString(EGuidFormats::DigitsWithHyphensLower) : FString());
				Rep->SetStringField(TEXT("label"), T.Label);
				Rep->SetStringField(TEXT("actorPath"), T.Path);
				Rep->SetBoolField(TEXT("wasUnloaded"), T.bWasUnloaded);

				if (!bDryRun)
				{
					FWorldPartitionReference TempRef;
					if (T.Actor == nullptr && T.Guid.IsValid() && World->GetWorldPartition() != nullptr)
					{
						TempRef = FWorldPartitionReference(World->GetWorldPartition(), T.Guid);
						T.Actor = TempRef.GetActor();
					}
					if (T.Actor == nullptr)
					{
						Rep->SetBoolField(TEXT("deleted"), false);
						Rep->SetStringField(TEXT("error"), TEXT("Failed to load unloaded actor for deletion."));
					}
					else
					{
						const bool bDestroyed = World->EditorDestroyActor(T.Actor, /*bShouldModifyLevel=*/ true);
						Rep->SetBoolField(TEXT("deleted"), bDestroyed);
						if (bDestroyed)
						{
							++DeletedCount;
						}
					}
				}
				else
				{
					Rep->SetBoolField(TEXT("deleted"), false);
				}
				TargetReports.Add(MakeShared<FJsonValueObject>(Rep));
			}

			Result->SetNumberField(TEXT("deletedCount"), DeletedCount);
			Result->SetArrayField(TEXT("actors"), TargetReports);
			OutResult = Result;
			return true;
		}

		bool HandleSetActorProperties(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			bool bLoadUnloaded = true;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			Params->TryGetBoolField(TEXT("loadUnloaded"), bLoadUnloaded);

			UWorld* World = nullptr;
			bool bIsCurrent = false, bLoaded = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoaded, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			AActor* TargetActor = nullptr;
			const FWorldPartitionActorDescInstance* Desc = nullptr;
			FString Err;
			if (!ResolveActorBySelector(World, Params, TargetActor, Desc, Err))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-not-found"), Err);
			}

			const bool bWasUnloaded = (TargetActor == nullptr && Desc != nullptr);
			FWorldPartitionReference DryRunTempRef;
			bool bPinned = false;
#if WITH_EDITOR
			if (bWasUnloaded)
			{
				if (!bLoadUnloaded)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-unloaded"), TEXT("Target actor is unloaded; pass loadUnloaded=true to load and edit it."));
				}
				if (World->GetWorldPartition() == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-not-partitioned"), TEXT("WorldPartition unavailable."));
				}
				if (bDryRun)
				{
					DryRunTempRef = FWorldPartitionReference(World->GetWorldPartition(), Desc->GetGuid());
					TargetActor = DryRunTempRef.GetActor();
				}
				else
				{
					bool bAlreadyLoaded = false;
					if (!PinExternalActor(World->GetWorldPartition(), Desc->GetGuid(), TargetActor, bAlreadyLoaded, Err))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-load-failed"), Err);
					}
					bPinned = !bAlreadyLoaded;
				}
			}
#endif
			if (TargetActor == nullptr)
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-load-failed"), TEXT("Unable to resolve target actor in memory."));
			}

			TUniquePtr<FScopedTransaction> Transaction;
			if (!bDryRun)
			{
				Transaction = MakeUnique<FScopedTransaction>(LOCTEXT("SetActorProperties", "UEAgentKit: Set Actor Properties"));
			}

			TArray<TSharedPtr<FJsonValue>> Changes;
			int32 ChangedCount = 0;
			if (!ApplyActorEditSpec(World, TargetActor, Params, bDryRun, Changes, ChangedCount, OutErrorCode, OutErrorMessage))
			{
				if (Transaction.IsValid()) { Transaction->Cancel(); }
				return false;
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("set_actor_properties"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetStringField(TEXT("actorPath"), TargetActor->GetPathName());
#if WITH_EDITOR
			Result->SetStringField(TEXT("guid"), TargetActor->GetActorGuid().ToString(EGuidFormats::DigitsWithHyphensLower));
			Result->SetStringField(TEXT("label"), TargetActor->GetActorLabel(false));
#endif
			Result->SetBoolField(TEXT("wasUnloaded"), bWasUnloaded);
			Result->SetBoolField(TEXT("pinnedInMemory"), bPinned);
			Result->SetNumberField(TEXT("changedFieldCount"), ChangedCount);
			Result->SetArrayField(TEXT("changes"), Changes);
			OutResult = Result;
			return true;
		}

		bool CollectFilteredActorsForBatch(
			UWorld* World,
			const TSharedPtr<FJsonObject>& Params,
			TArray<AActor*>& OutLoadedActors,
			TArray<FGuid>& OutUnloadedGuids,
			int32 MaxCount,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			OutLoadedActors.Reset();
			OutUnloadedGuids.Reset();

			TArray<FString> ExplicitGuids, ExplicitPaths;
			ReadOptionalStringArray(Params, TEXT("actorGuids"), ExplicitGuids);
			ReadOptionalStringArray(Params, TEXT("actorPaths"), ExplicitPaths);

			if (!ExplicitGuids.IsEmpty() || !ExplicitPaths.IsEmpty())
			{
				if (ExplicitGuids.Num() + ExplicitPaths.Num() > MaxCount)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-limit-exceeded"), FString::Printf(TEXT("Batch supports at most %d actors."), MaxCount));
				}
				TSet<FGuid> SeenGuids;
				TSet<AActor*> SeenActors;
				for (const FString& GStr : ExplicitGuids)
				{
					TSharedRef<FJsonObject> Sel = MakeShared<FJsonObject>();
					Sel->SetStringField(TEXT("actorGuid"), GStr);
					AActor* A = nullptr;
					const FWorldPartitionActorDescInstance* D = nullptr;
					FString Err;
					if (!ResolveActorBySelector(World, Sel, A, D, Err))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-not-found"), Err);
					}
					if (A != nullptr && !SeenActors.Contains(A))
					{
						SeenActors.Add(A);
						OutLoadedActors.Add(A);
					}
					else if (D != nullptr && !SeenGuids.Contains(D->GetGuid()))
					{
						SeenGuids.Add(D->GetGuid());
						OutUnloadedGuids.Add(D->GetGuid());
					}
				}
				for (const FString& PStr : ExplicitPaths)
				{
					TSharedRef<FJsonObject> Sel = MakeShared<FJsonObject>();
					Sel->SetStringField(TEXT("actorPath"), PStr);
					AActor* A = nullptr;
					const FWorldPartitionActorDescInstance* D = nullptr;
					FString Err;
					if (!ResolveActorBySelector(World, Sel, A, D, Err))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-not-found"), Err);
					}
					if (A != nullptr && !SeenActors.Contains(A))
					{
						SeenActors.Add(A);
						OutLoadedActors.Add(A);
					}
					else if (D != nullptr && !SeenGuids.Contains(D->GetGuid()))
					{
						SeenGuids.Add(D->GetGuid());
						OutUnloadedGuids.Add(D->GetGuid());
					}
				}
				return true;
			}

			// Filter-based selection
			FString ClassFilter, NameContains, LabelContains, FolderPrefix, DataLayerFilter, HLODLayerFilter, RuntimeGridFilter;
			bool bIncludeUnloaded = true;
			bool bHasSpatial = false, bFilterSpatial = false;
			bool bHasBounds = false;
			FBox BoundsBox(ForceInit);

			Params->TryGetStringField(TEXT("classFilter"), ClassFilter);
			Params->TryGetStringField(TEXT("nameContains"), NameContains);
			Params->TryGetStringField(TEXT("labelContains"), LabelContains);
			Params->TryGetStringField(TEXT("folderPrefix"), FolderPrefix);
			Params->TryGetStringField(TEXT("dataLayerFilter"), DataLayerFilter);
			if (DataLayerFilter.IsEmpty()) { Params->TryGetStringField(TEXT("filterDataLayer"), DataLayerFilter); }
			Params->TryGetStringField(TEXT("hlodLayerFilter"), HLODLayerFilter);
			Params->TryGetStringField(TEXT("runtimeGridFilter"), RuntimeGridFilter);
			Params->TryGetBoolField(TEXT("includeUnloaded"), bIncludeUnloaded);
			if (Params->TryGetBoolField(TEXT("isSpatiallyLoadedFilter"), bFilterSpatial))
			{
				bHasSpatial = true;
			}

			const TSharedPtr<FJsonObject>* MinObj = nullptr;
			const TSharedPtr<FJsonObject>* MaxObj = nullptr;
			const bool bHasMin = Params->TryGetObjectField(TEXT("boundsMin"), MinObj) && MinObj != nullptr && MinObj->IsValid();
			const bool bHasMax = Params->TryGetObjectField(TEXT("boundsMax"), MaxObj) && MaxObj != nullptr && MaxObj->IsValid();
			if (bHasMin || bHasMax)
			{
				if (!bHasMin || !bHasMax)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("Both boundsMin and boundsMax are required."));
				}
				FVector VMin = FVector::ZeroVector, VMax = FVector::ZeroVector;
				FString Err;
				if (!ParseVectorJson(*MinObj, VMin, Err) || !ParseVectorJson(*MaxObj, VMax, Err))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), Err);
				}
				BoundsBox = FBox(VMin.ComponentMin(VMax), VMin.ComponentMax(VMax));
				bHasBounds = true;
			}

			if (ClassFilter.IsEmpty() && NameContains.IsEmpty() && LabelContains.IsEmpty() && FolderPrefix.IsEmpty()
				&& DataLayerFilter.IsEmpty() && HLODLayerFilter.IsEmpty() && RuntimeGridFilter.IsEmpty()
				&& !bHasSpatial && !bHasBounds)
			{
				return Fail(
					OutErrorCode,
					OutErrorMessage,
					TEXT("world-invalid-parameters"),
					TEXT("Specify explicit actorGuids/actorPaths or at least one filter (classFilter, nameContains, labelContains, folderPrefix, dataLayerFilter, hlodLayerFilter, runtimeGridFilter, isSpatiallyLoadedFilter, boundsMin/boundsMax)."));
			}

			TArray<FString> DlWanted;
			if (!DataLayerFilter.IsEmpty())
			{
				DlWanted.Add(DataLayerFilter);
				if (const UDataLayerInstance* ResolvedDl = ResolveDataLayerInstance(World, DataLayerFilter))
				{
					DlWanted.AddUnique(ResolvedDl->GetDataLayerFName().ToString());
					DlWanted.AddUnique(ResolvedDl->GetDataLayerShortName());
					if (const UDataLayerAsset* Asset = ResolvedDl->GetAsset())
					{
						DlWanted.AddUnique(Asset->GetPathName());
					}
				}
			}

			auto MatchesClass = [&](const FString& CName, const FString& CPath) -> bool
			{
				return ClassFilter.IsEmpty()
					|| CName.Equals(ClassFilter, ESearchCase::IgnoreCase)
					|| CPath.Equals(ClassFilter, ESearchCase::IgnoreCase)
					|| CName.Contains(ClassFilter, ESearchCase::IgnoreCase)
					|| CPath.Contains(ClassFilter, ESearchCase::IgnoreCase);
			};

			TSet<FGuid> SeenLoadedGuids;
			for (ULevel* Level : World->GetLevels())
			{
				if (Level == nullptr) { continue; }
				for (AActor* Actor : Level->Actors)
				{
					if (Actor == nullptr || !IsValid(Actor)) { continue; }
					if (OutLoadedActors.Num() >= MaxCount) { break; }
#if WITH_EDITOR
					const FGuid G = Actor->GetActorGuid();
					if (G.IsValid()) { SeenLoadedGuids.Add(G); }
					const FString Label = Actor->GetActorLabel(false);
					const FString Folder = Actor->GetFolderPath().ToString();
					const bool bSp = Actor->GetIsSpatiallyLoaded();
					const FString Grid = Actor->GetRuntimeGrid().ToString();
					const FString Hlod = Actor->GetHLODLayer() ? Actor->GetHLODLayer()->GetPathName() : FString();
#else
					const FString Label = Actor->GetName();
					const FString Folder;
					const bool bSp = false;
					const FString Grid;
					const FString Hlod;
#endif
					if (!MatchesClass(Actor->GetClass()->GetName(), Actor->GetClass()->GetPathName())) { continue; }
					if (!NameContains.IsEmpty() && !Actor->GetName().Contains(NameContains, ESearchCase::IgnoreCase) && !Label.Contains(NameContains, ESearchCase::IgnoreCase)) { continue; }
					if (!LabelContains.IsEmpty() && !Label.Contains(LabelContains, ESearchCase::IgnoreCase)) { continue; }
					if (!FolderPrefix.IsEmpty() && !Folder.StartsWith(FolderPrefix, ESearchCase::IgnoreCase)) { continue; }
					if (bHasSpatial && bSp != bFilterSpatial) { continue; }
					if (!RuntimeGridFilter.IsEmpty() && !Grid.Equals(RuntimeGridFilter, ESearchCase::IgnoreCase)) { continue; }
					if (!HLODLayerFilter.IsEmpty())
					{
						if (HLODLayerFilter.Equals(TEXT("<default>"), ESearchCase::IgnoreCase) || HLODLayerFilter.Equals(TEXT("<none>"), ESearchCase::IgnoreCase))
						{
							if (!Hlod.IsEmpty()) { continue; }
						}
						else if (!Hlod.Contains(HLODLayerFilter, ESearchCase::IgnoreCase))
						{
							continue;
						}
					}
					if (bHasBounds)
					{
						const FBox B = Actor->GetComponentsBoundingBox(true);
						const FBox Eff = B.IsValid ? B : FBox(Actor->GetActorLocation(), Actor->GetActorLocation());
						if (!BoundsBox.Intersect(Eff)) { continue; }
					}
					if (!DlWanted.IsEmpty())
					{
						bool bDlOk = false;
#if WITH_EDITOR
						for (const UDataLayerInstance* Inst : Actor->GetDataLayerInstancesForLevel())
						{
							if (Inst == nullptr) { continue; }
							for (const FString& W : DlWanted)
							{
								if (Inst->GetDataLayerFName().ToString().Equals(W, ESearchCase::IgnoreCase)
									|| Inst->GetDataLayerShortName().Equals(W, ESearchCase::IgnoreCase)
									|| (Inst->GetAsset() && Inst->GetAsset()->GetPathName().Equals(W, ESearchCase::IgnoreCase)))
								{
									bDlOk = true;
									break;
								}
							}
							if (bDlOk) { break; }
						}
#endif
						if (!bDlOk) { continue; }
					}
					OutLoadedActors.Add(Actor);
				}
			}

#if WITH_EDITOR
			if (bIncludeUnloaded && World->GetWorldPartition() != nullptr && World->GetWorldPartition()->IsInitialized())
			{
				FWorldPartitionHelpers::ForEachActorDescInstance<AActor>(World->GetWorldPartition(), [&](const FWorldPartitionActorDescInstance* Desc)
				{
					if (Desc == nullptr || OutLoadedActors.Num() + OutUnloadedGuids.Num() >= MaxCount)
					{
						return false;
					}
					if (SeenLoadedGuids.Contains(Desc->GetGuid()) || Desc->IsLoaded(false))
					{
						return true;
					}
					const FString CPath = Desc->GetBaseClass().IsValid() ? Desc->GetBaseClass().ToString() : (Desc->GetActorNativeClass() ? Desc->GetActorNativeClass()->GetPathName() : FString());
					FString CName = CPath;
					int32 DotIdx = INDEX_NONE;
					if (CPath.FindLastChar(TEXT('.'), DotIdx)) { CName = CPath.Mid(DotIdx + 1); }
					const FString Name = Desc->GetActorNameString();
					const FString Label = Desc->GetActorLabelString();
					const FString Folder = Desc->GetFolderPath().ToString();
					const FString Grid = Desc->GetRuntimeGrid().ToString();
					const FString Hlod = Desc->GetHLODLayer().ToString();
					if (!MatchesClass(CName, CPath)) { return true; }
					if (!NameContains.IsEmpty() && !Name.Contains(NameContains, ESearchCase::IgnoreCase) && !Label.Contains(NameContains, ESearchCase::IgnoreCase)) { return true; }
					if (!LabelContains.IsEmpty() && !Label.Contains(LabelContains, ESearchCase::IgnoreCase)) { return true; }
					if (!FolderPrefix.IsEmpty() && !Folder.StartsWith(FolderPrefix, ESearchCase::IgnoreCase)) { return true; }
					if (bHasSpatial && Desc->GetIsSpatiallyLoaded() != bFilterSpatial) { return true; }
					if (!RuntimeGridFilter.IsEmpty() && !Grid.Equals(RuntimeGridFilter, ESearchCase::IgnoreCase)) { return true; }
					if (!HLODLayerFilter.IsEmpty())
					{
						if (HLODLayerFilter.Equals(TEXT("<default>"), ESearchCase::IgnoreCase) || HLODLayerFilter.Equals(TEXT("<none>"), ESearchCase::IgnoreCase))
						{
							if (!Hlod.IsEmpty()) { return true; }
						}
						else if (!Hlod.Contains(HLODLayerFilter, ESearchCase::IgnoreCase))
						{
							return true;
						}
					}
					if (bHasBounds)
					{
						const FBox B = Desc->GetRuntimeBounds();
						if (!B.IsValid || !BoundsBox.Intersect(B)) { return true; }
					}
					if (!DlWanted.IsEmpty())
					{
						bool bDlOk = false;
						for (const FName& DlN : Desc->GetDataLayers())
						{
							for (const FString& W : DlWanted)
							{
								if (DlN.ToString().Equals(W, ESearchCase::IgnoreCase) || DlN.ToString().Contains(W, ESearchCase::IgnoreCase))
								{
									bDlOk = true;
									break;
								}
							}
							if (bDlOk) { break; }
						}
						if (!bDlOk) { return true; }
					}
					OutUnloadedGuids.Add(Desc->GetGuid());
					return true;
				});
			}
#endif
			return true;
		}

		bool HandleBatchEditActors(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			int32 MaxActors = MaxBatchActors;
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			double MaxD = 0.0;
			if (Params->TryGetNumberField(TEXT("maxActors"), MaxD))
			{
				MaxActors = FMath::Clamp(static_cast<int32>(MaxD), 1, MaxBatchActors);
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false, bLoaded = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoaded, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TArray<AActor*> LoadedActors;
			TArray<FGuid> UnloadedGuids;
			if (!CollectFilteredActorsForBatch(World, Params, LoadedActors, UnloadedGuids, MaxActors, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TUniquePtr<FScopedTransaction> Transaction;
			if (!bDryRun && (!LoadedActors.IsEmpty() || !UnloadedGuids.IsEmpty()))
			{
				Transaction = MakeUnique<FScopedTransaction>(LOCTEXT("BatchEditActors", "UEAgentKit: Batch Edit Actors"));
			}

			TArray<TSharedPtr<FJsonValue>> ActorReports;
			TArray<TSharedPtr<FJsonValue>> ModifiedGuids;
			TArray<TSharedPtr<FJsonValue>> PinnedGuids;
			int32 ModifiedCount = 0;

			auto ProcessOneActor = [&](AActor* Actor, bool bWasUnloaded, bool bPinned) -> bool
			{
				TArray<TSharedPtr<FJsonValue>> FieldChanges;
				int32 ChangedCount = 0;
				if (!ApplyActorEditSpec(World, Actor, Params, bDryRun, FieldChanges, ChangedCount, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
				TSharedRef<FJsonObject> Rep = MakeShared<FJsonObject>();
				Rep->SetStringField(TEXT("name"), Actor->GetName());
				Rep->SetStringField(TEXT("actorPath"), Actor->GetPathName());
#if WITH_EDITOR
				const FString GStr = Actor->GetActorGuid().ToString(EGuidFormats::DigitsWithHyphensLower);
				Rep->SetStringField(TEXT("guid"), GStr);
				Rep->SetStringField(TEXT("label"), Actor->GetActorLabel(false));
#else
				const FString GStr;
#endif
				Rep->SetBoolField(TEXT("wasUnloaded"), bWasUnloaded);
				Rep->SetBoolField(TEXT("pinnedInMemory"), bPinned);
				Rep->SetNumberField(TEXT("changedFieldCount"), ChangedCount);
				Rep->SetArrayField(TEXT("changes"), FieldChanges);
				ActorReports.Add(MakeShared<FJsonValueObject>(Rep));
				if (ChangedCount > 0)
				{
					++ModifiedCount;
					if (!GStr.IsEmpty())
					{
						ModifiedGuids.Add(MakeShared<FJsonValueString>(GStr));
					}
				}
				if (bPinned && !GStr.IsEmpty())
				{
					PinnedGuids.Add(MakeShared<FJsonValueString>(GStr));
				}
				return true;
			};

			for (AActor* Actor : LoadedActors)
			{
				if (!ProcessOneActor(Actor, false, false))
				{
					if (Transaction.IsValid()) { Transaction->Cancel(); }
					return false;
				}
			}

#if WITH_EDITOR
			UWorldPartition* WP = World->GetWorldPartition();
			for (const FGuid& Guid : UnloadedGuids)
			{
				if (bDryRun)
				{
					FWorldPartitionReference TempRef(WP, Guid);
					if (AActor* Actor = TempRef.GetActor())
					{
						if (!ProcessOneActor(Actor, true, false))
						{
							return false;
						}
					}
				}
				else
				{
					AActor* Actor = nullptr;
					bool bAlreadyLoaded = false;
					FString PinErr;
					if (!PinExternalActor(WP, Guid, Actor, bAlreadyLoaded, PinErr) || Actor == nullptr)
					{
						if (Transaction.IsValid()) { Transaction->Cancel(); }
						return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-load-failed"), PinErr);
					}
					if (!ProcessOneActor(Actor, true, !bAlreadyLoaded))
					{
						if (Transaction.IsValid()) { Transaction->Cancel(); }
						return false;
					}
				}
			}
#endif

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("batch_edit_actors"));
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetNumberField(TEXT("matchedCount"), LoadedActors.Num() + UnloadedGuids.Num());
			Result->SetNumberField(TEXT("loadedMatchedCount"), LoadedActors.Num());
			Result->SetNumberField(TEXT("unloadedMatchedCount"), UnloadedGuids.Num());
			Result->SetNumberField(TEXT("modifiedActorCount"), ModifiedCount);
			Result->SetArrayField(TEXT("modifiedActorGuids"), ModifiedGuids);
			Result->SetNumberField(TEXT("pinnedActorCount"), PinnedGuids.Num());
			Result->SetArrayField(TEXT("pinnedActorGuids"), PinnedGuids);
			Result->SetArrayField(TEXT("actors"), ActorReports);
			OutResult = Result;
			return true;
		}

		// =========================================================================
		// 3. DataLayer Management Handlers
		// =========================================================================

		bool ParseDataLayerType(const FString& Str, EDataLayerType& OutType)
		{
			if (Str.Equals(TEXT("Runtime"), ESearchCase::IgnoreCase)) { OutType = EDataLayerType::Runtime; return true; }
			if (Str.Equals(TEXT("Editor"), ESearchCase::IgnoreCase)) { OutType = EDataLayerType::Editor; return true; }
			return false;
		}

		bool ParseDataLayerRuntimeState(const FString& Str, EDataLayerRuntimeState& OutState)
		{
			if (Str.Equals(TEXT("Unloaded"), ESearchCase::IgnoreCase)) { OutState = EDataLayerRuntimeState::Unloaded; return true; }
			if (Str.Equals(TEXT("Loaded"), ESearchCase::IgnoreCase)) { OutState = EDataLayerRuntimeState::Loaded; return true; }
			if (Str.Equals(TEXT("Activated"), ESearchCase::IgnoreCase)) { OutState = EDataLayerRuntimeState::Activated; return true; }
			return false;
		}

		bool ParseDataLayerLoadFilter(const FString& Str, EDataLayerLoadFilter& OutFilter)
		{
			if (Str.Equals(TEXT("None"), ESearchCase::IgnoreCase)) { OutFilter = EDataLayerLoadFilter::None; return true; }
			if (Str.Equals(TEXT("ClientOnly"), ESearchCase::IgnoreCase)) { OutFilter = EDataLayerLoadFilter::ClientOnly; return true; }
			if (Str.Equals(TEXT("ServerOnly"), ESearchCase::IgnoreCase)) { OutFilter = EDataLayerLoadFilter::ServerOnly; return true; }
			return false;
		}

		bool HandleManageDataLayer(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString Mode, MapPath;
			Params->TryGetStringField(TEXT("mode"), Mode);
			if (Mode.IsEmpty()) { Params->TryGetStringField(TEXT("subAction"), Mode); }
			Params->TryGetStringField(TEXT("mapPath"), MapPath);

			if (Mode.IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("mode must be one of create, configure, delete."));
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false, bLoaded = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoaded, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("manage_data_layer"));
			Result->SetStringField(TEXT("mode"), Mode);
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());

			if (Mode.Equals(TEXT("create"), ESearchCase::IgnoreCase))
			{
				FString RawAssetPath;
				if (!Params->TryGetStringField(TEXT("assetPath"), RawAssetPath) || RawAssetPath.TrimStartAndEnd().IsEmpty())
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("assetPath is required for create."));
				}
				FString PkgName, ObjPath, AssetName;
				if (!NormalizeGameAssetPath(RawAssetPath, PkgName, ObjPath, AssetName))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ assetPath: %s"), *RawAssetPath));
				}

				FString TypeStr = TEXT("Runtime");
				Params->TryGetStringField(TEXT("dataLayerType"), TypeStr);
				EDataLayerType DlType = EDataLayerType::Runtime;
				if (!ParseDataLayerType(TypeStr, DlType))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("dataLayerType must be Runtime or Editor."));
				}

				FString StateStr = TEXT("Unloaded");
				Params->TryGetStringField(TEXT("initialRuntimeState"), StateStr);
				EDataLayerRuntimeState InitState = EDataLayerRuntimeState::Unloaded;
				if (!ParseDataLayerRuntimeState(StateStr, InitState))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("initialRuntimeState must be Unloaded, Loaded, or Activated."));
				}

				bool bAddInstance = true;
				bool bReuseExistingAsset = true;
				bool bInitiallyVisible = true;
				FString ParentId;
				Params->TryGetBoolField(TEXT("addInstanceToWorld"), bAddInstance);
				Params->TryGetBoolField(TEXT("reuseExistingAsset"), bReuseExistingAsset);
				Params->TryGetBoolField(TEXT("initiallyVisible"), bInitiallyVisible);
				Params->TryGetStringField(TEXT("parentDataLayer"), ParentId);

				UDataLayerAsset* ExistingAsset = FindObject<UDataLayerAsset>(nullptr, *ObjPath);
				if (ExistingAsset == nullptr && FPackageName::DoesPackageExist(PkgName))
				{
					ExistingAsset = LoadObject<UDataLayerAsset>(nullptr, *ObjPath);
				}
				if (ExistingAsset != nullptr && !bReuseExistingAsset)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-already-exists"), FString::Printf(TEXT("DataLayerAsset already exists: %s"), *ObjPath));
				}

				UDataLayerInstance* ParentInst = nullptr;
				if (!ParentId.IsEmpty())
				{
					ParentInst = ResolveDataLayerInstance(World, ParentId);
					if (ParentInst == nullptr)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-not-found"), FString::Printf(TEXT("parentDataLayer '%s' not found."), *ParentId));
					}
				}

				Result->SetStringField(TEXT("assetPath"), ObjPath);
				Result->SetStringField(TEXT("packageName"), PkgName);
				Result->SetStringField(TEXT("dataLayerType"), TypeStr);
				Result->SetStringField(TEXT("initialRuntimeState"), StateStr);

				if (bDryRun)
				{
					Result->SetBoolField(TEXT("created"), false);
					OutResult = Result;
					return true;
				}

				FScopedTransaction Transaction(LOCTEXT("CreateDataLayer", "UEAgentKit: Create DataLayer"));
				UDataLayerAsset* Asset = ExistingAsset;
				bool bCreatedAsset = false;
				if (Asset == nullptr)
				{
					UPackage* Pkg = CreatePackage(*PkgName);
					if (Pkg == nullptr)
					{
						Transaction.Cancel();
						return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-create-failed"), FString::Printf(TEXT("Failed creating package %s"), *PkgName));
					}
					Asset = NewObject<UDataLayerAsset>(Pkg, *AssetName, RF_Public | RF_Standalone | RF_Transactional);
					Asset->SetType(DlType);
					bool bSupportsFilters = false;
					if (Params->TryGetBoolField(TEXT("supportsActorFilters"), bSupportsFilters))
					{
						FResolvedPropertyTarget T;
						FString IgnErr;
						if (ResolveObjectPropertyPath(Asset, TEXT("bSupportsActorFilters"), T, IgnErr))
						{
							ImportReflectedPropertyValue(T.Property, T.ValueAddress, MakeShared<FJsonValueBoolean>(bSupportsFilters), IgnErr);
						}
					}
					FString LoadFilterStr;
					if (Params->TryGetStringField(TEXT("loadFilter"), LoadFilterStr) && !LoadFilterStr.IsEmpty())
					{
						EDataLayerLoadFilter LF = EDataLayerLoadFilter::None;
						if (!ParseDataLayerLoadFilter(LoadFilterStr, LF))
						{
							Transaction.Cancel();
							return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("loadFilter must be None, ClientOnly, or ServerOnly."));
						}
						FResolvedPropertyTarget T;
						FString IgnErr;
						if (ResolveObjectPropertyPath(Asset, TEXT("LoadFilter"), T, IgnErr))
						{
							ImportReflectedPropertyValue(T.Property, T.ValueAddress, MakeShared<FJsonValueString>(LoadFilterStr), IgnErr);
						}
					}
					FAssetRegistryModule::AssetCreated(Asset);
					Asset->MarkPackageDirty();
					bCreatedAsset = true;
				}

				UDataLayerInstance* CreatedInstance = nullptr;
				if (bAddInstance)
				{
					AWorldDataLayers* WDL = World->GetWorldDataLayers();
					if (WDL == nullptr)
					{
						WDL = AWorldDataLayers::Create(World);
					}
					if (WDL == nullptr)
					{
						Transaction.Cancel();
						return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-create-failed"), TEXT("Failed to get or create AWorldDataLayers in target world."));
					}
					CreatedInstance = const_cast<UDataLayerInstance*>(WDL->GetDataLayerInstance(Asset));
					if (CreatedInstance == nullptr)
					{
						WDL->Modify();
						if (UDataLayerEditorSubsystem* DlSub = UDataLayerEditorSubsystem::Get())
						{
							FDataLayerCreationParameters CreateParams;
							CreateParams.DataLayerAsset = Asset;
							CreateParams.WorldDataLayers = WDL;
							CreateParams.bIsPrivate = false;
							CreatedInstance = DlSub->CreateDataLayerInstance(CreateParams);
						}
						else
						{
							CreatedInstance = WDL->CreateDataLayer<UDataLayerInstanceWithAsset>(Asset);
						}
					}
					if (CreatedInstance != nullptr)
					{
						CreatedInstance->Modify();
						if (Asset->IsRuntime())
						{
							CreatedInstance->SetInitialRuntimeState(InitState);
						}
						CreatedInstance->SetIsInitiallyVisible(bInitiallyVisible);
						if (ParentInst != nullptr)
						{
							CreatedInstance->SetParent(ParentInst);
						}
						WDL->MarkPackageDirty();
					}
				}

				Result->SetBoolField(TEXT("created"), true);
				Result->SetBoolField(TEXT("createdAsset"), bCreatedAsset);
				Result->SetStringField(TEXT("instanceName"), CreatedInstance ? CreatedInstance->GetDataLayerFName().ToString() : FString());
				Result->SetStringField(TEXT("shortName"), CreatedInstance ? CreatedInstance->GetDataLayerShortName() : FString());
				OutResult = Result;
				return true;
			}

			if (Mode.Equals(TEXT("configure"), ESearchCase::IgnoreCase))
			{
				FString TargetId;
				if (!Params->TryGetStringField(TEXT("dataLayer"), TargetId) || TargetId.TrimStartAndEnd().IsEmpty())
				{
					Params->TryGetStringField(TEXT("assetPath"), TargetId);
				}
				if (TargetId.TrimStartAndEnd().IsEmpty())
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("dataLayer (or assetPath) is required for configure."));
				}

				UDataLayerInstance* Inst = ResolveDataLayerInstance(World, TargetId);
				UDataLayerAsset* Asset = Inst != nullptr ? const_cast<UDataLayerAsset*>(Inst->GetAsset()) : nullptr;
				if (Asset == nullptr)
				{
					FString Pkg, Obj, Name;
					if (NormalizeGameAssetPath(TargetId, Pkg, Obj, Name))
					{
						Asset = LoadObject<UDataLayerAsset>(nullptr, *Obj);
					}
				}
				if (Inst == nullptr && Asset == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-not-found"), FString::Printf(TEXT("DataLayer '%s' not found."), *TargetId));
				}

				FString TypeStr, StateStr, LoadFilterStr, ParentId;
				const bool bSetType = Params->TryGetStringField(TEXT("dataLayerType"), TypeStr) && !TypeStr.IsEmpty();
				const bool bSetState = Params->TryGetStringField(TEXT("initialRuntimeState"), StateStr) && !StateStr.IsEmpty();
				const bool bSetFilter = Params->TryGetStringField(TEXT("loadFilter"), LoadFilterStr) && !LoadFilterStr.IsEmpty();
				const bool bSetParent = Params->HasField(TEXT("parentDataLayer"));
				if (bSetParent) { Params->TryGetStringField(TEXT("parentDataLayer"), ParentId); }

				EDataLayerType NewType = EDataLayerType::Runtime;
				if (bSetType && !ParseDataLayerType(TypeStr, NewType))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("dataLayerType must be Runtime or Editor."));
				}
				EDataLayerRuntimeState NewState = EDataLayerRuntimeState::Unloaded;
				if (bSetState && !ParseDataLayerRuntimeState(StateStr, NewState))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("initialRuntimeState must be Unloaded, Loaded, or Activated."));
				}
				EDataLayerLoadFilter NewFilter = EDataLayerLoadFilter::None;
				if (bSetFilter && !ParseDataLayerLoadFilter(LoadFilterStr, NewFilter))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("loadFilter must be None, ClientOnly, or ServerOnly."));
				}
				UDataLayerInstance* NewParent = nullptr;
				if (bSetParent && !ParentId.TrimStartAndEnd().IsEmpty())
				{
					NewParent = ResolveDataLayerInstance(World, ParentId);
					if (NewParent == nullptr)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-not-found"), FString::Printf(TEXT("parentDataLayer '%s' not found."), *ParentId));
					}
					if (NewParent == Inst)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("A DataLayer cannot be its own parent."));
					}
				}

				TUniquePtr<FScopedTransaction> Transaction;
				if (!bDryRun)
				{
					Transaction = MakeUnique<FScopedTransaction>(LOCTEXT("ConfigureDataLayer", "UEAgentKit: Configure DataLayer"));
				}

				int32 Changed = 0;
				if (bSetType && Asset != nullptr && Asset->GetType() != NewType)
				{
					++Changed;
					if (!bDryRun)
					{
						Asset->Modify();
						Asset->SetType(NewType);
						Asset->MarkPackageDirty();
					}
				}
				if (bSetFilter && Asset != nullptr)
				{
					++Changed;
					if (!bDryRun)
					{
						Asset->Modify();
						FResolvedPropertyTarget T;
						FString IgnErr;
						if (ResolveObjectPropertyPath(Asset, TEXT("LoadFilter"), T, IgnErr))
						{
							ImportReflectedPropertyValue(T.Property, T.ValueAddress, MakeShared<FJsonValueString>(LoadFilterStr), IgnErr);
						}
						Asset->MarkPackageDirty();
					}
				}
				if (bSetState && Inst != nullptr)
				{
					++Changed;
					if (!bDryRun)
					{
						Inst->Modify();
						Inst->SetInitialRuntimeState(NewState);
						Inst->MarkPackageDirty();
					}
				}
				bool bInitVis = false;
				if (Params->TryGetBoolField(TEXT("initiallyVisible"), bInitVis) && Inst != nullptr)
				{
					++Changed;
					if (!bDryRun)
					{
						Inst->Modify();
						Inst->SetIsInitiallyVisible(bInitVis);
						Inst->MarkPackageDirty();
					}
				}
				bool bLocked = false;
				if (Params->TryGetBoolField(TEXT("isLocked"), bLocked) && Inst != nullptr)
				{
					++Changed;
					if (!bDryRun)
					{
						Inst->Modify();
						Inst->SetIsLocked(bLocked);
						Inst->MarkPackageDirty();
					}
				}
				if (bSetParent && Inst != nullptr)
				{
					++Changed;
					if (!bDryRun)
					{
						Inst->Modify();
						Inst->SetParent(NewParent);
						Inst->MarkPackageDirty();
					}
				}

				Result->SetStringField(TEXT("assetPath"), Asset ? Asset->GetPathName() : FString());
				Result->SetStringField(TEXT("instanceName"), Inst ? Inst->GetDataLayerFName().ToString() : FString());
				Result->SetNumberField(TEXT("changedFieldCount"), Changed);
				OutResult = Result;
				return true;
			}

			if (Mode.Equals(TEXT("delete"), ESearchCase::IgnoreCase))
			{
				FString TargetId;
				if (!Params->TryGetStringField(TEXT("dataLayer"), TargetId) || TargetId.TrimStartAndEnd().IsEmpty())
				{
					Params->TryGetStringField(TEXT("assetPath"), TargetId);
				}
				if (TargetId.TrimStartAndEnd().IsEmpty())
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("dataLayer (or assetPath) is required for delete."));
				}
				bool bDeleteAsset = false;
				Params->TryGetBoolField(TEXT("deleteAsset"), bDeleteAsset);

				UDataLayerInstance* Inst = ResolveDataLayerInstance(World, TargetId);
				if (Inst == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-not-found"), FString::Printf(TEXT("DataLayer instance '%s' not found in world."), *TargetId));
				}

				UDataLayerAsset* AssetToDelete = const_cast<UDataLayerAsset*>(Inst->GetAsset());
				Result->SetStringField(TEXT("instanceName"), Inst->GetDataLayerFName().ToString());
				Result->SetStringField(TEXT("assetPath"), AssetToDelete ? AssetToDelete->GetPathName() : FString());

				if (bDryRun)
				{
					Result->SetBoolField(TEXT("deletedInstance"), false);
					OutResult = Result;
					return true;
				}

				FScopedTransaction Transaction(LOCTEXT("DeleteDataLayer", "UEAgentKit: Delete DataLayer"));
				AWorldDataLayers* WDL = World->GetWorldDataLayers();
				bool bRemoved = false;
				if (WDL != nullptr)
				{
					WDL->Modify();
					bRemoved = WDL->RemoveDataLayer(Inst);
					if (bRemoved)
					{
						WDL->MarkPackageDirty();
					}
				}
				bool bDeletedAsset = false;
				if (bRemoved && bDeleteAsset && AssetToDelete != nullptr && IsSafeGamePath(AssetToDelete->GetPathName()))
				{
					bDeletedAsset = ObjectTools::DeleteSingleObject(AssetToDelete, /*bPerformReferenceCheck=*/ true);
				}

				Result->SetBoolField(TEXT("deletedInstance"), bRemoved);
				Result->SetBoolField(TEXT("deletedAsset"), bDeletedAsset);
				OutResult = Result;
				return true;
			}

			return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Unsupported manage_data_layer mode '%s'."), *Mode));
		}

		bool HandleAssignDataLayers(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString MapPath;
			FString Mode = TEXT("add");
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			Params->TryGetStringField(TEXT("mode"), Mode);

			if (!Mode.Equals(TEXT("add"), ESearchCase::IgnoreCase)
				&& !Mode.Equals(TEXT("remove"), ESearchCase::IgnoreCase)
				&& !Mode.Equals(TEXT("replace"), ESearchCase::IgnoreCase))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("mode must be add, remove, or replace."));
			}

			TArray<FString> DlIds;
			ReadOptionalStringArray(Params, TEXT("dataLayers"), DlIds);
			if (DlIds.IsEmpty() && !Mode.Equals(TEXT("replace"), ESearchCase::IgnoreCase))
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("dataLayers array is required."));
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false, bLoaded = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoaded, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TArray<UDataLayerInstance*> TargetInstances;
			for (const FString& DlId : DlIds)
			{
				UDataLayerInstance* Inst = ResolveDataLayerInstance(World, DlId);
				if (Inst == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("data-layer-not-found"), FString::Printf(TEXT("DataLayer '%s' not found in world."), *DlId));
				}
				TargetInstances.AddUnique(Inst);
			}

			TArray<AActor*> LoadedActors;
			TArray<FGuid> UnloadedGuids;
			if (!CollectFilteredActorsForBatch(World, Params, LoadedActors, UnloadedGuids, MaxBatchActors, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TUniquePtr<FScopedTransaction> Transaction;
			if (!bDryRun)
			{
				Transaction = MakeUnique<FScopedTransaction>(LOCTEXT("AssignDataLayers", "UEAgentKit: Assign DataLayers"));
			}

			int32 ModifiedCount = 0;
			TArray<TSharedPtr<FJsonValue>> ModifiedGuids;
			TArray<TSharedPtr<FJsonValue>> PinnedGuids;

			auto ApplyToActor = [&](AActor* Actor, bool bPinned)
			{
				if (Actor == nullptr) { return; }
				bool bAnyChanged = false;
#if WITH_EDITOR
				if (Mode.Equals(TEXT("replace"), ESearchCase::IgnoreCase))
				{
					bAnyChanged = true;
					if (!bDryRun)
					{
						Actor->Modify();
						Actor->RemoveAllDataLayers();
						for (UDataLayerInstance* Inst : TargetInstances)
						{
							Actor->AddDataLayer(Inst);
						}
						Actor->MarkPackageDirty();
					}
				}
				else if (Mode.Equals(TEXT("add"), ESearchCase::IgnoreCase))
				{
					for (UDataLayerInstance* Inst : TargetInstances)
					{
						if (!Actor->GetDataLayerInstancesForLevel().Contains(Inst))
						{
							bAnyChanged = true;
							if (!bDryRun)
							{
								Actor->Modify();
								Actor->AddDataLayer(Inst);
								Actor->MarkPackageDirty();
							}
						}
					}
				}
				else if (Mode.Equals(TEXT("remove"), ESearchCase::IgnoreCase))
				{
					for (UDataLayerInstance* Inst : TargetInstances)
					{
						if (Actor->GetDataLayerInstancesForLevel().Contains(Inst))
						{
							bAnyChanged = true;
							if (!bDryRun)
							{
								Actor->Modify();
								Actor->RemoveDataLayer(Inst);
								Actor->MarkPackageDirty();
							}
						}
					}
				}
				const FString GStr = Actor->GetActorGuid().ToString(EGuidFormats::DigitsWithHyphensLower);
				if (bAnyChanged)
				{
					++ModifiedCount;
					ModifiedGuids.Add(MakeShared<FJsonValueString>(GStr));
				}
				if (bPinned)
				{
					PinnedGuids.Add(MakeShared<FJsonValueString>(GStr));
				}
#endif
			};

			for (AActor* A : LoadedActors)
			{
				ApplyToActor(A, false);
			}
#if WITH_EDITOR
			UWorldPartition* WP = World->GetWorldPartition();
			for (const FGuid& G : UnloadedGuids)
			{
				if (bDryRun)
				{
					FWorldPartitionReference TempRef(WP, G);
					ApplyToActor(TempRef.GetActor(), false);
				}
				else
				{
					AActor* A = nullptr;
					bool bAlready = false;
					FString PinErr;
					if (!PinExternalActor(WP, G, A, bAlready, PinErr) || A == nullptr)
					{
						if (Transaction.IsValid()) { Transaction->Cancel(); }
						return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-load-failed"), PinErr);
					}
					ApplyToActor(A, !bAlready);
				}
			}
#endif

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("assign_data_layers"));
			Result->SetStringField(TEXT("mode"), Mode);
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());
			Result->SetNumberField(TEXT("matchedActorCount"), LoadedActors.Num() + UnloadedGuids.Num());
			Result->SetNumberField(TEXT("modifiedActorCount"), ModifiedCount);
			Result->SetArrayField(TEXT("modifiedActorGuids"), ModifiedGuids);
			Result->SetNumberField(TEXT("pinnedActorCount"), PinnedGuids.Num());
			Result->SetArrayField(TEXT("pinnedActorGuids"), PinnedGuids);
			OutResult = Result;
			return true;
		}

		// =========================================================================
		// 4. Classic Streaming Sublevel Handler
		// =========================================================================

		TSubclassOf<ULevelStreaming> ResolveStreamingClass(const FString& Spec)
		{
			if (Spec.Equals(TEXT("AlwaysLoaded"), ESearchCase::IgnoreCase)
				|| Spec.Equals(TEXT("LevelStreamingAlwaysLoaded"), ESearchCase::IgnoreCase))
			{
				return ULevelStreamingAlwaysLoaded::StaticClass();
			}
			return ULevelStreamingDynamic::StaticClass();
		}

		bool HandleManageSublevel(
			const TSharedPtr<FJsonObject>& Params,
			const bool bDryRun,
			TSharedPtr<FJsonObject>& OutResult,
			FString& OutErrorCode,
			FString& OutErrorMessage)
		{
			FString Mode, MapPath, RawSublevelPath;
			Params->TryGetStringField(TEXT("mode"), Mode);
			if (Mode.IsEmpty()) { Params->TryGetStringField(TEXT("subAction"), Mode); }
			Params->TryGetStringField(TEXT("mapPath"), MapPath);
			Params->TryGetStringField(TEXT("sublevelPath"), RawSublevelPath);

			if (Mode.IsEmpty())
			{
				return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), TEXT("mode must be one of add, create, remove, configure, move_actors."));
			}

			UWorld* World = nullptr;
			bool bIsCurrent = false, bLoaded = false;
			if (!ResolveTargetWorld(MapPath, World, bIsCurrent, bLoaded, OutErrorCode, OutErrorMessage))
			{
				return false;
			}

			TSharedRef<FJsonObject> Result = MakeShared<FJsonObject>();
			Result->SetStringField(TEXT("action"), TEXT("manage_sublevel"));
			Result->SetStringField(TEXT("mode"), Mode);
			Result->SetBoolField(TEXT("dryRun"), bDryRun);
			Result->SetBoolField(TEXT("saved"), false);
			Result->SetStringField(TEXT("worldPath"), World->GetPathName());

			auto FindStreaming = [&](const FString& SubPkg) -> ULevelStreaming*
			{
				for (ULevelStreaming* S : World->GetStreamingLevels())
				{
					if (S != nullptr && S->GetWorldAssetPackageName().Equals(SubPkg, ESearchCase::IgnoreCase))
					{
						return S;
					}
				}
				return nullptr;
			};

			if (Mode.Equals(TEXT("add"), ESearchCase::IgnoreCase) || Mode.Equals(TEXT("create"), ESearchCase::IgnoreCase))
			{
				FString SubPkg, SubObj, SubAsset;
				if (!NormalizeGameAssetPath(RawSublevelPath, SubPkg, SubObj, SubAsset))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ sublevelPath: %s"), *RawSublevelPath));
				}

				FString StreamClassStr = TEXT("Dynamic");
				Params->TryGetStringField(TEXT("streamingClass"), StreamClassStr);
				TSubclassOf<ULevelStreaming> StreamClass = ResolveStreamingClass(StreamClassStr);

				FTransform LevelTf = FTransform::Identity;
				const TSharedPtr<FJsonObject>* TfObj = nullptr;
				if (Params->TryGetObjectField(TEXT("transform"), TfObj) && TfObj != nullptr && TfObj->IsValid())
				{
					bool bAny = false;
					FString Err;
					if (!ParseTransformJson(*TfObj, LevelTf, bAny, Err))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), Err);
					}
				}

				if (FindStreaming(SubPkg) != nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("sublevel-already-exists"), FString::Printf(TEXT("Sublevel '%s' is already attached to world."), *SubPkg));
				}

				if (Mode.Equals(TEXT("add"), ESearchCase::IgnoreCase) && !FPackageName::DoesPackageExist(SubPkg))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-not-found"), FString::Printf(TEXT("Sublevel map does not exist on disk: %s"), *SubPkg));
				}
				if (Mode.Equals(TEXT("create"), ESearchCase::IgnoreCase) && FPackageName::DoesPackageExist(SubPkg))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-already-exists"), FString::Printf(TEXT("Sublevel map already exists on disk: %s"), *SubPkg));
				}

				Result->SetStringField(TEXT("sublevelPath"), SubPkg);
				Result->SetStringField(TEXT("streamingClass"), StreamClass->GetName());

				if (bDryRun)
				{
					Result->SetBoolField(TEXT("applied"), false);
					OutResult = Result;
					return true;
				}

				FScopedTransaction Transaction(LOCTEXT("AddOrCreateSublevel", "UEAgentKit: Add/Create Sublevel"));
				ULevelStreaming* Added = nullptr;
				if (Mode.Equals(TEXT("add"), ESearchCase::IgnoreCase))
				{
					Added = UEditorLevelUtils::AddLevelToWorld(World, *SubPkg, StreamClass, LevelTf);
				}
				else
				{
					const FString Filename = FPackageName::LongPackageNameToFilename(SubPkg, FPackageName::GetMapPackageExtension());
					UEditorLevelUtils::FCreateNewStreamingLevelForWorldParams CreateParams(StreamClass, Filename);
					CreateParams.bUseSaveAs = false;
					CreateParams.Transform = LevelTf;
					Added = UEditorLevelUtils::CreateNewStreamingLevelForWorld(*World, CreateParams);
				}

				if (Added == nullptr)
				{
					Transaction.Cancel();
					return Fail(OutErrorCode, OutErrorMessage, TEXT("sublevel-operation-failed"), FString::Printf(TEXT("Failed to %s sublevel '%s'."), *Mode, *SubPkg));
				}

				World->MarkPackageDirty();
				Result->SetBoolField(TEXT("applied"), true);
				Result->SetStringField(TEXT("streamingClass"), Added->GetClass()->GetName());
				Result->SetObjectField(TEXT("transform"), ExportTransformJson(Added->LevelTransform));
				OutResult = Result;
				return true;
			}

			if (Mode.Equals(TEXT("remove"), ESearchCase::IgnoreCase))
			{
				FString SubPkg, SubObj, SubAsset;
				if (!NormalizeGameAssetPath(RawSublevelPath, SubPkg, SubObj, SubAsset))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ sublevelPath: %s"), *RawSublevelPath));
				}
				ULevelStreaming* Streaming = FindStreaming(SubPkg);
				if (Streaming == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("sublevel-not-found"), FString::Printf(TEXT("Sublevel '%s' is not attached to world."), *SubPkg));
				}
				Result->SetStringField(TEXT("sublevelPath"), SubPkg);
				if (bDryRun)
				{
					Result->SetBoolField(TEXT("removed"), false);
					OutResult = Result;
					return true;
				}
				bool bRemoved = false;
				if (ULevel* LoadedLevel = Streaming->GetLoadedLevel())
				{
					bRemoved = UEditorLevelUtils::RemoveLevelFromWorld(LoadedLevel, /*bClearSelection=*/ true, /*bResetTransBuffer=*/ true);
				}
				else
				{
					World->Modify();
					bRemoved = World->RemoveStreamingLevel(Streaming);
					World->MarkPackageDirty();
				}
				Result->SetBoolField(TEXT("removed"), bRemoved);
				OutResult = Result;
				return true;
			}

			if (Mode.Equals(TEXT("configure"), ESearchCase::IgnoreCase))
			{
				FString SubPkg, SubObj, SubAsset;
				if (!NormalizeGameAssetPath(RawSublevelPath, SubPkg, SubObj, SubAsset))
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ sublevelPath: %s"), *RawSublevelPath));
				}
				ULevelStreaming* Streaming = FindStreaming(SubPkg);
				if (Streaming == nullptr)
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("sublevel-not-found"), FString::Printf(TEXT("Sublevel '%s' is not attached to world."), *SubPkg));
				}
				Result->SetStringField(TEXT("sublevelPath"), SubPkg);

				TUniquePtr<FScopedTransaction> Transaction;
				if (!bDryRun)
				{
					Transaction = MakeUnique<FScopedTransaction>(LOCTEXT("ConfigureSublevel", "UEAgentKit: Configure Sublevel"));
				}

				int32 Changed = 0;
				FString StreamClassStr;
				if (Params->TryGetStringField(TEXT("streamingClass"), StreamClassStr) && !StreamClassStr.IsEmpty())
				{
					TSubclassOf<ULevelStreaming> TargetClass = ResolveStreamingClass(StreamClassStr);
					if (Streaming->GetClass() != TargetClass)
					{
						++Changed;
						if (!bDryRun)
						{
							if (ULevelStreaming* Replaced = UEditorLevelUtils::SetStreamingClassForLevel(Streaming, TargetClass))
							{
								Streaming = Replaced;
							}
						}
					}
				}

				const TSharedPtr<FJsonObject>* TfObj = nullptr;
				if (Params->TryGetObjectField(TEXT("transform"), TfObj) && TfObj != nullptr && TfObj->IsValid())
				{
					FTransform NewTf = Streaming->LevelTransform;
					bool bAny = false;
					FString Err;
					if (!ParseTransformJson(*TfObj, NewTf, bAny, Err))
					{
						if (Transaction.IsValid()) { Transaction->Cancel(); }
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), Err);
					}
					if (bAny && !Streaming->LevelTransform.Equals(NewTf, 1e-3))
					{
						++Changed;
						if (!bDryRun)
						{
							Streaming->Modify();
							Streaming->LevelTransform = NewTf;
						}
					}
				}

				if (ULevelStreamingDynamic* Dyn = Cast<ULevelStreamingDynamic>(Streaming))
				{
					bool bInitLoaded = false;
					if (Params->TryGetBoolField(TEXT("initiallyLoaded"), bInitLoaded) && (Dyn->bInitiallyLoaded != 0) != bInitLoaded)
					{
						++Changed;
						if (!bDryRun)
						{
							Dyn->Modify();
							Dyn->bInitiallyLoaded = bInitLoaded ? 1 : 0;
						}
					}
					bool bInitVisible = false;
					if (Params->TryGetBoolField(TEXT("initiallyVisible"), bInitVisible) && (Dyn->bInitiallyVisible != 0) != bInitVisible)
					{
						++Changed;
						if (!bDryRun)
						{
							Dyn->Modify();
							Dyn->bInitiallyVisible = bInitVisible ? 1 : 0;
						}
					}
				}

				bool bShouldLoad = false;
				if (Params->TryGetBoolField(TEXT("shouldBeLoaded"), bShouldLoad))
				{
					++Changed;
					if (!bDryRun)
					{
						Streaming->SetShouldBeLoaded(bShouldLoad);
						World->FlushLevelStreaming();
					}
				}
				bool bVisible = false;
				if (Params->TryGetBoolField(TEXT("editorVisible"), bVisible))
				{
					++Changed;
					if (!bDryRun && Streaming->GetLoadedLevel() != nullptr)
					{
						UEditorLevelUtils::SetLevelVisibility(Streaming->GetLoadedLevel(), bVisible, false);
					}
				}

				if (!bDryRun && Changed > 0)
				{
					World->MarkPackageDirty();
				}

				Result->SetStringField(TEXT("streamingClass"), Streaming->GetClass()->GetName());
				Result->SetObjectField(TEXT("transform"), ExportTransformJson(Streaming->LevelTransform));
				Result->SetNumberField(TEXT("changedFieldCount"), Changed);
				OutResult = Result;
				return true;
			}

			if (Mode.Equals(TEXT("move_actors"), ESearchCase::IgnoreCase))
			{
				ULevel* DestLevel = nullptr;
				if (RawSublevelPath.TrimStartAndEnd().IsEmpty() || RawSublevelPath.Equals(TEXT("PersistentLevel"), ESearchCase::IgnoreCase))
				{
					DestLevel = World->PersistentLevel;
					Result->SetStringField(TEXT("destLevel"), TEXT("PersistentLevel"));
				}
				else
				{
					FString SubPkg, SubObj, SubAsset;
					if (!NormalizeGameAssetPath(RawSublevelPath, SubPkg, SubObj, SubAsset))
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Invalid /Game/ sublevelPath: %s"), *RawSublevelPath));
					}
					ULevelStreaming* Streaming = FindStreaming(SubPkg);
					if (Streaming == nullptr || Streaming->GetLoadedLevel() == nullptr)
					{
						return Fail(OutErrorCode, OutErrorMessage, TEXT("sublevel-not-found"), FString::Printf(TEXT("Loaded sublevel '%s' not found."), *SubPkg));
					}
					DestLevel = Streaming->GetLoadedLevel();
					Result->SetStringField(TEXT("destLevel"), SubPkg);
				}

				TArray<AActor*> LoadedActors;
				TArray<FGuid> UnloadedGuids;
				if (!CollectFilteredActorsForBatch(World, Params, LoadedActors, UnloadedGuids, 64, OutErrorCode, OutErrorMessage))
				{
					return false;
				}
				if (LoadedActors.IsEmpty())
				{
					return Fail(OutErrorCode, OutErrorMessage, TEXT("actor-not-found"), TEXT("No loaded actors matched for move_actors."));
				}

				Result->SetNumberField(TEXT("matchedActorCount"), LoadedActors.Num());
				if (bDryRun)
				{
					Result->SetNumberField(TEXT("movedCount"), 0);
					OutResult = Result;
					return true;
				}

				FScopedTransaction Transaction(LOCTEXT("MoveActorsToSublevel", "UEAgentKit: Move Actors to Sublevel"));
				const int32 Moved = UEditorLevelUtils::MoveActorsToLevel(
					LoadedActors,
					DestLevel,
					/*bWarnAboutReferences=*/ false,
					/*bWarnAboutRenaming=*/ false);
				World->MarkPackageDirty();
				if (DestLevel != nullptr)
				{
					DestLevel->MarkPackageDirty();
				}
				Result->SetNumberField(TEXT("movedCount"), Moved);
				OutResult = Result;
				return true;
			}

			return Fail(OutErrorCode, OutErrorMessage, TEXT("world-invalid-parameters"), FString::Printf(TEXT("Unsupported manage_sublevel mode '%s'."), *Mode));
		}
	}

	bool TryDispatchP0BEdit(
		const FString& Action,
		const TSharedPtr<FJsonObject>& Params,
		const bool bDryRun,
		TSharedPtr<FJsonObject>& OutResult,
		FString& OutErrorCode,
		FString& OutErrorMessage,
		bool& bOutHandled)
	{
		bOutHandled = true;
		if (Action == TEXT("create_map"))
		{
			return HandleCreateMap(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("duplicate_map"))
		{
			return HandleDuplicateMap(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("open_map"))
		{
			return HandleOpenMap(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("close_map"))
		{
			return HandleCloseMap(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("release_external_actors"))
		{
			return HandleReleaseExternalActors(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("spawn_actor"))
		{
			return HandleSpawnActor(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("duplicate_actor"))
		{
			return HandleDuplicateActor(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("delete_actor"))
		{
			return HandleDeleteActor(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("set_actor_properties"))
		{
			return HandleSetActorProperties(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("batch_edit_actors"))
		{
			return HandleBatchEditActors(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("manage_data_layer"))
		{
			return HandleManageDataLayer(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("assign_data_layers"))
		{
			return HandleAssignDataLayers(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		if (Action == TEXT("manage_sublevel"))
		{
			return HandleManageSublevel(Params, bDryRun, OutResult, OutErrorCode, OutErrorMessage);
		}
		bOutHandled = false;
		return false;
	}
}

#undef LOCTEXT_NAMESPACE
