using UnrealBuildTool;

public class UEAgentKitEditorTests : ModuleRules
{
	public UEAgentKitEditorTests(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;

		PublicDependencyModuleNames.AddRange(
			new string[]
			{
				"Core",
				"CoreUObject",
				"Engine",
				"UEAgentKitEditor"
			});

		PrivateDependencyModuleNames.AddRange(
			new string[]
			{
				"AssetRegistry",
				"BlueprintGraph",
				"EditorFramework",
				"GraphEditor",
				"InputCore",
				"Json",
				"Kismet",
				"LevelEditor",
				"Niagara",
				"Projects",
				"Slate",
				"SlateCore",
				"ToolMenus",
				"UnrealEd"
			});
	}
}
