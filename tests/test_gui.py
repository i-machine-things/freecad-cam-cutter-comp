# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI test for CAM Cutter Comp: the Cutter compensation rows on FreeCAD's own Lead In/Out
task panel. Run with tests/run_gui_test.sh."""

import os
import sys
import time
import traceback

import FreeCAD
import FreeCADGui
from FreeCAD import Placement, Rotation, Vector
from PySide import QtCore, QtGui

OUT = os.environ["OUT"]
sys.path.insert(0, os.environ["CAM_CC_REPO"])
LOG = open(os.path.join(OUT, "gui.log"), "w")
RESULTS = []


def log(msg):
    LOG.write(msg + "\n")
    LOG.flush()


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    log("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))


def settle(n=10):
    for _ in range(n):
        QtGui.QApplication.processEvents()
        time.sleep(0.05)
    QtGui.QApplication.processEvents()


def watchdog():
    """Close any dialog that should not be there, so the test never waits for a click."""
    for w in QtGui.QApplication.topLevelWidgets():
        if isinstance(w, QtGui.QDialog) and w.isVisible():
            text = w.text() if isinstance(w, QtGui.QMessageBox) else w.windowTitle()
            log("UNEXPECTED dialog %s: %r" % (w.metaObject().className(), text))
            RESULTS.append(False)
            w.reject()


def main():
    import Part
    import Path.Main.Gui.Job as PathJobGui
    import Path.Op.Profile as PathProfile
    import Path.Tool.Controller as PathToolController
    from Path.Tool.toolbit import ToolBit

    from cam_cutter_comp import model

    FreeCADGui.activateWorkbench("CAMWorkbench")
    settle(20)
    doc = FreeCAD.newDocument("CamCcGui")
    block = doc.addObject("Part::Feature", "Block")
    block.Shape = Part.makeBox(60, 40, 20)
    block.Placement = Placement(Vector(10, 5, 0), Rotation())
    doc.recompute()
    job = PathJobGui.Create([block], openTaskPanel=False)
    import Path.Main.Job as PathJob

    bits = os.path.join(os.path.dirname(PathJob.__file__), "..", "..", "Tools", "Bit")
    # a job made in the GUI starts with a tool controller, and with two the GUI asks which one
    # a new operation gets: so the operation first, then its tool controller
    profile = PathProfile.Create("Profile", parentJob=job)
    tool = ToolBit.from_file(os.path.join(bits, "5mm_Endmill.fctb")).attach_to_doc(doc)
    tc = PathToolController.Create("TC: 5mm Endmill", tool=tool, toolNumber=3)
    job.Proxy.addToolController(tc)
    import Path.Op.Gui.Profile  # noqa: F401  (its view provider)
    import Path.Op.Gui.Base as PathOpGui

    PathOpGui.ViewProvider(profile.ViewObject, Path.Op.Gui.Profile.Command.res)
    profile.ToolController = tc
    profile.Side, profile.Direction = "Outside", "CW"
    doc.recompute()
    settle(10)

    import Path.Dressup.Gui.LeadInOut as LeadInOut

    lead = LeadInOut.Create(profile)  # FreeCAD's own: it opens the task panel
    settle(30)
    panel = lead.ViewObject.Proxy.panel if hasattr(lead.ViewObject.Proxy, "panel") else None
    dialog = FreeCADGui.Control.activeDialog()
    form = None
    for w in QtGui.QApplication.allWidgets():
        if w.objectName() == "camCcGroup":
            form = w
    check("the Lead In/Out panel has the Cutter compensation group", form is not None and dialog, dialog)
    side = form.findChild(QtGui.QComboBox, "camCcSide")
    register = form.findChild(QtGui.QDoubleSpinBox, "camCcRegister")
    leg = form.findChild(QtGui.QDoubleSpinBox, "camCcLeg")
    status = form.findChild(QtGui.QLabel, "camCcStatus")
    check(
        "its rows: the side (Off, Left (G41), Right (G42)), the register (the tool number) and the leg (the tool radius)",
        [side.itemText(i) for i in range(side.count())] == model.CHOICES
        and side.currentIndex() == 0
        and register.value() == 0 and register.specialValueText() == "Tool number"
        and leg.value() == 0 and leg.specialValueText() == "Tool radius"
        and not register.isEnabled() and not leg.isEnabled(),
        [side.itemText(i) for i in range(side.count())],
    )
    side.setCurrentIndex(1)
    settle(5)
    check("picking a side enables the register and the leg", register.isEnabled() and leg.isEnabled())

    # Apply, as the panel's Apply button does
    for w in QtGui.QApplication.allWidgets():
        if isinstance(w, QtGui.QDialogButtonBox) and w.button(QtGui.QDialogButtonBox.Apply):
            w.button(QtGui.QDialogButtonBox.Apply).click()
            break
    settle(30)
    check(
        "Apply sets Left (G41) on the dressup, and its toolpath gets the legs",
        getattr(lead, model.COMP) == "Left (G41)" and len(model.marks_of(lead.Path)) >= 2 and status.text() == "",
        "%s, %d marks, %r" % (getattr(lead, model.COMP), len(model.marks_of(lead.Path)), status.text()),
    )
    mw = FreeCADGui.getMainWindow()
    for w in QtGui.QApplication.allWidgets():
        if isinstance(w, QtGui.QDialogButtonBox) and w.button(QtGui.QDialogButtonBox.Apply):
            panel_widget = w.parentWidget()
            while panel_widget is not None and panel_widget.parentWidget() is not None and panel_widget.width() < 700:
                panel_widget = panel_widget.parentWidget()
            break
    form.parentWidget().grab().save(os.path.join(OUT, "lead-in-out-panel.png"))
    log("screenshot lead-in-out-panel.png")

    side.setCurrentIndex(2)
    for w in QtGui.QApplication.allWidgets():
        if isinstance(w, QtGui.QDialogButtonBox) and w.button(QtGui.QDialogButtonBox.Apply):
            w.button(QtGui.QDialogButtonBox.Apply).click()
            break
    settle(30)
    check(
        "Right outside a CW profile: the panel says why, naming Left (G41)",
        "Left (G41)" in status.text() and not model.marks_of(lead.Path),
        status.text()[:160],
    )
    side.setCurrentIndex(1)
    for w in QtGui.QApplication.allWidgets():
        if isinstance(w, QtGui.QDialogButtonBox) and w.button(QtGui.QDialogButtonBox.Ok):
            w.button(QtGui.QDialogButtonBox.Ok).click()
            break
    settle(30)
    check(
        "OK keeps Left (G41) and closes the panel",
        getattr(lead, model.COMP) == "Left (G41)" and FreeCADGui.Control.activeDialog() is False or FreeCADGui.Control.activeDialog() is None,
        getattr(lead, model.COMP),
    )
    _ = (panel, mw)


timer = QtCore.QTimer()
timer.timeout.connect(watchdog)
timer.start(500)
try:
    main()
except Exception:
    log(traceback.format_exc())
    RESULTS.append(False)
log("%d pass, %d fail" % (sum(RESULTS), len(RESULTS) - sum(RESULTS)))
LOG.close()
os._exit(0)
