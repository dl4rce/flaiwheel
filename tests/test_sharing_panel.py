"""Execute the actual dependency-free sharing panel against its mounted fragment."""
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.parametrize("scenario", [
    "defaultCompactAndLazy", "selectAllExcludeSaveAndNewProject",
    "independentPermissionAndNoGlobalSwitch", "conflictNeverRetriesAndRequiresExplicitReload",
    "wrongProjectCannotSavePreservedDraft", "outOfOrderLoadsCannotReplaceCurrentProject",
    "initialGetCanSwitchToNoProject", "activeSaveCannotBeSupersededOrSavedToWrongProject",
    "legacyPauseNoticeAndUncertainOutcome", "invalidSnapshotAndNoProjectStayDisabled",
    "pausedClearIsExplicitSaveAndRepeatedRefreshPreservesEdits",
])
def test_sharing_panel(scenario):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js unavailable")
    result = subprocess.run([node, "tests/sharing_panel_harness.cjs", scenario],
                            cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stdout + result.stderr
