import json
from types import SimpleNamespace as NS

from recruitrag.agent import RecruiterAgent
from recruitrag.embeddings import OpenAIEmbedder
from recruitrag.llm import LLM


def test_offline_questions(result, candidate_for):
    ag = RecruiterAgent(result)
    aisha = candidate_for(result, "aisha_rahman")
    zainab = candidate_for(result, "zainab_ali")
    mariam = candidate_for(result, "mariam_khan")
    assert ag.ask("top 2").startswith(f"1. {aisha}")
    assert f"Higher score: {aisha}" in ag.ask(f"compare {aisha} and {zainab}")
    assert ag.ask("who has langgraph") == f"Mention of langgraph: {aisha}"
    assert "[Name]" in ag.ask(f"draft email to {mariam}")
    assert "Try:" in ag.ask("blah")


def test_tools_return_no_pii(result, candidate_for):
    ag = RecruiterAgent(result)
    blob = json.dumps([ag.get_candidate(candidate_for(result, "aisha_rahman")), ag.search_evidence("python"), ag.list_candidates()])
    assert "@example.com" not in blob and "+92" not in blob and "Aisha Rahman" not in blob


def test_unknown_candidate_and_bad_args(result):
    ag = RecruiterAgent(result)
    assert "error" in ag.get_candidate("nobody")
    assert "error" in ag.call_tool("get_candidate", "{not json")
    assert "error" in ag.call_tool("nope", {})
    assert "error" in ag.call_tool("get_candidate", {"wrong": 1})


class FakeChat:
    """Scripted OpenAI client: first asks for a tool, then answers using its result."""

    def __init__(self, candidate_id="candidate_test"):
        self.calls = []
        self.candidate_id = candidate_id
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        if not any(m["role"] == "tool" for m in kw["messages"]):
            call = NS(id="c1", function=NS(name="get_candidate", arguments=json.dumps({"candidate_id": self.candidate_id})))
            msg = NS(content=None, tool_calls=[call])
        else:
            tool = next(m for m in kw["messages"] if m["role"] == "tool")
            msg = NS(content=f"Tool said tier={json.loads(tool['content'])['tier']}", tool_calls=None)
        return NS(choices=[NS(message=msg)])


def test_llm_tool_calling_loop(result, candidate_for):
    fake_candidate = candidate_for(result, "aisha_rahman")
    fake = FakeChat(candidate_id=fake_candidate)
    ag = RecruiterAgent(result, llm=LLM(client=fake, model="test"))
    assert ag.ask("How good is Aisha?") == "Tool said tier=Strong"
    assert len(fake.calls) == 2 and "tools" in fake.calls[0]
    roles = [m["role"] for m in ag.history]
    assert roles == ["system", "user", "assistant", "tool", "assistant"]


def test_step_limit(result):
    class Loop(FakeChat):
        def _create(self, **kw):
            call = NS(id="c", function=NS(name="list_candidates", arguments="{}"))
            return NS(choices=[NS(message=NS(content=None, tool_calls=[call]))])

    ag = RecruiterAgent(result, llm=LLM(client=Loop(), model="t"), max_steps=3)
    assert "step limit" in ag.ask("loop forever")


def test_openai_embedder_batches_and_normalises():
    class Emb:
        def __init__(self):
            self.embeddings = NS(create=self.create)
            self.n = 0

        def create(self, model, input):
            self.n += 1
            return NS(data=[NS(embedding=[3.0, 4.0]) for _ in input])

    c = Emb()
    out = OpenAIEmbedder(client=c).encode(["a"] * 100)
    assert c.n == 2 and out.shape == (100, 2)
    assert abs(float((out[0] ** 2).sum()) - 1.0) < 1e-6
