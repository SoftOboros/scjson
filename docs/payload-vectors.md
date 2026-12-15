# Opt-in Python payload vector search

Use this API for trusted, deterministic charts in the admitted Python or
ECMAScript subset of the [payload reference policy](payload-policy.md).
The existing single-tape API and null-datamodel path are unchanged. No
consumer switches automatically. This is a local reference tool. The
admitting generator still owns grammar checks, type analysis and rendering.

```python
from pathlib import Path
from vector_lib.payload import generate_payload_vectors, replay_payload_vectors

chart = Path("example.scxml")
fields = ()  # Supply the compiler's numeric declaration paths if applicable.
manifest = generate_payload_vectors(chart, out_dir=Path("new-run"), numeric_fields=fields)
report = replay_payload_vectors(chart, manifest, numeric_fields=fields)
print(report["status"], report["missing"])
```

Use a new directory per chart. Keep the manifest and all its numbered
UTF-8 JSONL files together. Bind the same parsed chart, declaration paths,
policy and settings on replay. Each tape starts at initialization with a
fresh context, strict execution, tolerant ordering and a logical clock.
The search advances just past the earliest pending deadline once after
initialization and once after each input with a pending deadline.
The tape records these advances explicitly. A canceled action may have
executed even when no message reaches the outbox.

## Search and evidence

Use model paths and expression-local indices from the policy to distinguish
identical source text. Discover literal host sends with parameters, content
or a namelist. Inspect assignments, guards, if and elseif conditions,
parameter and content expressions for event data and dependencies on
payload assignments. Track full reads and operator applications separately.
An executed expression or applied operator can fail. A skipped operand
cannot supply a read. A read requires a successful non-null result.
Zero and false qualify. Invoked documents need their own analysis.

The search uses breadth-first event sequences. Try bare events and
distinct JSON inputs, including missing fields, explicit nulls, ordered
objects, nested paths, heterogeneous operands and literal hints. Event
names come from the owning document. Wildcards alone do not propose an
event. Reserved error and completion events come from execution. Dynamic
processor choices on data-bearing sends and unsupported read paths are
reported as unreadable. This tool does not certify arbitrary expressions,
scripts, child machines or reachability.

The default limits are four external events, 2,000 sequences including
initialization and 30,000 milliseconds. Parallel or invocation reduces the
depth to at most two. The manifest records the reduction. Check budgets
before each candidate. Reject exploratory inputs that fail to settle
within 1,024 transition evaluations per step. Record them without credit.
This bound is local to the search context and cannot interrupt user code.

Finish surveying siblings of the prefix that achieves coverage within
budget. The matrix records observed result kind (or error), Boolean value
when applicable and operand kinds across settled candidates. This is a
finite survey. There is no guarantee of every combination or branch.
Select whole sequences greedily by additional site coverage, then shorter
length and discovery order. Only retained, replayed sequences count.
The sidecar records the initial state and each settled configuration,
ordered data, drained queues and host messages.

## Reading a result

- `covered` means the replayed set supplies all discovered witnesses.
- `no-payload-sites` means discovery found no obligations.
- `limited` means a search budget cut off exploration. Retain partial
  results for diagnosis only.
- `unreadable` identifies unsupported sites. `shortfall` lists remaining
  gaps after normal completion. Neither proves unreachability.

Generation checks saved bytes against the in-memory selection. Independent
replay repeats the recorded search prefix under the supplied policy,
checks the survey and exact selection, then runs each saved tape with and
without the observer. Replay fails if it cannot reproduce the prefix
within the recorded time budget. The canonical JSON preserves object
order, event data presence and exact time steps. Do not reformat it.
Digests detect mismatched inputs and files. They provide no authentication.
Use only trusted artifacts. Treat any replay exception as a failure.

Run `py/tests/test_payload_vectors.py` and `py/tests/test_payload_policy.py`
for focused checks. Changes to these diagnostics require review. The
[execution contract](concepts/SCJSON-EXEC-00-CONCEPTS.md) governs search
limits and standard outcomes. No trace or interchange schema changes here.
