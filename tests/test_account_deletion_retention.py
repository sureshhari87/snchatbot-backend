from account_deletion_retention import GROUPS, retention_plan
from models import ComplaintTicket, User
from tests.test_account_deletion_confirmation import confirm, headers, login
from tests.test_account_deletion_requests import submit


def test_classifications_are_disjoint_and_unknown_fails_closed():
    all_tables = [table for tables in GROUPS.values() for table in tables]
    assert len(all_tables) == len(set(all_tables))
    plan = retention_plan(
        {
            "associated_row_counts": {
                "users": 1,
                "wishlist_items": 2,
                "billing_documents": 1,
                "refresh_tokens": 1,
                "complaint_tickets": 1,
                "future_table": 3,
                "zero_table": 0,
            },
            "tables_without_known_account_path": ["unlinked_payloads"],
        }
    )
    groups = plan["review_groups"]
    assert groups["ordinary_data_removal_review"] == {"wishlist_items": 2}
    assert groups["financial_retention_review"] == {"billing_documents": 1}
    assert groups["authentication_revocation_review"] == {"refresh_tokens": 1}
    assert groups["unknown_associated_review"] == {"future_table": 3}
    assert groups["shared_or_audit_review"] == {"complaint_tickets": 1}
    assert plan["tables_without_known_account_path"] == ["unlinked_payloads"]
    assert not plan["erasure_authorized"] and not plan["erasure_completed"]


def test_plan_requires_customer_confirmation_and_only_reads(
    client,
    db,
    auth_headers,
    admin_headers,
    user_data,
):
    ticket = submit(client, auth_headers).json()
    path = f"/admin/account-deletion-requests/{ticket['id']}/retention-plan"
    assert client.get(path, headers=auth_headers).status_code == 403
    assert client.get(path, headers=admin_headers).status_code == 409
    assert confirm(client, ticket, headers(login(client, user_data))).status_code == 200
    plan = client.get(path, headers=admin_headers)
    assert plan.status_code == 200
    data = plan.json()
    assert data["review_groups"]["identity_finalization_review"] == {"users": 1}
    assert data["review_groups"]["shared_or_audit_review"]["complaint_tickets"] == 1
    assert not data["erasure_authorized"] and not data["erasure_completed"]
    assert db.get(User, ticket["user_id"]) is not None
    assert db.get(ComplaintTicket, ticket["id"]).status == "deletion_confirmed"
    assert "email" not in data and "phone" not in data
