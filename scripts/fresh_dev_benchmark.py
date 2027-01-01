#!/usr/bin/env python3
"""New synthetic development pilot; no original sealed corpus or evaluator."""

import argparse
import collections
import copy
import hashlib
import importlib.metadata as md
import json
import pathlib
import random
import sys
import tempfile
import time

from aalpy.learning_algs import run_KV, run_Lstar
from aalpy.oracles import RandomWMethodEqOracle

from blackbox_twin.contracts import (
    Action,
    BehavioralModel,
    Observation,
    QueryBudget,
    Target,
    Transition,
)
from blackbox_twin.learning import RecordedSUL, learn
from blackbox_twin.oracle import Session
from blackbox_twin.version_compare import compare_versions

A = ("advance", "mutate", "probe")
METHODS = ("bbt_current_lstar", "aalpy_native_lstar", "aalpy_native_kv")
SIZES = (4, 7, 11, 16, 23)


def canon(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(x):
    return hashlib.sha256(x).hexdigest()


def seed(domain, n, r):
    return int.from_bytes(hashlib.sha256(f"{domain}:{n}:{r}".encode()).digest()[:8], "big")


def make(n, r):
    rng = random.Random(seed("BBT_DEVELOPMENT_20270101_v1", n, r))
    rows = {}
    for s in range(n):
        rows[str(s)] = {"advance": [str((s + 1) % n), int(s == 0)]}
        for a in A[1:]:
            rows[str(s)][a] = [str(rng.randrange(n)), rng.randrange(2)]
    return rows


def model(rows, initial="0"):
    return BehavioralModel(
        initial_state=initial,
        actions={a: Action(operation=a) for a in A},
        transitions={
            s: {
                a: Transition(next_state=ns, output=Observation(payload={"bit": v}))
                for a, (ns, v) in row.items()
            }
            for s, row in rows.items()
        },
        provenance={"development": True},
    )


def convert_hyp(h):
    names = {q: str(i) for i, q in enumerate(h.states)}
    return model(
        {
            names[q]: {a: [names[q.transitions[a]], json.loads(q.output_fun[a])["bit"]] for a in A}
            for q in h.states
        },
        names[h.initial_state],
    )


def as_rows(m):
    return {
        s: {a: [t.next_state, t.output.payload["bit"]] for a, t in row.items()}
        for s, row in m.transitions.items()
    }


def witness(left, right, li="0", ri="0"):
    # Independent finite product scan: equivalent iff all reachable pairs are exhausted.
    q = collections.deque([(li, ri, ())])
    seen = {(li, ri)}
    while q:
        x, y, w = q.popleft()
        for a in A:
            xx, u = left[x][a]
            yy, v = right[y][a]
            if u != v:
                return w + (a,)
            if (xx, yy) not in seen:
                seen.add((xx, yy))
                q.append((xx, yy, w + (a,)))
    return None


def trace(rows, word, initial="0"):
    x = initial
    out = []
    for a in word:
        x, v = rows[x][a]
        out.append(v)
    return out


def control_rows(n, r, rows):
    # Explicit truth version comparison controls, not learner or test feedback.
    ren = {str(s): f"rel-{n - 1 - s}" for s in range(n)}
    equivalent = {
        ren[s]: {a: [ren[ns], v] for a, (ns, v) in row.items()} for s, row in rows.items()
    }
    mutant = copy.deepcopy(rows)
    rng = random.Random(seed("BBT_DEVELOPMENT_MUTATION_20270101_v1", n, r))
    s = str(rng.randrange(n))
    a = A[rng.randrange(len(A))]
    mutant[s][a][1] = 1 - mutant[s][a][1]
    return equivalent, ren["0"], mutant, s, a


class MemoryOracle:
    def __init__(self, rows):
        self.rows = rows
        self.s = "0"
        self.actions = 0
        self.resets = 0
        self.timeout = 1

    def reset(self):
        self.s = "0"
        self.resets += 1
        return {"ok": True}

    def step(self, action):
        self.actions += 1
        ns, v = self.rows[self.s][action.operation]
        self.s = ns
        return Observation(payload={"bit": v})


class MemoryRecorder:
    def __init__(self):
        self.n = 0
        self.events = collections.Counter()
        self.status = collections.Counter()
        self.artifacts = collections.Counter()
        self.h = hashlib.sha256()
        self.active = set()

    def begin(self, phase):
        self.n += 1
        self.active.add(self.n)
        return self.n

    def event(self, exp, kind, request, payload, elapsed, status):
        assert exp in self.active
        self.events[kind] += 1
        self.h.update(canon([exp, kind, request, payload, status]) + b"\n")

    def finish(self, exp, word, status):
        assert exp in self.active
        self.active.remove(exp)
        self.status[status] += 1

    def artifact(self, kind, content):
        self.artifacts[kind] += 1


def learner(rows, n, r, method, tmp):
    o = MemoryOracle(rows)
    rec = MemoryRecorder()
    tgt = Target(
        target_id=f"dev-{n}-{r}",
        version="fresh",
        executable="in-memory-owned-table",
        authorization="owned-local-fixture",
        actions={a: Action(operation=a) for a in A},
    )
    ses = Session(
        o,
        tgt,
        QueryBudget(
            max_actions=10000, max_resets=4000, max_sequence_length=100, total_seconds=20.0
        ),
        rec,
    )
    lseed = seed("BBT_DEVELOPMENT_LEARN_20270101_v1", n, r)
    start = time.monotonic()
    m = None
    err = None
    stats = None
    try:
        if method == "bbt_current_lstar":
            m, stats = learn(ses, tmp / "hypothesis.json", seed=lseed, walks=10, walk_length=6)
        else:
            random.seed(lseed)
            sul = RecordedSUL(ses)
            eq = RandomWMethodEqOracle(list(A), sul, walks_per_state=10, walk_len=6)
            native = run_Lstar if method == "aalpy_native_lstar" else run_KV
            h, stats = native(
                list(A), sul, eq, "mealy", max_learning_rounds=100, return_data=True, print_level=0
            )
            m = convert_hyp(h)
        if m is None:
            raise RuntimeError("missing final hypothesis")
    except Exception as e:
        err = type(e).__name__ + ":" + str(e)
    finally:
        ses.post("failed" if err else "completed")
    elapsed = time.monotonic() - start
    assert o.actions == ses.costs.actions == rec.events["action"]
    assert o.resets == ses.costs.resets == rec.events["reset"]
    assert not rec.active and sum(rec.status.values()) == rec.n
    w = witness(rows, as_rows(m), ri=m.initial_state) if m is not None else None
    if w is not None:
        assert trace(rows, w) != trace(as_rows(m), w, m.initial_state)
    return {
        "method": method,
        "learner_seed": lseed,
        "status": "learner_failed" if err else ("equivalent" if w is None else "not_equivalent"),
        "error": err,
        "actions": o.actions,
        "resets": o.resets,
        "sequences": ses.costs.sequences,
        "elapsed_s": elapsed,
        "query_digest": rec.h.hexdigest(),
        "artifacts": dict(rec.artifacts),
        "hypothesis_states": len(m.transitions) if m else None,
        "distinguishing_word": list(w) if w else None,
        "hypothesis": m.model_dump() if m else None,
    }


def make_plan(smoke=False):
    plan = [
        {
            "n": n,
            "replicate": r,
            "seed": seed("BBT_DEVELOPMENT_20270101_v1", n, r),
            "truth": make(n, r),
        }
        for n in SIZES
        for r in range(10)
    ]
    return plan[:2] if smoke else plan


def run_pilot(out, smoke=False):
    # new output directory required, no partial replacement
    out = pathlib.Path(out)
    out.mkdir(exist_ok=False)
    plan = make_plan(smoke)
    (out / "fresh_plan.json").write_bytes(canon(plan) + b"\n")
    print(
        "FRESH_PLAN_SHA",
        sha((out / "fresh_plan.json").read_bytes()),
        "models",
        len(plan),
        flush=True,
    )
    receipts = []
    for item in plan:
        n, r, rows = item["n"], item["replicate"], item["truth"]
        results = []
        for method in METHODS:
            with tempfile.TemporaryDirectory(dir=out) as d:
                result = learner(rows, n, r, method, pathlib.Path(d))
            results.append(result)
            print(n, r, method, result["status"], result["actions"], result["resets"], flush=True)
        eq, ei, mut, s, a = control_rows(n, r, rows)
        w = witness(rows, mut)
        assert w is not None and witness(rows, eq, ri=ei) is None
        q = compare_versions(model(rows), model(eq, ei))
        v = compare_versions(model(rows), model(mut))
        passed = (
            q.status == "equivalent_tables"
            and v.status == "distinguishable"
            and len(v.word) == len(w)
            and trace(rows, v.word) != trace(mut, v.word)
        )
        row = {
            "n": n,
            "replicate": r,
            "methods": results,
            "table_comparison": {
                "equivalent_status": q.status,
                "mutation_status": v.status,
                "mutation_word": list(v.word) if v.word else None,
                "independent_shortest_word": list(w),
                "mutation_edge": [s, a],
                "pass": passed,
            },
        }
        receipts.append(row)
        with (out / "receipts.jsonl").open("ab") as f:
            f.write(canon(row) + b"\n")
    summary = {
        "scope": (
            "fresh synthetic in-memory development only; no original frozen evaluator/corpus, "
            "no production integration"
        ),
        "cohort": len(receipts),
        "mode": "smoke" if smoke else "full-fresh-development",
        "runtime": sys.version,
        "versions": {
            p: md.version(p)
            for p in [
                "aalpy",
                "pydot",
                "pyparsing",
                "pydantic",
                "pydantic_core",
                "typing-inspection",
                "typing_extensions",
                "annotated-types",
            ]
        },
        "table_pass": sum(x["table_comparison"]["pass"] for x in receipts),
        "methods": {},
    }
    for method in METHODS:
        rr = [y for x in receipts for y in x["methods"] if y["method"] == method]
        summary["methods"][method] = {
            "denominator": len(rr),
            "statuses": dict(collections.Counter(y["status"] for y in rr)),
            "total_actions": sum(y["actions"] for y in rr),
            "total_resets": sum(y["resets"] for y in rr),
            "elapsed_s": sum(y["elapsed_s"] for y in rr),
        }
    summary["receipt_sha256"] = sha((out / "receipts.jsonl").read_bytes())
    summary["plan_sha256"] = sha((out / "fresh_plan.json").read_bytes())
    (out / "summary.json").write_bytes(canon(summary) + b"\n")
    print("SUMMARY", json.dumps(summary, sort_keys=True), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=pathlib.Path,
        required=True,
        help="New private output directory; existing paths refused.",
    )
    parser.add_argument(
        "--smoke",
        action="store_true",
        help="Run only two new developmental cases; not the full cohort.",
    )
    args = parser.parse_args()
    run_pilot(args.output, args.smoke)


if __name__ == "__main__":
    main()
