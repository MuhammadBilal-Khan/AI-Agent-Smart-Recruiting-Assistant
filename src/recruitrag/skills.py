"""A compact skills taxonomy with aliases, and extraction by whole-word match."""

from __future__ import annotations

import re
from datetime import date

from .resume_text import DASH, DATE, DATE_RANGE, ROLE, SINCE, parse_date

# canonical name -> aliases (case-insensitive, matched on word boundaries)
TAXONOMY: dict[str, list[str]] = {
    # languages
    "python": ["python", "python3"],
    "java": ["java"],
    "javascript": ["javascript", "js", "node.js", "nodejs"],
    "typescript": ["typescript", "ts"],
    "c++": ["c++"],
    "c#": ["c#"],
    "sql": ["sql", "postgresql", "postgres", "mysql", "sqlite"],
    "go": ["golang"],
    "rust": ["rust"],
    # ml / data
    "machine learning": ["machine learning", "ml"],
    "deep learning": ["deep learning"],
    "nlp": ["nlp", "natural language processing"],
    "computer vision": ["computer vision", "opencv", "image processing"],
    "scikit-learn": ["scikit-learn", "sklearn", "scikit learn"],
    "tensorflow": ["tensorflow", "keras"],
    "pytorch": ["pytorch", "torch"],
    "pandas": ["pandas"],
    "numpy": ["numpy"],
    "data analysis": ["data analysis", "data analytics", "eda"],
    "statistics": ["statistics", "statistical analysis"],
    "feature engineering": ["feature engineering"],
    "model evaluation": ["model evaluation", "cross-validation", "f1 score"],
    # llm / agents
    "llm": ["llm", "llms", "large language model", "large language models"],
    "rag": ["rag", "retrieval-augmented generation", "retrieval augmented generation"],
    "ai agents": ["ai agent", "ai agents", "agents", "agentic", "agent workflows", "multi-agent"],
    "prompt engineering": ["prompt engineering", "prompt design"],
    "tool calling": ["tool calling", "function calling", "tool use"],
    "openai api": ["openai", "openai api", "gpt-4", "gpt-4o", "chatgpt api"],
    "claude": ["claude", "anthropic"],
    "langchain": ["langchain"],
    "langgraph": ["langgraph"],
    "llamaindex": ["llamaindex", "llama-index", "llama index"],
    "embeddings": ["embeddings", "embedding", "sentence-transformers", "sentence transformers"],
    "vector database": ["vector database", "vector db", "faiss", "chroma", "chromadb", "pinecone", "qdrant", "weaviate", "pgvector"],
    "hugging face": ["hugging face", "huggingface", "transformers"],
    "fine-tuning": ["fine-tuning", "fine tuning", "finetuning", "lora"],
    # backend / infra
    "rest api": ["rest api", "rest apis", "restful"],
    "fastapi": ["fastapi"],
    "flask": ["flask"],
    "django": ["django"],
    "docker": ["docker", "containers"],
    "kubernetes": ["kubernetes", "k8s"],
    "aws": ["aws", "amazon web services", "ec2", "s3", "lambda"],
    "gcp": ["gcp", "google cloud"],
    "azure": ["azure"],
    "git": ["git", "github", "gitlab"],
    "ci/cd": ["ci/cd", "github actions", "jenkins", "continuous integration"],
    "linux": ["linux", "bash"],
    "mongodb": ["mongodb", "mongo"],
    "redis": ["redis"],
    # frontend
    "react": ["react", "react.js", "reactjs"],
    "html/css": ["html", "css"],
    # practices
    "testing": ["pytest", "unit testing", "unit tests", "test-driven", "tdd"],
    "agile": ["agile", "scrum"],
    "data structures": ["data structures", "algorithms", "dsa"],
    "mlops": ["mlops", "mlflow", "model deployment"],
}

_PATTERNS: dict[str, re.Pattern[str]] = {}
for _canon, _aliases in TAXONOMY.items():
    _alt = "|".join(re.escape(a) for a in sorted(set(_aliases + [_canon]), key=len, reverse=True))
    _PATTERNS[_canon] = re.compile(rf"(?<![A-Za-z0-9+#])(?:{_alt})(?![A-Za-z0-9+#])", re.I)


# Using the specific tool is evidence of the broader skill.
IMPLIES: dict[str, list[str]] = {
    "openai api": ["llm"],
    "claude": ["llm"],
    "langchain": ["llm"],
    "langgraph": ["llm", "ai agents"],
    "llamaindex": ["llm", "rag"],
    "fastapi": ["rest api", "python"],
    "flask": ["rest api", "python"],
    "django": ["python"],
    "pytorch": ["deep learning", "machine learning"],
    "tensorflow": ["deep learning", "machine learning"],
    "scikit-learn": ["machine learning"],
    "deep learning": ["machine learning"],
    "pandas": ["python", "data analysis"],
    "numpy": ["python"],
}


def extract_mentions(text: str) -> list[str]:
    """Skills named literally in text, without the implied ones."""
    return [canon for canon, pat in _PATTERNS.items() if pat.search(text)]


def remove_skills(text: str) -> str:
    for pattern in _PATTERNS.values():
        text = pattern.sub("", text)
    return text


def indexed_skill_mentions(text: str) -> list[str]:
    """Canonical names appearing literally in text, for phrase lookup."""
    folded = text.casefold()
    return [name for name in TAXONOMY if name.casefold() in folded]


def extract_skills(text: str) -> list[str]:
    """Canonical skills mentioned in text (plus obvious implications), in taxonomy order."""
    found = {canon for canon, pat in _PATTERNS.items() if pat.search(text)}
    for skill in list(found):
        found.update(IMPLIES.get(skill, []))
    return [canon for canon in TAXONOMY if canon in found]


# ---- years of experience -------------------------------------------------

_STATED = re.compile(r"(\d{1,2})\+?\s*(?:years|yrs)", re.I)
_DEGREE = re.compile(
    r"\b(?:b\.?sc?|m\.?sc?|b\.?a|m\.?a|b\.?tech|m\.?tech|b\.?eng|m\.?eng|mba|bachelor(?:'?s)?|master(?:'?s)?|ph\.?\s?d|"
    r"diploma|degree|university|college)\b", re.I
)
_EDUCATION_HEADING = re.compile(
    r"^\W*(?:education(?:al)?(?:\s*(?:and|&|/)\s*\w+|\s+(?:background|history|qualifications?|details))?|"
    r"academics?(?:\s+(?:background|history|qualifications?|details|record))?|(?:\w+\s+)?qualifications?)\W*$", re.I
)
_OTHER_HEADING = re.compile(
    r"^\W*(?:(?:[\w/&]+\s+){0,3}(?:experience|employment|internships?|projects?|skills|certifications?|summary|"
    r"awards|volunteering|publications)(?:\s+(?:history|record|summary|highlights|details))?|"
    r"(?:work|career|job|professional)\s+(?:history|background|record)|work|career|profile|history|positions?(?:\s+held)?)\W*$",
    re.I,
)
_SPLIT_RANGE = re.compile(rf"({DATE}[^\S\n]*{DASH})[^\S\n]*\n\s*(?={DATE}|present|current|now)", re.I)


def _is_education(lines: list[str], position: int) -> bool:
    """Whether the dates on this line belong to a degree rather than a job."""
    line = lines[position]
    if ROLE.search(line):
        return False
    if _DEGREE.search(line):
        return True
    # The degree is often on one of the two lines above its dates, or just below.
    for previous in reversed(lines[max(0, position - 2):position]):
        if ROLE.search(previous) or DATE_RANGE.search(previous) or _OTHER_HEADING.match(previous):
            return False
        if _DEGREE.search(previous):
            return True
    if DATE_RANGE.sub("", line).strip(" ()|,") or position + 1 == len(lines):
        return False
    following = lines[position + 1]
    return bool(_DEGREE.search(following)) and not (ROLE.search(following) or DATE_RANGE.search(following))


def estimate_years(text: str, today: date | None = None) -> float:
    """Years of experience from date ranges (merged, so overlaps are not double counted).

    Months are used when given. Without any range, falls back to "since 2020" or
    an explicit "N years" statement. Education is excluded, and dates in the
    future are not credited. 0 means that no dated experience was found.
    """
    today = today or date.today()
    now = today.year + today.month / 12
    spans: list[tuple[float, float]] = []
    in_education = False
    lines = [line for line in _SPLIT_RANGE.sub(r"\1 ", text).splitlines() if line.strip()]
    for position, line in enumerate(lines):
        if _EDUCATION_HEADING.match(line):
            in_education = True
            continue
        if _OTHER_HEADING.match(line):
            in_education = False
        matches = list(DATE_RANGE.finditer(line))
        if not matches or (in_education and not ROLE.search(line)) or _is_education(lines, position):
            continue
        for m in matches:
            start_year, start_month = parse_date(m.group("start"))
            start = start_year + ((start_month - 1) / 12 if start_month else 0.0)
            end_month = None
            if m.group("present"):
                end = now
            elif m.group("short_end"):
                end = float(start_year // 100 * 100 + int(m.group("short_end")))
            else:
                end_year, end_month = parse_date(m.group("end"))
                end = end_year + (end_month / 12 if end_month else 0.0)
            if start > now or end < start or end - start > 40:
                continue
            if not (start_month and (end_month or m.group("present"))):
                end = max(end, start + 0.5)  # "2022 - 2022" still shows some experience
            spans.append((start, min(end, now)))
    if spans:
        spans.sort()
        merged = [list(spans[0])]
        for s, e in spans[1:]:
            if s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        return round(sum(e - s for s, e in merged), 1)
    stated = [float(x) for x in _STATED.findall(text)]
    for m in SINCE.finditer(text):
        year, month = parse_date(m.group("start"))
        stated.append(round(max(0.0, now - year - ((month - 1) / 12 if month else 0.0)), 1))
    return max(stated, default=0.0)
