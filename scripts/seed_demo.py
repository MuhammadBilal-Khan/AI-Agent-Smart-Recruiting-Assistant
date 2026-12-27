"""Create a fictional company with live applicants, for demos.

    python scripts/seed_demo.py demo.db

Everyone here is invented. The file must be new, so real data is never touched.
"""

from __future__ import annotations

import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
for _name in ("SMTP_HOST", "SMTP_FROM", "DATA_ENCRYPTION_KEY"):
    os.environ.pop(_name, None)  # a demo must never email anyone
os.environ["RECRUITRAG_ENV"] = "development"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from recruitrag.api import create_app  # noqa: E402
from recruitrag.privacy import unprotect_payload  # noqa: E402
from recruitrag.storage import (  # noqa: E402
    Application, AuditEvent, CandidateCommunication, Interview, Requisition, RunStore, Tenant, TenantMembership,
)
from recruitrag.worker import process_one  # noqa: E402

BACKEND = """You will build the booking and payments services our hotels rely on every day.

Requirements:
- 4+ years of Python experience
- FastAPI or Django in production
- SQL and PostgreSQL
- Docker and AWS

Nice to have:
- Kubernetes
- Redis"""
ANALYST = """You will turn booking data into decisions our hotel managers can act on.

Requirements:
- 2+ years of SQL experience
- Python and Pandas for data analysis
- Clear reporting to business teams

Nice to have:
- Machine learning"""
MOBILE = """You will build the app our guests use to check in.

Requirements:
- 3+ years of JavaScript or TypeScript
- React
- Automated testing"""

BACKEND_APPLICANTS = [
    ("Leila Haddad", 1, "Senior Software Engineer\nStayly, 2020 - Present\nBuilt Python and FastAPI booking services on PostgreSQL, shipped with Docker to AWS\nMoved 14 services to Kubernetes and cut response times with Redis caching\nSoftware Engineer\nCartwheel, 2017 - 2020\nWrote Django REST APIs and SQL reporting"),
    ("Tomas Lindqvist", 3, "Backend Engineer\nPayroll Labs, 2019 - Present\nPython, Django and PostgreSQL for payments used by 900 companies\nRuns everything in Docker on AWS with CI/CD\nAdded Redis queues for payouts"),
    ("Priya Raman", 9, "Platform Engineer\nMedibook, 2018 - Present\nFastAPI services in Python with SQL and PostgreSQL\nDocker images deployed to AWS and Kubernetes with Terraform"),
    ("Daniel Osei", 20, "Software Engineer\nFreightly, 2021 - Present\nPython and Flask APIs with PostgreSQL\nDocker for local development"),
    ("Mei Tanaka", 26, "Java Developer\nOrbis Bank, 2016 - Present\nJava services with SQL and PostgreSQL\nMoved the team to Docker and AWS"),
    ("Ravi Menon", 31, "Junior Developer\nBrightpath, 2023 - Present\nPython scripts and SQL reports\nLearning Django"),
    ("Hannah Weiss", 44, "Marketing Manager\nLumen Foods, 2015 - Present\nRan campaigns in four countries with a team of six\nPlanned budgets and agency work"),
    ("Kofi Mensah", 50, "Backend Engineer\nSwiftpay, 2019 - 2025\nDjango and FastAPI in Python, SQL, PostgreSQL, Docker, AWS\nRedis caching for a wallet with two million users"),
]
ANALYST_APPLICANTS = [
    ("Sofia Marques", 2, "Data Analyst\nTripwise, 2021 - Present\nSQL and Python with Pandas for data analysis of bookings\nWeekly reporting to business teams\nBuilt a machine learning forecast of demand"),
    ("Jonas Keller", 6, "Reporting Analyst\nNordbank, 2020 - Present\nSQL reporting to business teams every month\nExcel dashboards"),
    ("Amara Nwosu", 15, "Data Scientist\nHealthgrid, 2019 - Present\nPython, Pandas and scikit-learn for data analysis\nSQL models and reporting to clinical and business teams"),
    ("Ben Carter", 28, "Barista\nCorner Coffee, 2020 - Present\nServed customers and trained new staff"),
]


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/seed_demo.py <new-file.db>")
    path = Path(sys.argv[1]).resolve()
    if path.exists():
        raise SystemExit(f"{path} already exists. Choose a new file name.")
    store = RunStore(f"sqlite:///{path.as_posix()}", "default")
    store.create_schema()
    now = datetime.now(timezone.utc)
    with store._sessions.begin() as session:
        session.get(Tenant, "default").display_name = "Harbor & Finch Hotels"
        user_id = session.scalar(select(TenantMembership.user_id).where(TenantMembership.tenant_id == "default"))

    with TestClient(create_app(store)) as http:
        def job(title: str, department: str, location: str, description: str, publish: bool = True) -> tuple[str, str]:
            requisition = store.create_requisition(
                requisition_id=uuid.uuid4().hex, actor_user_id=user_id, actor_sub="local-development", title=title,
                description=description, department=department, location=location)["requisition_id"]
            if not publish:
                return requisition, ""
            with store._sessions.begin() as session:
                session.get(Requisition, requisition).status = "approved"
            return requisition, store.publish_requisition(requisition, "local-development")["public_slug"]

        def autopilot(requisition: str, interviewer: str, enabled: bool) -> None:
            http.put(f"/requisitions/{requisition}/autopilot", json={
                "enabled": enabled, "advance_score": 70, "decline_score": 40, "interviewer": interviewer,
                "timezone": "Europe/London", "weekdays": [0, 1, 2, 3, 4], "start_hour": 9, "end_hour": 17,
                "duration_minutes": 45,
                "interviewer_email": f"{interviewer.lower().replace(' ', '.')}@example.com",
                "meeting_link": "https://meet.example.com/harbor-finch"}).raise_for_status()

        def apply(slug: str, name: str, hours_ago: int, resume: str) -> str:
            email = f"{name.lower().replace(' ', '.')}@example.com"
            response = http.post(
                f"/public/default/jobs/{slug}/applications", data={"name": name, "email": email, "consent": "true"},
                files={"resume": (f"{name}.txt", f"{name}\n{email}\n\nExperience\n{resume}".encode())})
            response.raise_for_status()
            while process_one(store):
                pass
            application = response.json()["application_id"]
            shift = timedelta(hours=hours_ago)
            with store._sessions.begin() as session:
                row = session.get(Application, application)
                row.created_at = now - shift
                for event in session.scalars(select(AuditEvent)):
                    if event.details.get("application_id") == application:
                        event.occurred_at -= shift
            return application

        def private_link(application: str, page: str) -> str:
            with store._sessions() as session:
                bodies = [unprotect_payload(body)["body"] for body in session.scalars(
                    select(CandidateCommunication.body_encrypted).where(
                        CandidateCommunication.application_id == application))]
            return next(m.group(1) for body in bodies if (m := re.search(rf"/{page}/default/(\S+)", body)))

        def book(application: str, slot: int) -> None:
            url = f"/public/default/booking/{private_link(application, 'book')}"
            http.post(url, json={"starts_at": http.get(url).json()["slots"][slot]}).raise_for_status()

        def interviewed(application: str, ratings: list[int], notes: str) -> None:
            url = f"/public/default/scorecard/{private_link(application, 'scorecard')}"
            criteria = http.get(url).json()["criteria"]
            http.post(url, json={"ratings": {name: ratings[i % len(ratings)] for i, name in enumerate(criteria)},
                                 "notes": notes, "recommendation": "yes"}).raise_for_status()
            with store._sessions.begin() as session:
                row = session.scalar(select(Interview).where(Interview.application_id == application))
                row.starts_at, row.ends_at = now - timedelta(hours=5), now - timedelta(hours=4, minutes=15)

        backend, backend_slug = job("Backend Engineer", "Engineering", "London", BACKEND)
        analyst, analyst_slug = job("Data Analyst", "Insights", "Remote, UK", ANALYST)
        job("Mobile Developer", "Engineering", "Lisbon", MOBILE, publish=False)
        autopilot(backend, "Grace Holloway", True)
        autopilot(analyst, "Marcus Bell", True)
        applications = {}
        for slug, people in ((backend_slug, BACKEND_APPLICANTS), (analyst_slug, ANALYST_APPLICANTS)):
            for name, hours_ago, resume in sorted(people, key=lambda person: -person[1]):
                applications[name] = apply(slug, name, hours_ago, resume)
        for name, slot in (("Kofi Mensah", 2), ("Priya Raman", 5), ("Amara Nwosu", 3)):
            book(applications[name], slot)
        interviewed(applications["Priya Raman"], [5, 4, 5, 4],
                    "Explained how they split a booking service without downtime, and why. Honest about what they would do "
                    "differently. Less hands-on with AWS networking than the resume suggests.")
        for card in http.get("/pipeline").json()["cards"]:
            person = next(name for name, item in applications.items() if item == card["application_id"])
            print(f"{person:16} {card['role']:17} {str(card['score']):>4}  {card['stage']:10} {card['outcome']}")
        print(f"\nTry applying yourself: /careers/default/{backend_slug}")
    store.engine.dispose()


if __name__ == "__main__":
    main()
