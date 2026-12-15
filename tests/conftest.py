from pathlib import Path

import pytest

from recruitrag.parsing import load_folder
from recruitrag.pipeline import screen

DATA = Path(__file__).parent.parent / "data"


@pytest.fixture(scope="session")
def jd_text() -> str:
    return (DATA / "job_description.txt").read_text(encoding="utf-8")


@pytest.fixture(scope="session")
def resumes() -> dict[str, str]:
    return load_folder(DATA / "resumes")


@pytest.fixture(scope="session")
def result(jd_text, resumes):
    return screen(jd_text, resumes, backend="tfidf")


@pytest.fixture
def candidate_for():
    def resolve(result, source_id):
        return next(
            candidate_id
            for candidate_id, candidate in result.candidates.items()
            if candidate_id == source_id or candidate.contact.get("source_file") == source_id
        )

    return resolve
