"""Gives ezdxf a TTF fallback in containers that ship no system fonts.

Without one, every text extent or render logs "no fonts available, not even
fallback fonts" and text is dropped. matplotlib bundles DejaVu TTFs, so they
are added to ezdxf's font manager when its cache lacks the fallback font.
"""

from __future__ import annotations

import os


def ensure_ezdxf_fonts() -> bool:
  """Adds matplotlib's bundled fonts to ezdxf when its fallback font is missing.

  Returns:
    True when fonts were added, False when they were already present or no
    bundled font directory exists.
  """
  try:
    from ezdxf.fonts import fonts  # pylint: disable=g-import-not-at-top
    import matplotlib  # pylint: disable=g-import-not-at-top
  except ImportError:
    return False
  manager = fonts.font_manager
  if manager.has_font("DejaVuSans.ttf"):
    return False
  ttf = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
  if not os.path.isdir(ttf):
    return False
  manager.build([ttf], support_dirs=False)
  return manager.has_font("DejaVuSans.ttf")
