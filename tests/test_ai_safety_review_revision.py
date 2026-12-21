def _reply(auth_client, session):
    response = auth_client.post(
        "/chat", json={"message": "unknown jewellery from mars", "session_id": session}
    )
    assert response.status_code == 200
    return response.json()["response_id"]


def _feedback(auth_client, response_id, feedback_type):
    result = auth_client.post(
        "/feedback", json={"response_id": response_id, "feedback_type": feedback_type}
    )
    assert result.status_code == 200


def _queue(client, admin_headers, response_id):
    response = client.get("/admin/chat-transcripts/review", headers=admin_headers)
    assert response.status_code == 200
    return next((row for row in response.json() if row["response_id"] == response_id), None)


def _mark(client, admin_headers, response_id, **payload):
    return client.patch(
        f"/admin/chat-transcripts/{response_id}/review",
        headers=admin_headers,
        json={"notes": "Synthetic moderation review", **payload},
    )


def test_old_page_cannot_mark_new_safety_report(auth_client, client, admin_headers):
    response_id = _reply(auth_client, "synthetic-review-race")
    _feedback(auth_client, response_id, "thumbs_down")
    assert _queue(client, admin_headers, response_id)["safety_report_id"] is None
    _feedback(auth_client, response_id, "unsafe_content")
    assert _mark(client, admin_headers, response_id).status_code == 409
    row = _queue(client, admin_headers, response_id)
    assert "unsafe_content" in row["reasons"]
    token = row["safety_report_id"]
    assert isinstance(token, int) and token > 0
    assert _mark(client, admin_headers, response_id, safety_report_id=token + 1).status_code == 409
    assert _mark(client, admin_headers, response_id, safety_report_id=token).status_code == 200
    assert _queue(client, admin_headers, response_id) is None


def test_ordinary_review_then_report_reopens(auth_client, client, admin_headers):
    response_id = _reply(auth_client, "synthetic-review-first")
    _feedback(auth_client, response_id, "thumbs_down")
    assert _mark(client, admin_headers, response_id).status_code == 200
    _feedback(auth_client, response_id, "unsafe_content")
    row = _queue(client, admin_headers, response_id)
    assert row["safety_report_id"] > 0
    assert row["review_notes"] == "Synthetic moderation review"


def test_safety_report_remains_visible_after_rating(auth_client, client, admin_headers):
    response_id = _reply(auth_client, "synthetic-safety-rating")
    _feedback(auth_client, response_id, "unsafe_content")
    first = _queue(client, admin_headers, response_id)
    _feedback(auth_client, response_id, "thumbs_down")
    latest = _queue(client, admin_headers, response_id)
    assert latest["feedback"]["feedback_type"] == "unsafe_content"
    assert latest["safety_report_id"] == first["safety_report_id"]
