# CAM Cutter Comp

Cutter compensation (G41/G42) for the FreeCAD 26.3 CAM workbench, on its own **Lead In/Out**
dressup.

The toolpath stays where FreeCAD computes it, at the tool's centre. The control's offset
register (D) holds only the wear, so a worn or reground tool is corrected at the machine
without posting the program again.

## Using it

1. Add a **Lead In/Out** dressup to a contour operation (Profile, say), as usual.
2. In its task panel, under **Cutter compensation**, pick the **Side**: **Left (G41)** or
   **Right (G42)**, the side of its travel the cutter is on. Outside a contour cut clockwise
   (seen from above) that is Left; inside it, or outside it counter-clockwise, Right.
3. **Offset register (D)** is the tool number unless you give one. **Leg** is the length of
   the straight move compensation is turned on and off along; the tool's radius unless you
   give one.
4. Switch on **Tool Radius Compensation (G41/G42)** for the machine, in FreeCAD 26.3's
   **Machine Editor**, and post.

A control turns compensation on and off along a straight move in the plane, never on an arc
or a plunge. So each cut gets a straight leg before its lead-in, along the lead's own
direction, and one after its lead-out:

```
G0 X7.177 Y-1.353
G1 Z11.000 F300.000
G41 D3
G1 X7.967 Y1.019 F600.000
G3 X7.764 Y3.882 Z11.000 F600.000 I-3.558 J1.186
(... the contour ...)
G3 X5.596 Y5.762 Z11.000 F600.000 I-3.354 J-1.677
G40
G1 X3.224 Y6.553 F600.000
G0 X3.224 Y6.553 Z24.000
```

The tool goes over to the leg's start, plunges there, and runs the leg with compensation
turning on; after the lead-out, compensation turns off along the second leg before the
retract. FreeCAD's own posts write the words in their own form: Heidenhain's turns them into
RL/RR on the moves and R0.

## The rules

Posting is refused, with a message naming what to change, when:

- the lead-in or lead-out moves in Z (Helix, ArcZ, LineZ and the like). Use **Arc**, **Line**,
  **Perpendicular** or **Tangent**;
- passes are linked without a retract;
- a cut doubles back on itself, so the side the cutter is on would change;
- the side contradicts the operation's: Left outside a contour cut counter-clockwise, say,
  would put the wear correction into the part;
- the machine does not declare Tool Radius Compensation (G41/G42), or the job has no machine
  (FreeCAD 26.3 then posts the older way, which cannot write the words), or the post is a
  legacy one.

## How it is built

FreeCAD keeps its toolpaths free of modal machine words (its CAM design records, ADR-002 and
ADR-007): the dressup only adds the legs and marks them, and the post writes G41/G42 D and
G40 where the marks are, for a machine that declares it can. Without CAM Cutter Comp
installed, the same document posts without compensation (the legs, until the dressup is
recomputed, as plain moves): still at the tool's centre, so the path keeps its nominal size,
but the part comes out right only for a cutter at its nominal diameter; with no wear offset,
nothing corrects for a worn or reground one.

## Limits

- Wear compensation only: the control does not apply the tool's full radius to a path on the
  part's outline. That is planned; see the [roadmap](ROADMAP.md).
- OpenSBP refuses the arcs FreeCAD's Lead In/Out writes, with or without compensation.

## Development

Each script runs the add-on from this checkout in a throwaway FreeCAD profile, so your own
settings and add-ons are left alone.

- `tests/run_tests.sh [FreeCADCmd]` runs the headless tests: the legs and marks, the G-code of
  every post FreeCAD 26.3 ships, the refusals, and a document saved and opened again.
  `FreeCADCmd` is the FreeCAD 26.3 console program; without it, `freecad-cmd` on your PATH.
- `tests/run_gui_test.sh [FreeCAD]` tests the Cutter compensation rows on the Lead In/Out
  panel. FreeCAD's window opens on your screen; the test answers its own dialogs. `FreeCAD`
  is the FreeCAD 26.3 program; without it, `freecad` on your PATH.

## License

LGPL-2.1-or-later.
