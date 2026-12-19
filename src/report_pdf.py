"""Build a compact, downloadable recommendation report."""
from html import escape
from io import BytesIO
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle


def _font_path():
    root = Path(__file__).resolve().parents[1]
    candidates = [
        root / "assets/fonts/IBMPlexSansArabic-Regular.ttf",
        root / "assets/fonts/NotoNaskhArabic-Regular.ttf",
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf"),
    ]
    return next((p for p in candidates if p.is_file()), None)


def _shape(text, arabic):
    if not arabic:
        return escape(str(text))
    import arabic_reshaper
    from bidi.algorithm import get_display
    return escape(get_display(arabic_reshaper.reshape(str(text))))


def build_report(student, recommendations, language="ar"):
    """Return PDF bytes, embedding a local Arabic-capable font when available."""
    font = _font_path()
    if not font:
        raise RuntimeError("Install an Arabic TTF font in assets/fonts to export Arabic PDF reports.")
    if "CareerReportArabic" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("CareerReportArabic", str(font)))
    arabic = language == "ar"
    align = TA_RIGHT if arabic else 0
    styles = getSampleStyleSheet()
    title = ParagraphStyle("ReportTitle", parent=styles["Title"], fontName="CareerReportArabic",
                           fontSize=18, leading=25, alignment=align, textColor=colors.HexColor("#312E81"))
    body = ParagraphStyle("ReportBody", parent=styles["BodyText"], fontName="CareerReportArabic",
                          fontSize=10, leading=16, alignment=align, spaceAfter=5)
    heading = ParagraphStyle("ReportHeading", parent=styles["Heading2"], fontName="CareerReportArabic",
                             fontSize=13, leading=18, alignment=align, textColor=colors.HexColor("#312E81"))
    labels = ({"title": "تقرير التوصيات المهنية", "student": "الطالب", "major": "التخصص",
               "score": "التوافق", "coverage": "توافق المهارات", "prob": "احتمالية النموذج",
               "interest": "ملاءمة الاهتمامات",
               "rank": "ترتيب النموذج النسبي",
               "missing": "مهارات للتعلم", "plan": "خطة التطوير", "no_missing": "لا توجد مهارات ناقصة."}
              if arabic else {"title": "Career Recommendations", "student": "Student", "major": "Major",
               "score": "Compatibility", "coverage": "Skill match", "prob": "Model probability",
               "interest": "Interest relevance",
               "rank": "Relative model rank",
               "missing": "Skills to learn", "plan": "Development plan", "no_missing": "No missing skills."})
    paragraph = lambda value, style=body: Paragraph(_shape(value, arabic), style)
    story = [paragraph(labels["title"], title),
             paragraph(f"{labels['student']}: {student.get('name', '')}"),
             paragraph(f"{labels['major']}: {student.get('major', '')}"), Spacer(1, 10)]
    for rank, rec in enumerate(recommendations[:3], 1):
        story.append(paragraph(f"{rank}. {rec['job_title']}", heading))
        data = [[labels["score"], f"{rec.get('score', 0):.1f}%"],
                [labels["coverage"], f"{rec.get('coverage', 0):.1f}%"],
                [labels["prob"], f"{rec.get('model_prob', 0):.1f}%"],
                [labels["rank"], f"{rec.get('model_rank', 0):.1f}%"],
                [labels["interest"], "-" if rec.get("interest_fit") is None else f"{rec['interest_fit']:.1f}%"]]
        table = Table([[paragraph(a), paragraph(b)] for a, b in data], colWidths=[240, 220])
        table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                                   ("BOX", (0, 0), (-1, -1), .5, colors.HexColor("#E2E8F0")),
                                   ("INNERGRID", (0, 0), (-1, -1), .3, colors.HexColor("#E2E8F0")),
                                   ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                   ("ALIGN", (0, 0), (-1, -1), "RIGHT" if arabic else "LEFT")]))
        story.extend([table, Spacer(1, 6)])
        missing = [item["skill"] for item in rec.get("missing", [])]
        story.append(paragraph(f"{labels['missing']}: {', '.join(missing[:8]) or labels['no_missing']}"))
        plan_items = [item["skill"] for phase in rec.get("plan", []) for item in phase]
        story.append(paragraph(f"{labels['plan']}: {', '.join(plan_items) or labels['no_missing']}"))
        story.append(Spacer(1, 12))
    output = BytesIO()
    SimpleDocTemplate(output, pagesize=A4, rightMargin=42, leftMargin=42,
                      topMargin=42, bottomMargin=42).build(story)
    return output.getvalue()
