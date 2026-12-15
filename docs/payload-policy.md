# Python payload reference policy

## Purpose and compatibility

The policy is an opt-in reference for host payload generators. It is owned by
this document. Names, event queues, the host outbox and scheduling follow
`py/scjson/context.py` and `py/scjson/events.py` without modification. The
three adaptations below apply to a single context. Omitting the policy
retains existing execution. The policy has no effect on generated schemas,
serialized model fields or the public trace format. Local observations use
Expert Review. Changes to this option's semantics require an updated
specification. Changing default behavior or a cross-language contract
requires Standards Action.

## Acceptance

Pass `payload_policy=PayloadPolicy.for_doc(doc, numeric_fields=paths)` to
the document, JSON or XML factory. Build the policy from the parsed Scxml
model, with the same execution and ordering choices on all paths. The
admitting generator owns the field analysis. Supply the paths of data
declarations that receive payload values and are also used outside the
payload value grammar in assignment expressions, such as subtraction. A
field used only in addition remains unrestricted. A model path is a tuple
of (model field, zero-based occurrence) pairs, with zero for a singleton.
`payload_sites(doc)` enumerates them. For example, the first root field is
`(("datamodel", 0), ("data", 0))`. Validate the chart digest and all supplied
declarations before activation. A policy belongs to one document. Invoked
documents require their own admission and cannot contribute evidence to
their parent.

1. Check numeric destinations before writing an assignment. A boolean or
   any non-number fails. Retain the old value, stop the block and report
   the execution error through the existing queue mechanism.
2. Use binary64 numbers for JSON payloads, nested values and numeric
   computation in payload expressions. Keep booleans distinct. For an
   integral double in an ECMAScript string concatenation omit the redundant
   fractional zero. The generator remains responsible for output rendering.
3. A failed host parameter or content expression omits only that field.
   Emit one internal `error.execution` and one external `error` per failure.
   Continue other parameters and actions. Successful null parameters retain
   their keys. Successful null content contributes no field and no error.
   Empty literal content contributes the empty string. Still send an empty
   message with null data. Ordinary sends keep their own builder rules.

## Evidence

An optional `payload_observer` callback receives per-occurrence dictionaries
during initialization and execution. Identify sites by chart digest, model
path and kind, plus the zero-based expression-local index from
`expression_sites` for reads and operators. A send observation concerns a
successfully executed host action, independent of later cancellation or
receipt. A skipped operand supplies no read. A read of a final null field
is successful but cannot prove non-null coverage. Track failed evaluation
separately. Preserve each event's key order. Collect fresh observations
and outcomes for every tape, then replay with the same context policy.

Run `py/tests/test_payload_policy.py` with the normal Python suite. Compare
the unconfigured context with the option enabled on the same fixtures.
Use individual error-queue checks as well as host message order.
