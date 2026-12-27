"""A stranger signs up and hires someone, through the public HTTPS address only.

    stranger.py hire      sign up, publish a job, receive an applicant, interview, offer, hire
    stranger.py return    after a restore: sign in again and find the same hire
"""

import email
import email.policy
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx

SITE = os.environ["SITE"]
MEMORY = Path("/memory/hire.json")
bundle = Path("/tmp/trust.pem")
bundle.write_text(Path("/certs/ca.pem").read_text() + Path("/caddy/caddy/pki/authorities/local/root.crt").read_text())
OWNER, CANDIDATE, INTERVIEWER = "founder@newcompany.example", "ada@applicant.example", "sam@newcompany.example"
JOB = "Build our booking platform.\n\nRequirements:\n- Python\n- SQL and PostgreSQL\n- Docker\n- 3+ years of experience"
RESUME = f"Ada Example\n{CANDIDATE}\n\nExperience\nBackend Engineer\nStayly, 2018 - Present\nBuilt Python services with SQL, PostgreSQL and Docker"


def browser(address: str = "") -> httpx.Client:
    return httpx.Client(base_url=SITE, verify=str(bundle), timeout=30, headers={"Origin": SITE, "X-Rehearsal-Email": address})


def done(text: str) -> None:
    print(f"PASS  {text}", flush=True)


def wait(find, what: str, seconds: int = 45):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := find():
            return value
        time.sleep(0.5)
    raise SystemExit(f"FAIL  waited {seconds}s for {what}")


def ok(response: httpx.Response):
    if not response.is_success:
        raise SystemExit(f"FAIL  {response.request.method} {response.request.url.path}: {response.status_code} {response.text[:300]}")
    return response.json() if response.content and "json" in response.headers.get("content-type", "") else response


def sign_in(address: str, path: str) -> httpx.Client:
    client = browser(address)
    page = client.get(path, follow_redirects=True)
    assert page.status_code == 200 and str(page.url) == f"{SITE}/", f"sign-in ended at {page.url} ({page.status_code})"
    assert any(cookie.secure for cookie in client.cookies.jar), "the session cookie is not marked secure"
    return client


def mail(to: str, subject: str = "") -> list[dict]:
    listed = httpx.get("http://mail:8025/api/v1/messages?limit=200").json()["messages"]
    return [httpx.get(f"http://mail:8025/api/v1/message/{item['ID']}").json() for item in listed
            if any(address["Address"] == to for address in item["To"]) and subject.lower() in item["Subject"].lower()]


def calendar(message: dict) -> str:
    """The invitation inside a message, as a calendar app would read it."""
    raw = httpx.get(f"http://mail:8025/api/v1/message/{message['ID']}/raw").content
    parts = email.message_from_bytes(raw, policy=email.policy.default).walk()
    return next((part.get_content() for part in parts if part.get_content_type() == "text/calendar"), "")


def link(to: str, page: str) -> str:
    def find():
        return next((m.group(1) for item in mail(to) if (m := re.search(rf"{re.escape(SITE)}/{page}/(\S+)", item["Text"]))), None)

    return wait(find, f"the {page} link in {to}'s inbox")


def hire() -> None:
    visitor = browser()
    assert visitor.get("/").status_code == 200
    assert httpx.get(SITE.replace("https", "http") + "/", follow_redirects=False).status_code == 308
    done("The site opens over HTTPS, and plain HTTP is redirected")

    unverified = sign_in("unverified@elsewhere.example", "/signup")
    assert unverified.post("/api/recruiting/organizations", json={"slug": "nope", "display_name": "Nope"}).status_code == 403
    done("Someone with an unverified email cannot create a company")

    owner = sign_in(OWNER, "/signup")
    assert ok(owner.get("/api/workspace/organization"))["organizations"] == []
    company = ok(owner.post("/api/recruiting/organizations", json={"slug": "new-company", "display_name": "New Company"}))
    tenant = company["tenant_id"]
    ok(owner.post("/api/workspace/organization", json={"tenant_id": tenant}))
    done("A stranger signs up and creates a company")

    def api(method: str, path: str, body=None):
        return ok(owner.request(method, f"/api/recruiting{path}", json=body))

    job = api("POST", "/requisitions", {"title": "Backend Engineer", "description": JOB, "department": None, "location": "Remote"})
    job_id = job["requisition_id"]
    api("POST", f"/requisitions/{job_id}/submit", {})
    approval = next(a for a in api("GET", f"/requisitions/{job_id}/approvals") if a["status"] == "pending")
    api("POST", f"/requisitions/{job_id}/approvals/{approval['approval_id']}/decision", {"decision": "approved", "reason": None})
    slug = api("POST", f"/requisitions/{job_id}/publish", {})["public_slug"]
    api("PUT", f"/requisitions/{job_id}/autopilot", {
        "enabled": True, "advance_score": 60, "decline_score": 30, "interviewer": "Sam Lee", "interviewer_email": INTERVIEWER,
        "meeting_link": "https://meet.example.com/new", "timezone": "Europe/London", "weekdays": [0, 1, 2, 3, 4],
        "start_hour": 9, "end_hour": 17, "duration_minutes": 45})
    done("They publish a job and turn autopilot on")

    assert "Backend Engineer" in visitor.get(f"/careers/{tenant}/{slug}").text
    apply = f"/api/careers/{tenant}/jobs/{slug}/applications"
    form = {"name": "Ada Example", "email": CANDIDATE, "consent": "true"}
    files = {"resume": ("ada.txt", RESUME.encode())}
    assert visitor.post(apply, data=form, files=files, headers={"Origin": "https://evil.example"}).status_code == 403
    ok(visitor.post(apply, data=form, files=files))
    booking = link(CANDIDATE, "book")
    card = api("GET", "/pipeline")["cards"][0]
    done(f"A candidate applies, is scored {card['score']}, and gets an invitation by email")

    path = f"/api/careers/{booking.split('/')[0]}/booking/{booking.split('/')[1]}"
    ok(visitor.post(path, json={"starts_at": ok(visitor.get(path))["slots"][0]}))
    invites = wait(lambda: [m for m in mail(INTERVIEWER) if "METHOD:REQUEST" in calendar(m)], "the interviewer's calendar invitation")
    done(f"The candidate books a time, and the interviewer gets “{invites[0]['Subject']}”")

    card_token = link(INTERVIEWER, "scorecard").split("/")[1]
    path = f"/api/careers/{tenant}/scorecard/{card_token}"
    criteria = ok(visitor.get(path))["criteria"]
    ok(visitor.post(path, json={"ratings": {name: 5 for name in criteria}, "notes": "Clear and practical.", "recommendation": "yes"}))
    done("The interviewer fills in the scorecard without an account")

    application = card["application_id"]
    api("POST", f"/applications/{application}/offer", {"terms": "Backend Engineer, starting 1 March, 60,000 a year."})
    path = f"/api/careers/{tenant}/offer/{link(CANDIDATE, 'offer').split('/')[1]}"
    assert "60,000" in ok(visitor.get(path))["terms"]
    ok(visitor.post(path, json={"accept": True}))
    hired = next(c for c in api("GET", "/pipeline")["cards"] if c["application_id"] == application)
    assert hired["status"] == "hired", hired
    done("The offer is accepted online, and the candidate is hired")

    rival = sign_in("rival@competitor.example", "/signup")
    ok(rival.post("/api/recruiting/organizations", json={"slug": "rival", "display_name": "Rival"}))
    assert rival.post("/api/workspace/organization", json={"tenant_id": tenant}).status_code == 403
    rival.cookies.set("recruitrag_tenant", tenant, domain=SITE.split("//")[1])
    stolen = rival.get("/api/recruiting/pipeline")
    assert stolen.status_code == 403, stolen.text
    done("Another company cannot open this one, even with a forged cookie")

    assert visitor.get("/api/recruiting/pipeline").status_code == 401
    assert visitor.post("/billing/stripe/webhook", content=b"{}").status_code in {400, 503}
    assert "swagger" not in visitor.get("/docs").text.lower()
    try:
        assert visitor.post(apply, content=b"x" * (61 << 20)).status_code in {413, 502}
    except httpx.HTTPError:
        pass  # the proxy hung up on the oversized upload, which is a refusal too
    headers = visitor.get("/").headers
    assert headers["x-frame-options"] == "DENY" and "max-age" in headers["strict-transport-security"] and "server" not in headers
    done("Signed-out visitors, oversized uploads, and framing are refused")

    status = wait(lambda: (r := visitor.get("/status")).status_code == 200 and r.json(), "a healthy status")
    assert status == {"status": "ok", "problems": []}
    done("The public status page reports that everything works, including the first backup")
    MEMORY.write_text(json.dumps({"tenant": tenant, "application": application, "label": hired["label"]}))


def alert() -> None:
    wait(lambda: any("gave up" in text for text in httpx.get("https://signin.internal/alerts", verify=str(bundle)).json()),
         "the failed-job alert")
    done("A job that keeps failing alerts the operator")


def come_back() -> None:
    known = json.loads(MEMORY.read_text())
    owner = sign_in(OWNER, "/login")
    ok(owner.post("/api/workspace/organization", json={"tenant_id": known["tenant"]}))
    card = next(c for c in ok(owner.get("/api/recruiting/pipeline"))["cards"] if c["application_id"] == known["application"])
    assert card["status"] == "hired" and card["label"] == known["label"], card
    messages = ok(owner.get(f"/api/recruiting/applications/{known['application']}/communications"))
    assert any("Backend Engineer" in json.dumps(message) for message in messages)
    done(f"After the restore, the owner signs in and finds {card['label']} hired, with readable messages")
    ok(owner.post("/api/recruiting/requisitions", json={"title": "Designer", "description": JOB, "department": None, "location": None}))
    done("They can add new work, so the restored permissions are complete")


{"hire": hire, "alert": alert, "return": come_back}[sys.argv[1]]()
