"""Print Verovio's score to a vector PDF using the existing Windows Qt runtime."""

import xml.etree.ElementTree as ET

from PyQt6.QtCore import QIODevice, QMarginsF, QRectF, QSaveFile, Qt
from PyQt6.QtGui import QFont, QFontDatabase, QGuiApplication, QPageLayout, QPageSize, QPainter, QPdfWriter
from PyQt6.QtSvg import QSvgRenderer
import platform_support as host

SVG = "{http://www.w3.org/2000/svg}"
TEXT = ("x", "y", "font-size", "font-weight", "font-style", "text-anchor")
_app = None


def printable_svg(svg, lyric_font=None):
    """Translate the two Verovio SVG constructs that Qt does not lay out.

    The page uses a nested viewport. Verovio also emits zero-size outer
    labels with several nested tspans for each word, including its title.
    Retain the paths, glyph references and positions at the original scale.
    """
    root = ET.fromstring(svg)
    page = root.find(SVG + "svg")
    if page is None or not page.get("viewBox"):
        raise ValueError("No Verovio page viewport was found.")
    root.set("viewBox", page.attrib.pop("viewBox"))
    page.tag = SVG + "g"
    for style in root.findall(SVG + "style"):
        # All notation glyphs are paths. The embedded web font cannot be
        # loaded by Qt SVG and is not needed for the score's ordinary labels.
        if "@font-face" in (style.text or ""):
            root.remove(style)
    # Verovio spaces sung syllables using Times-like metrics. A wider sans
    # face can run through the next lyric even when the notes fit correctly.
    labels = set()
    if lyric_font and root.find(f".//{SVG}g[@class='syl']") is not None:
        for group in page.iter(SVG + "g"):
            if group.get("class") in ("syl", "dir", "harm"):
                labels.update(group.iter(SVG + "text"))
    for text in page.iter(SVG + "text"):
        words = []
        for node in text.iter(SVG + "tspan"):
            for name in TEXT:
                if name in node.attrib and (name not in text.attrib or name == "font-size"):
                    text.set(name, node.attrib[name])
            if node.text and node.text.strip():
                words.append(node.text)
        if words:
            text[:] = []
            text.set("font-family", lyric_font if text in labels else "DejaVu Sans")
            text.set("x", text.get("x", "0"))
            text.text = "".join(words)
    ET.register_namespace("", SVG[1:-1])
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    return ET.tostring(root, encoding="utf-8")


def write(pages, page_svg, dest, title):
    # Keep one application alive across multiple exports in the same worker.
    global _app
    if _app is None:
        _app = QGuiApplication.instance() or QGuiApplication(["Scorework", "-platform", "offscreen"])
        # Qt's offscreen plugin can have an empty system font database.
        # Register the fonts already shipped with the numerical environment.
        fonts = host.site_packages(host.app_dir()) / "matplotlib/mpl-data/fonts/ttf"
        for variant in ("", "-Bold", "-Oblique", "-BoldOblique"):
            QFontDatabase.addApplicationFont(str(fonts / f"DejaVuSans{variant}.ttf"))
        for variant in ("", "Bol", "Italic", "BolIta"):
            QFontDatabase.addApplicationFont(str(fonts / f"STIXGeneral{variant}.ttf"))
        if "DejaVu Sans" not in QFontDatabase.families():
            raise RuntimeError("The PDF text font is unavailable. Rebuild the worker.")
    lyric_font = "STIXGeneral" if "STIXGeneral" in QFontDatabase.families() else None
    target = QSaveFile(str(dest))
    if not target.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(target.errorString())
    writer = QPdfWriter(target)
    writer.setCreator("Scorework · Verovio")
    writer.setTitle(title)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(), QPageLayout.Unit.Millimeter)
    writer.setResolution(360)
    painter = QPainter(writer)
    if not painter.isActive():
        raise OSError("Could not start the PDF writer.")
    try:
        width, height = writer.width(), writer.height()
        for number in range(1, pages + 1):
            if number > 1 and not writer.newPage():
                raise OSError("Could not add a PDF page.")
            image = QSvgRenderer(printable_svg(page_svg(number), lyric_font))
            if not image.isValid():
                raise ValueError("Unable to read the engraved page.")
            image.render(painter, QRectF(0, 0, width, height))
            painter.setFont(QFont("DejaVu Sans", 9))
            painter.setPen(Qt.GlobalColor.darkGray)
            painter.drawText(
                QRectF(0, height - 122, width, 60), Qt.AlignmentFlag.AlignCenter,
                f"{number}  /  {pages}",
            )
    finally:
        painter.end()
        del writer
    if not target.commit():
        raise OSError(target.errorString())
