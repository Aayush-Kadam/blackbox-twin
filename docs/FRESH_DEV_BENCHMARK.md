# Fresh development benchmark: finite behavioral learning

This is a **development-only** benchmark for the current repository implementation. It
is separate from the existing sealed 50-model confirmatory cohort, evaluator, evidence
and unfinished result. No claims about that cohort, production execution or superiority
follow from this experiment.

## Run locally

Install the repository's pinned developer and runtime dependencies. From the repository
root after an editable install:

```bash
mkdir -p work
python scripts/fresh_dev_benchmark.py --output work/new-development-run
python scripts/fresh_dev_benchmark.py --output work/new-development-smoke --smoke
```

Output directories must be new; the runner refuses overwrite. Keep generated private
run folders out of Git. The smoke mode uses only two cases and is not a full result.
The full run has 50 fresh synthetic complete deterministic Mealy machines: 10 each
at sizes 4, 7, 11, 16, and 23. The seed domain and exact generated truth tables are
fixed and hashed before any training. One action advances around a cycle, emitting a
unique marker; this guarantees reachability and distinguishability, so this is a
purposefully structured distribution rather than representative unknown software.

Each model is learned with current BlackBox Twin L*, native AALpy L*, and native
AALpy KV, using the same finite in-memory owned-table oracle and physical Session
accounting. The sampled RandomW equivalence settings, per-target learner seed, action,
reset, sequence and time limits are the same. Every terminal attempt and failed
hypothesis is retained. The independent post-training complete finite product check
does not provide feedback to the learners. Finite table comparison controls include
an equivalent state relabeling and an output mutation; the independent oracle
checks shortest counterexample length and actual trace disagreement.

This compares learner wrappers and native algorithms, not a new cost-aware ranker.
The source-level in-memory recorder checks physical count and records query digests,
not a persisted query stream or production SQLite/subprocess durability. Runtime
timing is descriptive. Learning termination without a counterexample from sampled
equivalence is not proof of equivalence. No raw held-out observations, evaluator
or sealed original cohort are loaded. See the aggregate evidence receipt for actual
results and adverse examples; full synthetic generated truth and hypotheses are
retained privately but reproducible from the public script.
