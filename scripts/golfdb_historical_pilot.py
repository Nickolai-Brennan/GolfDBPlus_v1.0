"""Bounded cross-endpoint SG audit; publish aggregate diagnostics only."""
import argparse
import json
import math
import os
import re
import time
from pathlib import Path

import pgatourpy as pga
from pga_tour_api import client as extended

SG = {"02675", "02567", "02568", "02569", "02564"}
ROUNDS = {"1", "2", "3", "4"}
OUT = Path("pilot-output")
OUT.mkdir(exist_ok=True)

def number(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None

def score(value):
    x = number(value)
    return x is not None and x.is_integer() and x > 0

def scorecard_audit(event, row, expected):
    # Decode the independent scoring endpoint; compare hole sums, not request echoes.
    data = extended.graphql_request("ScorecardCompressedV3", {"tournamentId":event,"playerId":str(row.player_id)})
    payload = extended._safe_get(data,"scorecardCompressedV3","payload")
    parsed = extended.decompress_payload(payload) if payload else {}
    tokens = re.findall(r"[A-Za-z0-9]+", str(parsed.get("id") or ""))
    identity = event in tokens and str(row.player_id) in tokens
    matched, seen, conflicts = set(), set(), set()
    for rnd in parsed.get("roundScores", []) or []:
        rd = str(rnd.get("roundNumber"))
        if rd not in ROUNDS:
            conflicts.add(rd)
            continue
        if rd in seen:
            conflicts.add(rd)
        seen.add(rd)
        holes = [h for nine in ("firstNine","secondNine") for h in (rnd.get(nine) or {}).get("holes", [])]
        nums = [number(h.get("holeNumber")) for h in holes]
        scores = [number(h.get("score")) for h in holes]
        target = number(row.get("round_"+rd))
        complete = len(holes)==18 and set(nums)==set(range(1,19)) and all(score(v) for v in scores)
        if complete and sum(scores)==target and number(rnd.get("total"))==target:
            matched.add(rd)
        elif complete or rd in expected:
            conflicts.add(rd)
    return {"identity_match":identity,"upstream_id_present":bool(parsed.get("id")),
            "returned_rounds":sorted(seen),"matched_rounds":sorted(matched-conflicts),
            "conflicting_rounds":sorted(conflicts),"passed":identity and matched==expected and not conflicts}

def audit_player(event, row, sample):
    expected = {str(i) for i in range(1, 5) if score(row.get(f"round_{i}"))}
    # Fail closed if independent scorecard participation disagrees with results.
    card = scorecard_audit(event,row,expected)
    if not expected or not card["passed"]:
        return {"sample":sample,"player_id":str(row.player_id),"scorecard":card,"expected_rounds":sorted(expected),"expected":len(expected)*len(SG),"passed":False,"missingness_status":"SCORECARD_UNVERIFIED"}
    expected = set(card["matched_rounds"])
    frame = extended.pga_scorecard_stats(event, str(row.player_id))
    # Retry only incomplete SG responses, preserving the original if no improvement.
    def keys(f):
        return {(str(a),str(b).zfill(5)) for a,b in zip(f.loc[f.section=="strokesGained","round"],f.loc[f.section=="strokesGained","stat_id"])}
    required_keys = {(rd,c) for rd in expected for c in SG}
    initial = keys(frame) & required_keys
    retry_attempted = initial != required_keys
    retry_error = None
    if retry_attempted:
        time.sleep(2)
        try:
            candidate = extended.pga_scorecard_stats(event,str(row.player_id))
            candidate_tokens = re.findall(r"[A-Za-z0-9]+",str(candidate.attrs.get("id") or ""))
            if event in candidate_tokens and str(row.player_id) in candidate_tokens and initial < (keys(candidate) & required_keys):
                frame = candidate
        except Exception as exc:
            retry_error = type(exc).__name__
    sg = frame[frame.section == "strokesGained"].copy()
    sg["rd"] = sg["round"].astype(str)
    sg["code"] = sg.stat_id.astype(str).str.zfill(5)
    sg = sg[sg.code.isin(SG)]
    groups = {(rd, code): list(g.total_num) for (rd, code), g in sg.groupby(["rd", "code"])}
    required = {(rd, code) for rd in expected for code in SG}
    present = required & groups.keys()
    valid = {k for k in present if len(groups[k]) == 1 and number(groups[k][0]) is not None}
    def reconciles(rd):
        keys = {(rd, c) for c in SG}
        if not all(k in groups and len(groups[k]) == 1 and number(groups[k][0]) is not None for k in keys):
            return False
        v = {c: number(groups[(rd,c)][0]) for c in SG}
        return abs(v["02675"] - sum(v[c] for c in SG - {"02675"})) <= .05
    reconciled = sorted(rd for rd in expected if reconciles(rd))
    aggregate_present = all(("-1", c) in groups for c in SG)
    aggregate_matches_rounds = None
    if valid == required and aggregate_present and reconciles("-1"):
        aggregate_matches_rounds = all(abs(number(groups[("-1",c)][0]) - sum(number(groups[(rd,c)][0]) for rd in expected)) <= .05 * (len(expected)+1) for c in SG)
    # Compare upstream decoded identity only; never publish its raw value.
    upstream_id = frame.attrs.get("id")
    tokens = re.findall(r"[A-Za-z0-9]+", str(upstream_id or ""))
    event_match = event in tokens
    player_match = str(row.player_id) in tokens
    identity_verified = event_match and player_match
    # Adapter identity columns are request echoes, not independent proof.
    return {"sample": sample, "player_id":str(row.player_id), "scorecard":card, "retry_attempted":retry_attempted, "retry_error":retry_error, "initial_present":len(initial), "recovered_keys":len(present-initial), "missingness_status": "COMPLETE" if valid==required else ("PARTIAL_ROUNDS" if expected-set(sg.rd) else "PARTIAL_METRICS"), "expected_rounds": sorted(expected),
            "returned_rounds": sorted(set(sg.rd) - {"-1"}),
            "expected": len(required), "present": len(present), "valid": len(valid),
            "missing": sorted([list(k) for k in required - present]),
            "duplicate_groups": sum(len(v)>1 for v in groups.values()),
            "unexpected_rounds": sorted(set(sg.rd) - expected - {"-1"}),
            "reconciled_rounds": reconciled,
            "aggregate_present": aggregate_present,
            "aggregate_reconciled": reconciles("-1"),
            "aggregate_matches_rounds": aggregate_matches_rounds,
            "response_identity_verified": identity_verified,
            "identity_diagnostics": {"upstream_id_present": upstream_id is not None, "event_token_match": event_match, "player_token_match": player_match, "token_count": len(tokens)},
            "passed": identity_verified and card["passed"] and bool(expected) and valid == required and set(reconciled) == expected and not any(len(v)>1 for v in groups.values()) and not (set(sg.rd)-expected-{"-1"})}

def check(event, year, limit):
    summary = {"event": event, "year": year, "players": [], "passed": False}
    try:
        schedule = pga.pga_schedule(year)
        match = schedule[schedule.tournament_id.astype(str) == event]
        if len(match) != 1 or str(match.iloc[0].status).upper() != "COMPLETED":
            raise ValueError("Event not uniquely identified as completed")
        results = pga.pga_tournament_past_results(event, year=year)
        ids = results.player_id.dropna().astype(str)
        if len(ids)!=len(results) or ids.duplicated().any() or not ids.str.fullmatch(r"[0-9]+").all():
            raise ValueError("Invalid player identities")
        eligible = results[results.apply(lambda row: any(score(row.get(f"round_{i}")) for i in range(1,5)), axis=1)]
        # Preserve the original first three finishers and add a short-round case.
        finishers = eligible[eligible.apply(lambda row: bool(re.fullmatch(r"T?[0-9]+", str(row.get("position")).strip())) and all(score(row.get(f"round_{i}")) for i in range(1,5)), axis=1)]
        short = eligible[eligible.apply(lambda row: sum(score(row.get(f"round_{i}")) for i in range(1,5)) < 4, axis=1)]
        selected = list(finishers.head(limit).iterrows()) + list(short.head(1).iterrows())
        summary.update(field_rows=len(results), eligible=len(eligible))
        for n, (_, row) in enumerate(selected, 1):
            try:
                summary["players"].append(audit_player(event,row,n))
            except Exception as exc:
                summary["players"].append({"sample":n,"player_id":str(row.player_id),"expected":sum(score(row.get(f"round_{i}")) for i in range(1,5))*len(SG),"passed":False,"error_type":type(exc).__name__})
            time.sleep(1)
        summary["passed"] = len(summary["players"])==limit+1 and all(p["passed"] for p in summary["players"])
    except Exception as exc:
        summary["error_type"] = type(exc).__name__
    print(json.dumps(summary), flush=True)
    return summary

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--expand", action="store_true")
    args = parser.parse_args()
    report = {"status":"blocked","events":[],"expansion_permitted":False}
    try:
        if not os.environ.get("PGA_API_KEY","").strip():
            report["reason"]="credential_unavailable"
            raise SystemExit("Authorized PGA_API_KEY required")
        report["events"] = [check(event,year,3) for event,year in [("R2025006",2025),("R2026006",2026)]]
        players = [p for e in report["events"] for p in e["players"]]
        report["coverage"] = {"sample_target":8,"sample_audited":len(players),"expected":sum(p.get("expected",0) for p in players),
                              "present":sum(p.get("present",0) for p in players),
                              "valid":sum(p.get("valid",0) for p in players)}
        report["sample_passed"] = all(e["passed"] for e in report["events"])
        # Do not expand until independent payload identity is established.
        report["reason"] = "manual_expansion_review_required" if report["sample_passed"] else "sample_validation_failed"
        raise SystemExit(report["reason"])
    finally:
        (OUT/"coverage.json").write_text(json.dumps(report,indent=2))

if __name__ == "__main__":
    main()
