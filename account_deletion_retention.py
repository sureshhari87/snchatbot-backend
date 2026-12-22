"""Read-only classification of associated counts; no authorization or erasure."""

ACCOUNT = {"users"}
AUTH = {
    "refresh_tokens",
    "password_reset_tokens",
    "email_verification_tokens",
    "phone_auth_identities",
    "phone_otp_challenges",
    "push_devices",
    "push_events",
    "push_attempts",
    "customer_contact_challenges",
}
ORDINARY = {
    "customer_profiles",
    "user_addresses",
    "commerce_cart_items",
    "wishlist_items",
    "save_for_later_items",
    "recently_viewed_products",
    "notification_settings",
    "customer_notifications",
    "chat_sessions",
    "chat_messages",
    "chat_response_analytics",
    "response_feedback",
    "ai_generated_concepts",
    "back_in_stock_subscriptions",
}
FINANCIAL = {
    "billing_documents",
    "billing_document_audit",
    "billing_invoice_adjustments",
    "billing_receipts",
    "billing_receipt_audit",
    "billing_supply_events",
    "billing_tax_approvals",
    "financial_reservations",
    "financial_checkout_attempts",
    "financial_reservation_events",
    "order_snapshots",
    "order_snapshot_items",
    "order_cancellations",
    "order_cancellation_events",
    "custom_designs",
    "custom_order_requests",
    "custom_design_advances",
    "custom_design_audit",
    "custom_design_balance_checkouts",
    "custom_design_balance_entries",
    "custom_design_balance_requests",
    "custom_design_checkouts",
    "custom_design_decisions",
    "custom_design_holds",
    "custom_design_quotes",
    "gift_vouchers",
    "gift_voucher_entries",
    "voucher_funding",
    "voucher_funding_events",
    "reward_accounts",
    "reward_entries",
    "reward_voucher_holds",
    "referral_codes",
    "referral_applications",
    "referral_credits",
    "referral_outcomes",
    "savings_audit",
    "savings_checkout_attempts",
    "savings_entries",
    "savings_gold_rates",
    "savings_hold_decisions",
    "savings_holds",
    "savings_payment_resolutions",
    "savings_payments",
    "savings_schemes",
    "purchase_identities",
    "purchase_identity_uses",
    "purchase_identity_reviews",
}
SHARED = {
    "complaint_tickets",
    "order_support_requests",
    "appointment_bookings",
    "callback_requests",
    "lead_captures",
    "catalogue_campaign_recipients",
    "catalogue_content_audit",
    "delivery_draft_audits",
    "inbox_broadcasts",
    "product_reviews",
    "review_photos",
    "review_helpful_votes",
    "external_integration_events",
}
GROUPS = {
    "identity_finalization_review": ACCOUNT,
    "authentication_revocation_review": AUTH,
    "ordinary_data_removal_review": ORDINARY,
    "financial_retention_review": FINANCIAL,
    "shared_or_audit_review": SHARED,
}
EXTERNAL_REVIEWS = [
    "Firebase identities and Firestore records if used",
    "Cloudinary and other media stores",
    "OpenAI conversation and provider retention",
    "OnHandSMS and Brevo communications",
    "Sentry and hosting logs",
    "Razorpay and Sequel records",
    "encrypted backup expiry and restoration safeguards",
]


def retention_plan(inventory):
    groups = {name: {} for name in GROUPS}
    groups["unknown_associated_review"] = {}
    for table, count in sorted(inventory["associated_row_counts"].items()):
        if type(count) is not int or count < 0:
            raise ValueError("Invalid inventory count")
        if count == 0:
            continue
        candidates = [name for name, tables in GROUPS.items() if table in tables]
        group = candidates[0] if len(candidates) == 1 else "unknown_associated_review"
        groups[group][table] = count
    return {
        "review_groups": groups,
        "tables_without_known_account_path": inventory["tables_without_known_account_path"],
        "external_reviews_required": list(EXTERNAL_REVIEWS),
        "financial_records_require_individual_retention_basis": True,
        "erasure_authorized": False,
        "erasure_completed": False,
    }
