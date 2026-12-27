"""Coordinator import must pull in the Tado X mapper eagerly (#243).

`from pydantic import ValidationError` is resolved through pydantic's module
__getattr__, which calls importlib.import_module. Home Assistant's loop
protector reports that as a blocking call when the import happens on the
event loop, which is where the mapper was imported before.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_coordinator_import_loads_tadox_mapper_with_pydantic_error() -> None:
    """The mapper and pydantic's ValidationError resolve during module import."""
    script = (
        "import sys, pydantic;"
        f"sys.path.insert(0, {str(REPO_ROOT)!r});"
        "import custom_components.tado_hijack.coordinator;"
        "assert 'custom_components.tado_hijack.helpers.tadox.mapper' in sys.modules;"
        "assert 'ValidationError' in pydantic.__dict__"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
