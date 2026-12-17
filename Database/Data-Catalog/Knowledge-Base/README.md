# GolfDB+ statistical knowledge base

Run from repository root:

```bash
python -m http.server 8000 --directory Database/Data-Catalog/Knowledge-Base
```

Open http://localhost:8000. No dependencies or database credentials required.

## Registers
registry.json contains 66 initial entries: 27 statistics, 14 formulas, 9 baselines, 16 models. Search by ID, name, definition, provider ID or dependency. Filter by kind, grain and status.

## Governance
- Stable IDs and explicit versions; retain historical versions before changing definitions.
- draft: proposed, not production approved.
- sample_verified: five official SG IDs and arithmetic checked in the six-player Sony Open pilot; incomplete 2025 coverage remains.
- pilot_tested: scoring-only historical weight comparison, not a validated SG or predictive model.
- Numeric baseline values remain null until calibrated. Missing observations never become zero.
- Dependencies are references, not executable calculation order; metric-to-formula links describe definitions.
- Existing analytics.metric_definition and intake.metric_id_mapping remain canonical database registries. No database migration or GraphQL integration is included.
- Before production promotion record source revision, effective dates, evidence cutoff, cohort, sample count, unit, eligibility, validation results and reviewer. Model runs must pin versions.

## Evidence
See [existing catalog](../README.md) for database and source rules. SG pilot evidence: https://github.com/Nickolai-Brennan/GolfDBPlus_v1.0/actions/runs/50050119605 . Remaining entries are initial project design proposals, not a complete inventory of existing code or official definitions.
