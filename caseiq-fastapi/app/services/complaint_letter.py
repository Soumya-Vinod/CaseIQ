"""The complaint letter: a short first-person letter to the police, built here
from the form's own fields (COMP-06).

The model supplies four parts only: what happened, in the first person; the
offence in plain words, for the subject line; the request; and which of the
allowed sections match the offence. Every part is checked word by word against
what the user entered. A part that says anything the user did not say is
replaced by the user's own words or a fixed sentence, so the letter states no
fact the user did not give. A detail a letter needs but the user did not give
is left as a "[fill in: ...]" placeholder.

The incident date decides the law (COMP-07): from 1 July 2024 only the
Bharatiya Nyaya Sanhita may be cited as the offence; before it, only the
Indian Penal Code. Procedure and evidence Acts (BNSS, BSA, CrPC) define no
offence, so the "may amount to" sentence never cites them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from app.models.complaint import ComplaintType

NEW_CODES_FROM = date(2024, 7, 1)
INDIA = timezone(timedelta(hours=5, minutes=30))  # no daylight saving

ACT_NAMES = {
    "BNS": "Bharatiya Nyaya Sanhita, 2023",
    "IPC": "Indian Penal Code, 1860",
}
MAX_CITED = 2


def today_in_india() -> date:
    return datetime.now(INDIA).date()


def long_date(d: date) -> str:
    return f"{d.day} {d:%B %Y}"


def act_code(act: str) -> str:
    """ "IPC 1860" -> "IPC"."""
    return act.split()[0] if act else ""


def offence_code(incident_date: date) -> str:
    """The Act that defines offences on this date."""
    return "BNS" if incident_date >= NEW_CODES_FROM else "IPC"


# Not law as written today, so never named as the offence (Readiness E13).
_NOT_CITABLE = {"struck_down", "not_operative", "stayed"}


def citable(sections: list[dict], incident_date: date) -> list[dict]:
    """The sections the letter may name as the offence: the right Act for the
    date, in operation, each section once."""
    code = offence_code(incident_date)
    seen, out = set(), []
    for s in sections:
        key = (act_code(s["act"]), s["section"].strip())
        status = (s.get("judicial_status") or {}).get("status")
        if key[0] == code and key not in seen and status not in _NOT_CITABLE:
            seen.add(key)
            out.append(s)
    return out


def label(s: dict) -> str:
    return f"{act_code(s['act'])} {s['section'].strip()}"


_LABEL = re.compile(r"\s*(BNSS|BNS|BSA|IPC|CrPC)\b\.?\s*(?:Section\s*)?(\d+[A-Z]*)", re.IGNORECASE)
_ACTS = {a.upper(): a for a in ("BNS", "BNSS", "BSA", "IPC", "CrPC")}


def parse_label(text: str) -> str | None:
    """ "BNS 78", "BNS 78: stalking" or "BNS Section 78" -> "BNS 78"."""
    m = _LABEL.match(text) if isinstance(text, str) else None
    return f"{_ACTS[m[1].upper()]} {m[2].upper()}" if m else None


def plain_title(s: dict) -> str:
    """ "House-breaking" from "445. House-breaking.—A person is said ...".
    The snippet first: stored titles are sometimes cut short or empty."""
    for text in (s.get("snippet") or "", s.get("title") or ""):
        head = re.sub(r"^\s*\d+[A-Z]*\.\s*", "", text)
        cut = re.split(r"\.?\s*—|\.\s", head, maxsplit=1)
        if len(cut) == 2 and 0 < len(cut[0]) <= 120:
            title = cut[0].strip(" .")
            title = re.sub(r"^Punishment (?:for|of) ", "", title)
            return title[:1].lower() + title[1:] if title[1:2].islower() else title
    return "an offence"


# ---- the fact guard ---------------------------------------------------------

_WORD = re.compile(r"[a-z]+|\d+")
_PLACEHOLDER = re.compile(r"\[fill in:([^\]]*)\]", re.IGNORECASE)

# Words that carry no fact of their own.
_FUNCTION_WORDS = """
a an the and or but nor so yet if then than that this these those there here
i me my mine myself we us our ours you your he him his she her hers they them their theirs it its
am is are was were be been being have has had having do does did done
will would shall should can could may might must not no nor also too very just only even still
of in on at by for from to into onto with without about after before during since until upon over
under near between through against among around while when where which who whom whose what how why
as all any some each every both either neither other another such same own more most less few
again already ever never once
""".split()

# Words a placeholder may use to describe what is missing.
_PLACEHOLDER_WORDS = """
fill time date day items item things thing value amount approximate approximately exact
description describe details detail name names address place location landmark area number
contact list total estimated model colour color serial person persons people seen how what
which where when any known if were was that taken lost stolen damaged missing involved
""".split()

# Plain words for the subject line's offence.
_OFFENCE_WORDS = """
theft stealing stolen robbery snatching cheating fraud assault hurt injury cruelty harassment
threat threats intimidation criminal stalking trespass house breaking house-breaking breach trust
misappropriation extortion abuse molestation dowry demand complaint regarding incident offence
""".split()

# Words that tell no fact in a retelling.
_NEUTRAL_WORDS = "incident happened occurred".split()

# Words for the request, with the offence words.
_REQUEST_WORDS = _OFFENCE_WORDS + """
ask asking offence offences incident happened
request kindly please register registration complaint investigate investigation matter take
action necessary appropriate law accordance recover recovery return returned property belongings
protect protection safety ensure help assist copy free cost police inquiry enquiry arrest
""".split()


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _stems(text: str) -> set[str]:
    return {_stem(w) for w in _WORD.findall(text.lower())}


_FUNCTION = {_stem(w) for w in _FUNCTION_WORDS}


def unsupported(text: str, source: str, extra: list[str] | tuple[str, ...] = ()) -> list[str]:
    """Words in `text` that are in neither the user's input (`source`) nor the
    allowed `extra` words: each one could be a fact the user did not give.
    Placeholders are checked too, with words for naming what is missing."""
    allowed = _stems(source) | _FUNCTION | {_stem(w) for w in extra}
    bad = []
    for m in _PLACEHOLDER.finditer(text):
        inner = allowed | {_stem(w) for w in _PLACEHOLDER_WORDS}
        bad += [w for w in _WORD.findall(m[1].lower()) if _stem(w) not in inner]
    rest = _PLACEHOLDER.sub(" ", text)
    bad += [w for w in _WORD.findall(rest.lower()) if _stem(w) not in allowed]
    return bad


# ---- the letter -------------------------------------------------------------

LAW_TO_CONFIRM = {
    "BNS": "[fill in: BNS section, to be confirmed with the police or an advocate]",
    "IPC": "[fill in: IPC section, to be confirmed with the police or an advocate]",
}
_ADDRESSEE = {
    ComplaintType.MAGISTRATE: ("The Judicial Magistrate First Class",
                               "[fill in: name and address of the court]"),
    ComplaintType.CONSUMER: ("The Consumer Disputes Redressal Commission",
                             "[fill in: name and address of the commission]"),
}


@dataclass
class Letter:
    text: str
    cited: list[dict]
    # Parts replaced because they said something the user did not, with the words.
    replaced: dict[str, list[str]] = field(default_factory=dict)


def source_text(form: dict) -> str:
    """Everything the user entered, as one text to check the letter against."""
    d: date = form["incident_date"]
    fields = ("complainant_name", "complainant_address", "complainant_phone", "police_station_name",
              "police_station_address", "incident_location", "incident_description",
              "accused_details", "witnesses", "evidence_description", "relief_sought")
    return " ".join([*(str(form.get(k) or "") for k in fields), long_date(d), d.isoformat()])


def _own_words(form: dict) -> str:
    """What happened, as the user wrote it."""
    told = form["incident_description"].strip()
    lines = [told if told.endswith((".", "!", "?")) else f"{told}."]
    if (form.get("accused_details") or "").strip():
        lines.append(f"Person(s) involved: {form['accused_details'].strip()}")
    if (form.get("witnesses") or "").strip():
        lines.append(f"Witnesses: {form['witnesses'].strip()}")
    lines.append("[fill in: any other details, such as the time and what was taken or damaged, "
                 "if any]")
    return "\n".join(lines)


def _law_sentence(cited: list[dict], code: str) -> str:
    if not cited:
        return f"This may amount to an offence under {LAW_TO_CONFIRM[code]}."
    parts = [f"{plain_title(s)} under Section {s['section'].strip()} of the "
             f"{ACT_NAMES[act_code(s['act'])]}" for s in cited]
    return "This may amount to " + ", and ".join(parts) + "."


def _title_words(s: dict) -> set[str]:
    title = plain_title(s)
    words = _WORD.findall(title.lower()) if title != "an offence" else []
    return {_stem(w) for w in words} - _FUNCTION - {"punishment", "etc"}


def agrees(s: dict, confirmed: list[dict]) -> bool:
    """Whether the relevance check backs section `s`: it named the section, or
    it named one (of either code) whose title holds every word of the title of
    `s`. IPC 326 backs BNS 118, both about hurt by dangerous weapons or means,
    but IPC 378, plain theft, does not back BNS 305, theft in a dwelling house
    or vehicle: the letter would claim a place the user did not give."""
    words = _title_words(s)
    return any(label(c) == label(s) or (words and words <= _title_words(c)) for c in confirmed)


def confirmed_by(verdict: dict | None, sections: list[dict]) -> list[dict] | None:
    """The retrieved sections the relevance check named, or None if it named
    none (it did not run, or the narrative skipped it)."""
    named = {parse_label(x) for x in (verdict or {}).get("sections") or []} - {None}
    return [s for s in sections if label(s) in named] if named else None


def _names_a_given_field(text: str, form: dict) -> list[str]:
    """Placeholders asking for something the letter already gives."""
    given = {"date": form.get("incident_date"), "location": form.get("incident_location"),
             "place": form.get("incident_location")}
    return [w for m in _PLACEHOLDER.finditer(text) for w in _WORD.findall(m[1].lower())
            if given.get(w)]


def build(form: dict, parts: dict | None, allowed: list[dict], today: date,
          confirmed: list[dict] | None = None) -> Letter:
    """The letter from the form and the model's parts. `allowed` is what
    citable() returned; `parts` may be None when the model was not reachable.
    `confirmed` holds the retrieved sections the answer gate's relevance check
    named, or None if it named none: then a section is cited only if agrees()."""
    parts = parts or {}
    source = source_text(form)
    code = offence_code(form["incident_date"])
    replaced: dict[str, list[str]] = {}

    by_label = {label(s): s for s in allowed}
    cited: list[dict] = []
    for name in parts.get("sections") or []:
        s = by_label.get(parse_label(name) or "")
        if s is None or s in cited:  # only allowed sections, each once
            continue
        if confirmed is not None and not agrees(s, confirmed):
            continue
        cited.append(s)
    cited = cited[:MAX_CITED]
    titles = [plain_title(s) for s in cited]

    def checked(name: str, text, fallback: str, extra=()) -> str:
        text = text.strip() if isinstance(text, str) else ""
        bad = (unsupported(text, source, extra) + _names_a_given_field(text, form)
               if text else ["(empty)"])
        if bad:
            replaced[name] = bad
            return fallback
        return text

    happened = checked("what_happened", parts.get("what_happened"), _own_words(form),
                       extra=_NEUTRAL_WORDS)
    offence = checked("offence", parts.get("offence"), titles[0] if titles else "an incident",
                      extra=[*_OFFENCE_WORDS, *" ".join(titles).split()])
    relief = (form.get("relief_sought") or "").strip()
    fallback_request = "I request you to register my complaint and take action as per law."
    if relief:
        fallback_request += f" I also request: {relief.rstrip('.')}."
    request = checked("request", parts.get("request"), fallback_request, extra=_REQUEST_WORDS)

    addressee, place_line = _ADDRESSEE.get(
        form["complaint_type"],
        ("The Station House Officer", (form.get("police_station_name") or "").strip()
         or "[fill in: police station name]"))
    where = (form.get("police_station_address") or "").strip() or form["incident_location"].strip()
    when = long_date(form["incident_date"])
    phone = (form.get("complainant_phone") or "").strip()
    evidence = ((form.get("evidence_description") or "").strip()
                or "[fill in: documents attached, if any]")

    lines = [
        "To,",
        f"{addressee},",
        f"{place_line},",
        f"{where}.",
        "",
        f"Date: {long_date(today)}",
        "",
        f"Subject: Complaint regarding {offence} on {when} at {form['incident_location'].strip()}",
        "",
        "Respected Sir/Madam,",
        "",
        f"I, {form['complainant_name'].strip()}, residing at "
        f"{form['complainant_address'].strip()}, wish to report the following.",
        "",
        happened,
        "",
        _law_sentence(cited, code),
        "",
        request,
        "",
        "Thanking you,",
        "Yours faithfully,",
        form["complainant_name"].strip(),
        "[Signature]",
        "",
        f"Address: {form['complainant_address'].strip()}",
        *([f"Phone: {phone}"] if phone else []),
        f"Enclosures: {evidence}",
    ]
    return Letter(text="\n".join(lines), cited=cited, replaced=replaced)


# ---- the printed letter -----------------------------------------------------

# A placeholder, closed or not: a user editing the letter can delete the "]".
_ANY_PLACEHOLDER = re.compile(r"\[\s*fill in\b[^\]\n]*\]?", re.IGNORECASE)
_SIGNATURE = re.compile(r"\[\s*signature\s*\]", re.IGNORECASE)
# Placeholders for details a letter can do without. Everything else (the
# police station, the section, a detail the model asked for) is needed.
OPTIONAL_PLACEHOLDERS = ("any other details", "documents attached")
BLANK = "________________"


def _optional(placeholder: str) -> bool:
    inner = re.sub(r"^\[\s*fill in\b:?\s*", "", placeholder, flags=re.IGNORECASE).lower()
    return inner.startswith(OPTIONAL_PLACEHOLDERS)


def for_print(text: str) -> str:
    """The letter as printed: no placeholder text. A needed detail and the
    signature become a blank to fill in by hand; an optional one goes, with
    its line when nothing but a label ("Enclosures:") is left on it."""
    lines = []
    for line in text.split("\n"):
        optional = [m[0] for m in _ANY_PLACEHOLDER.finditer(line) if _optional(m[0])]
        line = _ANY_PLACEHOLDER.sub(lambda m: "" if _optional(m[0]) else BLANK, line)
        line = _SIGNATURE.sub(BLANK, line)
        if optional:
            line = re.sub(r"[ \t]{2,}", " ", line).rstrip()
            if not line.strip() or line.strip().endswith(":"):
                continue
        lines.append(line)
    return "\n".join(lines)

