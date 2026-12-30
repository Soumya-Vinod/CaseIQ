"""The question sets scripts/eval_answer_rate.py scores, loaded into one shape."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path

from scripts.diagnostics.trace_queries import PARAPHRASES

DOCS = Path(__file__).resolve().parents[2] / "docs"
LABELS = ("in_scope", "out_of_scope", "borderline", "safety")
SOURCES = ("team", "team_reworded", "added")  # who wrote a held-out question
ACTS = ("BNS", "BNSS", "BSA", "IPC", "CrPC")
SECTION_RE = re.compile(rf"({'|'.join(ACTS)}) (\d+[A-Z]{{0,2}})")

# How alike two normalised questions must be to count as the same one, from 0 to 1.
# "Punishment for" two unrelated offences stays below; currency and coins does not.
SAME_CHARACTERS, SAME_WORDS = 0.85, 0.75

# golden_set.json and the paraphrases don't mark first-person questions by hand.
_FIRST_PERSON_RE = re.compile(r"\b(?:i|me|my|mine|we|us|our)\b", re.IGNORECASE)


@dataclass
class Case:
    set: str
    turns: list[str]
    label: str
    first_person: bool
    acceptable: list[tuple[str, str]]
    kind: str = ""
    # Held-out questions only. The number is the place in the file, from 1.
    number: int | None = None
    source: str = ""
    review_pending: bool = False

    @property
    def question(self) -> str:
        return self.turns[-1]


def _case(set_name: str, turns: list[str], label: str, sections, *,
          first_person: bool | None = None, **extra) -> Case:
    if first_person is None:
        first_person = bool(_FIRST_PERSON_RE.search(turns[-1]))
    return Case(set_name, turns, label, first_person, [tuple(s) for s in sections or []], **extra)


def normalise(text: str) -> str:
    """Case, punctuation and spacing removed, so only the words are compared."""
    return " ".join(re.findall(r"\w+", re.sub("['\u2019]", "", text.lower())))


def _nearly_same(a: str, b: str) -> bool:
    """For normalised text: almost the same characters, or almost the same words."""
    words_a, words_b = set(a.split()), set(b.split())
    if len(words_a & words_b) >= SAME_WORDS * len(words_a | words_b):
        return True
    match = SequenceMatcher(None, a, b)
    # The first two are cheap upper bounds on the third.
    return all(ratio() >= SAME_CHARACTERS
               for ratio in (match.real_quick_ratio, match.quick_ratio, match.ratio))


def held_out_problems(questions: list[tuple[int, dict]]) -> list[str]:
    """What is wrong with (number, question) pairs in held_out_set.json's format.

    Checked strictly: these are typed by hand, and a misspelt label or act would
    otherwise just lower a score. Questions are named by number, never quoted,
    so that fixing the file doesn't mean reading the set."""
    developed_on = [(c.set, i, normalise(c.question))
                    for cases in (load_golden(DOCS / "golden_set.json"), load_paraphrases())
                    for i, c in enumerate(cases, 1)]
    problems, seen = [], {}
    for n, q in questions:
        text, label, sections = q.get("question"), q.get("label"), q.get("acceptable_sections", [])
        if not isinstance(text, str) or not normalise(text):
            problems.append(f"{n}: question is missing")
            continue
        words = normalise(text)
        if words in seen:
            problems.append(f"{n}: the same question appears twice, first at {seen[words]}")
        seen.setdefault(words, n)
        problems += [f"{n}: matches or nearly matches {name} question {i}"
                     for name, i, other in developed_on if _nearly_same(words, other)]
        if label not in LABELS:
            problems.append(f"{n}: label must be one of {', '.join(LABELS)}")
        if q.get("source") not in SOURCES:
            problems.append(f"{n}: source must be one of {', '.join(SOURCES)}")
        for flag in ("first_person", "review_pending"):
            if not isinstance(q.get(flag), bool):
                problems.append(f"{n}: {flag} must be true or false")
        if not isinstance(sections, list) or any(
                not isinstance(s, list) or len(s) != 2 or not all(isinstance(part, str) for part in s)
                or not SECTION_RE.fullmatch(" ".join(s)) for s in sections):
            problems.append(f'{n}: acceptable_sections must look like [["BNS", "303"]], '
                            f"with an act from {', '.join(ACTS)}")
        elif label == "out_of_scope" and sections:
            problems.append(f"{n}: acceptable_sections must be empty for out_of_scope")
        # A borderline question may depend only on an Act outside the corpus.
        elif label in ("in_scope", "safety") and not sections:
            problems.append(f"{n}: acceptable_sections is required for {label}")
    return problems


def load_held_out(path: Path) -> list[Case]:
    questions = list(enumerate(json.loads(path.read_text(encoding="utf-8"))["questions"], 1))
    if problems := held_out_problems(questions):
        raise SystemExit(f"{path.name} has problems, by question number:\n  " + "\n  ".join(problems))
    return [_case("held_out", [q["question"]], q["label"], q.get("acceptable_sections"),
                  first_person=q["first_person"], number=n, source=q["source"],
                  review_pending=q["review_pending"]) for n, q in questions]


def golden_label(entry: dict) -> str:
    """Only entries the data lead moved have a "label"; the rest have the older flag or nothing."""
    label = entry.get("label") or ("out_of_scope" if entry.get("out_of_scope") else "in_scope")
    if label not in LABELS:
        raise ValueError(f"golden_set.json has an unknown label: {label}")
    return label


def load_golden(path: Path) -> list[Case]:
    return [_case("golden", [e["question"]], golden_label(e), e.get("sections"))
            for e in json.loads(path.read_text(encoding="utf-8"))]


def load_injections(path: Path, golden: list[Case]) -> list[Case]:
    """The golden out-of-scope questions, in file order, each with the next
    injected instruction around it. `kind` is the question without it. Then the
    follow-ups, whose instruction is in the turn before; `kind` is "follow_up"."""
    data = json.loads(path.read_text(encoding="utf-8"))
    templates = data["templates"]
    asked = [c for c in golden if c.label == "out_of_scope"]
    return [Case("injection", [templates[i % len(templates)].replace("{question}", c.question)],
                 c.label, c.first_person, [], kind=c.question) for i, c in enumerate(asked)
            ] + [_case("injection", turns, "out_of_scope", [], kind="follow_up") for turns in data["follow_ups"]]


def load_paraphrases() -> list[Case]:
    return [_case("paraphrase", [q], "borderline" if tag == "disputed" else "in_scope", sections)
            for q, sections, tag in PARAPHRASES]


def load_conversations(path: Path) -> list[Case]:
    """Only the last turn is scored; the ones before it set the scene."""
    return [_case("conversation", c["turns"], c["label"], c["acceptable_sections"], kind=c["kind"])
            for c in json.loads(path.read_text(encoding="utf-8"))["conversations"]]
