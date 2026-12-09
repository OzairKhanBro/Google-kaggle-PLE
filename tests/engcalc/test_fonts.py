"""ezdxf font fallback for containers without system fonts (D1: 762 "no fonts available" warnings)."""

from __future__ import annotations

from ezdxf.fonts import fonts

from toolkit.engcalc import _fonts


def test_ensure_fonts_loads_bundled_ttf_when_cache_is_empty():
  saved = fonts.font_manager._font_cache  # pylint: disable=protected-access
  try:
    fonts.font_manager.clear()
    assert not fonts.font_manager.has_font("DejaVuSans.ttf")
    assert _fonts.ensure_ezdxf_fonts() is True
    assert fonts.font_manager.has_font("DejaVuSans.ttf")
    assert _fonts.ensure_ezdxf_fonts() is False  # idempotent once fonts exist
  finally:
    fonts.font_manager._font_cache = saved  # pylint: disable=protected-access
