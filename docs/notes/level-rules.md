# Level construction rules

Rules the map (`tools/map/build_map.py`) and the level build (`tools/level/blender_level.py`, `build_level.py`) follow so the Saturn draws the house reliably. They favour what renders cleanly over exact real-world sizes. The rooms keep close to real proportions, which feels pleasantly cramped.

## Geometry
1. **No quad longer than 1.6 m** (0.8 m on walls and floors, 1.6 m on ceilings). Long things such as dado rails, skirting, door frames and long furniture faces are cut into pieces. A long quad with one end behind the camera projects badly; it was behind the "wild dados" and frames coming away from walls.
2. **Faces are flat parallelograms.** Curved or many-sided shapes such as the wing chair get a **simple game version** made of boxes, in the "Game versions (simple, for the Saturn)" collection. The game draws that version, and the reference renders use the detailed one.
3. **Solids face outwards.** The exporter turns every box face away from the middle of its object, because some transformed boxes come out inside-out.
4. **Where two surfaces meet, only one is drawn.** For example, a chimney breast is drawn as its plaster or limewash cladding, not the masonry underneath. A floor slab shows only its edge over the stair well, and its underside where there's no ceiling. Plaster runs straight past slabs, with no holes.
4a. **Hidden faces are culled, two ways, so the map can model solids whole.** A face (not a wall finish) pressed against another object's face that's turned back towards it, within 3.3 cm everywhere over it, is left out: the back of a skirting, a surround's back on its breast, a newel's top under its cap (`kept_polys` in `blender_level.py`). And a face that no standing eye position ever sees is left out of the game (`build_level.py`): undersides below eye height, the second-floor landing. The viewer shows the game's set, so flying where you can't stand shows these holes.
4b. **A finish is any one-face object** (the map builds every wall, floor, lining and reveal as a plane), never a name match.
4c. **Chimney breasts are part of their room's finish** (`room_finish(breasts=...)`): the wall's finish stops at the breast's sides, its sides and front carry the wall's bands (so the same quads), and the trim runs round it.

## Trim (skirting, dado rails, cornices, door and window frames, sills, shutters, stair wall strings)
5. **Trim belongs to a wall.** The map floats every piece of trim **2 cm (`GAP`) off the wall finish** (finishes sit 2 mm off the structure). The exporter finds the wall it lies flat against (the wall's normal runs along the trim's thinnest side) and the game **sorts the trim just after that wall**, one depth step nearer. It never draws over anything in front of that wall, and never through to another room.
6. **Trim never runs into the wall it's on.** Stair strings sit on the stair side of the wall, and window boards fill the hole, with a slightly wider lip only in front of the wall.
6a. **Rooms are whole without their trim.** Walls run floor to ceiling behind skirting, dado rails and cornices, and panelling meets paper behind the dado. Check with the viewer's trim toggle.
6b. **Trim meets in concave corners without crossing or a gap.** Trim on the walls along y runs to the other wall's finish; trim on the walls along x stops against its front. Round an outside corner (a chimney breast) the front's trim runs on past the corner, over the side's trim end. Skirting, dado and cornice stop at the architrave of each opening. Architraves are deeper than skirting and dado (3.5 cm), so the trim butts into their sides.
6c. **Whatever meets floating trim runs out to it:** door linings and window reveals extend past the wall face to the front of the architrave and form its inner side; the architrave itself is only its front and outer faces. Stair treads stop at the wall string; the soffit meets the bottom of both strings. The wall string is as thick as the skirting (its face in line), with nothing facing the wall. Steps have no nosing: each riser runs up to its tread's top and each tread back to the next riser, so they meet edge to edge.
7. **Windows:** plastered reveals on all four sides of the hole (the sill is the bottom reveal), out to the front of the trim; a lip under the sill's front and a frame round the hole on the room side as trim.

## Doors
8. **Every door you can walk through stands open**, about 110-135°: well clear of the wall (a leaf close to a wall z-fights it) and clear of furniture. Scrooge's door stays at 100°. Doors you can't use stay shut. Leave out doors you'd only see from odd angles, such as the back office.
9. **Every opening through a wall has linings** (both jambs and the head, the wall's full thickness), since the game doesn't draw the wall's own masonry. Doorways at floor level have a threshold, and doors and the hall arch have architraves on both faces. Windows have reveals.
10. **A door leaf is a whole slab** (its edges drawn) with raised stiles, rails and muntins 2.5-3 cm proud on each face: their fronts in the door paint (turned doors share one texture per board size), their edges a flat darker colour so the depth reads. The slab shows in the panels, a little darker. The boards sort with their slab. Very dark paints are lifted to a minimum brightness (`min_mean` in `tools/level/level.json`) so the panels still show in 5-bit colour.
10a. **Small parts that hold things up are kept** (legs, posts, chair backs), with every face: a floating seat looks wrong. Rails stop at the posts' faces (never into them).
10b. **Sprites** for soft things that boxes can't do (the dressing-gown): a picture with clear texels (0x0000, skipped by the VDP1 with transparent pixels enabled) on one plane, in front of any trim on its wall, with that trim stopped behind it (a sprite can't sort reliably against trim sharing its wall). Details that only read as stray blocks at the Saturn's size are left out (`GAME_SKIP` in `blender_level.py`).

## Movement
11. **Collision is the walk mesh:** convex polygons, portals between them, and sliding along any other edge (`_walk_move`, ported from `walkmesh.py`). Furniture and open door leaves are cut out, grown by the player's radius (0.22 m).
12. **Keep routes wide:** leave at least about 0.7 m between furniture where you walk (the player's diameter plus some slack). The sitting-room chair was moved to keep the way clear to the fire and the bedroom.

## Memory
13. **Bulk data lives on the disc:** textures and candle visibility are in `cd/LEVEL.DAT` and loaded into low work RAM at boot. The program keeps geometry, the walk mesh and the visibility sets (about 235 KiB). High work RAM is now about 70% used, so there's room to add things.

## Checking
14. **The browser viewer** (`build/level_viewer/index.html`, written by every level build) shows exactly the Saturn's geometry and textures. Use WASD/QE and the mouse, toggle outlines, back faces, trim tint, the walk mesh and ceilings, and right-click a quad to see which map object it came from. Mention the object name when reporting a problem.
