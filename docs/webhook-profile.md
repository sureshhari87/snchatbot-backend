# Synchronous webhook timing profile

This candidate adds diagnostics only to the synchronous checkout webhook path.
The inbox and worker remain off. No migration or payment configuration change is included.

For each synchronous webhook the new structured log event
payments.razorpay_webhook_profile uses the existing request ID and records:
- handler/commit phase milliseconds and total synchronous-handler elapsed time;
- provider call counts, total/max milliseconds and error counts by bounded route category;
- database cursor execution counts, total/max milliseconds and error counts by SQL verb;
- whether SQL listeners were installed and the handler completed normally.

No provider path, ID, credential, payload, SQL text, query parameter or exception message
is retained by this profiler. Existing business logs are unchanged.

Durations overlap: SQL can occur inside a handler/commit phase. Do not add the
reported categories together or claim they cover the entire request. Connection acquisition,
thread scheduling, HTTP body/response work and other unmeasured work may remain outside
these counters. The existing webhook_response event remains the application ACK measurement,
not proof of provider-side receipt time.

Provider verification, financial locks, adverse-event checks, settlement, idempotency and
commit ordering are preserved. Diagnostic failures must not replace the business result.
Only a separately approved source deployment can make these logs appear on staging.
Diagnostic collection failures are counted in collection_errors; a nonzero count means the timing profile is incomplete. 
