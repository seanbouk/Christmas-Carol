# Scrooge's house: reference map (the route)

A Blender model of the scene's route at real scale: correct as reference, higher fidelity than the game will use, and sparsely furnished. It's built by a script so it can be changed and regenerated.

- `scrooges_house_map.blend`: open in Blender. Collections toggle rooms, ceilings, props, doors/windows and the plan labels. Cameras for each route view are in the scene.
- `scrooges_house_map.fbx`: the same, with UVs. Textures are referenced relative to `textures/`.
- `previews/`: each route view rendered **by candlelight** (warm candle at hand height, low fire, faint moonlight at the windows) and in **neutral** light, plus floor plans.
- `textures/`: the finished textures. `textures/source/` holds the fal originals.

Regenerate (about 30 s including renders):

```
python tools/map/make_textures.py
"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --background --factory-startup --python tools/map/build_map.py -- docs/map
```

## The route
1. **Hall** (ground floor, stone flags, ochre-stripe paper over drab panelling). It starts just inside the **front door**: bolted, rim lock, fanlight, and on its back *"the screws and nuts that held the knocker on"*. Closed doors lead to the front office, back office and cellar. A square-headed opening leads to the stair hall.
2. **Staircase:** wide open-well dog-leg (1.7 m flights, 10 risers each, oak treads, painted risers and strings, turned mahogany balusters, mahogany handrail, newels). Half-landing with a back window, then the **first-floor landing** (about 1.5 m deep: the house was made 0.6 m deeper on 2026-12-08 so you can step off the stairs). The stair carries on to a second-floor half-landing and landing (closed office door) and into darkness, but it has rotted through: on the flight above Scrooge's floor, steps 6–8 are gone, leaving a hole with splintered stubs on the wall string and one tread hanging into it. You can climb five steps and look up into the dark, no further (view 05b).
3. **Scrooge's heavy door**, standing open (every door you can walk through is open), into a small **lobby**: green damask, peg rail with his **great-coat and top hat**.
4. **Sitting-room** (front, three tall sash windows with folded shutters, green damask over drab panelling):
   - The **fireplace** on the party wall: Portland stone bolection surround and mantel, firebox *"paved all round with quaint Dutch tiles, designed to illustrate the Scriptures"*, a barred hob grate with *"a very low fire"*, and *"the little saucepan of gruel… upon the hob"*.
   - **Scrooge's wing chair** before the fire, and **the chair opposite**, where Marley sits.
   - An elbow table with the **basin and spoon**.
   - The **sofa** (*"nobody under the sofa"*), the **disused bell** high on the wall wired towards the top floor, and a spare candlestick on the mantel.
5. **Bedroom** (off the sitting-room, blue-grey sprig paper): four-poster with curtains on rings, closet, and the **dressing-gown** *"hanging up in a suspicious attitude against the wall"*.
6. **Lumber-room** (off the lobby, limewashed plaster, bare boards): exactly *"old fire-guard, old shoes, two fish-baskets, washing-stand on three legs, and a poker."* Its story: the chambers *"had once belonged to his deceased partner"*, so this was **Marley's bedchamber**. Scrooge lets it go cold and fills it with things he won't throw away:
   - a small fireplace on the party wall, dead, with a plain stone surround and an empty grate;
   - the old fire-guard still standing before it, and the poker leaning on its jamb, because they belong to it;
   - the washing-stand left from when someone slept here, its basin long gone, with worn shoes pushed under it;
   - the fish-baskets stacked askew in a corner, "in case";
   - the shutters closed.

   It's the one unheated room on the route.

Not modelled: office interiors, the cellar, the yard or street. Doors inside his chambers stand open so the rooms read together; everything else is closed.

## Additions beyond the text (easy to remove)
- **A heel of bread and a crumb of cheese** on a plate by the basin. Strictly, Scrooge eats at the tavern and has only gruel at home. But he tells Marley he might be *"a crumb of cheese"*, so it's a wink.
- **A writing table** under the left window with a **ledger, inkwell and quill**.
- **Great-coat and top hat** by his door (he *"buttoned his great-coat to the chin"* leaving the office).

## Textures
- Three wallpapers (sitting-room, hall/stair, bedroom), three 2×2 material sheets and one Delft tile panel were generated with fal nano-banana-2: 7 images, $0.56 in total. Originals and their URLs are in `textures/source/`.
- `tools/map/make_textures.py` splits the sheets, makes each texture seamless, lowers contrast and saturation and adds light grime. This was all done locally.
- UVs are world-space, so every surface has a consistent real-world texel scale. Wallpaper repeats every 0.53 m, about the width of a period roll.

## Architectural notes
- **Front door:** door and fanlight share one doorcase (a single architrave), with a transom bar between them.
- **Windows:** keep a Georgian head line, from a low sill (~0.6 m) to just under the cornice frieze (~0.4 m below the ceiling). Doors sit lower, at a common 2.25 m head.
- **Half-landing windows:** rise past the floor levels in the open stairwell; nothing crosses them.

## Known limitations
- The seamless cross-fade leaves some doubled planks and joints in strongly structured textures (floorboards, flags). Fine for reference; production textures should be authored to tile.
- The stair-hall walls are plain-papered (no raked dado following the stair). The hall-to-stair opening is square-headed rather than arched.
- The bedroom paper reads very pale in neutral light.
- No ambient-occlusion bake yet. It's the natural next step if we want AO in the textures: Cycles AO bake per surface into the world-space UVs.
- The lumber-room fire-guard's wires are too thin to read.
- Dimensions follow `docs/concept` (8 m × 10 m, floor-to-floor 3.3 m and 3.5 m), with Scrooge's chambers on the first floor.
