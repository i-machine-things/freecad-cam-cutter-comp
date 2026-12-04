# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless tests for CAM Cutter Comp, against the G-code FreeCAD's own posts write. Run with
tests/run_tests.sh, which installs the add-on in a throwaway profile."""

import math
import os
import re
import sys
import traceback

import FreeCAD
from FreeCAD import Placement, Rotation, Vector

REPO = os.environ["CAM_CC_REPO"]
OUT = os.environ["OUT"]
sys.path.insert(0, REPO)

import Part  # noqa: E402
import Path  # noqa: E402
import Path.Main.Job as PathJob  # noqa: E402
import Path.Op.Profile as PathProfile  # noqa: E402
import Path.Post.Processor as Processor  # noqa: E402
import Path.Tool.Controller as PathToolController  # noqa: E402
from Path.Tool.toolbit import ToolBit  # noqa: E402

from cam_cutter_comp import hooks, model  # noqa: E402

BITS = os.path.join(os.path.dirname(PathJob.__file__), "..", "..", "Tools", "Bit")
SCRIPTS = os.path.join(os.path.dirname(Processor.__file__), "scripts")
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)


def machine(comp=True):
    from Machine.models.machine import Machine

    m = Machine(name="Mill with G41/G42" if comp else "Mill without G41/G42")
    m.output.output_header = False
    m.postprocessor_properties["supports_tool_radius_compensation"] = comp
    return m


def post(job, name="linuxcnc", on=None, flow="export2"):
    p = Processor.PostProcessorFactory.get_post_processor(job, name)
    if flow == "export2":
        p.reinitialize()
        p._machine = on if on is not None else machine()
        out = p.export2()
    else:
        out = p.export()
    return "\n".join(g for _, g in out)


def refusal(job, *args, **kwargs):
    try:
        post(job, *args, **kwargs)
    except Exception as e:
        return str(e)
    return None


def lead_in_out(job, base, **props):
    """A Lead In/Out dressup on base, made as its Create makes one, without the task panel."""
    import Path.Dressup.Gui.LeadInOut as LeadInOut

    obj = job.Document.addObject("Path::FeaturePython", "DressupLeadInOut")
    proxy = LeadInOut.ObjectDressup(obj, base)
    job.Proxy.addOperation(obj, base)
    proxy.setup(obj)
    for k, v in props.items():
        setattr(obj, k, v)
    job.Document.recompute()
    return obj


def moves_of(gcode):
    """[(line, words dict, position after)] of the G-code's motion and compensation lines."""
    out, pos, motion = [], {"X": None, "Y": None, "Z": None}, None
    for raw in gcode.splitlines():
        line = re.sub(r"\(.*?\)", "", raw).strip()
        words = dict((k, float(v)) for k, v in re.findall(r"([A-Z])([-+]?\d*\.?\d+)", line) if k != "N")
        gs = [float(v) for k, v in re.findall(r"G([-+]?\d*\.?\d+)", line)]
        for g in gs:
            if g in (0, 1, 2, 3):
                motion = int(g)
        for k in "XYZ":
            if k in words:
                pos[k] = words[k]
        if gs or any(k in words for k in "XYZ"):
            out.append((line, words, dict(pos), motion, gs))
    return out


def main():
    doc = FreeCAD.newDocument("CamCcTest")
    block = doc.addObject("Part::Feature", "Block")
    block.Shape = Part.makeBox(60, 40, 20)
    block.Placement = Placement(Vector(10, 5, 0), Rotation())
    doc.recompute()
    job = PathJob.Create("Comp", [block], None)
    tool = ToolBit.from_file(os.path.join(BITS, "5mm_Endmill.fctb")).attach_to_doc(doc)
    tc = PathToolController.Create("TC: 5mm Endmill", tool=tool, toolNumber=3)
    tc.HorizFeed, tc.VertFeed = 10.0, 5.0
    job.Proxy.addToolController(tc)
    profile = PathProfile.Create("Profile", parentJob=job)
    profile.ToolController = tc
    profile.Side, profile.Direction = "Outside", "CW"
    profile.setExpression("StepDown", None)
    profile.StepDown = 10.0
    doc.recompute()
    check("the profile cuts", len(profile.Path.Commands) > 10, len(profile.Path.Commands))

    # --- compensation Off: Lead In/Out exactly as FreeCAD makes it ------------------------
    lead = lead_in_out(job, profile, StyleIn="Arc", StyleOut="Arc", RadiusIn=3.0, RadiusOut=3.0)
    check(
        "a new Lead In/Out has the compensation properties, Off",
        getattr(lead, model.COMP, None) == "Off" and hasattr(lead, model.REGISTER) and hasattr(lead, model.LEG),
        [p for p in lead.PropertiesList if "Compens" in p],
    )
    plain = [c.toGCode() for c in lead.Path.Commands]
    check("Off: no marks in the toolpath", not model.marks_of(lead.Path))
    g_off = post(job)
    check("Off: no G41/G42 posted", not re.search(r"\bG4[12]\b", g_off), "")
    z = None
    depths = set()
    for c in profile.Path.Commands:
        z = c.Parameters.get("Z", z)
        if c.Name in ("G1", "G2", "G3") and ("X" in c.Parameters or "Y" in c.Parameters) and z is not None:
            depths.add(round(z, 6))
    passes = len(depths)

    # --- the side: FreeCAD's CW is clockwise seen from above, so outside it the cutter is
    # on the left of its travel -------------------------------------------------------------
    pts = [(c.Parameters["X"], c.Parameters["Y"]) for c in profile.Path.Commands if c.Name in ("G1", "G2", "G3") and "X" in c.Parameters and "Y" in c.Parameters]
    area = sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1])) / 2.0
    check("an Outside profile going CW is clockwise seen from above", area < 0, "signed area %.1f" % area)
    check(
        "so the cutter is on the left: G41 (and inside it, or CCW outside, G42)",
        model.expected_side("Outside", "CW") == "left"
        and model.expected_side("Outside", "CCW") == "right"
        and model.expected_side("Inside", "CW") == "right"
        and model.expected_side("Inside", "CCW") == "left",
    )

    # --- Left (G41): legs and marks ---------------------------------------------------------
    setattr(lead, model.COMP, "Left (G41)")
    doc.recompute()
    marks = model.marks_of(lead.Path)
    check(
        "Left: each pass gets a leg on, marked G41 with the tool number, and a leg off",
        passes >= 2 and marks == [("left", "3"), ("off", None)] * passes and getattr(lead, model.ERROR) == "",
        "%d passes: %s %r" % (passes, marks, getattr(lead, model.ERROR)),
    )
    commands = list(lead.Path.Commands)
    on = [i for i, c in enumerate(commands) if c.Annotations.get(model.MARK) == "left"]
    off = [i for i, c in enumerate(commands) if c.Annotations.get(model.MARK) == "off"]
    i = on[0]
    leg = commands[i]

    def travels(k):
        """The rapids that travel in X or Y between the cut (or the start) and the plunge of the
        leg at k, as (command, where it ends)."""
        pos, found = (None, None), []
        for c in commands[: k - 1]:
            if c.Name not in ("G0", "G00", "G1", "G01", "G2", "G02", "G3", "G03"):
                continue
            end = (c.Parameters.get("X", pos[0]), c.Parameters.get("Y", pos[1]))
            if c.Name in ("G0", "G00"):
                if end != pos:
                    found.append((c, end))
            else:
                found = []
            pos = end
        return found

    def straight_over(k):
        """One rapid travels over the plunge, to the leg's start, one leg (2.5 mm, the tool's
        radius) back from the lead-in: no move over to the lead-in's start first."""
        found = travels(k)
        if len(found) != 1:
            return False
        p0, plunge = found[0][1], commands[k - 1].Parameters
        return (
            abs(math.hypot(commands[k].Parameters["X"] - p0[0], commands[k].Parameters["Y"] - p0[1]) - 2.5) < 1e-6
            and abs(plunge.get("X", p0[0]) - p0[0]) < 1e-9 and abs(plunge.get("Y", p0[1]) - p0[1]) < 1e-9
        )

    check(
        "each pass: one rapid travels over, straight to the leg's start (none to the lead-in's "
        "start first); the plunge is there, then the leg (2.5 mm) runs to the lead-in",
        all(straight_over(k) for k in on),
        [[c.toGCode() for c, _ in travels(k)] + [commands[k - 1].toGCode()] for k in on],
    )
    over = travels(i)[-1][0]
    leg_len = 2.5
    t_leg = ((leg.Parameters["X"] - over.Parameters["X"]) / leg_len, (leg.Parameters["Y"] - over.Parameters["Y"]) / leg_len)
    arc = commands[i + 1]
    centre = (leg.Parameters["X"] + arc.Parameters.get("I", 0), leg.Parameters["Y"] + arc.Parameters.get("J", 0))
    r = (leg.Parameters["X"] - centre[0], leg.Parameters["Y"] - centre[1])
    t_arc = (-r[1], r[0]) if arc.Name in ("G3", "G03") else (r[1], -r[0])
    n = math.hypot(*t_arc)
    check(
        "the leg runs on into the arc lead-in along its tangent",
        arc.Name in ("G2", "G3", "G02", "G03") and abs(t_leg[0] * t_arc[0] / n + t_leg[1] * t_arc[1] / n - 1) < 1e-6,
        "%s then %s" % (leg.toGCode(), arc.toGCode()),
    )
    # the cut itself is FreeCAD's, untouched
    cut = [c.toGCode() for c in commands if not c.Annotations.get(model.MARK)]

    # the plunges between passes (FreeCAD marks them linking) go down where the legs start
    def cutting(lines):
        return [
            line for line in lines
            if re.match(r"G0?[123]\b", line) and re.search(r"\b[XY]-?\d", line) and "linking" not in line
        ]

    feeds = cutting(plain)
    kept = cutting(cut)
    check(
        "every cutting move of FreeCAD's own toolpath, the leads included, is kept as it is, in order",
        feeds and kept == feeds,
        "%d kept of %d, first difference: %s"
        % (len(kept), len(feeds), next(((a, b) for a, b in zip(feeds, kept) if a != b), None)),
    )

    g = post(job)
    open(os.path.join(OUT, "comp-left.ngc"), "w").write(g)
    lines = [line.strip() for line in g.splitlines()]
    g41 = [k for k, line in enumerate(lines) if re.search(r"\bG41\b", line)]
    g40 = [k for k, line in enumerate(lines) if line == "G40"]
    check(
        "posted: G41 D3 before each leg on, G40 before each leg off",
        len(g41) == passes and all("D3" in lines[k] for k in g41) and len(g40) == passes,
        [lines[k] for k in g41 + g40],
    )
    check(
        "the line after G41 D3 is the straight leg at depth, the line after G40 the leg off",
        all(re.match(r"G1\b", lines[k + 1]) and "Z" not in lines[k + 1] for k in g41 + g40),
        [lines[k + 1] for k in g41 + g40],
    )
    check(
        "no compensation word anywhere else",
        len([line for line in lines if re.search(r"\bG4[12]\b", line)]) == passes,
    )

    # --- refusals ---------------------------------------------------------------------------
    message = refusal(job, on=machine(comp=False)) or ""
    check("a machine without Tool Radius Compensation is refused", "does not declare" in message, message[:160])
    message = refusal(job, flow="export") or ""
    check("posting without a machine is refused", "Pick a machine" in message, message[:160])
    message = refusal(job, "linuxcnc_legacy", flow="export") or ""
    check("a legacy post is refused", "Pick a machine" in message, message[:160])

    setattr(lead, model.COMP, "Right (G42)")
    doc.recompute()
    error = getattr(lead, model.ERROR)
    message = refusal(job) or ""
    check(
        "Right outside a CW profile would cut into the part: refused, naming Left (G41)",
        "Left (G41)" in error and "Left (G41)" in message and not model.marks_of(lead.Path),
        error[:200],
    )
    setattr(lead, model.COMP, "Left (G41)")
    lead.StyleIn = "Helix"
    doc.recompute()
    error = getattr(lead, model.ERROR)
    check("a lead-in that moves in Z (Helix) is refused, naming the styles that work", "Arc, Line" in error, error[:200])
    lead.StyleIn = "Arc"
    doc.recompute()
    check("back to Arc: compensated again", getattr(lead, model.ERROR) == "" and len(model.marks_of(lead.Path)) == 2 * passes)

    zigzag = Path.Path([
        Path.Command("G0", {"X": -5.0, "Y": 0.0, "Z": 5.0}),
        Path.Command("G1", {"Z": -1.0, "F": 5.0}),
        Path.Command("G1", {"X": 10.0, "Y": 0.0, "F": 10.0}),
        Path.Command("G1", {"X": 0.0, "Y": 0.0}),
        Path.Command("G0", {"Z": 5.0}),
    ])  # fmt: skip
    try:
        model.compensate(zigzag, "left", 1, 2.0)
        message = ""
    except model.Refusal as e:
        message = str(e)
    check("a cut that doubles back is refused: the cutter's side would change", "doubles back" in message, message)

    # --- every post ---------------------------------------------------------------------------
    posts = sorted(f[: -len("_post.py")] for f in os.listdir(SCRIPTS) if f.endswith("_post.py") and not f.endswith("_legacy_post.py"))
    written, refused, other = [], [], []
    for name in posts:
        try:
            text = post(job, name)
        except Exception as e:
            refused.append("%s: %s" % (name, str(e).splitlines()[0][:100]))
            continue
        on = len(re.findall(r"G41(?!\d)", text))
        off = len(re.findall(r"G40(?!\d)", text))
        d = len(re.findall(r"G41(?!\d)\s*D0*3(?!\d)", text))
        rl = len(re.findall(r"^\d+ L X[^\n]* RL ", text, re.M))  # Heidenhain: RL on the move
        if on == passes and d == passes and off >= passes:
            written.append(name)
        elif name == "heidenhain" and rl >= passes and " R0 " in text:
            written.append(name + " (RL/R0)")
        else:
            other.append("%s: G41 %d (with D3 %d), G40 %d" % (name, on, d, off))
    print("NOTE posts writing G41 D3 and G40: %s" % ", ".join(written), flush=True)
    for line in refused + other:
        print("NOTE %s" % line, flush=True)
    check(
        "every post writes the compensation, but OpenSBP, which refuses Lead In/Out's arcs with or without it",
        set(posts) - {"opensbp"} <= {w.split(" ")[0] for w in written},
        sorted(set(posts) - {w.split(" ")[0] for w in written}),
    )

    # --- saved and opened again -----------------------------------------------------------------
    path = os.path.join(OUT, "cam_cc_test.FCStd")
    names = job.Name, lead.Name
    doc.saveAs(path)
    before = post(job)
    FreeCAD.closeDocument(doc.Name)
    doc = FreeCAD.openDocument(path)
    job = doc.getObject(names[0])
    lead = doc.getObject(names[1])
    doc.recompute()
    check("kept in the file", getattr(lead, model.COMP) == "Left (G41)" and len(model.marks_of(lead.Path)) == 2 * passes)
    check("and posts the same after opening", post(job) == before)
    check("the post hooks are in place", hooks.POST_STATE["ready"], hooks.FAILED)


try:
    main()
except Exception:
    traceback.print_exc()
    RESULTS.append(("exception", False))
failed = [n for n, ok in RESULTS if not ok]
print("%d pass, %d fail" % (len(RESULTS) - len(failed), len(failed)), flush=True)
os._exit(1 if failed else 0)
