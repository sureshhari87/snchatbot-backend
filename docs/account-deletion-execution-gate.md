# Account deletion execution gate

The request, confirmation, inventory, retention planning and authentication freeze are separate from actual erasure. No deletion request is complete merely because a ticket is closed.

## Before freezing
- Require a customer-confirmed ticket and named authorized staff approval.
- Identify open orders, payments, refunds, holds, vouchers and financial or shared records. Route any such account to manual retention review.
- Review unlinked contact fields, integration payloads and third-party records. Inventory counts alone do not establish ownership.
- Prepare a recovery and external-provider cleanup plan. Staff must record approval and the reviewed inventory without exporting personal information.

## Execution
- Keep the executor disabled by default and unavailable to ordinary customers.
- Lock the target account; freeze new sessions and revoke existing sessions. Stop marketing and push delivery. Preserve payment reconciliation.
- Drain in-flight account activity and re-inventory. Refuse unexpected changes or ambiguous ownership.
- For the no-financial-history path, delete only explicit, reviewed account-owned records in dependency order, in a single transaction with exact row-count checks. Roll back on mismatch.
- Preserve required financial records under an accountant-approved record-level retention policy. Do not blanket-delete financial accounts.
- Complete provider cleanup and backup-restoration suppression separately. Record only necessary non-sensitive audit evidence.

## Completion gate
- Verify no account access, old tokens, or remaining non-retained personal records.
- Confirm other customers and required financial records are unchanged.
- Verify external cleanup or document justified retention and its expiry.
- Notify the verified requester only after completion. Do not request passwords or OTPs by email.
- Validate in isolated staging using synthetic accounts before any production activation.
