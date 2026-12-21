"""Trusted, operator-only tenant provisioning commands."""

from __future__ import annotations

import argparse
import uuid

from .storage import store_from_environment


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="recruitrag-admin", description="Provision tenant access for RecruitRAG.")
    commands = parser.add_subparsers(dest="command", required=True)

    tenant = commands.add_parser("tenant-create", help="create a tenant")
    tenant.add_argument("--slug", required=True)
    tenant.add_argument("--name", required=True)

    member = commands.add_parser("membership-grant", help="grant a verified identity a tenant role")
    member.add_argument("--tenant-id", required=True)
    member.add_argument("--issuer", required=True, help="exact OIDC issuer URL")
    member.add_argument("--subject", required=True, help="exact OIDC subject claim")
    member.add_argument("--email")
    member.add_argument("--role", required=True, choices=["admin", "recruiter", "hiring_manager", "interviewer", "viewer"])

    args = parser.parse_args(argv)
    store = store_from_environment("PROVISIONING_DATABASE_URL")
    if args.command == "tenant-create":
        tenant_id = str(uuid.uuid4())
        store.create_tenant(tenant_id, args.slug, args.name)
        print(tenant_id)
        return
    store.grant_membership(
        issuer=args.issuer,
        subject=args.subject,
        email=args.email,
        tenant_id=args.tenant_id,
        role=args.role,
    )
    print(f"Granted {args.role} membership for {args.subject} in tenant {args.tenant_id}.")


if __name__ == "__main__":
    main()
