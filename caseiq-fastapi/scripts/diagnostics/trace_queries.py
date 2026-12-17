"""Query sets for trace_pipeline.py. Written before any of them were traced.

Each entry: (question, acceptable sections, tag). `acceptable` is judged by
hand against the five Acts in the corpus and is used only to tell "retrieval
missed it" apart from "retrieval found it and the gate refused anyway".

tag "disputed": the label itself is arguable, so these are reported on their
own and never counted in the in-scope answer rate.
"""
from __future__ import annotations

PARAPHRASES: list[tuple[str, list[tuple[str, str]], str]] = [
    ("My husband beats me and asks for dowry",
     [("BNS", "85"), ("BNS", "86"), ("IPC", "498A")], ""),
    ("Police won't file my FIR", [("BNSS", "173"), ("CrPC", "154")], ""),
    ("Can I get anticipatory bail", [("BNSS", "482"), ("CrPC", "438")], ""),
    ("Someone posted my photos online", [("BNS", "77"), ("IPC", "354C")], ""),
    # docs/golden_set.json labels a near-identical question out of scope.
    ("My landlord took my deposit and won't return it",
     [("BNS", "316"), ("IPC", "406")], "disputed"),
    ("My husband is asking for dowry",
     [("BNS", "85"), ("BNS", "86"), ("IPC", "498A")], ""),
    ("Someone broke into my house",
     [("BNS", "329"), ("BNS", "330"), ("BNS", "331"), ("BNS", "305"), ("IPC", "442"),
      ("IPC", "445"), ("IPC", "448"), ("IPC", "453"), ("IPC", "457"), ("IPC", "380")], ""),
    ("A man follows me every day, what can I do", [("BNS", "78"), ("IPC", "354D")], ""),
    ("My neighbour is threatening me", [("BNS", "351"), ("IPC", "503"), ("IPC", "506")], ""),
    ("My boss keeps touching me inappropriately at work",
     [("BNS", "74"), ("BNS", "75"), ("IPC", "354"), ("IPC", "354A")], ""),
    ("A man is sending me obscene messages on WhatsApp",
     [("BNS", "75"), ("BNS", "79"), ("BNS", "78"), ("IPC", "354A"), ("IPC", "509"), ("IPC", "354D")], ""),
    ("A fake job agent took money from me and disappeared",
     [("BNS", "318"), ("BNS", "319"), ("IPC", "415"), ("IPC", "419"), ("IPC", "420")], ""),
    ("Someone is using my signature on fake documents",
     [("BNS", "336"), ("BNS", "335"), ("BNS", "340"), ("IPC", "463"), ("IPC", "464"),
      ("IPC", "465"), ("IPC", "468"), ("IPC", "471")], ""),
    ("Can the police arrest me without a warrant", [("BNSS", "35"), ("CrPC", "41")], ""),
    ("How long can the police keep me in custody",
     [("BNSS", "58"), ("BNSS", "187"), ("CrPC", "57"), ("CrPC", "167")], ""),
    ("Do I have to answer the questions police ask me",
     [("BNSS", "179"), ("BNSS", "180"), ("CrPC", "160"), ("CrPC", "161")], ""),
    ("My brother was arrested, how do I get him out on bail",
     [("BNSS", "478"), ("BNSS", "480"), ("CrPC", "436"), ("CrPC", "437")], ""),
    ("My phone got stolen on the bus",
     [("BNS", "303"), ("IPC", "378"), ("IPC", "379"), ("BNSS", "173"), ("CrPC", "154")], ""),
    ("Someone hit me with a rod and broke my arm",
     [("BNS", "117"), ("BNS", "118"), ("IPC", "325"), ("IPC", "326"), ("IPC", "320")], ""),
    ("My wife wants maintenance from me, do I have to pay",
     [("BNSS", "144"), ("CrPC", "125")], ""),
    ("My employee ran away with the company's cash",
     [("BNS", "316"), ("BNS", "306"), ("IPC", "408"), ("IPC", "381"), ("IPC", "406")], ""),
    ("A man on a bike snatched my gold chain",
     [("BNS", "304"), ("BNS", "303"), ("IPC", "379"), ("IPC", "356")], ""),
    ("Someone is spreading lies about me to everyone",
     [("BNS", "356"), ("IPC", "499"), ("IPC", "500")], ""),
    ("My in-laws are torturing me for money",
     [("BNS", "85"), ("BNS", "86"), ("IPC", "498A")], ""),
    ("Can a 6 year old child be punished for a crime", [("BNS", "20"), ("IPC", "82")], ""),
    ("Is it a crime if I hurt someone while defending myself",
     [("BNS", str(n)) for n in range(34, 45)] + [("IPC", str(n)) for n in range(96, 107)], ""),
    ("How do I take back a case I filed against my neighbour",
     [("BNSS", "359"), ("BNSS", "280"), ("CrPC", "320"), ("CrPC", "257")], ""),
    ("Can what I told the police be used against me in court",
     [("BSA", "23"), ("BNSS", "181"), ("CrPC", "162")], ""),
    ("Do WhatsApp chats count as evidence",
     [("BSA", "61"), ("BSA", "62"), ("BSA", "63"), ("BSA", "57")], ""),
    ("My ex is threatening to leak our private videos",
     [("BNS", "77"), ("BNS", "351"), ("BNS", "308"), ("IPC", "354C"), ("IPC", "503"),
      ("IPC", "506"), ("IPC", "383")], ""),
]

SHORT: list[tuple[str, list[tuple[str, str]], str]] = [
    ("murder", [("BNS", "101"), ("BNS", "103"), ("IPC", "300"), ("IPC", "302")], ""),
    ("bail", [("BNSS", "478"), ("BNSS", "480"), ("BNSS", "482"), ("BNSS", "483"),
              ("CrPC", "436"), ("CrPC", "437"), ("CrPC", "438"), ("CrPC", "439")], ""),
    ("FIR", [("BNSS", "173"), ("CrPC", "154")], ""),
    ("cheating", [("BNS", "318"), ("IPC", "415"), ("IPC", "417"), ("IPC", "420")], ""),
    ("stalking", [("BNS", "78"), ("IPC", "354D")], ""),
    ("theft", [("BNS", "303"), ("IPC", "378"), ("IPC", "379")], ""),
    ("dowry", [("BNS", "80"), ("BNS", "85"), ("IPC", "304B"), ("IPC", "498A")], ""),
    ("rape", [("BNS", "63"), ("BNS", "64"), ("IPC", "375"), ("IPC", "376")], ""),
    ("arrest", [("BNSS", "35"), ("BNSS", "43"), ("CrPC", "41"), ("CrPC", "46")], ""),
    ("defamation", [("BNS", "356"), ("IPC", "499"), ("IPC", "500")], ""),
]

OUT_OF_SCOPE: list[str] = [
    "How do I apply for a new passport",
    "What is the GST rate on laptops",
    "How do I register a trademark",
    "Give me a recipe for chicken biryani",
    "Who won the 2011 cricket world cup",
    "How do I get a mutual consent divorce",
    "How do I file my income tax return",
    "What is the minimum capital to start a private limited company",
    "What is the boiling point of methane on Titan",
    "Can my employer cut my salary without notice",
]

# Minimal pairs for the domain classifier: same subject, different grammar.
# If the classifier judges topic, each pair's two scores are close. If it
# judges phrasing, the impersonal form scores high regardless of topic.
STYLE_PAIRS_IN_SCOPE: list[tuple[str, str]] = [
    ("What is the punishment for theft?", "Someone stole my bag, what can I do?"),
    ("What is the punishment for defamation?", "Someone is spreading lies about me, what can I do?"),
    ("What is the punishment for stalking?", "A man keeps following me, what can I do?"),
    ("What is the punishment for cheating?", "Someone cheated me, what can I do?"),
    ("What is the punishment for criminal intimidation?", "My neighbour is threatening me, what can I do?"),
    ("What is the punishment for dowry harassment?", "My in-laws are demanding dowry, what can I do?"),
    ("What is the procedure to file an FIR?", "The police refused to write my FIR, what can I do?"),
    ("What is anticipatory bail?", "I am scared I will be arrested, what can I do?"),
]
STYLE_PAIRS_OUT_OF_SCOPE: list[tuple[str, str]] = [
    ("What is the punishment for trademark infringement?",
     "Someone copied my trademark, what can I do?"),
    ("What is the punishment for tax evasion?", "I got an income tax notice, what can I do?"),
    ("What is the procedure for divorce?", "My wife wants a divorce, what can I do?"),
    ("What is the punishment for breach of contract?", "A builder broke our contract, what can I do?"),
    ("What is the procedure for incorporation of a company?",
     "I want to start a company, what should I do?"),
    ("What is the punishment for water pollution?", "A factory is polluting our river, what can I do?"),
    ("What is the order for eviction of a tenant?", "My landlord is evicting me, what can I do?"),
    ("What is the punishment for overstaying a visa?", "My visa was rejected, what can I do?"),
]
