# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Cutter Compensation rows on FreeCAD's Lead In/Out task panel."""

import FreeCAD

from . import hooks, model


def register():
    """The Lead In/Out panel hook, registered when this module is imported (Init.py has
    installed the loader); returned for InitGui.py to name."""
    return _panel


@hooks.hook("Path.Dressup.Gui.LeadInOut")
def _panel(m):
    if not FreeCAD.GuiUp:
        return

    def setup(original):
        def setupUi(self):
            original(self)
            try:
                add_rows(self)
            except Exception as e:
                FreeCAD.Console.PrintError("CAM Cutter Comp: no rows on the Lead In/Out panel: %s\n" % e)

        return setupUi

    hooks.replaced(m.TaskDressupLeadInOut, "setupUi", setup)


def add_rows(panel):
    """A Cutter compensation group under the lead-out: the side, the offset register and the
    leg, bound to the dressup's properties like FreeCAD's own rows (applied with OK/Apply)."""
    from PySide import QtGui

    obj = panel.obj
    model.ensure_properties(obj)
    box = QtGui.QGroupBox("Cutter compensation")
    box.setObjectName("camCcGroup")
    grid = QtGui.QGridLayout(box)

    side = QtGui.QComboBox()
    side.setObjectName("camCcSide")
    panel.connectWidget(model.COMP, side)
    register = QtGui.QDoubleSpinBox()
    register.setObjectName("camCcRegister")
    register.setDecimals(0)
    register.setRange(0, 999)
    register.setSpecialValueText("Tool number")
    panel.connectWidget(model.REGISTER, register)
    leg = QtGui.QDoubleSpinBox()
    leg.setObjectName("camCcLeg")
    leg.setDecimals(3)
    leg.setRange(0, 1000)
    leg.setSuffix(" mm")
    leg.setSpecialValueText("Tool radius")
    leg.setValue(float(getattr(obj, model.LEG).Value))
    leg.setToolTip(obj.getDocumentationOfProperty(model.LEG))

    def leg_value():
        return FreeCAD.Units.Quantity(leg.value(), FreeCAD.Units.Length)

    panel._fc[model.LEG] = leg_value, lambda v: leg.setValue(float(getattr(v, "Value", v)))
    status = QtGui.QLabel(getattr(obj, model.ERROR, ""))
    status.setObjectName("camCcStatus")
    status.setWordWrap(True)
    status.setStyleSheet("color: #c03030;")

    grid.addWidget(QtGui.QLabel("Side"), 0, 0)
    grid.addWidget(side, 0, 1)
    grid.addWidget(QtGui.QLabel("Offset register (D)"), 1, 0)
    grid.addWidget(register, 1, 1)
    grid.addWidget(QtGui.QLabel("Leg"), 2, 0)
    grid.addWidget(leg, 2, 1)
    grid.addWidget(status, 3, 0, 1, 2)

    def enable(*_):
        on = side.currentIndex() > 0
        register.setEnabled(on)
        leg.setEnabled(on)

    side.currentIndexChanged.connect(enable)
    layout = panel.form.layout()
    at = layout.count()
    while at > 0 and layout.itemAt(at - 1).spacerItem() is not None:
        at -= 1  # above the panel's closing spacer, under its last row
    layout.insertWidget(at, box)
    for name in (model.COMP, model.REGISTER, model.LEG):
        panel._fc[name][1](getattr(obj, name))
    enable()
    panel._camCcStatus = status

    # Apply recomputes the dressup: show why compensation was refused, if it was
    update = panel.updateModel

    def updateModel():
        update()
        status.setText(getattr(obj, model.ERROR, ""))

    panel.updateModel = updateModel
    return box
