"""Compares column splits for the two First Schedules, without a database.

CORP-11: the parsers split columns halfway between two left edges, so the last
words of a wide column land in the next one. This runs both schedule parsers
with that split ("middle") and with a split just before each left edge
("edge"), and counts the rows that keep, lose or gain their data. For CrPC it
also tries "gaps", which finds each left edge from words that follow a gap.
Each run is a separate process, because the split is replaced in memory.

Usage (from caseiq-fastapi/):
  python -m scripts.diagnostics.measure_schedule_columns
  python -m scripts.diagnostics.measure_schedule_columns --show "BNSS:85,CrPC:379"
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

EDGE_GAP = 3.0  # points before a column's left edge

WORD_GAP = 5.0  # a wider gap than this starts a new column
GAPS_OFFSET = 4.0  # points before the edge that "gaps" finds

# Text that has lost its amount, e.g. "Imprisonment for or fine".
_LOST_AMOUNT = re.compile(r"\bfor (?:and|or|fine|both)\b|\bfor(?: \d+)?$|\b\d+ (?:or|and) fine", re.I)


def _plain(raw: str, word: str) -> bool:
    return bool(re.fullmatch(rf"(?:(?:non-\s?)?{word}|ditto|do)\.?", raw.strip(), re.I))


def _peaks_from_gaps(references: list[float]):
    """A replacement for measure_page_peaks: the leftmost x near each reference
    where at least three lines have a word that follows a gap."""
    def measure(page, diagnostics: list[dict], page_no: int) -> list[float]:
        lines = defaultdict(list)
        for w in page.extract_words():
            if w["top"] > 60:
                lines[round(w["top"])].append(w)
        starts = []
        for words in lines.values():
            end = float("-inf")
            for w in sorted(words, key=lambda w: w["x0"]):
                if w["x0"] - end > WORD_GAP:
                    starts.append(w["x0"])
                end = w["x1"]
        peaks = []
        for reference in references:
            near = [x for x in starts if abs(x - reference) <= 20]
            common = [x for x, n in sorted(Counter(round(x) for x in near).items()) if n >= 3]
            peaks.append(float(common[0]) if common else min(near, default=reference))
        return peaks
    return measure


def run(job: tuple[str, str]) -> dict:
    schedule, split = job
    sys.path[:0] = [str(Path(__file__).resolve().parents[1])]
    import parse_bnss_schedule as bnss
    import parse_crpc_schedule as crpc

    parser = bnss if schedule == "BNSS" else crpc
    if split == "edge":
        parser._boundaries_from_peaks = lambda peaks: [p - EDGE_GAP for p in peaks[1:]]
    elif split == "gaps":
        parser.measure_page_peaks = _peaks_from_gaps(parser._REF_PEAKS)
        parser._boundaries_from_peaks = lambda peaks: [p - GAPS_OFFSET for p in peaks[1:]]
    diagnostics: list[dict] = []
    if schedule == "BNSS":
        rows = bnss.reconstruct_rows(bnss.extract_lines(bnss.PDF_PATH, diagnostics), diagnostics)
    else:
        rows = crpc.pipeline_rows(diagnostics)
    kept = parser.complete_rows(rows)
    return {"schedule": schedule, "split": split,
            "rows": [vars(r) for r in rows], "kept": [vars(r) for r in kept]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", default="", help='rows to print, e.g. "BNSS:85,CrPC:379"')
    args = ap.parse_args()
    jobs = [("BNSS", "middle"), ("BNSS", "edge"),
            ("CrPC", "middle"), ("CrPC", "edge"), ("CrPC", "gaps")]
    with ProcessPoolExecutor(max_workers=5) as pool:
        results = {(r["schedule"], r["split"]): r for r in pool.map(run, jobs)}

    for schedule in ("BNSS", "CrPC"):
        print(f"\n{schedule} First Schedule")
        splits = [split for s, split in jobs if s == schedule]
        for split in splits:
            r = results[schedule, split]
            kept = r["kept"]
            lost = [k["section_number"] for k in kept
                    if _LOST_AMOUNT.search(f"{k['offence_description']} {k['punishment_text']}".strip())]
            print(f"  {split:6} rows {len(r['rows'])}, stored {len(kept)}; not a plain value: "
                  f"cognizable {sum(not _plain(k['cognizable_raw'], 'cognizable') for k in kept)}, "
                  f"bailable {sum(not _plain(k['bailable_raw'], 'bailable') for k in kept)}; "
                  f"punishment lost its amount {len(lost)}  e.g. {', '.join(lost[:5]) or '-'}")
        old = {k["section_number"]: k for k in results[schedule, "middle"]["kept"]}
        for split in splits[1:]:
            new = {k["section_number"]: k for k in results[schedule, split]["kept"]}
            print(f"  sections no longer stored with {split}: {sorted(old.keys() - new.keys())[:12]} "
                  f"({len(old.keys() - new.keys())}); newly stored: {sorted(new.keys() - old.keys())[:12]}")
        if schedule == "BNSS":  # one row per number, so rows can be compared
            flips = [(n, f, old[n][f], new[n][f]) for n in old.keys() & new.keys()
                     for f in ("cognizable", "bailable") if old[n][f] != new[n][f]]
            print(f"  true/false value changed: {flips}")
            every = {k["section_number"] for k in results[schedule, "middle"]["rows"]}
            print(f"  rows never stored (CORP-05): {len(every - old.keys())}")

    for item in filter(None, args.show.split(",")):
        schedule, number = item.split(":")
        for split in [split for s, split in jobs if s == schedule]:
            for k in results[schedule, split]["rows"]:
                if k["section_number"] == number:
                    print(f"\n{item} {split}, page {k['source_page']}")
                    for f in ("offence_description", "punishment_text", "cognizable_raw", "bailable_raw", "triable_by"):
                        print(f"  {f}: {k[f]}")


if __name__ == "__main__":
    main()
