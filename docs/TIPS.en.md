[Project home](../README.md) · [User guide](../slime2d_skin/README.md#english-guide) · [简体中文](TIPS.md)

# Tips and troubleshooting for hands and feet

Use this guide to lay out UVs, position whorls, steer ridges and connect materials. For a first test, [generate a height map on a plane](../slime2d_skin/README.md#make-a-first-map). The button names here match the English interface in **v1.6.0**. If a button looks shorter, widen the Slime2D sidebar.

> [!WARNING]
> **Work in a separate copy.** Blender may crash while RidgeFlow is running. Save the original, then use **File → Save As** and check that you have the copy open before generating materials.

| Topic | Quick links |
| --- | --- |
| UV layout | [Broken ridges](#ridges-break-at-a-uv-seam) · [Check the island](#check-the-island-after-editing-uvs) |
| Discs | [Spacing and whorls](#adjust-ridge-spacing-and-whorl-position-on-one-toe) · [Sync controls](#controls-stay-in-place-after-a-disc-edit) |
| Guides | [Sync edits](#curve-or-barrier-edits-do-not-appear-in-the-other-view) · [Snapping](#control-points-jump-in-2d) · [Barrier influence](#a-barrier-changes-nearby-ridge-flow) |
| Turns | [Guide influence](#ridges-do-not-follow-the-guide-closely) · [Ridge density](#adjust-ridge-density-around-a-turn) · [Turn controls](#choose-the-inner-or-outer-turn-control) |
| Materials | [Sculpted detail](#add-ridges-while-preserving-sculpted-detail) · [Texture alignment](#the-exported-texture-is-offset-or-the-relief-looks-wrong) |
| Preview | [Blocks in Live](#blocks-or-jagged-lines-in-live-preview) · [Diagonal lines](#diagonal-lines-remain-in-the-render-after-an-l4-refresh) |
| Painting | [Stray paint](#stray-paint-appears-on-the-model) |

## UV layout

### Ridges break at a UV seam

**Likely cause**　RidgeFlow works on the unwrapped UV island. A seam across the toe pads or the ball of the foot can leave neighboring faces far apart in UV space, splitting a projected guide.

**Steps**　If your model already has textures, you can add a UV layer just for ridges. Seam marks belong to the mesh and are shared by all UV layers. Check which layer is active before unwrapping.

For a foot, decide which stretch of skin you want to keep continuous from the toe pads to the ball of the foot. Route seams away from that area wherever the topology allows. For a hand, follow the same steps with the wrist and fingernails.

![Five separate seams run from five nail loops to one wrist or ankle loop](media/seams.en.svg)

*The diagram shows connectivity. Choose the actual paths along the edges of your mesh.*

In Edit Mode, switch to Edge Select. For each selection below, choose **Ctrl + E → Mark Seam**.

1. **One large loop.** Mark a complete loop around the ankle where the foot meets the lower leg.
2. **Five small loops.** Mark a separate closed loop around the rim of each toenail. Check that all five loops are closed.
3. **Five connecting seams.** From each nail loop, follow a continuous, fairly straight chain of edges all the way to the ankle loop. Each path reaches the ankle independently. Keep the paths separate and avoid chaining nail loops together.
4. **Unwrap and inspect.** Select the faces, check the active UV layer and use **U → Unwrap**. Look for a continuous patch from the toe pads to the forefoot. Check for overlaps or stretching at the roots of the toes and between them.

> **Quick check**　Start at any nail loop and trace its seam to the ankle. You should reach the ankle without passing through another nail loop. Repeat for all five.

If one island has its own texture, try using **70–80%** of the canvas height for that island. Adjust the margin to leave room for the outer wall.

### Check the island after editing UVs

**How it works**　Gold outlines the UV island. Cyan marks the expanded collision wall. RidgeFlow can pick the island from a selected face or use its index. Islands are numbered from largest to smallest by UV area, starting at **0**.

**Check the selection**　For a sole, activate the UV layer you use for ridges on the target mesh. Enter Edit Mode, deselect everything and select just one face on the sole.

- **For a new group**, keep that face selected and click **Create First Simulator**. If you already have an empty group, click **Create 2D Simulator** in ①.
- **After editing UVs in an existing group**, click **Update UV Island and Wall** in **① Target and UVs**. To select by number, switch to Object Mode, set **UV Island**, then click **Update UV Island and Wall**.

Check that the gold outline follows the island containing the sole. If you moved or scaled the UVs, check the discs and guides, adjust them if needed and refresh L4.

## Placing whorls

Try one small disc on each toe pad and a larger ellipse on the ball of the foot. Place the 3D cursor at a whorl center and click **Add at Cursor** in ②. Use guides to connect the arch and heel. For a guides-only layout, remove every disc.

### Adjust ridge spacing and whorl position on one toe

**How it works**　This is a normal texture mapping adjustment. UVs determine which point on the texture corresponds to each point on the model. Scaling a patch of UVs changes how much of the texture it covers. Moving the UVs changes where the pattern lands on the skin.

**Adjustment**　Keep the global density unchanged. Generate an L4 map with clearly visible ridges. Open Material Preview next to the UV Editor and watch the same toe as you work.

1. Select UVs near the whorl center. Press **O** to enable Proportional Editing. During a transform, scroll to adjust the radius until it covers just that toe. Watch the neighboring toes for unwanted movement.
2. **Ridges too wide?** Press **S** and enlarge the local UV area slightly. On the same map, the patch of skin now samples more ridges. Scale the UVs down if the ridges are too close together.
3. **Whorl off center?** Press **G** to nudge the UVs while watching the toe pad on the model. Check for overlaps or folds, update the wall and refresh L4.

### Controls stay in place after a disc edit

**Why it happens**　Edit Mode changes the disc mesh. Leaving with Tab alone can leave its control empty and 3D marker at their old positions. Playback may still use the previous simulation state.

**Steps**　Click **Edit Discs in Top View** in ②. Hover over a disc and press **L** to select its connected mesh. Move, rotate, scale or use Proportional Editing to reshape it. The simulation depends on the original vertex layout, so keep the disc topology intact. Use **Add Disc** and **Remove Disc** for whole discs.

Finish with **Finish and Sync Empties**. If you already pressed Tab to leave Edit Mode, choose the button that matches your last edit.

| Last edit | Button in ② | What moves |
| --- | --- | --- |
| Reshaped discs in Edit Mode | **Align Empties** | Control empties and 3D markers move to the new disc centers. |
| Placed control empties in Object Mode | **Align Discs** | The starting position and rotation of each disc follow its control. |

## Guides and turns

### Curve or barrier edits do not appear in the other view

**Likely cause**　The 3D curve and its 2D controls are linked by projection. Editing gives a preview. Finishing the edit updates the projection and collision edges from the final stroke.

**Steps**　Select the 3D curve or its 2D control curve and press **Tab**. Move control points or adjust Bézier handles to round the tip. Finish in ③ with **Finish 3D and Sync to 2D** for a 3D edit or **Finish 2D and Sync to 3D** for a 2D edit.

### Control points jump in 2D

**Likely cause**　Surface snapping can stay active after you leave the 3D surface. Dragging a point in the simulation area can snap it back onto nearby geometry.

**Steps**　Check the magnet icon. If it is active, press **Shift + Tab** to turn snapping off before moving 2D points.

### A barrier changes nearby ridge flow

**Why it happens**　A single stroke can block discs and steer ridges. A barrier with nonzero influence can still change the surrounding pattern.

**Steps**　Select the line in ③, leave **Use as Collision Barrier** enabled and set **Influence** to **0**. For a little steering, increase it gradually toward 0.3. Replay from the start to check the collision, then refresh L4 for the pattern.

### Ridges do not follow the guide closely

**Likely cause**　The selected guide’s **Influence** may be too low. The ridges still tend to spread outward from the discs along their original paths.

**Steps**　Keep the stroke and finish syncing. Select the existing guide. In ③, look for its name under **Guide** and gradually raise **Influence**. **Default Influence** applies only to new guides. In ⑤, set **Preview** to **L4 Map** and **Fill** to **Inside Wall** or **Full UV Canvas**. Click **Refresh L4 Height Map** after each change and wait for it to finish before comparing the same bend.

**With no discs**　When the full canvas has no other direction reference, each participating guide supplies its full direction. Influence acts much like a switch. Set it to 0 to disable steering, adjust the width, or add a disc for a reference direction. Phase locking and turn controls use separate criteria.

If the ridges already follow the turn but the stroke falls between two ridges, try adjusting the phase. With the selected guide’s influence at **0.5 or higher**, enable **Align Ridge Crest to Guide** and refresh L4 to encourage a ridge crest to sit on the stroke.

### Adjust ridge density around a turn

**How it works**　With **Influence Radius** held constant, increasing density brings more ridges within the guide’s reach. This gives the pattern more room to change direction and blend into neighboring ridges around a bend.

**Suggested settings**　If only a few ridges fit in the bend, leave the stroke, influence and width unchanged. In ⑤, raise **Density (max 400)** to about **100**, refresh L4 and compare the same bend.

For fingerprints, palms and soles, try **200–230** as a starting range. Adjust for UV coverage and the desired spacing. The slider stops at 200. Click the field to enter a higher value.

**Check the spacing first.** Section ⑤ shows the map size and predicted ridge spacing. Turn and elastic constraints switch off below 3.5 pixels. At simulation scale 3 with a 2048 cap, stay at or below a density of 194. To keep those effects at 200–230, try a 3072 cap. Even with a 4096 cap, density 400 gives only about 3.41 pixels.

Initial maps at 2048 pixels and above run in the background. A single 4096² float image takes about 256 MiB. Calculation, the previous map and packing need additional memory. If memory is tight, cancel and lower both density and resolution before refreshing.

> **Density and strength**　Density controls the distance between ridges. To soften the relief while keeping the spacing, reduce the strength of the ridge bump layer.

### Choose the inner or outer turn control

**Why it happens**　The inner control works outward from the center. The outer control works inward from the sides and is available only in Elastic mode.

**Steps**　In ⑤, select **L4 Map** and **Elastic**. Change one value at a time.

![One arch-shaped guide, nested inner curves and straighter ridges reaching up toward the tip](media/hairpin.jpg)

- **Extend the inner ridges toward the tip.** Leave **Outer Ridges** at **0**. Increase **Inner Ridges** from **0** to **1**. The image shows the guide, the result at 0 and the result at 1.
- **Keep the curved center and straighten the outside.** Set **Inner Ridges** to **0** and **Outer Ridges** to **0.5**.

Export any result you want to keep before refreshing. Wait for L4 to finish before comparing. The message “No contact, so no pressure was applied.” refers to disc contact. If the detected turn count is zero, there is no turn to adjust. Try longer straight sides and a rounder tip, then sync and refresh. Run the [hairpin test](../slime2d_skin/README.md#hairpin-test) on a plane.

## Working with existing materials

### Add ridges while preserving sculpted detail

**Likely cause**　With a custom group or several shader branches at the material output, RidgeFlow may leave existing connections intact because it cannot identify a single Normal input. Manually replacing the original normal connection can remove the sculpted detail.

**Steps**　Check the active group in ⓪ and the material notice in ①. In the Shader Editor for the material on the selected faces, press **Shift + A** and search for `Slime2D`. Match the full name of the group's `RidgeBump` node.

Feed the existing normal chain into `Base Normal` and connect the group's `Normal` output to the shader's Normal input. Leave `Base Normal` empty if there was no previous connection. Switch to **Live GN** and move a disc to check that the correct area responds.

### The exported texture is offset or the relief looks wrong

**Likely cause**　An image with no explicit UV input may use the default render UV layer. A separate ridge layout will then sample the wrong area. An L4 export contains grayscale heights, which a tangent-space Normal Map node would interpret incorrectly.

**Steps**　Specify the UV layer, use Non-Color data and route the height map and original normals through a Bump node.

| From | To |
| --- | --- |
| UV Map node with the ridge UV layer selected | L4 Image Texture → Vector input |
| L4 Image Texture → Color output, set to **Non-Color** | Bump → Height input |
| Existing sculpted normal chain | Bump → Normal input |
| Bump → Normal output | Original shader → Normal input |

The base material, masks and ridges may use different UV layers. If a texture shifts, check each map against its intended layer and preserve the other connections.

### Blocks or jagged lines in Live preview

**Likely cause**　Live estimates the pattern between samples on the mesh. On large faces, tight curves can appear to break into straight segments along triangle edges.

**Steps**　Enable **Auto Subdivision** in ⑤. More subdivision means more faces to process. If playback slows down, disable it and set **Subdivision Level** to 6 or 5. Check final detail in a refreshed L4 map.

### Diagonal lines remain in the render after an L4 refresh

**Likely cause**　On a sharply curving surface, the ridge direction can change at different rates across neighboring triangles. Strong bump shading emphasizes these transitions. UV stretching or folds can also leave a visible boundary.

**Steps**　Keep the camera and lighting fixed. For the group’s `Normal` output, lower **Bump Strength**. For a `Height` output or exported map feeding an external Bump node, lower that node’s Strength. Changing material strength alone requires no L4 refresh. If the line persists, check the local UVs and mesh.

## Before texture painting

### Stray paint appears on the model

**Why it happens**　In this workflow, the 2D simulation area and the model share UV coordinates. If a brush stroke over the visible simulation area writes to the same pixels on the same texture the model uses, the color also appears on the corresponding part of the model.

**Steps**　Refresh L4 and check the result. Before painting, click the group’s eye icon (**Freeze and Hide Simulation**) in ⓪ to hide the simulation area and 3D markers. Check the active object and paint target. To resume ridge editing, click **Frozen · Click to Unfreeze** next to the group ID, or **Frozen · Unfreeze** in a narrow sidebar.

> A copied project may still reference the original external texture files. To protect the originals, save separate image copies and check that you are painting on the copies.

[Back to top](#tips-and-troubleshooting-for-hands-and-feet) · [Export and save](../slime2d_skin/README.md#export-and-save) · [Report an issue](https://github.com/TyolZ/Slime2D-RidgeFlow/issues)
