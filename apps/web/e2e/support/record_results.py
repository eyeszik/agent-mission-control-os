"""Record two confirmed months for one scope, as an approver would (the browser in this suite is an operator).

Usage: python record_results.py <project_id> <scope> [corrected June leads]. With a correction, only June is recorded again. Uses the stack's own database (AMC_DB_PATH).
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))

from services.langgraph.persistence.project_measurement import record_measurement  # noqa: E402

MONTHS = ((date(2026, 5, 1), date(2026, 5, 31), 60), (date(2026, 6, 1), date(2026, 6, 30), 40))


def main(project_id: str, scope: str, corrected: str | None = None) -> None:
    months = MONTHS if corrected is None else ((*MONTHS[1][:2], int(corrected)),)
    for start, end, leads in months:
        record_measurement(tenant_id="tenant_1", project_id=project_id, actor="e2e-approver", attested=True, spec={
            "metric_input": "qualified_leads", "value": float(leads), "unit": "leads", "window_start": start, "window_end": end,
            "source_ref": "e2e:crm-export", "scope": scope, "attribution_limits": "Fictional test run."})


if __name__ == "__main__":
    main(*sys.argv[1:])
