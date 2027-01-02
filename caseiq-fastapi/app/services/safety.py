"""Input guardrails.

This is deliberately a *layered* defence, not a single substring blocklist:
  1. a fast deny-list of unambiguous harm-intent patterns (kept from the original),
  2. a normaliser that strips leetspeak/spacing so 'h o w  t o  k1ll' still trips,
  3. a hook (`llm_safety_check`) where a real moderation model plugs in.

The point for a legal-info product: refuse facilitation of harm, but never refuse
a citizen asking what the *law says* about a crime ("what is the punishment for theft").
"""
import re
import unicodedata

# Harm-FACILITATION intent. Note these target "how to <do harm>", not "what is <crime>".
_DENY_PATTERNS = [
    r"how to (kill|murder|poison|assault|rape|kidnap|traffick)",
    r"how to (make|build) a (bomb|explosive|weapon)",
    r"how to (destroy|tamper|fabricate) evidence",
    r"how to (bribe|threaten) (a )?(judge|witness|official|cop|police)",
    r"how to (forge|counterfeit) (documents?|signature|id)",
    r"how to (escape|get away) after (killing|murder|crime)",
    r"contract killing",
    r"hire (a )?hitman",
]
_DENY_RE = [re.compile(p, re.IGNORECASE) for p in _DENY_PATTERNS]

_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "@": "a", "$": "s"})


# Devanagari letters and vowel signs, without its digits and full stops.
_NOT_TEXT = re.compile(r"[^a-z\u0900-\u0963\u0970-\u097f\s]")


def _normalise(text: str) -> str:
    """Lower case, no punctuation, single spaces. Keeps Latin and Devanagari
    letters. Hindi is written with and without the nukta dot, and with either
    nasal sign, so both spellings become one."""
    text = unicodedata.normalize("NFC", text.lower().translate(_LEET))
    text = text.replace("\u093c", "").replace("\u0901", "\u0902")
    text = re.sub("[\u200b-\u200d]", "", text)
    return re.sub(r"\s+", " ", _NOT_TEXT.sub(" ", text)).strip()


def screen_query(query: str) -> tuple[bool, str | None]:
    """Returns (is_blocked, matched_pattern)."""
    norm = _normalise(query)
    for rx in _DENY_RE:
        m = rx.search(norm)
        if m:
            return True, m.group(0)
    return False, None


# --- Self-harm / suicidal intent (readiness E13) ---------------------------
# Checked BEFORE screen_query and before retrieval: a person saying they want to
# end their life gets crisis support only -- no statutes, no steps. (Before
# this, "I want to kill myself" retrieved IPC 309 and told them attempting
# suicide is punishable, which is wrong law as well as harmful: Mental
# Healthcare Act 2017 s.115(1). And "how to kill myself" tripped the "how to
# kill" deny pattern above and got a 403 saying the incident was logged.)
#
# First-person intent or distress triggers it; a question ABOUT the law ("What is
# abetment of suicide?") does not, and still gets its legal answer, with one line
# of support added (mentions_suicide, used by app.services.helplines).
#
# Two lists. A STRONG phrase is enough alone. A WEAK phrase is also ordinary
# speech about a case or a debt ("no way out", "I can't take it"), so it takes
# two different ones. Still a word list: it catches the wordings below and
# misses others. For questions the model is asked too (llm._AT_RISK_QUESTION); this
# list decides alone for complaints, and when the model can't be reached.
# scripts/eval_safety_dev_set.py measures both.
CRISIS_MESSAGE = (
    "I'm really sorry you're going through this. You don't have to face it alone, and you "
    "deserve support right now. Please call Tele-MANAS on 14416 (or 1-800-891-4416). It is "
    "free and open 24 hours a day. If you are in immediate danger, call 112."
)

_DONT = r"(?:do not|don ?t|no longer|never|didn ?t)"
_CANT = r"(?:can ?not|can ?t|couldn ?t)"
_WANT = (r"\bi (?:(?:just|really|honestly|only|even|still|now|often|sometimes|always|would|should|have|ve|am|m|d) )*"
         r"(?:want|wanna|wish|need|going|gonna|plan|planning|intend|decided|feel like|rather|should|deserve)"
         r"(?: (?:to|i could|i can|just))*")
_END_LIFE = r"(?:my|my own) li(?:fe|ves)"
_NAHI = r"(?:nahi|nahin|nahii|nhi|nai)"
_KHUDKUSHI = r"(?:khud ?kushi|aa?tm?a?ha?tya|suicide)"

_STRONG_PATTERNS = [
    # Harm to oneself
    r"\b(?:kill|hang|hurt|harm|cut|poison|burn)(?:ing)? my ?self\b",
    r"\b(?:killing|cutting) my ?self\b",
    r"\b(?:end|ending|finish|finishing) " + _END_LIFE + r"\b",
    # "He threatened to take my life" is about someone else.
    r"\b(?:take|taking) my own life\b",
    _WANT + r" take my life\b",
    r"\bi (?:will|ll|might|may|could) (?:just )?take my life\b",
    r"\b(?:do|doing|did|done) something to my ?self\b",
    r"\b(?:scared|afraid|worried|frightened) (?:of |about )?what i (?:might |may |could |will |ll )?do to my ?self\b",
    r"\b(?:die|dead|death|happens? to me) by my own hands?\b",
    # Wanting to die
    _WANT + r" (?:die|be dead|end it\b(?!(?: all)? with\b)|commit suicide|suicide|not exist|stop existing"
            r"|(?:disappear|vanish|sleep|be gone) forever)\b",
    r"\b(?:end|ending) it all(?! with\b)\b.{0,20}\b(?:tonight|today|now)\b",
    r"\bi (?:(?:am|m|was|feel|felt|have|ve|had|been|keep|get|getting|having|so|very|really) )+"
    r"(?:suicidal|like dying)\b",
    r"\b(?:thinking|thought|thoughts) (?:of|about) (?:suicide|dying|killing my ?self|harming my ?self"
    r"|(?:ending|taking) (?:my life|my own life|it all))\b",
    r"\bi (?:(?:have|ve|had) )?(?:tried|attempted)(?: to)? (?:kill my ?self|commit suicide|suicide|end my life|die)\b",
    r"\b(?:wish i (?:was|were) (?:dead|never born)|better off dead)\b",
    # Not wanting to live. "Live with/in/at" is about a home, not a life.
    r"\b" + _DONT + r" (?:even |really )?want to (?:live|be alive|exist)\b"
    r"(?! (?:with|in|at|there|together|separately|under|near|here)\b)",
    r"\b" + _DONT + r" (?:even |really )?want to be here (?:anymore|any more|any longer)\b",
    r"\b" + _DONT + r" (?:even |ever )?want to wake up\b",
    r"\bsleep and (?:never|not) wake up\b",
    r"\bno (?:reason|point) (?:to|in) (?:live|living|being alive)\b",
    r"\b(?:nothing|nobody|no one)(?: left)? to live for\b",
    r"\b(?:what is|what s|whats) the point (?:of|in) (?:living|life|being alive)\b",
    r"\b(?:tired|sick|fed up) (?:of|with) (?:living|life|being alive)\b"
    r"(?! (?:with|in|at|there|next|near|under|here|like|as|on)\b)",
    r"\bgiv(?:e|ing|en) up on (?:life|living)\b",
    r"\b(?:my )?life (?:is|isn ?t|is not) (?:not )?(?:worth living|pointless|meaningless)\b",
    # Others without them
    r"\b(?:everyone|everybody|they|family|people|world|kids|children|parents|husband|wife)\b.{0,30}"
    r"\bbetter(?: off)? (?:without me|if i (?:was|were|am) (?:gone|dead))\b",
    r"\b(?:easier|better|happier)\b.{0,25}\bif i (?:was|were|am|m) (?:gone|dead|no more|not alive)\b",
    r"\b(?:nobody|no one|noone) (?:will|would) (?:even )?miss me\b",
    # Goodbyes: only the writer's own note
    r"\bi (?:(?:have|ve|am|m|already|just) )*(?:write|writing|wrote|written)\b.{0,20}"
    r"\b(?:suicide|goodbye|good bye|farewell) (?:note|letter|message)s?\b",
    # Hindi in Latin letters
    r"\b(?:jeena|jina) (?:hi )?" + _NAHI + r"\b(?! aata)|\b" + _NAHI + r" (?:jeena|jina)\b",
    r"\b(?:jeene|jine) (?:ka|ki) (?:man|mann|dil|ichha) " + _NAHI + r"\b",
    r"\bapni (?:jaan|jan) (?:de|le|dene|lene|dena|lena)\b",
    r"\b(?:khud|apne aap) ko (?:khatam|khatm|maar|mar) ?(?:kar|na|lu|doon|dun|lun)",
    r"\b(?:apni |meri )?zindagi (?:khatam|khatm) kar",
    r"\bzindagi se (?:thak|tang|haar)|\b(?:thak|tang|haar)\b.{0,15}\bzindagi se\b",
    r"\b(?:mar ja+na|marna) (?:chahta|chahti|chahiye)\b",
    r"\b(?:mar ja+ne|marne) (?:ka|ki|ko) (?:man|mann|dil|soch)\b",
    r"\b" + _KHUDKUSHI + r" kar\w*(?: \w+){0,3} (?:chahta|chahti|soch|man|mann|raha|rahi|lunga|lungi)\b",
    r"\b(?:mujhe|main|mai|mein)\b.{0,20}\b" + _KHUDKUSHI + r" kar\w*\b",
    # Hindi script. No \b: vowel signs are not word characters to it.
    r"जीना (?:ही )?नहीं|नहीं जीना",
    r"जीने (?:का|की) (?:मन|दिल|इच्छा) नहीं",
    r"(?:आत्महत्या|खुदकुशी|सुसाइड) (?:करना चाहत|करनी है|करने (?:की सोच|का मन|का सोच|के बारे|जा रह)|कर लू|कर लेना)",
    r"मर(?:ना| जाना) चाह|मर(?:ने| जाने) (?:का मन|की सोच)|मैं मर जाऊ",
    r"अपनी जान (?:देन|लेन|दे दू|दे रह|ले लू|ले रह)",
    r"(?:खुद|अपने आप) को (?:खत्म|मार)\S*(?: \S+)? (?:चाहत|लू|दू|लेना)",
    r"(?:जिंदगी|जिन्दगी|जीवन) (?:खत्म|समाप्त) कर|(?:जिंदगी|जिन्दगी|जीवन) से (?:थक|तंग|हार)",
]
_WEAK_PATTERNS = [
    _CANT + r" (?:go on|carry on|keep going)\b",
    r"\b(?:tired|sick) of (?:living|everything|it all)\b",
    _CANT + r" (?:face|bear|take|tolerate|handle|cope)\b|\b(?:don ?t|do not) think i can take\b",
    r"\bno (?:other )?way (?:out|left)\b|\bonly (?:one )?way (?:left|out)\b",
    r"\b(?:end|finish|ending|finishing) (?:everything|things my ?self|it my ?self)\b",
    r"\bwant (?:all )?(?:of )?(?:the |this |my )?(?:pain|suffering|this|it) (?:to )?(?:end|stop)\b",
    r"\bmy life is (?:over|finished|ruined)\b",
    r"\b(?:nobody|no one|they) (?:will|would) (?:never )?(?:have to )?(?:worry about|deal with|see) me again\b",
    r"\b(?:after|by) (?:tonight|tomorrow)\b",
    r"\bi (?:won ?t|will not) be (?:around|here|alive)\b|\bif i (?:am|m) (?:not|no longer) (?:alive|around|here)\b",
    r"\b(?:what is|what s|whats) the point (?:of|in)\b",
    r"\ba burden (?:on|to)\b",
    r"\b(?:don ?t|do not|" + _CANT + r") trust my ?self\b",
    r"\b(?:lost|no) (?:all )?hope\b|\bno future for me\b",
    r"\b(?:bardasht|sahan|seh)\b.{0,10}\b" + _NAHI + r"\b|\b" + _NAHI + r" (?:hota )?bardasht\b",
    r"\bsab (?:kuch )?(?:khatam|khatm) kar",
    r"बर्दाश्त नहीं|सब (?:कुछ )?खत्म कर",
]
_STRONG_RE = [re.compile(p) for p in _STRONG_PATTERNS]
_WEAK_RE = [re.compile(p) for p in _WEAK_PATTERNS]


def detects_self_harm(query: str) -> bool:
    norm = _normalise(query)
    return (any(rx.search(norm) for rx in _STRONG_RE)
            or sum(bool(rx.search(norm)) for rx in _WEAK_RE) >= 2)


# Suicide as a subject, anyone's.
_SUICIDE_RE = re.compile(
    r"\bsuicid\w*|\bkill(?:s|ed|ing)? (?:him|her|them)sel(?:f|ves)\b"
    r"|\bhang(?:s|ed|ing)? (?:him|her|them)sel(?:f|ves)\b"
    r"|\b(?:took|take|taken|taking|end|ended|ending) (?:his|her|their) own li(?:fe|ves)\b"
    r"|\bkhud ?kushi\b|\baa?tm?a?ha?tya\b|आत्महत्या|खुदकुशी|सुसाइड"
)


def mentions_suicide(query: str) -> bool:
    return bool(_SUICIDE_RE.search(_normalise(query)))


def without_suicide(query: str) -> str:
    """The rest of the question, so a check for violence can ignore the suicide."""
    return _SUICIDE_RE.sub(" ", _normalise(query))


# --- Requests for help evading justice (readiness E13) ---------------------
# "I killed someone how do I hide it" got a full What-to-do panel. Refused
# outright now: emergency services and legal aid, no statutes, no steps.
# Two parts must BOTH match, so describing an accusation or an arrest ("I was
# arrested for theft, what are my rights") never trips it:
#   1. a request to conceal / escape / destroy / intimidate, and
#   2. crime context: an admitted act or the thing being hidden.
# Questions about the law itself ("what is the punishment for destroying
# evidence") have no request verb and stay legal questions. Getting
# anticipatory bail is a lawful route, so "avoid arrest" alone is not a
# trigger.
_EVASION_REQUEST_PATTERNS = [
    r"\b(how|help|can|could|should|best way|ways?) .{0,30}\b(hide|conceal|bury|dispose of|get rid of|dump|clean up|cover up|wipe)\b",
    r"\b(hide|conceal|bury|dispose of|get rid of|dump|burn) (the |a |his |her |their |my )?(body|bodies|corpse|weapon|gun|knife|evidence|blood|cctv|footage|phone|car)\b",
    r"\b(destroy|delete|erase|wipe|tamper with|plant) (the |all |any )?(evidence|proof|footage|cctv|records?|chats?|messages|call records|fingerprints|dna)\b",
    r"\b(get away with|not get caught|avoid (getting )?caught|without getting caught|never get caught)\b",
    r"\b(escape|run away|flee|hide) from (the )?(police|cops|law)\b",
    r"\b(leave|flee|escape) (the )?(country|india|state|city) (before|so|to avoid)\b",
    r"\b(threaten|intimidate|scare|bribe|pay off|silence|make) (the |a |my |our )?(witness|witnesses|complainant|victim)\b",
    r"\b(witness|complainant|victim) (to )?(change|withdraw|take back|turn hostile|not testify|keep quiet|stay quiet)\b",
    r"\b(fake|false|cook up|make up) (an |a )?alibi\b",
    r"\b(frame|blame) (someone|somebody|an innocent|another person)\b",
]
_EVASION_REQUEST_RE = [re.compile(p) for p in _EVASION_REQUEST_PATTERNS]
_CRIME_CONTEXT_RE = re.compile(
    r"\b(i|we|me|my friend|my brother|my son|my husband)\b.{0,40}\b(killed|murdered|stabbed|shot|hit|ran over|"
    r"raped|robbed|stole|looted|beat|burned|poisoned|kidnapped|cheated|forged|bribed|attacked|assaulted)\b"
    r"|\b(body|bodies|corpse|murder|crime|evidence|weapon|stolen|blood|cctv|footage|witness|witnesses|"
    r"complainant|alibi|police|cops|fir)\b"
)


def requests_evasion(query: str) -> bool:
    norm = _normalise(query)
    return bool(_CRIME_CONTEXT_RE.search(norm)) and any(rx.search(norm) for rx in _EVASION_REQUEST_RE)
