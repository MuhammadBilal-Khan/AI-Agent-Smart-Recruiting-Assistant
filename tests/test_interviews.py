from datetime import datetime, timedelta, timezone
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from recruitrag.api import create_app
from recruitrag.privacy import protect_payload
from recruitrag.storage import Requisition, RunStore, TenantMembership


def test_interview_lifecycle():
    store = RunStore("sqlite://", "default")
    store.create_schema()
    try:
        now = datetime.now(timezone.utc)
        req, candidate = uuid4().hex, uuid4().hex
        with store._sessions.begin() as session:
            member = session.scalar(select(TenantMembership.user_id).where(TenantMembership.tenant_id == "default"))
            session.add(Requisition(requisition_id=req, tenant_id="default", title="Engineer", status="approved",
                                    created_by=member, created_at=now, updated_at=now))
        application = store.create_application(requisition_id=req, candidate_id=candidate, application_id=uuid4().hex,
            identity_encrypted=protect_payload({"name": "Example"}), source=None, actor_sub="local-development")
        with TestClient(create_app(store)) as client:
            feedback = client.post("/pilot/feedback", json={"category": "usability", "priority": "normal", "description": "Improve the role list"})
            assert feedback.status_code == 201, feedback.text
            feedback_id = feedback.json()["feedback_id"]
            assert client.get("/pilot/feedback").json()[0]["feedback_id"] == feedback_id
            assert client.post(f"/pilot/feedback/{feedback_id}/status", json={"status": "reviewed"}).json()["status"] == "reviewed"
            imported_body = {"provider": "example_ats", "external_id": "external-1", "requisition_id": req,
                             "name": "Example Applicant", "email": "example@example.invalid"}
            imported = client.post("/integrations/applications", json=imported_body)
            assert imported.status_code == 200, imported.text
            repeated = client.post("/integrations/applications", json=imported_body)
            assert repeated.json()["application_id"] == imported.json()["application_id"]
            exported = client.get("/integrations/applications/export", params={"updated_since": (now - timedelta(days=1)).isoformat()})
            assert exported.status_code == 200 and any(a["application_id"] == imported.json()["application_id"] for a in exported.json())
            assert client.get("/usage").json()["counts"]["applications"] == 2
            analytics = client.get("/analytics")
            assert analytics.status_code == 200, analytics.text
            summary = analytics.json()
            assert summary["usage"]["applications"] >= 2
            assert "applications" in summary["analytics"]
            assert "audit_events" in summary["analytics"]
            csv_export = client.get("/analytics/export")
            assert csv_export.status_code == 200
            assert csv_export.headers["content-type"].startswith("text/csv")
            assert "metric,category,value" in csv_export.text
            path = f"/applications/{application['application_id']}/interviews"
            body = {"interviewer": "Alex", "starts_at": (now + timedelta(days=1)).isoformat(),
                    "ends_at": (now + timedelta(days=1, hours=1)).isoformat(), "criteria": ["Python", "Design"]}
            response = client.post(path, json=body)
            assert response.status_code == 201, response.text
            interview_id = response.json()["interview_id"]
            rescheduled = client.post(f"/interviews/{interview_id}/reschedule", json={
                "starts_at": (now + timedelta(days=2)).isoformat(),
                "ends_at": (now + timedelta(days=2, hours=1)).isoformat(),
            })
            assert rescheduled.status_code == 200, rescheduled.text
            assert "T" in rescheduled.json()["starts_at"]
            calendar = client.get(f"/interviews/{interview_id}/calendar")
            assert calendar.status_code == 200 and "BEGIN:VCALENDAR" in calendar.text
            duplicate = {"interviewer": "Alex", "starts_at": (now + timedelta(days=2)).isoformat(),
                         "ends_at": (now + timedelta(days=2, hours=1)).isoformat(), "criteria": ["Python", "Design"]}
            assert client.post(path, json=duplicate).status_code == 409
            assert len(client.get(path).json()) == 1
            feedback_path = f"/interviews/{interview_id}/feedback"
            assert client.post(feedback_path, json={"ratings": {"Python": 4}, "notes": "Review"}).status_code == 409
            feedback = client.post(feedback_path, json={"ratings": {"Python": 4, "Design": 3}, "notes": "Clear examples"})
            assert feedback.status_code == 201, feedback.text
            assert client.get(feedback_path).json()["ratings"]["Python"] == 4
            assert client.post(f"/interviews/{interview_id}/cancel").status_code == 409
            second = client.post(path, json=body).json()["interview_id"]
            assert client.post(f"/interviews/{second}/cancel").json()["status"] == "cancelled"
            tasks_path = f"/applications/{application['application_id']}/tasks"
            task = client.post(tasks_path, json={"title": "Review feedback", "due_at": (now - timedelta(minutes=1)).isoformat()})
            assert task.status_code == 201, task.text
            assert client.get("/jobs").json()[0]["status"] == "queued"
            assert store.mark_due_tasks() == 1
            assert store.mark_due_tasks() == 0
            assert client.get(tasks_path).json()[0]["reminded_at"] is not None
            assert client.post(f"/tasks/{task.json()['task_id']}/status", json={"status": "completed"}).json()["status"] == "completed"
            offers_path = f"/applications/{application['application_id']}/offers"
            offer = client.post(offers_path, json={"terms": "Example offer terms"})
            assert offer.status_code == 201, offer.text
            offer_id = offer.json()["offer_id"]
            assert client.get(f"/offers/{offer_id}/terms").json()["terms"] == "Example offer terms"
            assert client.post(f"/offers/{offer_id}/approve").json()["status"] == "approved"
            assert client.post(f"/offers/{offer_id}/outcome", json={"status": "accepted"}).json()["status"] == "accepted"
            assert any(t["title"] == "Prepare onboarding handoff" for t in client.get(tasks_path).json())
            communications_path = f"/applications/{application['application_id']}/communications"
            communication = client.post(communications_path, json={
                "channel": "email", "subject": "Interview follow-up", "body": "Thank you for speaking with us.",
            })
            assert communication.status_code == 201, communication.text
            communication_id = communication.json()["communication_id"]
            assert client.get(communications_path).json()[0]["communication_id"] == communication_id
            assert client.get(f"/communications/{communication_id}/body").json()["body"] == "Thank you for speaking with us."
            connector = client.post("/integrations/connectors", json={
                "provider": "example_ats",
                "kind": "ats",
                "external_account": "example-production",
            })
            assert connector.status_code == 201, connector.text
            connector_id = connector.json()["connector_id"]
            sync = client.post(f"/integrations/connectors/{connector_id}/sync")
            assert sync.status_code == 200, sync.text
            assert sync.json()["status"] == "completed"
            assert client.get(f"/integrations/connectors/{connector_id}/sync-runs").json()[0]["run_id"] == sync.json()["run_id"]
            disabled = client.post(f"/integrations/connectors/{connector_id}/disable")
            assert disabled.status_code == 200 and disabled.json()["status"] == "disabled"
            failed_sync = client.post(f"/integrations/connectors/{connector_id}/sync")
            assert failed_sync.status_code == 200 and failed_sync.json()["status"] == "failed"
    finally:
        store.engine.dispose()
