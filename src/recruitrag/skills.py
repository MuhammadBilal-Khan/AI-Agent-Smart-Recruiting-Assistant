"""A compact skills taxonomy with aliases, and extraction by whole-word match."""

from __future__ import annotations

import re
from datetime import date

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

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = rf"(?:(?P<{{0}}_name>{'|'.join(_MONTHS)})[a-z]*\.?,?\s+|(?P<{{0}}_num>0?[1-9]|1[0-2])[/.])?"
_RANGE = re.compile(
    rf"(?<![\w/]){_MONTH.format('start')}(?P<start>(?:19|20)\d{{2}})\s*(?:-|\u2013|\u2014|to|until)\s*"
    rf"(?:{_MONTH.format('end')}(?P<end>(?:19|20)\d{{2}})(?!\d)|(?P<present>present|current|now|ongoing|today))",
    re.I,
)
_STATED = re.compile(r"(\d{1,2})\+?\s*(?:years|yrs)", re.I)
_DEGREE = re.compile(
    r"\b(b\.?s|b\.?sc|m\.?s|m\.?sc|bachelors?|masters?|ph\.?d|diploma|degree|university|college)\b", re.I
)
_EDUCATION_HEADING = re.compile(r"^\W*(?:education|academic|qualifications?)\b[^\d.]{0,40}$", re.I)
_OTHER_HEADING = re.compile(
    r"^\W*(?:(?:work|professional|relevant|employment|career)\s+)?"
    r"(?:experience|history|employment|projects?|skills|certifications?|summary|profile|awards|volunteering)\b[^\d.]{0,20}$",
    re.I,
)


def _month(match: re.Match[str], side: str) -> int | None:
    if name := match.group(f"{side}_name"):
        return _MONTHS.index(name.lower()) + 1
    number = match.group(f"{side}_num")
    return int(number) if number else None


def estimate_years(text: str, today: date | None = None) -> float:
    """Years of experience from date ranges (merged, so overlaps are not double counted).

    Months are used when given. Falls back to an explicit "N years" statement if
    no ranges are found. Ranges under an education heading, or on a line that
    mentions a degree, are excluded, and dates in the future are not credited.
    """
    today = today or date.today()
    now = today.year + today.month / 12
    spans: list[tuple[float, float]] = []
    in_education = False
    for line in text.splitlines():
        if _EDUCATION_HEADING.match(line):
            in_education = True
            continue
        if _OTHER_HEADING.match(line):
            in_education = False
        if in_education or _DEGREE.search(line):
            continue
        for m in _RANGE.finditer(line):
            start_month, end_month = _month(m, "start"), _month(m, "end")
            start = int(m.group("start")) + ((start_month - 1) / 12 if start_month else 0.0)
            end = now if m.group("present") else int(m.group("end")) + (end_month / 12 if end_month else 0.0)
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
    stated = [int(x) for x in _STATED.findall(text)]
    return float(max(stated)) if stated else 0.0
