"""Shared engcalc fixtures.

``sculta_bin`` skips a test when no Sculta binary is found. ``SCULTA_BIN`` may point
at the real binary or at a wrapper (e.g. a docker shim on macOS that runs the
Linux musl binary with the same paths mounted).
"""

import pytest

from toolkit.engcalc import sculta


@pytest.fixture(scope="session")
def sculta_bin() -> str:
    path = sculta.find_binary()
    if path is None:
        pytest.skip("sculta binary not found (set SCULTA_BIN or run install.sh)")
    return path
