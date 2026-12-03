from pathlib import Path
from xml.sax.saxutils import escape

import reportlab
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, Table, TableStyle

FONTS = Path(reportlab.__file__).resolve().parent / "fonts"
pdfmetrics.registerFont(TTFont("PMYS-Vera", str(FONTS / "Vera.ttf")))
pdfmetrics.registerFont(TTFont("PMYS-Vera-Bold", str(FONTS / "VeraBd.ttf")))


def styles_for_report():
    styles = getSampleStyleSheet()
    styles["Title"].fontName = "PMYS-Vera-Bold"
    styles["Normal"].fontName = "PMYS-Vera"
    return styles


def report_table(headers, rows, widths):
    style = styles_for_report()["Normal"]
    style.fontSize = 8
    style.leading = 11
    data = [headers]
    for row in rows:
        data.append(
            [
                Paragraph(escape(str("—" if value is None or value == "" else value)), style)
                for value in row
            ]
        )
    table = Table(data, colWidths=widths, repeatRows=1, splitInRow=1)
    table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, 0), "PMYS-Vera-Bold"),
                ("FONTSIZE", (0, 0), (-1, 0), 9),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#86198f")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#94a3b8")),
            ]
        )
    )
    return table
