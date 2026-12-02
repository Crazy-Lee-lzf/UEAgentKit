using UnrealBuildTool;

public class UEAgentKitEditor : ModuleRules
{
	public UEAgentKitEditor(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;

		PublicDependencyModuleNames.AddRange(
			new string[]
			{
				"Core",
				"CoreUObject",
				"Engine",
				"Json"
			});

		PrivateDependencyModuleNames.AddRange(
			new string[]
			{
				"AdvancedPreviewScene",
				"ApplicationCore",
				"AssetRegistry",
				"AssetTools",
				"BlueprintGraph",
				"CurveEditor",
				"DataHierarchyEditor",
				"DataLayerEditor",
				"DataValidation",
				"EditorFramework",
				"EditorWidgets",
				"GraphEditor",
				"InputCore",
				"JsonUtilities",
				"Kismet",
				"LevelEditor",
				"LevelSequence",
				"MaterialEditor",
				"MovieScene",
				"MovieSceneTracks",
				"Networking",
				"Niagara",
				"NiagaraEditor",
				"Projects",
				"PropertyEditor",
				"RHI",
				"RenderCore",
				"Renderer",
				"Sequencer",
				"TimeManagement",
				"ToolWidgets",
				"Slate",
				"SlateCore",
				"SlateRHIRenderer",
				"Sockets",
				"ToolMenus",
				"UnrealEd"
			});
	}
}
