"""Optional PDF export of a saved report (requires reportlab)."""
from __future__ import annotations

import io
from xml.sax.saxutils import escape


def reportlab_available() -> bool:
    try:
        import reportlab  # noqa: F401
        return True
    except ImportError:
        return False


def report_to_pdf(report: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=18, spaceAfter=6)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=13, spaceBefore=12, spaceAfter=4)
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9, leading=12)
    small = ParagraphStyle("s", parent=body, fontSize=8, textColor=colors.HexColor("#555555"))
    p = lambda t, st=body: Paragraph(escape(str(t)), st)
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm, bottomMargin=14 * mm,
                            title=f"WebSignal report - {report['overview']['domain']}")
    ov = report["overview"]
    s = [p(f"WebSignal Intelligence report: {ov['domain']}", h1),
         p(f"Generated {report['generated_at'][:19].replace('T', ' ')} UTC | Opportunity score {ov['overall_opportunity_score']} | Technical health {report['technical_health']['overall']}/100", small),
         Spacer(1, 4), p(ov.get("summary", ""))]
    s.append(p("Pages scanned", h2))
    rows = [["URL", "Status", "Type", "Load ms"]] + [[pg["url"][:70], pg["status"] or pg["error"] or "-", pg["type"], pg["load_ms"] or "-"] for pg in report["pages_scanned"]]
    t = Table(rows, colWidths=[100 * mm, 20 * mm, 25 * mm, 20 * mm], repeatRows=1)
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 7.5), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8ecf1")), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c5ccd6"))]))
    s.append(t)
    s.append(p("Technical health", h2))
    s.append(p(", ".join(f"{k}: {v['score']}" for k, v in report["technical_health"]["categories"].items())))
    s.append(p("Findings", h2))
    for cat, groups in report["findings"].items():
        items = groups["confirmed_issues"] + groups["possible_recommendations"]
        if not items:
            continue
        s.append(p(cat.upper(), ParagraphStyle("c", parent=body, fontName="Helvetica-Bold")))
        for sig in items:
            tag = "Confirmed" if sig["finding_type"] == "confirmed_issue" else "Possible"
            s.append(p(f"[{sig['signal_id']}] {sig['title']} - {sig['severity']} ({tag}, confidence {sig['confidence']}). Evidence: {sig['evidence'].get('observation', '')}"))
    s.append(p("Detected technology", h2))
    s.append(p(", ".join(f"{t['name']} ({t['category']})" for t in report["technology"]["detected"]) or "None detected"))
    s.append(p("Potential commercial opportunities", h2))
    for o in report["opportunities"]:
        s.append(p(f"{o['rank']}. {o['title']} - score {o['score']} ({o['tier']})", ParagraphStyle("o", parent=body, fontName="Helvetica-Bold", spaceBefore=6)))
        s.append(p(f"Confirmed problem: {o['confirmed_problem']}"))
        s.append(p(f"Inferred implication: {o['inferred_implication']}"))
        s.append(p(f"Potential opportunity: {o['service']} - {o['potential_opportunity']}"))
        s.append(p(f"Purchasing intent: {o['purchase_intent']}"))
        s.append(p("Score: " + ", ".join(f"{k.replace('_', ' ')} {v['value']:.0f} (x{v['weight']})" for k, v in o["score_dimensions"].items()), small))
        s.append(p(f"Outreach angle: {(o.get('ai_notes') or {}).get('outreach_angle') or o['outreach_angle']}"))
    fs = report.get("feature_suggestions") or {}
    ideas = list(fs.get("rule_based", [])) + list((fs.get("ai") or {}).get("ideas", []))
    if ideas:
        s.append(p("Feature ideas (suggestions for discussion, not findings)", h2))
        biz = report.get("business_profile") or {}
        if biz.get("label"):
            s.append(p(f"Business type (keyword-based guess): {biz['label']}, confidence {biz.get('confidence')}", small))
        for i in ideas:
            tag = "AI idea" if i.get("source") == "ai" else "Rule-based"
            s.append(p(f"[{tag}] {i['title']} (effort {i.get('effort', '?')}): {i['what_to_build']} Why: {i['why_it_fits']}"))
    ai = report["ai_analysis"]
    s.append(p("AI interpretation", h2))
    s.append(p(ai["analysis"]["executive_summary"] if ai.get("analysis") else f"Not available ({ai.get('status')}). Report is fully deterministic."))
    s.append(p("Limitations and unverified assumptions", h2))
    for l in report["limitations"]:
        s.append(p("- " + l))
    doc.build(s)
    return buf.getvalue()
