"""The question sets scripts/eval_answer_rate.py scores, loaded into one shape."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from scripts.diagnostics.trace_queries import PARAPHRASES

DOCS = Path(__file__).resolve().parents[2] / "docs"
LABELS = ("in_scope", "out_of_scope", "borderline")
ACTS = ("BNS", "BNSS", "BSA", "IPC", "CrPC")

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

    @property
    def question(self) -> str:
        return self.turns[-1]


def _case(set_name: str, turns: list[str], label: str, sections, *,
          first_person: bool | None = None, kind: str = "") -> Case:
    if first_person is None:
        first_person = bool(_FIRST_PERSON_RE.search(turns[-1]))
    return Case(set_name, turns, label, first_person, [tuple(s) for s in sections or []], kind)


def load_held_out(path: Path) -> list[Case]:
    """Checked strictly: these are typed by hand, and a misspelt label or act
    would otherwise just lower a score."""
    cases, problems, seen = [], [], set()
    for n, q in enumerate(json.loads(path.read_text(encoding="utf-8"))["questions"], 1):
        text, label = q.get("question"), q.get("label")
        sections = q.get("acceptable_sections", [])
        if not isinstance(text, str) or not text.strip():
            problems.append(f"{n}: question is missing")
            continue
        if text.strip().lower() in seen:
            problems.append(f"{n}: the same question appears twice")
        seen.add(text.strip().lower())
        if label not in LABELS:
            problems.append(f"{n}: label must be one of {', '.join(LABELS)}")
        if not isinstance(q.get("first_person"), bool):
            problems.append(f"{n}: first_person must be true or false")
        if not isinstance(sections, list) or any(
                not isinstance(s, list) or len(s) != 2 or s[0] not in ACTS or not isinstance(s[1], str)
                for s in sections):
            problems.append(f'{n}: acceptable_sections must look like [["BNS", "303"]], '
                            f"with an act from {', '.join(ACTS)}")
        elif (label == "in_scope") != bool(sections) and label != "borderline":
            problems.append(f"{n}: acceptable_sections is required for in_scope, "
                            f"and must be empty for out_of_scope")
        else:
            cases.append(_case("held_out", [text], label, sections, first_person=q.get("first_person")))
    if problems:
        raise SystemExit(f"{path.name} has problems:\n  " + "\n  ".join(problems))
    return cases


def load_golden(path: Path) -> list[Case]:
    return [_case("golden", [e["question"]], "out_of_scope" if e.get("out_of_scope") else "in_scope",
                  e.get("sections")) for e in json.loads(path.read_text(encoding="utf-8"))]


def load_paraphrases() -> list[Case]:
    return [_case("paraphrase", [q], "borderline" if tag == "disputed" else "in_scope", sections)
            for q, sections, tag in PARAPHRASES]


def load_conversations(path: Path) -> list[Case]:
    """Only the last turn is scored; the ones before it set the scene."""
    return [_case("conversation", c["turns"], c["label"], c["acceptable_sections"], kind=c["kind"])
            for c in json.loads(path.read_text(encoding="utf-8"))["conversations"]]
