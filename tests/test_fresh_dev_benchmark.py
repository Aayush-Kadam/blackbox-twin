"""Public development benchmark tests without the original sealed evaluator."""

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/fresh_dev_benchmark.py"
SPEC = importlib.util.spec_from_file_location("fresh_dev_benchmark", SCRIPT)
DEV = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(DEV)


def test_frozen_new_development_plan_identity():
    plan = DEV.make_plan()
    assert len(plan) == 50
    assert len({(p["n"], p["replicate"]) for p in plan}) == 50
    assert DEV.make_plan(smoke=True) == plan[:2]
    assert hashlib.sha256(DEV.canon(plan) + b"\n").hexdigest() == (
        "fa1bac9d86a10677bad32e9c59f3796e6df76c1a77318e7099d4d2283a089f6c"
    )


def test_exact_table_controls_from_each_fresh_plan():
    for p in DEV.make_plan():
        n, r, rows = p["n"], p["replicate"], p["truth"]
        eq, ei, mutant, _, _ = DEV.control_rows(n, r, rows)
        assert DEV.witness(rows, eq, ri=ei) is None
        observed = DEV.witness(rows, mutant)
        assert observed is not None
        assert DEV.trace(rows, observed) != DEV.trace(mutant, observed)


def test_development_smoke_native_and_no_clobber(tmp_path):
    output = tmp_path / "fresh"
    summary = DEV.run_pilot(output, smoke=True)
    assert summary["cohort"] == 2 and summary["mode"] == "smoke"
    assert summary["table_pass"] == 2
    assert all(v["denominator"] == 2 for v in summary["methods"].values())
    rows = [json.loads(x) for x in (output / "receipts.jsonl").read_text().splitlines()]
    assert len(rows) == 2
    for r in rows:
        assert all(m["hypothesis"] is not None for m in r["methods"])
        assert r["methods"][0]["query_digest"] == r["methods"][1]["query_digest"]
        assert r["methods"][0]["status"] == r["methods"][1]["status"]
    prior = (output / "summary.json").read_bytes()
    with pytest.raises(FileExistsError):
        DEV.run_pilot(output, smoke=True)
    assert (output / "summary.json").read_bytes() == prior
