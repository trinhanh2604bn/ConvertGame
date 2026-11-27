# UI implementation audit — Kitty Jam (2026-11-11)

This audit reads current C# and serialized Unity assets. It does not run Unity or
prove which camera/material is active in a particular captured frame. The game
agents were running during inspection; source can change after this snapshot.

## Actual construction path

1. EditorBuildSettings enables SplashScene, then MainScene.
2. LevelManager.Initialize opens Home through GameController.SetupMenuSystem;
   the Play path calls GameController.SetupGame.
3. SetupGame selects the level and resolves LevelManager.GetLevelScreen.
   SetupLevel hides the Home menu. CreateLevelScreen instantiates that original
   level prefab under levelContainer; it does not reconstruct a reference layout.
4. SpawnAreaController.Awake finds ItemContainers and initializes each one.
5. ItemContainer reads ItemContainerSetup and creates/initializes Item children.
   Item.InitializeItem → ItemSkin.SetSkin → ItemManager.GetModel → ItemModel.itemSprite.
6. The cluster uses ItemContainerSkin; its revealed background is Baloon-BG plus
   Baloon-Light. TargetItemContainerSkin separately selects lowerbox/lowerfront/
   topbox sprites from ItemModel. This is world-space SpriteRenderer content,
   layered with MainScene's UI Canvases and result popups.

## Verified findings

| Finding | Direct evidence | Implication |
| --- | --- | --- |
| Base appearance is still the recovered APK appearance | Current Level 4.prefab, ItemManager.prefab and ItemContainerSkin.prefab are byte-for-byte identical to their original export counterparts | Restoring functional code did not replace the board art/layout with the producer's reference design |
| Clusters deliberately render bubble artwork | ItemContainerSkin.prefab resolves sprite GUIDs to Baloon-BG, Baloon-Light and hidden variants | The bubbles are actual configured assets, not a font/CSS issue or merely an accidentally shown popup |
| Cat and target assets are selected by colour only | ItemManager itemInfos maps redcat/greencat/orangecat/etc. and lowerbox/topbox variants; ItemSkin and TargetItemContainerSkin assign them directly | There is no current model selection path for the reference's different basket/cat art |
| Cluster visual reconstruction remains incomplete | ItemContainerSkin.SetSize, SetOutline, EnableOutlines and SetOutline(bool) are empty; ItemContainer.InitializeContainer calls SetRevealState but not SetSize | No completed size/shape restoration path is present; implementing outlines alone cannot supply missing basket artwork |
| A newly recovered path fits visual size to physics | ItemContainer.cs scales newly instantiated skin to circle.radius / first renderer sprite radius and places it at circle.offset | Visual scale is derived from collider geometry, not measured reference boxes. This can affect sizing; exact on-screen displacement needs runtime confirmation |
| Camera/environment remain serialized export values | Level 4 Environment/GameArea/Frame objects; orthographic size 6.5 and blue clear colour [0.4078,0.5059,0.8314] | The green HUD/wood tray reference has not been demonstrated to exist in this rendering path. Clear colour alone does not prove the final background |

GUID resolution was checked against Assets/Sprite and Assets/Resources/prefabs
metadata only. No Library/package cache search was performed.

## What cannot be concluded from this inspection

- A standalone TargetItemContainerSkin prefab with unassigned renderer fields
  does not prove the instantiated level uses null fields. Level prefab instances
  can carry their own fully wired component references.
- An AI research note claiming a different game/version is not independent proof
  of APK provenance, missing bundles or original gameplay. The verified narrower
  conclusion is that the current serialized art is different from the supplied
  reference appearance. A 3D-looking picture does not prove mesh assets are required.
- A fail/tutorial screenshot and Level 4 normal gameplay are different states.
  Compare matched states before measuring exact deltas or camera correctness.
- More communication rules do not themselves change Unity rendering. The missing
  art/layout must actually be implemented and captured.

## Concrete repair order for the assigned Dev/Tester/PM

1. Capture real Level 4 gameplay and failure separately; record active cameras,
   level/sublevel, visible canvases, renderer assets and settled animation state.
2. Map the reference's tray, each basket shape, cats, target basket, buffer dishes,
   HUD and popup to confirmed existing assets or an explicit missing-art request.
3. Use the original reference crop → request_asset → NodeCanvas for genuinely
   missing components, keeping movable components and transparency separate.
   Reusing unrelated bubble/box art is not a visual restoration.
4. Restore a coherent prefab hierarchy and reference-based layout. Make visual
   bounds explicit rather than using the collider as the artwork specification.
   Preserve input/physics/gameplay contracts and original asset provenance.
5. Complete the skin size/state/layer path using the chosen artwork. Do not fix
   standalone placeholders when the actual runtime level has different wiring.
6. Tester captures all named reference states at matching viewport; PM checks
   current comparison sheets and element differences. Functional tests and
   safe-area containment remain necessary but insufficient for visual approval.

No production game file was changed by this audit, and no new Unity/gameplay test
result is claimed. The audit was passed to the running Studio as technical evidence.
