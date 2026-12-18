# Razorpay webhook response timing

This candidate adds the timing middleware from 31c792916f2707f2d09c855fff4cceef99270008 to reviewed release 1493038413e73819b23e22b22f74f923b2bc1bfa.

The middleware measures application time through the final ASGI response send. It does not measure upstream proxy or network delays and cannot prove the acknowledgement time observed by Razorpay. Signature validation, payment processing and database commit still complete before acknowledgement.

The reviewed release's refund/dispute ordering, browser-origin protections, private catalogue safeguards and Silver 999 support remain in the baseline. No deployment, provider call, payment or settings change is part of this local integration.

Validation evidence is saved alongside the candidate in tests.safe.json and tests.log. Read the final test receipt before using this candidate. The previous branch's CI result does not validate this combined candidate.
