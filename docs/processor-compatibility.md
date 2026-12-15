# Processor compatibility

This note records the Python reference engine's routing decisions and the shared XML export rule from [SCJSON-CONV-00](concepts/SCJSON-CONV-00-CONCEPTS.md#python-scxml-export-for-scion). The host processor is a Python extension. Converter checks alone establish no Ruby engine behavior.

## Send routing in Python

`SCJSON_REJECT_UNSUPPORTED_SEND_TYPES` is read when each `DocumentContext` is created, before initialization. Exactly `1` enables rejection. The default is off. The context includes `reject_unsupported_send_types` in its model dump. Existing contexts retain their setting when the environment changes.

| Send type or outcome | Default | Rejection enabled |
|---|---|---|
| Omitted, `scxml` or `http://www.w3.org/TR/scxml/#SCXMLEventProcessor` | SCXML routing | SCXML routing |
| `x-host` or `https://softoboros.com/istate/host` | Host routing | Host routing |
| Unknown literal or evaluated processor name | SCXML routing | Execution error |
| Failed send `typeexpr` evaluation | SCXML routing | Execution error |
| Failed send `targetexpr` evaluation | Execution error | Execution error |
| Host send with `target` or `targetexpr` | Execution error | Execution error |

An execution error here queues internal `error.execution` and external `error` instead of dispatching that send. The switch applies to send type selection only. Invoke service handling has separate semantics.

## Host visibility and delivery

`_ioprocessors` exposes two URI entries. The standard processor's location is `#_scxml_` followed by the session ID. The host entry has a null location because it accepts no target. The alias `x-host` is a routing shorthand and has no registry entry. Charts enumerating the registry can observe the host entry. A new expression scope receives a fresh registry view.

An immediate host send enters the host outbox. A delayed one enters it when due unless canceled first. A host send never loops back into the session's own event queue. `DocumentContext.take_host_outbox()` returns pending messages in order and clears the outbox.

## XML interchange

The maintained writers omit the exact default alias `scxml` from typed SCXML send and invoke elements, even when the original source spelled it out. Canonical SCJSON retains its input defaults. Preserve other processor literals including the full standard URI, retain `typeexpr`, and leave assignment type defaults and opaque XML payloads alone. The default alias and an expression can coexist in stored SCJSON because defaults can come from the model.

Use `scjson validate chart.scxml` to reject a typed send or invoke with both `type` and `typeexpr` in the source. In Python, opt into the same check with `SCXMLDocumentHandler(strict_processor_types=True)` and use `load` or `xml_to_json`. The check runs on the authored attributes before defaulting, including in nested charts. Foreign elements and opaque payloads are outside its scope.

Ordinary conversion, runtime loading and validation of saved SCJSON remain permissive about this specific conflict. For a nondefault literal plus expression, conversion retains both. For a default alias plus expression, export retains the expression alone. A permissive round trip cannot certify that the original XML was conflict-free. The strict XSD supplies defaults as well as mutual exclusion assertions, so check the raw output separately. The handler's schema-based `validate` method remains independent of this source check.

See [processor tests](../py/tests/test_processor_compatibility.py) for the two switch states, unaddressed host behavior and the original and re-exported tutorial cases 174, 326 and 336.
