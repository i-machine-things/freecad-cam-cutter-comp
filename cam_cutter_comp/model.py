# SPDX-License-Identifier: LGPL-2.1-or-later
"""Cutter compensation (G41/G42) on FreeCAD's Lead In/Out dressup.

The toolpath stays at the tool centre, as FreeCAD computes it: the control's offset
register (D) holds the wear only. Each cut, a run of moves at one depth between a plunge
and a retract, gets a straight leg before its lead-in and one after its lead-out, along the
lead's own direction; a control starts and ends compensation on a straight move in the
plane, never on an arc or a plunge. The legs are marked, and the post writes G41/G42 D
before the first and G40 before the second: FreeCAD's toolpath itself stays free of modal
machine words, as its CAM design records (ADR-002, ADR-007) ask.
"""

import math

COMP = "CutterCompensation"
REGISTER = "CompensationRegister"
LEG = "CompensationLeg"
ERROR = "CompensationError"
CHOICES = ["Off", "Left (G41)", "Right (G42)"]
SIDE_OF_CHOICE = {"Left (G41)": "left", "Right (G42)": "right"}
WORD = {"left": "G41", "right": "G42"}

MARK = "cam_cc"  # on a leg: "left" or "right" turns compensation on, "off" ends it
MARK_D = "cam_cc_d"  # the offset register, on a leg that turns it on

RAPID = ("G0", "G00")
STRAIGHT = ("G1", "G01")
ARC_CW = ("G2", "G02")
ARC_CCW = ("G3", "G03")
FEED = STRAIGHT + ARC_CW + ARC_CCW
MOVES = RAPID + FEED
TOL = 1e-6
REVERSAL = 150.0  # degrees: a turn this sharp between two moves doubles back

PLANAR_STYLES = ("Arc", "Line", "Perpendicular", "Tangent")


class Refusal(ValueError):
    """What has to change before the cut can be compensated."""


def ensure_properties(obj):
    """Add the compensation properties to a Lead In/Out dressup that lacks them."""
    if not hasattr(obj, COMP):
        obj.addProperty(
            "App::PropertyEnumeration",
            COMP,
            "Cutter Compensation",
            "Cutter compensation by the control: Left (G41) or Right (G42) of the direction of "
            "travel, the side the cutter is on. The toolpath stays at the tool centre; the "
            "offset register holds the wear.",
        )
        setattr(obj, COMP, CHOICES)
        setattr(obj, COMP, "Off")
    if not hasattr(obj, REGISTER):
        obj.addProperty(
            "App::PropertyInteger",
            REGISTER,
            "Cutter Compensation",
            "The offset register written with G41/G42 (D). 0: the tool number.",
        )
    if not hasattr(obj, LEG):
        obj.addProperty(
            "App::PropertyLength",
            LEG,
            "Cutter Compensation",
            "Length of the straight move that turns compensation on before the lead-in, and "
            "off after the lead-out. 0: the tool's radius.",
        )
    if not hasattr(obj, ERROR):
        obj.addProperty(
            "App::PropertyString",
            ERROR,
            "Cutter Compensation",
            "Why compensation cannot be applied to this toolpath (posting is refused)",
            0,
            True,
            True,
        )


def wanted(obj):
    """'left', 'right' or None for the dressup obj."""
    return SIDE_OF_CHOICE.get(str(getattr(obj, COMP, "Off")))


def expected_side(op_side, op_direction):
    """The side the cutter is on, seen along its travel, for an operation that cuts Outside or
    Inside a contour, CW or CCW seen from above: outside a contour travelled clockwise the
    part is on the right, so the cutter is on the left (G41). None when unknown."""
    if op_side not in ("Outside", "Inside") or op_direction not in ("CW", "CCW"):
        return None
    left = (op_side == "Outside") == (op_direction == "CW")
    return "left" if left else "right"


# --- geometry -------------------------------------------------------------------------------


def _unit(dx, dy):
    length = math.hypot(dx, dy)
    return (dx / length, dy / length) if length > TOL else None


def _arc_tangents(name, start, end, params):
    """(start tangent, end tangent) of an arc in XY, travel direction."""
    cx, cy = start[0] + params.get("I", 0.0), start[1] + params.get("J", 0.0)
    ccw = name in ARC_CCW

    def tangent(px, py):
        rx, ry = px - cx, py - cy
        return _unit(-ry, rx) if ccw else _unit(ry, -rx)

    return tangent(start[0], start[1]), tangent(end[0], end[1])


def _tangents(move):
    name, start, end, params = move["name"], move["start"], move["end"], move["params"]
    if name in ARC_CW + ARC_CCW:
        return _arc_tangents(name, start, end, params)
    t = _unit(end[0] - start[0], end[1] - start[1])
    return t, t


def _angle(a, b):
    dot = max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1]))
    return math.degrees(math.acos(dot))


# --- the toolpath ---------------------------------------------------------------------------


def _moves(path):
    """Every motion command of path with where it starts and ends; non-motion commands are
    kept in between. Returns (commands, moves): moves index into commands."""
    commands = list(path.Commands)
    moves = []
    pos = [None, None, None]
    for i, c in enumerate(commands):
        if c.Name not in MOVES:
            continue
        p = c.Parameters
        end = [p.get("X", pos[0]), p.get("Y", pos[1]), p.get("Z", pos[2])]
        moves.append({"index": i, "name": c.Name, "start": tuple(pos), "end": tuple(end), "params": dict(p)})
        pos = end
    return commands, moves


def _kind(move):
    """'xy' a feed in the plane at one depth, 'z' a move along Z only, 'rapid' a rapid in XY,
    '3d' a feed that moves in Z and XY, 'none' a move nowhere."""
    s, e = move["start"], move["end"]
    if None in s:
        return "first"
    dxy = math.hypot(e[0] - s[0], e[1] - s[1])
    dz = abs(e[2] - s[2])
    arc = move["name"] in ARC_CW + ARC_CCW
    if move["name"] in RAPID:
        if dxy <= TOL:
            return "z" if dz > TOL else "none"
        return "rapid"
    if dz <= TOL and (dxy > TOL or arc):
        return "xy"
    if dxy <= TOL and not arc:
        return "z" if dz > TOL else "none"
    return "3d"


def _sections(moves):
    """Runs of consecutive moves in the plane at one depth: the cuts, leads included."""
    runs, current = [], []
    for k, m in enumerate(moves):
        kind = _kind(m)
        if kind == "xy":
            current.append(k)
        elif kind != "none":
            if current:
                runs.append(current)
            current = []
    if current:
        runs.append(current)
    return runs


def _approach(moves, plunge):
    """The rapids that bring the tool over the plunge (index into moves) and down to it, from
    the one that travels there in X and Y: those that name an X or Y, all of them ending over
    the plunge. Empty when no rapid travels there (a feed comes first, say)."""
    found = []
    k = plunge - 1
    while k >= 0 and moves[k]["name"] in RAPID:
        if "X" in moves[k]["params"] or "Y" in moves[k]["params"]:
            found.append(k)
        if _kind(moves[k]) in ("rapid", "first"):
            return found
        k -= 1
    return []


def _where(point):
    return "X%.3f Y%.3f Z%.3f" % point


def compensate(path, side, register, leg, op_side=None, op_direction=None):
    """path with compensation legs for side ('left' or 'right'), each cut entered and left on
    a straight leg of length leg along its lead's direction; the leg in is marked with the
    side and register, the leg out with 'off'. Raises Refusal when it cannot be done."""
    import Path

    expected = expected_side(op_side, op_direction)
    if expected is not None and expected != side:
        raise Refusal(
            "The cutter is on the %s of its travel for a cut %s the contour going %s, so it needs "
            "%s, not %s." % (expected, (op_side or "").lower(), op_direction, _choice(expected), _choice(side))
        )
    if leg <= TOL:
        raise Refusal("The compensation leg needs a length.")
    commands, moves = _moves(path)
    runs = _sections(moves)
    if not runs:
        raise Refusal("There is no cut in the plane to compensate.")

    inserts = {}  # command index -> (before: [commands], after: [commands])
    replace = {}  # command index -> command

    for run in runs:
        first, last = moves[run[0]], moves[run[-1]]
        before = moves[run[0] - 1] if run[0] > 0 else None
        after = moves[run[-1] + 1] if run[-1] + 1 < len(moves) else None
        start, end = first["start"], last["end"]

        # it is entered from a plunge straight down, and left by a retract or a rapid
        if before is None or _kind(before) != "z" or before["end"][2] >= before["start"][2]:
            how = "a move that also travels in X or Y" if before is not None and _kind(before) == "3d" else "no plunge"
            raise Refusal(
                "The cut at %s starts from %s. Compensation is turned on along a straight move at "
                "depth after a plunge: use a lead-in style of %s, and a retract between passes."
                % (_where(start), how, ", ".join(PLANAR_STYLES))
            )
        if after is not None:
            kind = _kind(after)
            if kind == "3d" or (kind == "z" and after["end"][2] < after["start"][2]):
                raise Refusal(
                    "The cut at %s goes on to %s without a retract. Compensation is turned off "
                    "along a straight move at depth before a retract: use a lead-out style of %s, "
                    "and a retract between passes." % (
                        _where(end),
                        "a move that also travels in X or Y" if kind == "3d" else "a deeper pass",
                        ", ".join(PLANAR_STYLES),
                    )
                )

        # it keeps going one way: no turn so sharp that it doubles back
        previous = None
        for k in run:
            t_in, t_out = _tangents(moves[k])
            if previous is not None and t_in is not None and _angle(previous, t_in) > REVERSAL:
                raise Refusal(
                    "The cut doubles back at %s, so the side the cutter is on changes: "
                    "compensation needs a cut that keeps one direction." % _where(moves[k]["start"])
                )
            if t_out is not None:
                previous = t_out

        t_in = _tangents(first)[0]
        t_out = _tangents(last)[1]
        if t_in is None or t_out is None:
            raise Refusal("The cut at %s has no direction to turn compensation on along." % _where(start))
        p0 = (start[0] - leg * t_in[0], start[1] - leg * t_in[1])
        p1 = (end[0] + leg * t_out[0], end[1] + leg * t_out[1])
        feed = {}
        for k in run:
            if "F" in moves[k]["params"]:
                feed = {"F": moves[k]["params"]["F"]}
                break

        # above the cut: the plunge goes in where the leg starts. The rapid that brought the
        # tool over the lead-in's start goes to the leg's start instead, and the rapids down
        # from it with it, so there is no extra move over; without one, a move over is added
        plunge = before
        up = plunge["start"]
        if up[2] is None:
            raise Refusal("The toolpath starts with its plunge: there is no height to move over at.")
        on = Path.Command("G1", dict({"X": start[0], "Y": start[1]}, **feed))
        on.Annotations = {MARK: side, MARK_D: str(register)}
        params = dict(plunge["params"])
        if "X" in params or "Y" in params:
            params["X"], params["Y"] = p0
        replace[plunge["index"]] = Path.Command(plunge["name"], params)
        approach = _approach(moves, run[0] - 1)
        for k in approach:
            params = dict(moves[k]["params"])
            params["X"], params["Y"] = p0
            replace[moves[k]["index"]] = Path.Command(moves[k]["name"], params)
        if not approach:
            inserts.setdefault(plunge["index"], ([], []))[0].append(Path.Command("G0", {"X": p0[0], "Y": p0[1]}))
        inserts.setdefault(plunge["index"], ([], []))[1].append(on)

        off = Path.Command("G1", dict({"X": p1[0], "Y": p1[1]}, **feed))
        off.Annotations = {MARK: "off"}
        inserts.setdefault(last["index"], ([], []))[1].append(off)
        if after is not None:
            params = dict(after["params"])
            if _kind(after) == "z" and ("X" in params or "Y" in params):
                params["X"], params["Y"] = p1
                replace[after["index"]] = Path.Command(after["name"], params)

    out = []
    for i, c in enumerate(commands):
        pre, post = inserts.get(i, ([], []))
        out.extend(pre)
        command = replace.get(i, c)
        if command is not c and c.Annotations:
            command.Annotations = dict(c.Annotations)
        out.append(command)
        out.extend(post)
    return Path.Path(out)


def _choice(side):
    return "Left (G41)" if side == "left" else "Right (G42)"


def marks_of(path):
    """The compensation marks in path, in order: ('left'|'right'|'off', register)."""
    found = []
    for c in path.Commands:
        mark = c.Annotations.get(MARK) if c.Annotations else None
        if mark:
            found.append((mark, c.Annotations.get(MARK_D)))
    return found


def tool_radius(obj):
    """The radius of the tool of the dressup obj's operation, or None."""
    from Path.Base.Util import toolControllerForOp

    try:
        controller = toolControllerForOp(obj)
        diameter = controller.Tool.Diameter
        return float(getattr(diameter, "Value", diameter)) / 2.0
    except Exception:
        return None


def register_of(obj):
    """The offset register for the dressup obj: its own, else the tool number."""
    register = int(getattr(obj, REGISTER, 0) or 0)
    if register > 0:
        return register
    from Path.Base.Util import toolControllerForOp

    try:
        return int(toolControllerForOp(obj).ToolNumber)
    except Exception:
        return 1


def leg_of(obj):
    leg = getattr(obj, LEG, None)
    leg = float(getattr(leg, "Value", leg) or 0.0)
    if leg > TOL:
        return leg
    return tool_radius(obj) or 1.0
