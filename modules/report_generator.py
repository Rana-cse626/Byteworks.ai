"""Portable PDF review report, without resume text or unnecessary PII."""
from io import BytesIO
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

def generate_report(application, analysis):
    output = BytesIO()
    styles = getSampleStyleSheet()
    styles["Title"].textColor = colors.HexColor("#253b32")
    flow = [Paragraph("BYTEWORKS.AI / REVIEW REPORT", styles["Title"])]
    ai=bool(analysis.get("semantic_available"))
    fields = [
        ("Application", str(application["id"])),
        ("Role", application["title"]),
        ("Status", application["status"]),
        ("CV verification", "Verified by reviewer" if application["verified"] else "Not verified"),
        ("Semantic model", analysis.get("semantic_model","sentence-transformers/all-MiniLM-L6-v2")),
        ("Overall AI match", f'{analysis["overall_match"]}%' if ai else "Not computed"),
        ("MiniLM semantic match", f'{analysis["semantic_match"]}%' if ai else "Not computed"),
        ("Required-skill match", f'{analysis["coverage"]}%'),
        ("Skill gaps (missing mentions)", f'{analysis.get("gap",round(100-analysis["coverage"],1))}%'),
    ]
    if not ai:
        fields.extend([
            ("Fallback evidence score",f'{analysis["score"]}%'),
            ("Model unavailable",analysis.get("semantic_reason") or "Legacy analysis; reanalyze with MiniLM.")
        ])
    fields.extend([
        ("Required skills", ", ".join(analysis["required"])),
        ("Matched skill mentions", ", ".join(analysis["matched"]) or "None detected"),
        ("Evidence to discuss", ", ".join(analysis["missing"]) or "None"),
        ("Evidence overview",analysis.get("overview","Review actual CV skills and verify proficiency.")),
        ("Method", analysis["method"]),
        ("Important", "Skill mentions are not proof of competency. No automated hiring decision is made. Human review is required."),
    ])
    for key, val in fields:
        flow.extend([Paragraph("<b>" + escape(key) + "</b>", styles["Heading3"]),
                     Paragraph(escape(str(val)), styles["BodyText"]), Spacer(1, 6)])
    SimpleDocTemplate(output, title="Byteworks.ai candidate review").build(flow)
    return output.getvalue()
