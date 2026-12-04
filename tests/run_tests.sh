#!/bin/sh
# Run the headless tests against FreeCAD 26.3, with the add-on installed in a throwaway
# profile (so its Init.py hooks CAM as it does for a user).
# Usage: tests/run_tests.sh [FreeCADCmd]   (default: freecad-cmd on PATH)
set -e
REPO=$(cd "$(dirname "$0")/.." && pwd)
FC=${1:-freecad-cmd}
H=$(mktemp -d)
mkdir -p "$H/.config/FreeCAD" "$H/.local/share/FreeCAD/v26-3/Mod" "$H/.cache"
ln -s "$REPO" "$H/.local/share/FreeCAD/v26-3/Mod/freecad-cam-cutter-comp-dev"
export CAM_CC_REPO="$REPO" OUT="$H"
echo "profile: $H"
status=0
HOME=$H XDG_CONFIG_HOME=$H/.config XDG_DATA_HOME=$H/.local/share XDG_CACHE_HOME=$H/.cache \
    timeout 600 "$FC" "$REPO/tests/test_comp.py" </dev/null >"$H/test.log" 2>&1 || status=$?
grep -E '^(PASS|FAIL)|pass, |Error|Traceback|  File|^\w+Error' "$H/test.log" || cat "$H/test.log"
echo "G-code and test document: $H"
# a run that stops early prints no summary: that is a failure too
grep -qE '^[0-9]+ pass, 0 fail$' "$H/test.log" || { [ $status = 0 ] && status=1; }
exit $status
