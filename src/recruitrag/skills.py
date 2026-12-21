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

_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_RANGE = re.compile(
    rf"(?:(?:{_MONTHS})[a-z]*\.?\s+)?((?:19|20)\d{{2}})\s*(?:-|–|—|to)\s*"
    rf"(?:(?:(?:{_MONTHS})[a-z]*\.?\s+)?((?:19|20)\d{{2}})|(present|current|now|ongoing))",
    re.I,
)
_STATED = re.compile(r"(\d{1,2})\+?\s*(?:years|yrs)", re.I)


def estimate_years(text: str, today: date | None = None) -> float:
    """Years of experience from date ranges (merged, so overlaps are not double counted).

    Falls back to an explicit "N years" statement if no ranges are found.
    Education date ranges are excluded when the line mentions a degree.
    """
    today = today or date.today()
    spans: list[tuple[float, float]] = []
    for line in text.splitlines():
        if re.search(r"\b(b\.?s|b\.?sc|m\.?s|m\.?sc|bachelor|master|ph\.?d|degree|university|college)\b", line, re.I):
            continue
        for m in _RANGE.finditer(line):
            start = float(m.group(1))
            end = float(today.year + 0.5) if m.group(3) else float(m.group(2))
            if end >= start and end - start <= 40:
                spans.append((start, max(end, start + 0.5)))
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
