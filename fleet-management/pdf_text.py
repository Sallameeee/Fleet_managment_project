"""Arabic-capable text for the reportlab PDFs (reports, scheduled summaries).

reportlab draws Arabic letters unjoined and left-to-right with its built-in
fonts, and Arabic names come out as empty boxes. When a font with Arabic glyphs
is available (DejaVu Sans in the backend image, Arial / Tahoma on Windows) it
is registered once, and `t()` shapes and orders Arabic text (arabic_reshaper +
python-bidi) so names and words read correctly. Anything missing -> the text
is returned unchanged and the default font is used (the PDF still renders).
"""
from __future__ import annotations

import os
import re
from typing import Optional

_FONT: Optional[str] = None
_FONT_BOLD: Optional[str] = None
_TRIED = False
_AR = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")

CANDIDATES = [
    ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ("/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf", "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf"),
    ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
    ("C:/Windows/Fonts/tahoma.ttf", "C:/Windows/Fonts/tahomabd.ttf"),
]


def fonts() -> tuple[str, str]:
    """(regular, bold) font names to use; registers an Arabic-capable TTF once."""
    global _FONT, _FONT_BOLD, _TRIED
    if not _TRIED:
        _TRIED = True
        try:
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            for reg, bold in CANDIDATES:
                if os.path.exists(reg):
                    pdfmetrics.registerFont(TTFont("FleetSans", reg))
                    _FONT = "FleetSans"
                    if os.path.exists(bold):
                        pdfmetrics.registerFont(TTFont("FleetSans-Bold", bold))
                        _FONT_BOLD = "FleetSans-Bold"
                    else:
                        _FONT_BOLD = "FleetSans"
                    break
        except Exception:
            _FONT = _FONT_BOLD = None
    return (_FONT or "Helvetica", _FONT_BOLD or "Helvetica-Bold")


def t(value) -> str:
    """Text ready for reportlab: Arabic shaped and in visual order."""
    s = "" if value is None else str(value)
    if not s or not _AR.search(s):
        return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        s = get_display(arabic_reshaper.reshape(s))
    except Exception:
        pass
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
