# SPDX-License-Identifier: LGPL-2.1-or-later
"""Where CAM Cutter Comp changes FreeCAD's CAM.

Each hook is applied to its module the moment the module is imported (or at once, if it
already is), so nothing of CAM is loaded early. A Lead In/Out dressup with compensation Off,
and every other operation, is handled by FreeCAD's own code untouched. If a hook cannot be
applied, posting a toolpath that asks for compensation is refused rather than posted without
it.
"""

import importlib.abc
import sys

import FreeCAD

from . import model

_HOOKS = {}
_INSTALLED = False
FAILED = []
IN_EXPORT2 = "_cam_cc_in_export2"
# Until every post hook is in place, a toolpath asking for compensation is refused
POST_STATE = {"ready": False, "why": "its hooks into the post-processor were not applied"}


def hook(module_name):
    """Register fn(module) to run when module_name is imported."""

    def register(fn):
        _HOOKS.setdefault(module_name, []).append(fn)
        if _INSTALLED and module_name in sys.modules:
            _run(fn, sys.modules[module_name])
        return fn

    return register


def _run(fn, module):
    try:
        fn(module)
    except Exception as e:
        FAILED.append((module.__name__, fn.__name__, str(e)))
        FreeCAD.Console.PrintError(
            "CAM Cutter Comp: could not hook %s (%s). Cutter compensation will be refused.\n"
            % (module.__name__, e)
        )


def _apply(module):
    for fn in _HOOKS.get(module.__name__, []):
        _run(fn, module)


def replaced(owner, name, make):
    """Replace owner.name by make(original), once: a function already replaced is left."""
    current = owner.__dict__.get(name) if isinstance(owner, type) else None
    if current is None:
        current = getattr(owner, name)
    is_static = isinstance(current, staticmethod)
    function = current.__func__ if is_static else current
    if getattr(function, "_cam_cc_original", None) is not None:
        return
    new = make(function)
    new._cam_cc_original = function
    new.__name__ = function.__name__
    new.__doc__ = function.__doc__
    setattr(owner, name, staticmethod(new) if is_static else new)


class _Loader(importlib.abc.Loader):
    """The module's own loader, with the hooks run after the module is executed."""

    def __init__(self, loader):
        self._loader = loader

    def create_module(self, spec):
        return self._loader.create_module(spec)

    def exec_module(self, module):
        self._loader.exec_module(module)
        _apply(module)

    def __getattr__(self, name):
        return getattr(self._loader, name)


_RESOLVING = set()


class _Finder(importlib.abc.MetaPathFinder):
    """Finds a hooked module with the finders after it, and wraps its loader. Another add-on
    hooking the same way asks every finder, this one included: while this one is resolving a
    module it answers nothing for it, so the two do not ask each other for ever."""

    def find_spec(self, fullname, path, target=None):
        if fullname not in _HOOKS or fullname in _RESOLVING:
            return None
        _RESOLVING.add(fullname)
        try:
            for finder in sys.meta_path:
                if isinstance(finder, _Finder):
                    continue
                find = getattr(finder, "find_spec", None)
                if find is None:
                    continue
                spec = find(fullname, path, target)
                if spec is not None:
                    if spec.loader is not None and hasattr(spec.loader, "exec_module"):
                        spec.loader = _Loader(spec.loader)
                    return spec
            return None
        finally:
            _RESOLVING.discard(fullname)


def install():
    """Hook CAM's modules as they are imported."""
    global _INSTALLED
    if not any(isinstance(f, _Finder) for f in sys.meta_path):
        sys.meta_path.insert(0, _Finder())
    _INSTALLED = True
    for name in list(_HOOKS):
        if name in sys.modules:
            _apply(sys.modules[name])


# --- the Lead In/Out dressup ------------------------------------------------------------------


def dressups_of(obj):
    """The Lead In/Out dressups that ask for compensation in the dressup chain of obj, top
    first."""
    found, seen = [], set()
    while obj is not None and obj.Name not in seen:
        seen.add(obj.Name)
        if model.wanted(obj) is not None:
            found.append(obj)
        obj = getattr(obj, "Base", None)
        if obj is not None and not hasattr(obj, "Path"):
            break
    return found


@hook("Path.Dressup.Gui.LeadInOut")
def _lead_in_out(m):
    from Path.Dressup import Utils as PathDressup

    def init(original):
        def __init__(self, obj, base):
            original(self, obj, base)
            model.ensure_properties(obj)

        return __init__

    def restored(original):
        def onDocumentRestored(self, obj):
            original(self, obj)
            model.ensure_properties(obj)

        return onDocumentRestored

    def execute(original):
        def execute(self, obj):
            original(self, obj)
            if not hasattr(obj, model.COMP):
                return
            side = model.wanted(obj)
            error = ""
            if side is not None and obj.Path and obj.Path.Commands:
                base = PathDressup.baseOp(obj.Base) if obj.Base else None
                try:
                    obj.Path = model.compensate(
                        obj.Path,
                        side,
                        model.register_of(obj),
                        model.leg_of(obj),
                        getattr(base, "Side", None),
                        getattr(base, "Direction", None),
                    )
                except model.Refusal as e:
                    error = str(e)
                    FreeCAD.Console.PrintError("%s: %s\n" % (obj.Label, error))
            if getattr(obj, model.ERROR, "") != error:
                setattr(obj, model.ERROR, error)

        return execute

    replaced(m.ObjectDressup, "__init__", init)
    replaced(m.ObjectDressup, "onDocumentRestored", restored)
    replaced(m.ObjectDressup, "execute", execute)


# --- the post-processor -----------------------------------------------------------------------


def _insert_words(path):
    """path with G41/G42 D before each leg that turns compensation on, G40 before each that
    turns it off, marked so the post writes them though FreeCAD lists them as non-conforming."""
    import Path
    import Constants

    allow = {Constants.ANNOT_ALLOW_UNSUPPORTED: "True"}
    out = []
    for c in path.Commands:
        mark = c.Annotations.get(model.MARK) if c.Annotations else None
        if mark in model.WORD:
            word = Path.Command(model.WORD[mark], {"D": float(c.Annotations.get(model.MARK_D) or 1)})
            word.Annotations = dict(allow)
            out.append(word)
        elif mark == "off":
            word = Path.Command("G40", {})
            word.Annotations = dict(allow)
            out.append(word)
        out.append(c)
    return Path.Path(out)


@hook("Path.Post.Processor")
def _post(m):
    POST_STATE["ready"] = False
    PostProcessor, CAMValueError = m.PostProcessor, m.CAMValueError
    for name in ("export2", "_buildPostList"):
        if not hasattr(PostProcessor, name):
            POST_STATE["why"] = "this FreeCAD's post-processor has no %s" % name
            raise RuntimeError(POST_STATE["why"])

    def flag(original):
        def export2(self, *args, **kwargs):
            self.__dict__[IN_EXPORT2] = True
            try:
                return original(self, *args, **kwargs)
            finally:
                self.__dict__.pop(IN_EXPORT2, None)

        return export2

    def build(original):
        def _buildPostList(self):
            postables = original(self)
            job = getattr(self, "_job", None)
            asking = []
            for _, items in postables:
                for item in items:
                    if item.item_type != "operation" or item.source is None:
                        continue
                    dressups = dressups_of(item.source)
                    if dressups or model.marks_of(item.path):
                        asking.append((item, dressups))
            if not asking:
                return postables
            item, dressups = asking[0]
            label = getattr(dressups[0] if dressups else item.source, "Label", "?")
            if not POST_STATE["ready"]:
                raise CAMValueError(
                    "CAM Cutter Comp cannot post %s with cutter compensation: %s."
                    % (label, POST_STATE["why"]),
                    job=job,
                    operation=item.source,
                )
            if not self.__dict__.get(IN_EXPORT2):
                raise CAMValueError(
                    "%s asks for cutter compensation (G41/G42), which only a post-processor run "
                    "for a machine writes. Pick a machine for the job on the Job editor's Output "
                    "tab, and switch on its Tool Radius Compensation (G41/G42)." % label,
                    job=job,
                    operation=item.source,
                )
            if not self.values.get("SUPPORTS_TOOL_RADIUS_COMPENSATION", False):
                raise CAMValueError(
                    "%s asks for cutter compensation (G41/G42), and the machine does not declare "
                    "it: switch on Tool Radius Compensation (G41/G42) in the Machine Editor's "
                    "post-processor options, if the control has it." % label,
                    job=job,
                    operation=item.source,
                )
            for item, dressups in asking:
                for dressup in dressups:
                    error = getattr(dressup, model.ERROR, "")
                    if error:
                        raise CAMValueError(
                            "%s: %s" % (dressup.Label, error), job=job, operation=item.source
                        )
                if dressups and not model.marks_of(item.path):
                    raise CAMValueError(
                        "%s asks for cutter compensation, but its toolpath has none: recompute "
                        "it." % dressups[0].Label,
                        job=job,
                        operation=item.source,
                    )
                item.path = _insert_words(item.path)
            return postables

        return _buildPostList

    replaced(PostProcessor, "export2", flag)
    replaced(PostProcessor, "_buildPostList", build)
    POST_STATE["ready"] = True
