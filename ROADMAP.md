# CAM Cutter Comp roadmap

What CAM Cutter Comp does today is in the [README](README.md). Next, most wanted first.

## Pick the side for me

Offer **Auto** beside Left and Right: the side follows from the operation's own cut side
(Outside or Inside) and direction (CW or CCW), as the check that refuses a wrong side already
works it out.

## Other dressups on top

Ramp Entry can be added on top of Lead In/Out, and Tags, Boundary and Dogbone can sit in the
same chain. Check each against the legs, and refuse the combinations that would move them.

## Control compensation

The toolpath on the part's outline (Profile without its own offset) and the control applying
the tool's full radius. Needs guards a control alarms on: inside corners tighter than the
cutter, legs shorter than its radius. FreeCAD's simulator would then show the path a radius
off, so it needs the compensated path drawn too.

## Upstream

FreeCAD's CAM roadmap points this way (ADR-007 marks lead-in moves for the post; machines
already declare Tool Radius Compensation). Once FreeCAD 26.3 is released, propose it to
FreeCAD itself.
