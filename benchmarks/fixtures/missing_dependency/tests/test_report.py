from report import monthly_report

def test_report_formats_months():
    out = monthly_report([("2026-01-03", 120)])
    assert "Jan 2026" in out

def test_report_has_header():
    assert "amount" in monthly_report([])
