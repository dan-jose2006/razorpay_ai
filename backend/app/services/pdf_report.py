"""One-click PDF executive summary for a batch run (Phase 5).

Pure-Python minimal PDF writer (no new dependencies). The report contains the
batch configuration, holdout vs treated rates with Wilson CIs, incremental
lift, net recovered, cost per recovered rupee, contacts per recovery, the
stopping-rule breakdown, audit chain verification status, and a simulated-data
disclaimer.
"""

from __future__ import annotations

from typing import Any

from app.models.batch_run import BatchRun


def _ascii(value: Any) -> str:
    text = str(value if value is not None else "")
    text = (
        text.replace("\u20b9", "Rs ")
        .replace("\u2013", "-")
        .replace("\u2014", "-")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap(text: str, width: int = 100) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def _inr(paise: Any) -> str:
    try:
        return f"Rs {float(paise) / 100:,.2f}"
    except (TypeError, ValueError):
        return "Rs 0.00"


def _ci(pair: Any) -> str:
    if isinstance(pair, (list, tuple)) and len(pair) == 2:
        return f"[{float(pair[0]):.2f}%, {float(pair[1]):.2f}%]"
    return "[n/a]"


def build_batch_report_lines(row: BatchRun) -> list[tuple[str, bool]]:
    """Return (line, is_heading) pairs for the PDF body."""
    report: dict[str, Any] = row.report_json or {}
    holdout = report.get("holdout") or {}
    treated = report.get("treated") or {}
    chain = report.get("audit_chain") or {}
    stopped = report.get("stopped_by_rule") or {}
    assumptions = report.get("simulation_assumptions") or {}

    lines: list[tuple[str, bool]] = [
        ("RecoverAI - Batch Executive Summary", True),
        ("", False),
        ("Batch configuration", True),
        (f"Batch run id: {row.id}    Profile: {row.profile}    Dry run: {bool(row.dry_run)}", False),
        (f"Batch size: {row.batch_size}    Seed: {row.seed}", False),
        (f"Created at: {row.created_at.isoformat() if row.created_at else 'n/a'}", False),
        (f"Attribution window: {assumptions.get('attribution_window_days', 'n/a')} days", False),
        ("", False),
        ("Holdout vs treated (holdout measurement)", True),
        (f"Holdout: {holdout.get('recovered_count', row.holdout_recovered_count)} / "
         f"{holdout.get('count', row.holdout_count)} recovered = "
         f"{float(holdout.get('recovery_rate_percent', 0.0)):.2f}% "
         f"95% Wilson CI {_ci(holdout.get('ci_95_percent'))}", False),
        (f"Treated: {treated.get('recovered_count', row.treated_recovered_count)} / "
         f"{treated.get('count', row.treated_count)} recovered = "
         f"{float(treated.get('recovery_rate_percent', 0.0)):.2f}% "
         f"95% Wilson CI {_ci(treated.get('ci_95_percent'))}", False),
        (f"Incremental lift: {float(report.get('incremental_recovery_lift_percent', 0.0)):.2f} pp "
         f"95% CI {_ci(report.get('incremental_lift_ci_95_percent'))}", False),
        (f"Incremental recovered revenue: "
         f"{_inr(report.get('incremental_recovered_paise', row.incremental_recovered_paise))}", False),
        ("", False),
        ("Revenue and cost", True),
        (f"Revenue at risk: {_inr(report.get('revenue_at_risk_paise', row.revenue_at_risk_paise))}", False),
        (f"Gross recovered: {_inr(report.get('gross_recovered_paise', row.gross_recovered_paise))}", False),
        (f"Contact cost: {_inr(report.get('contact_cost_paise', 0))}", False),
        (f"Net recovered after contact cost: "
         f"{_inr(report.get('net_recovered_paise', row.net_recovered_paise))}", False),
        (f"Cost per recovered rupee: {float(report.get('cost_per_recovered_rupee', 0.0)):.4f}", False),
        (f"Contacts per recovery: {float(report.get('contacts_per_recovery', 0.0)):.2f}", False),
        (f"Contacts sent: {report.get('contacts_sent', row.contacts_sent)}    "
         f"Human escalations: {report.get('human_escalations', 0)}", False),
        ("", False),
        ("Stopping rules and blocks", True),
    ]
    if stopped:
        for rule, count in sorted(stopped.items()):
            lines.append((f"- {rule}: {count}", False))
    else:
        lines.append(("- No stopping rule blocked an action in this batch.", False))
    lines.extend(
        [
            ("", False),
            ("Audit chain verification", True),
            (f"Verified: {bool(chain.get('verified'))}    "
             f"Checked entries: {chain.get('checked_entries', 'n/a')}    "
             f"Total entries: {chain.get('total_entries', 'n/a')}", False),
            (f"Chain reason: {chain.get('reason') or 'none'}", False),
            ("", False),
            ("Data disclaimer", True),
            ("Simulated data disclaimer: results come from a synthetic outcome model "
             "and synthetic demo data. They demonstrate the bounded recovery "
             "methodology and are not production gateway performance.", False),
            (str(assumptions.get("disclaimer") or ""), False),
            ("", False),
            ("Generated by RecoverAI. Financial values are in INR unless marked. "
             "All amounts are integer paise in the underlying data.", False),
        ]
    )
    return [(line, heading) for line, heading in lines]


def build_batch_pdf(row: BatchRun) -> bytes:
    """Build a valid single-font multi-page PDF document for a batch run."""
    raw_lines = build_batch_report_lines(row)

    # Wrap long lines before pagination.
    prepared: list[tuple[str, bool]] = []
    for text, heading in raw_lines:
        if heading or not text:
            prepared.append((text, heading))
        else:
            for part in _wrap(text, 96):
                prepared.append((part, False))

    lines_per_page = 54
    pages: list[list[tuple[str, bool]]] = [
        prepared[i : i + lines_per_page] for i in range(0, len(prepared), lines_per_page)
    ] or [[("", False)]]

    # Object layout:
    # 1 catalog, 2 pages, 3 font regular, 4 font bold,
    # then per page: page object + content stream object.
    objects: list[bytes] = []

    def add_obj(body: str) -> int:
        objects.append(body.encode("latin-1", errors="replace"))
        return len(objects)

    # Reserve ids 1-4.
    add_obj("<< /Type /Catalog /Pages 2 0 R >>")
    add_obj("PLACEHOLDER_PAGES")
    add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    add_obj("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

    page_ids: list[int] = []
    for page_lines in pages:
        ops: list[str] = ["BT", "50 792 Td"]
        first = True
        for text, heading in page_lines:
            if first:
                ops.append(f"/{'F2' if heading else 'F1'} {13 if heading else 10} Tf")
                ops.append(f"({_escape(_ascii(text))}) Tj")
                first = False
            else:
                ops.append(f"0 -14 Td /{'F2' if heading else 'F1'} {13 if heading else 10} Tf")
                ops.append(f"({_escape(_ascii(text))}) Tj")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1", errors="replace")
        content_id = add_obj(
            f"<< /Length {len(stream)} >>\nstream\n{stream.decode('latin-1')}\nendstream"
        )
        page_id = add_obj(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {content_id} 0 R >>"
        )
        page_ids.append(page_id)

    objects[1] = (
        f"<< /Type /Pages /Kids [{' '.join(f'{pid} 0 R' for pid in page_ids)}] "
        f"/Count {len(page_ids)} >>"
    ).encode("latin-1")

    # Serialize with a correct xref table.
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("latin-1"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("latin-1")
    )
    return bytes(out)


__all__ = ["build_batch_pdf", "build_batch_report_lines"]
