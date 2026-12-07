# Scrooge's house: concept model

SketchUp-level massing and layout, built from `docs/research/scrooges-house.md`. It isn't game geometry.

- `scrooges_house.blend`: open in Blender and orbit. Collections (outliner, top right) toggle each part: outer shell, roof, cellar, ground floor, staircase, Scrooge's chambers, his furniture, upper floors, labels. The outer walls, roof and upper floors are see-through.
- `scrooges_house.fbx`: the same, for other tools. Labels are converted to meshes.
- `preview_*.jpg`: renders from the front, back, a section through Scrooge's floor, and a plan of the first floor.

Regenerate with:

```
"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --background --factory-startup --python tools/concept/build_house.py -- docs/concept
```

## Layout assumptions (all open to change)
- **House:** 8 m wide (four bays) × 10 m deep. Four storeys plus garret, red brick, parapet and pitched roof, in the style of an early-18th-century City house (the Brabant Court listing).
- **Cellar:** a wine merchant's, with rows of casks. Steps down from the hall; flaps to the street.
- **Ground floor:** the front door, with a pedimented doorcase and the very large knocker, opens into the hall. The cellar door is off the hall. The rest of the floor is offices let out.
- **Staircase:** open-well dog-leg at the back left, 1.85 m flights (generous, "a hearse broadwise"), half-landings, balusters and handrail on the well side. It rises through every floor.
- **First floor, Scrooge's chambers:** the landing leads to his heavy door, then a lobby off which open:
  - **Sitting-room** (front right, two tall sash windows): the fireplace is on the right party wall, with Dutch-tiled cheeks, a hob grate, the saucepan on the hob and a mantel. Scrooge's armchair faces the fire with Marley's chair opposite; there's a small table with the tallow dip and basin, a sofa, and the disused bell high up with its wire running to the garret.
  - **Bedroom** (back right, off the sitting-room): four-poster with curtains, closet, dressing-gown on its hook.
  - **Lumber-room** (front left): the old fire-guard, fish-baskets, three-legged washing-stand, poker.
- **Upper floors:** offices. The garret is the old servants' room at the bell's other end.
- A 1.7 m figure stands on the landing for scale.

Rooms are at real-world scale. For the game's scope (the entry door and the interior), the parts that matter are the hall, the staircase, the landing and the chambers.
