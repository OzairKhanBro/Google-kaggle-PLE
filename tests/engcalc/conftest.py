"""Shared engcalc fixtures.

``forma_bin`` skips a test when no Forma binary is found. ``FORMA_BIN`` may point
at the real binary or at a wrapper (e.g. a docker shim on macOS that runs the
Linux musl binary with the same paths mounted).
"""

import pytest

from toolkit.engcalc import forma


@pytest.fixture(scope="session")
def forma_bin() -> str:
    path = forma.find_binary()
    if path is None:
        pytest.skip("forma binary not found (set FORMA_BIN or run install.sh)")
    return path
