"""Fail-closed event-specific SG pilot; never publish raw data from this public repo."""
import argparse
import json
import math
import os
import time
from pathlib import Path

import pgatourpy as pga
from pga_tour_api import client as extended

SG = {"02675", "02567", "02568", "02569", "02564"}
OUT = Path("pilot-output")
OUT.mkdir(exist_ok=True)

def check(event, year, limit):
    schedule = pga.pga_schedule(year)
    match = schedule[schedule.tournament_id.astype(str) == event]
    if len(match) != 1 or str(match.iloc[0].status).upper() != "COMPLETED":
        raise ValueError("Event not uniquely identified as completed")
    results = pga.pga_tournament_past_results(event, year=year)
    ids = results.player_id.dropna().astype(str)
    if len(ids) != len(results) or ids.duplicated().any() or not ids.str.fullmatch(r"[0-9]+").all():
        raise ValueError("Invalid player identities")
    # Select completed four-round players for the pilot, not withdrawals.
    eligible = results[results["round_4"].astype(str).str.fullmatch(r"[0-9]+")]
    if len(eligible) < limit:
        raise ValueError("Insufficient eligible players")
    summary = {"event": event, "year": year, "field_rows": len(results), "checked": 0}
    for pid in eligible.player_id.astype(str).head(limit):
        frame = extended.pga_scorecard_stats(event, pid)
        # Require round-level numeric values, not year-to-date comparisons.
        sg = frame[(frame.section == "strokesGained") & frame["round"].astype(str).isin(["1","2","3","4"])].copy()
        sg["code"] = sg.stat_id.astype(str).str.zfill(5)
        sg = sg[sg.code.isin(SG)]
        if len(sg) != 20 or sg.duplicated(["round","code"]).any():
            # Publish schema/count diagnostics only, not player measurements.
            counts = sg.groupby(["round", "code"]).size()
            diagnostic = {"event": event, "expected": 20, "observed": len(sg), "missing": [[rd, code] for rd in ["1","2","3","4"] for code in sorted(SG) if (rd, code) not in {(str(a), b) for a,b in counts.index}], "duplicate_groups": int((counts > 1).sum()), "returned_sections": sorted(frame.section.dropna().astype(str).unique().tolist()), "returned_rounds": sorted(frame["round"].dropna().astype(str).unique().tolist()), "returned_sg_codes": sorted(frame.loc[frame.section=="strokesGained","stat_id"].dropna().astype(str).unique().tolist())}
            print(json.dumps(diagnostic), flush=True)
            (OUT / "sg-diagnostics.json").write_text(json.dumps(diagnostic, indent=2))
            raise ValueError("Incomplete or duplicate round SG metrics")
        for value in sg.total_num:
            if not math.isfinite(float(value)):
                raise ValueError("Nonfinite SG value")
        # Compare components to total, allowing rounding only.
        for _, group in sg.groupby("round"):
            v = dict(zip(group.code, group.total_num.astype(float)))
            if abs(v["02675"] - sum(v[k] for k in SG - {"02675"})) > 0.05:
                raise ValueError("SG components do not reconcile")
        summary["checked"] += 1
        time.sleep(1)
    return summary

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--expand", action="store_true")
    args = parser.parse_args()
    if not os.environ.get("PGA_API_KEY", "").strip():
        # Record only presence, never the credential or its length.
        (OUT / "coverage.json").write_text(json.dumps({"status": "blocked", "reason": "credential_unavailable", "events": []}, indent=2))
        raise SystemExit("Authorized PGA_API_KEY required")
    report = []
    try:
        for event, year in [("R2025006", 2025), ("R2026006", 2026)]:
            report.append(check(event, year, 3))
        if args.expand:
            # Bounded expansion: one additional completed event per year.
            for year in (2024, 2025, 2026):
                schedule = pga.pga_schedule(year)
                completed = schedule[schedule.status.astype(str).str.upper() == "COMPLETED"]
                candidates = [str(x) for x in completed.tournament_id if str(x) not in {"R2025006","R2026006"}]
                if not candidates:
                    raise ValueError("No completed expansion candidate")
                report.append(check(candidates[0], year, 3))
    finally:
        (OUT / "coverage.json").write_text(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
