"""Nothing of an application reaches a model without the rules on models being read.

This test walks the source. Everything that can give content to a model, or to a service that reads
it, is one of the calls below; each must stand in a function listed here with what reads the rules
for it. A new call fails until somebody says how the rules reach it.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "evokai"

CHECKED = "calls ContentRules.check first"
RAW: dict[str, dict[str, str]] = {
    # The language models: only ``ContentRules.model`` may take one from the catalogue.
    "catalog.get": {
        "api/redteam_routes.py:get_run": "the attacks' catalogue, not the models'",
        "llm/content_rules.py:ContentRules.model": "the wrapper itself",
        "gateway/service.py:GatewayService.ask": "a gateway's supervisor: _supervised_by first",
        "costs/service.py:CostService.efforts_of": "asked for its efforts, never sent anything",
        "knowledge/service.py:KnowledgeService.process": "an embedding model: _may_embed first",
        "knowledge/service.py:KnowledgeService.search": CHECKED,
        "memory/service.py:MemoryService._embed": CHECKED,
        "quality/questions.py:Questions._embed": CHECKED,
    },
    "infer_model": {"llm/catalog.py:ModelCatalog.get": "builds the catalogue's"},
    "from_environment": {
        "llm/catalog.py:ModelCatalog.get": "builds the catalogue's",
        "llm/catalog.py:ModelCatalog._azure_responses": "builds the catalogue's",
    },
    "build_from_endpoint": {
        "llm/catalog.py:ModelCatalog.get": "builds the catalogue's",
        "llm/catalog.py:ModelCatalog._azure_responses": "builds the catalogue's",
    },
    "embed": {
        "knowledge/service.py:KnowledgeService.process": "_may_embed first",
        "knowledge/service.py:KnowledgeService.search": CHECKED,
        "memory/service.py:MemoryService._embed": CHECKED,
        "quality/questions.py:Questions._embed": CHECKED,
        "knowledge/embeddings.py:BedrockEmbedder.embed": "the embedder itself",
        "knowledge/embeddings.py:OpenAIEmbedder.embed": "the embedder itself",
    },
    "rerank": {"knowledge/service.py:KnowledgeService._rerank": CHECKED},
    "reader.read": {"knowledge/service.py:KnowledgeService._extract": CHECKED},
    "classify": {
        "compliance/packs.py:ai_act": "a function on the inventory, not a classifier",
        "compliance/service.py:take_snapshot": "a function on the inventory, not a classifier",
        "guard/engine.py:TurnGuard._add_classifier": "Guard.may_read first",
        "guard/engine.py:TurnGuard._moderate": "Guard.may_read first",
    },
    "make_stt": {
        "api/speech_routes.py:transcribe": CHECKED,
        "api/speech_routes.py:_stream": CHECKED,
        "audio/voice/pipeline.py:VoiceServer._run": "_may_hear first",
    },
    "make_tts": {
        "api/speech_routes.py:speech.stream": "speech checks before it answers",
        "audio/voice/pipeline.py:VoiceServer._run": "each sentence, in the agent's processor",
    },
    "TTSSpeakFrame": {
        "audio/voice/agent.py:EvokaiAgentProcessor._deliver": "_may_say first",
        "audio/voice/oneshot.py:synthesize": "one text, of speech_routes.speech",
    },
}
"""The calls that lead to a model, where they may stand, and what reads the rules there."""

READS = {
    "check", "_may_embed", "_may_hear", "_may_say", "may_read", "_supervised_by",
}  # fmt: skip
"""What reads the rules, inside a function of ``RAW``."""
NO_READ = {
    "the wrapper itself", "the embedder itself", "builds the catalogue's",
    "asked for its efforts, never sent anything", "the attacks' catalogue, not the models'",
    "a function on the inventory, not a classifier",
}  # fmt: skip
ELSEWHERE = {
    "api/speech_routes.py:speech.stream",
    "audio/voice/oneshot.py:synthesize",
}

ASKED = {"model_request", "model_request_stream", "model_request_sync"}
"""pydantic-ai's direct calls: their model must come from ``models.model`` in the same function."""
CLIENTS = (
    "openai", "anthropic", "mistralai", "google.genai", "cohere", "groq", "elevenlabs",
    "litellm",
)  # fmt: skip
"""Providers' own libraries: only the catalogue builds clients with them."""
MAY_BUILD = {"llm/catalog.py", "knowledge/embeddings.py", "audio/voice/providers.py"}
ADDRESSES = (
    "/chat/completions", "/v1/messages", "/responses", "/embeddings", "/moderations", "/rerank",
    ":generateContent", "bedrock-runtime",
)  # fmt: skip
"""The ends of a model's address: who writes one calls a model without a library."""
MAY_CALL = {
    "guard/classifiers/bedrock.py", "guard/classifiers/http.py", "knowledge/rerank.py",
    "knowledge/embeddings.py",
    "api/openai_routes.py",  # a route of Evokai's own, which runs a turn
    "api/gateway_routes.py", "gateway/service.py", "gateway/targets.py",  # the gateway's rules
    "desktop/judge.py",  # a person's computer: the supervisor of its own tools
    "desktop/tools.py", "desktop/more_tools.py",  # where a person's tool sends by itself
    "desktop/check.py", "gateway/rehearsal.py",  # invented data to a provider made of code
}  # fmt: skip


def _called(call: ast.Call) -> set[str]:
    """The names a call can be known by: ``get``, ``catalog.get``."""
    f = call.func
    if isinstance(f, ast.Name):
        return {f.id}
    if not isinstance(f, ast.Attribute):
        return set()
    owner = f.value
    last = owner.attr if isinstance(owner, ast.Attribute) else getattr(owner, "id", "")
    return {f.attr, f"{last}.{f.attr}"}


class _Walker(ast.NodeVisitor):
    def __init__(self, rel: str) -> None:
        self.rel = rel
        self.scope: list[str] = []
        self.calls: dict[str, set[str]] = defaultdict(set)
        """Every function, with the calls in it (and in the functions inside it)."""
        self.imports: list[str] = []
        self.addresses: set[str] = set()

    def _scoped(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = _scoped

    def visit_Call(self, node: ast.Call) -> None:
        self.calls[f"{self.rel}:{'.'.join(self.scope) or '<module>'}"] |= _called(node)
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        said = node.value if isinstance(node.value, str) else ""
        self.addresses |= {x for x in ADDRESSES if said.endswith(x)}

    def visit_Import(self, node: ast.Import) -> None:
        self.imports += [a.name for a in node.names]

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.imports += [f"{node.module}.{a.name}" for a in node.names if not node.level]


def _walk(source: str, rel: str) -> _Walker:
    walker = _Walker(rel)
    walker.visit(ast.parse(source))
    return walker


def problems(walker: _Walker) -> list[str]:
    out = []
    for where, calls in walker.calls.items():
        for name, allowed in RAW.items():
            if name in calls and where not in allowed:
                out.append(f"{where} calls {name}: nothing reads the rules on models there")
        if calls & ASKED and "models.model" not in calls:
            if where != "gateway/supervisor.py:asked":
                out.append(f"{where} asks a model that does not come from models.model")
    if walker.rel not in MAY_CALL and not walker.rel.startswith("gateway/proxy/"):
        out += [f"{walker.rel} writes the address of a model: {x}" for x in walker.addresses]
    if walker.rel not in MAY_BUILD:
        out += [
            f"{walker.rel} imports {x}: only the catalogue builds clients"
            for x in walker.imports
            if any(x == c or x.startswith(f"{c}.") for c in CLIENTS)
        ]
    return out


def _source() -> list[_Walker]:
    files = sorted(SRC.rglob("*.py"))
    return [_walk(p.read_text(encoding="utf-8"), p.relative_to(SRC).as_posix()) for p in files]


def test_every_call_that_reaches_a_model_reads_the_rules() -> None:
    walkers = _source()
    assert [x for w in walkers for x in problems(w)] == []
    calls = {where: names for w in walkers for where, names in w.calls.items()}
    for name, places in RAW.items():
        for where, how in places.items():
            assert name in calls.get(where, set()), f"{where} no longer calls {name}: take it out"
            if how not in NO_READ and where not in ELSEWHERE:
                assert calls[where] & READS, f"{where} says «{how}», and does not"
    assert "models.check" in calls["api/speech_routes.py:speech"]


def test_the_walk_sees_a_new_way_around() -> None:
    for source in (
        "async def f(svc):\n    await model_request(svc.catalog.get('x:y'), [])\n",
        "def f(self):\n    return self.catalog.get(self.name)\n",
        "async def f(kb):\n    await kb.embedder.embed(['x'], 'query')\n",
        "async def f(guard):\n    await guard.clf.classify('x')\n",
        "def f():\n    return make_tts('elevenlabs')\n",
        "from openai import AsyncOpenAI\n",
        "import anthropic\n",
        "async def f(http, base):\n    await http.post(f'{base}/chat/completions', json={})\n",
        "def f(boto):\n    return boto.client('bedrock-runtime')\n",
    ):
        assert problems(_walk(source, "new/module.py")), source
    fine = "async def f(svc, app):\n    await model_request(svc.models.model(app, 'x:y'), [])\n"
    assert problems(_walk(fine, "new/module.py")) == []
