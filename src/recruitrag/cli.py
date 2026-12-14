"""Command line interface: ``recruitrag screen`` and ``recruitrag chat``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .agent import RecruiterAgent
from .llm import get_llm
from .parsing import load_folder, read_file
from .pipeline import screen
from .report import to_csv, to_html, to_json, to_markdown


def _run(args: argparse.Namespace):
    jd = read_file(args.jd)
    resumes = load_folder(args.resumes)
    if not resumes:
        sys.exit(f"No resumes (.pdf/.docx/.txt/.md) found in {args.resumes}")
    llm = None if args.offline else get_llm()
    backend = "tfidf" if args.offline else args.backend
    return screen(jd, resumes, backend=backend, llm=llm, blind=not args.no_blind), llm


def cmd_screen(args: argparse.Namespace) -> None:
    result, _ = _run(args)
    print(to_markdown(result, top=args.top))
    if args.out:
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        to_csv(result, out / "ranking.csv", include_contact=args.contact)
        to_json(result, out / "report.json")
        to_html(result, out / "report.html")
        (out / "report.md").write_text(to_markdown(result), encoding="utf-8")
        print(f"\nSaved ranking.csv, report.json, report.html, report.md to {out}/")


def cmd_chat(args: argparse.Namespace) -> None:
    result, llm = _run(args)
    agent = RecruiterAgent(result, llm=llm)
    mode = "LLM tool-calling" if llm else "offline"
    print(f"Screened {len(result.scores)} candidates for '{result.job_title}' ({mode} mode). Type 'quit' to exit.")
    while True:
        try:
            q = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in {"quit", "exit", "q"}:
            break
        if q:
            print(agent.ask(q))


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="recruitrag", description="Explainable, privacy-aware resume screening.")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn, help_ in (("screen", cmd_screen, "rank resumes against a job description"), ("chat", cmd_chat, "ask the recruiter agent questions")):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--jd", required=True, help="job description file")
        sp.add_argument("--resumes", required=True, help="folder of resumes (.pdf .docx .txt .md)")
        sp.add_argument("--backend", choices=["auto", "tfidf", "openai"], default="auto")
        sp.add_argument("--offline", action="store_true", help="never call an API (TF-IDF + rule-based agent)")
        sp.add_argument("--no-blind", action="store_true", help="disable PII redaction before scoring")
        if name == "screen":
            sp.add_argument("--top", type=int, default=None, help="only print the top N")
            sp.add_argument("--out", help="folder for ranking.csv, report.json, report.html, report.md")
            sp.add_argument("--contact", action="store_true", help="include email/phone in ranking.csv")
        sp.set_defaults(func=fn)
    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
