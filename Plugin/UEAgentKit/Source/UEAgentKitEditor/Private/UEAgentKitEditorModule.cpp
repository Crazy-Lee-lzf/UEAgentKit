#include "EditorBridge.h"
#include "NativePreviewMenuSettings.h"
#include "WorldEditCore.h"
#include "Native/NativeGraphMenuBinding.h"
#include "Native/NativeNodeRegistry.h"
#include "Misc/CommandLine.h"
#include "Misc/Parse.h"
#include "Modules/ModuleManager.h"

#if WITH_DEV_AUTOMATION_TESTS
#include "BlueprintEditSessionUIGate.h"
#endif

class FUEAgentKitEditorModule final : public IModuleInterface
{
public:
	virtual void StartupModule() override
	{
		const bool bAutomationChild = FParse::Param(FCommandLine::Get(), TEXT("UEAgentKitAutomationChild"));
		FUEAgentKitNativePreviewSettings::InitializeFromStartup(bAutomationChild);
		if (GIsEditor && !IsRunningCommandlet() && !bAutomationChild)
		{
			// Read-only native registry.  Off by default; a missing/invalid
			// manifest only disables the native surface (legacy P12 is untouched).
			FNativeNodeRegistry& NativeRegistry = FNativeNodeRegistry::Get();
			NativeRegistry.Initialize(FNativeNodeRegistry::ParseMode(FNativeNodeRegistry::ReadConfiguredModeText()));

			EditorBridge = MakeUnique<FUEAgentKitEditorBridge>();
			EditorBridge->Start();
			// T7 is opt-in only in active mode.  Shadow deliberately has no UI;
			// its read-only registry remains available through native.invoke.
			if (FUEAgentKitNativeGraphMenu::IsModeEligible(NativeRegistry.GetMode())
				&& NativeRegistry.IsAvailable())
			{
				NativeGraphMenu = MakeShared<FUEAgentKitNativeGraphMenu>();
				NativeGraphMenu->Startup();
			}
		}
	}

	virtual void ShutdownModule() override
	{
		UEAgentKitWorldEdit::ClearAllPinnedExternalActors();
#if WITH_DEV_AUTOMATION_TESTS
		// Never leave a disabled graph widget behind if the module unloads.
		UEAgentKitBlueprintEdit::FBlueprintEditSessionUIGate::Get().ClearSessionTarget();
#endif
		if (NativeGraphMenu.IsValid())
		{
			NativeGraphMenu->Shutdown();
			NativeGraphMenu.Reset();
		}
		if (EditorBridge.IsValid())
		{
			EditorBridge->Stop();
			EditorBridge.Reset();
		}
		FNativeNodeRegistry::Get().Shutdown();
	}

private:
	TUniquePtr<FUEAgentKitEditorBridge> EditorBridge;
	TSharedPtr<FUEAgentKitNativeGraphMenu> NativeGraphMenu;
};

IMPLEMENT_MODULE(FUEAgentKitEditorModule, UEAgentKitEditor)
