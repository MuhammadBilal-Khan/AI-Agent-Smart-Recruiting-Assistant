"""RecruitRAG: explainable, privacy-aware resume screening with RAG and an agent."""

from .pipeline import screen, ScreeningResult
from .models import Candidate, Requirement, CandidateScore

__all__ = ["screen", "ScreeningResult", "Candidate", "Requirement", "CandidateScore"]
__version__ = "0.1.0"
