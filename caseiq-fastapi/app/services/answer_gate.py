"""The answer/refuse decision for questions and complaints, in one place, with
the value behind every signal kept alongside it, so a refusal can say what
caused it.

`decide` is the only entry point. Text about violence or self-harm always
passes. Everything else goes through `relevance_gate`: first the checks that
need no model (`early_refusal`: a similarity floor for gibberish, and a short
list of civil-law phrases), then an LLM verdict that names what the person asks
for and whether the retrieved sections provide it
(app.services.llm._ANSWERABILITY_PROMPT).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from app.core.config import settings
from app.core.exceptions import LLMBusyError
from app.core.logging import logger
from app.services.llm import llm_service
from app.services.retrieval import is_civil_scope_mismatch, touches_violence_or_harm

CIVIL_SCOPE = "civil_scope"
SIMILARITY_FLOOR = "similarity_floor"
RELEVANCE_VERDICT = "relevance_verdict"

OTHER_LAW = "other law"  # one of the values _ANSWERABILITY_PROMPT gives for "about"


@dataclass(frozen=True)
class GateSignal:
    signal: str
    value: float | None = None
    threshold: float | None = None
    detail: str | None = None


@dataclass
class GateDecision:
    abstained: bool
    # Signals that caused the refusal -- empty when answering.
    fired: list[GateSignal] = field(default_factory=list)
    # Everything computed, fired or not, for logging.
    observed: list[GateSignal] = field(default_factory=list)
    gate: str = "relevance"
    verdict: dict | None = None

    def log(self, query_id=None) -> None:
        logger.info(
            "answer_gate", gate=self.gate, abstained=self.abstained, query_id=str(query_id),
            fired=[s.signal for s in self.fired], observed=[asdict(s) for s in self.observed],
            verdict=self.verdict,
        )


def best_similarity(sections: list[dict]) -> float | None:
    sims = [s["similarity"] for s in sections if s.get("similarity") is not None]
    return max(sims) if sims else None


def _floor_signal(sections: list[dict]) -> GateSignal:
    return GateSignal(SIMILARITY_FLOOR, best_similarity(sections), settings.RELEVANCE_GATE_SIMILARITY_FLOOR)


def early_refusal(query: str, sections: list[dict]) -> GateSignal | None:
    """The check that refuses a question without asking the model, if one does."""
    floor = _floor_signal(sections)
    # No score at all doesn't pass the floor. Search ranks its closest section by
    # similarity into every result, so that only happens when nothing was searched
    # by similarity.
    if floor.value is None or floor.value < floor.threshold:
        return floor
    return GateSignal(CIVIL_SCOPE) if is_civil_scope_mismatch(query) else None


def _section_label(s: dict) -> str:
    return f"{s['act']} {s['section']}"


def _normalise_label(label: str) -> str:
    # The model sometimes echoes the prompt's "IPC 415 -- Cheating" line whole.
    label = str(label).split(" -- ")[0].split(" — ")[0].split(":")[0]
    return " ".join(label.upper().replace("SECTION", " ").replace("S.", " ").split())


async def relevance_gate(query: str, sections: list[dict], *, earlier: list[str] | None = None) -> GateDecision:
    """Floor -> civil phrase -> LLM verdict. Raises LLMBusyError when no usable
    verdict can be obtained: that is an outage, not a judgment on the question."""
    observed = [_floor_signal(sections)]
    if refusal := early_refusal(query, sections):
        if refusal.signal != SIMILARITY_FLOOR:
            observed.append(refusal)
        return GateDecision(True, [refusal], observed)

    try:
        raw = await llm_service.judge_answerability(query, sections, earlier=earlier)
    except Exception as exc:
        logger.warning("relevance_gate_unavailable", reason="call_failed", error=str(exc))
        raise LLMBusyError() from exc

    # answerable must be a real JSON boolean -- a string "true"/"false" or a
    # missing key is unusable, not a guess either way.
    answerable = raw.get("answerable") if isinstance(raw, dict) else None
    if not isinstance(answerable, bool):
        logger.warning("relevance_gate_unavailable", reason="bad_verdict", raw=raw)
        raise LLMBusyError()

    retrieved = {_normalise_label(_section_label(s)): _section_label(s) for s in sections}
    named = raw.get("sections") or []
    if not isinstance(named, list):
        named = []
    used = [retrieved[_normalise_label(n)] for n in named if _normalise_label(n) in retrieved]
    record = {
        "asks_for": str(raw.get("asks_for", ""))[:300],
        "about": str(raw.get("about", ""))[:300],
        "answerable": answerable,
        "sections": used,
        "named_not_retrieved": [n for n in named if _normalise_label(n) not in retrieved],
        "missing": str(raw.get("missing", ""))[:300],
    }

    # An answerable=true that can't name one retrieved section is not grounded.
    if answerable and not used:
        record["overridden"] = "no retrieved section named"
        answerable = False

    # The two parts of the verdict contradict each other. Refusing is the safe reading.
    elif answerable and record["about"].strip().lower() == OTHER_LAW:
        record["overridden"] = "about other law"
        answerable = False

    sig = GateSignal(RELEVANCE_VERDICT, None, None, record["missing"] or None)
    observed.append(sig)
    if not answerable:
        return GateDecision(True, [sig], observed, verdict=record)
    return GateDecision(False, [], observed, verdict=record)


async def decide(query: str, sections: list[dict], *, earlier: list[str] | None = None) -> GateDecision:
    """The one answer/refuse decision, for questions and complaints alike. Text
    about violence or self-harm is never refused here; see touches_violence_or_harm.
    `earlier`: for a follow-up, the person's questions before it, oldest first."""
    if touches_violence_or_harm(query):
        return GateDecision(abstained=False, gate="violence_bypass")
    return await relevance_gate(query, sections, earlier=earlier)
