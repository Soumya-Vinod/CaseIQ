"""The complaint letter (COMP-06, COMP-07): built from the form, with the
model's parts checked word by word against what the user entered."""
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.services import complaint_letter as cl

TODAY = date(2026, 12, 18)
PURSE = "My purse was stolen while I was going to the medical"


def form(**changes) -> dict:
    return {
        "complaint_type": "fir", "complainant_name": "Asha Rao",
        "complainant_address": "12 MG Road, Pune", "complainant_phone": "",
        "police_station_name": "", "police_station_address": "",
        "incident_date": date(2026, 12, 10), "incident_location": "Pune",
        "incident_description": PURSE, "accused_details": "", "witnesses": "",
        "evidence_description": "", "relief_sought": "", **changes,
    }


def section(act, number, title, status=None) -> dict:
    return {"act": act, "section": number, "title": title, "snippet": f"{number}. {title}.—Whoever",
            "judicial_status": {"status": status} if status else None}


THEFT, KIDNAPPING = section("BNS", "303", "Theft"), section("BNS", "142", "Wrongful confinement")
OLD_THEFT = section("IPC", "379", "Punishment for theft")
MEDICAL = section("BNSS", "51", "Examination of accused by medical practitioner")


def letter(parts, sections=(THEFT,), **changes):
    f = form(**changes)
    return cl.build(f, parts, cl.citable(list(sections), f["incident_date"]), TODAY)


def test_invented_facts_never_reach_the_letter():
    # From a live draft: none of this was in the user's input.
    invented = ("I was walking alone on a public thoroughfare when my purse containing my "
                "mobile phone, cash and identification documents was stolen at 18:45.")
    out = letter({"what_happened": invented, "sections": ["BNS 303"]})
    for word in ("thoroughfare", "alone", "mobile", "cash", "identification", "18:45"):
        assert word not in out.text
    assert PURSE + "." in out.text  # the user's own words instead
    assert {"thoroughfare", "mobile", "cash", "18"} <= set(out.replaced["what_happened"])


def test_a_faithful_retelling_with_placeholders_is_kept():
    told = ("My purse was stolen while I was going to the medical. "
            "[fill in: items that were in the purse] [fill in: time]")
    out = letter({"what_happened": told, "sections": ["BNS 303"]})
    assert told in out.text and "what_happened" not in out.replaced


def test_a_placeholder_that_suggests_a_new_fact_is_not_kept():
    told = "My purse was stolen. [fill in: value of the mobile phone]"
    assert "mobile" not in letter({"what_happened": told}).text


def test_the_letter_has_the_police_letter_format():
    out = letter({"what_happened": PURSE + ".", "offence": "theft of my purse",
                  "request": "I request you to register my complaint and investigate.",
                  "sections": ["BNS 303"]}).text
    lines = out.splitlines()
    assert lines[:4] == ["To,", "The Station House Officer,", "[fill in: police station name],",
                         "Pune."]
    assert "Date: 18 December 2026" in lines
    assert "Subject: Complaint regarding theft of my purse on 10 December 2026 at Pune" in lines
    assert "Respected Sir/Madam," in lines
    assert "I, Asha Rao, residing at 12 MG Road, Pune, wish to report the following." in lines
    law = "This may amount to theft under Section 303 of the Bharatiya Nyaya Sanhita, 2023."
    assert law in lines
    assert lines[-7:] == ["Thanking you,", "Yours faithfully,", "Asha Rao", "[Signature]", "",
                          "Address: 12 MG Road, Pune",
                          "Enclosures: [fill in: documents attached, if any]"]
    assert "complainant" not in out.lower()


def test_form_details_fill_the_letter():
    out = letter({}, police_station_name="Shivajinagar Police Station",
                 police_station_address="Shivajinagar, Pune", complainant_phone="9876543210",
                 evidence_description="Bill for the purse").text
    assert "Shivajinagar Police Station," in out and "Shivajinagar, Pune." in out
    assert "Phone: 9876543210" in out and "Enclosures: Bill for the purse" in out


@pytest.mark.parametrize("incident, cited, refused", [
    (date(2026, 12, 10), "Section 303 of the Bharatiya Nyaya Sanhita", "Indian Penal Code"),
    (date(2024, 7, 1), "Section 303 of the Bharatiya Nyaya Sanhita", "Indian Penal Code"),
    (date(2024, 6, 30), "Section 379 of the Indian Penal Code", "Bharatiya Nyaya Sanhita"),
])
def test_the_incident_date_decides_the_law(incident, cited, refused):
    out = letter({"sections": ["BNS 303", "IPC 379"]}, sections=(THEFT, OLD_THEFT),
                 incident_date=incident).text
    assert cited in out and refused not in out


def test_repealed_law_alone_is_left_to_confirm_after_1_july_2024():
    out = letter({"sections": ["IPC 379"]}, sections=(OLD_THEFT,)).text
    assert ("This may amount to an offence under [fill in: BNS section, to be confirmed with the "
            "police or an advocate].") in out
    assert "379" not in out


def test_only_offence_sections_that_were_offered_can_be_cited():
    # Kidnapping was not offered for this theft, the medical-examination
    # section is procedure, and an unknown label is ignored.
    out = letter({"sections": ["BNS 142", "BNSS 51", "BNS 999", "BNS 303"]},
                 sections=(THEFT, MEDICAL))
    assert [cl.label(s) for s in out.cited] == ["BNS 303"]
    assert "142" not in out.text and "Section 51" not in out.text


def test_a_section_the_model_leaves_out_is_not_cited():
    out = letter({"sections": ["BNS 303"]}, sections=(KIDNAPPING, THEFT))
    assert [cl.label(s) for s in out.cited] == ["BNS 303"]


def test_at_most_two_sections_each_once():
    sections = (THEFT, section("BNS", "304", "Snatching"),
                section("BNS", "305", "Theft in a dwelling"))
    out = letter({"sections": ["BNS 303", "BNS 303", "BNS 304", "BNS 305"]}, sections=sections)
    assert [cl.label(s) for s in out.cited] == ["BNS 303", "BNS 304"]


@pytest.mark.parametrize("reply", ["BNS 303", "BNS 303: theft", "BNS Section 303", "bns 303."])
def test_the_models_section_labels_are_read_in_any_common_form(reply):
    assert [cl.label(s) for s in letter({"sections": [reply]}).cited] == ["BNS 303"]


def test_a_section_is_cited_only_if_the_relevance_check_backs_it():
    hurt = section("IPC", "326", "Voluntarily causing grievous hurt by dangerous weapons or means")
    weapons = section("BNS", "118", "Voluntarily causing hurt or grievous hurt by dangerous "
                      "weapons or means")
    plain = section("IPC", "378", "Theft.—Whoever, intending to take dishonestly any movable")
    in_a_vehicle = section("BNS", "305", "Theft in a dwelling house, or means of "
                           "transportation or place of worship, etc.")
    breach = section("IPC", "406", "Punishment for criminal breach of trust")

    def cited(choice, confirmed, sections, date_=date(2026, 12, 10)):
        f = form(incident_date=date_)
        out = cl.build(f, {"sections": choice}, cl.citable(sections, date_), TODAY, confirmed)
        return [cl.label(s) for s in out.cited]

    # Named, or the same offence under the other code: cited.
    assert cited(["BNS 118"], [hurt], [hurt, weapons]) == ["BNS 118"]
    assert cited(["BNS 303"], [THEFT], [THEFT]) == ["BNS 303"]
    # Plain theft does not back theft in a vehicle: that adds a place.
    assert cited(["BNS 305"], [plain], [plain, in_a_vehicle]) == []
    old = date(2023, 5, 10)
    assert cited(["IPC 379", "IPC 406"], [breach], [OLD_THEFT, breach], old) == ["IPC 406"]
    # Nothing named (the check did not run): the model's choice stands.
    assert cited(["IPC 379"], None, [OLD_THEFT], old) == ["IPC 379"]


def test_confirmed_by_reads_the_relevance_verdict():
    sections = [THEFT, OLD_THEFT]
    assert cl.confirmed_by({"sections": ["IPC 379: theft"]}, sections) == [OLD_THEFT]
    assert cl.confirmed_by({"sections": []}, sections) is None
    assert cl.confirmed_by(None, sections) is None


def test_a_placeholder_for_something_the_form_gives_is_refused():
    told = ("My purse was stolen. "
            "It happened on [fill in: incident date] in [fill in: incident location].")
    out = letter({"what_happened": told})
    assert out.replaced["what_happened"] == ["date", "location"]
    assert "[fill in: incident date]" not in out.text


def test_neutral_words_do_not_replace_a_retelling():
    told = "The incident happened while I was going to the medical. My purse was stolen."
    assert "what_happened" not in letter({"what_happened": told}).replaced


def test_sections_not_in_operation_are_never_cited():
    inactive = section("BNS", "303", "Theft", "not_operative")
    out = letter({"sections": ["BNS 303"]}, sections=(inactive,))
    assert out.cited == [] and "[fill in: BNS section" in out.text


def test_without_the_model_the_letter_uses_the_users_own_words():
    out = letter(None, relief_sought="Find my purse", accused_details="A man in a red shirt")
    assert PURSE + "." in out.text
    assert "Person(s) involved: A man in a red shirt" in out.text
    assert "I also request: Find my purse." in out.text
    assert "[fill in: BNS section" in out.text


def test_titles_are_plain_words():
    assert cl.plain_title(OLD_THEFT) == "theft"
    untitled = {"title": "", "snippet": "330. House-trespass and house-breaking.—(1) Whoever"}
    assert cl.plain_title(untitled) == "house-trespass and house-breaking"


def test_today_is_indias_date(monkeypatch):
    class Late(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 18, 20, 0, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(cl, "datetime", Late)
    assert cl.today_in_india() == date(2026, 12, 19)  # 01:30 the next day in India


def test_for_print_blanks_needed_details_and_drops_optional_lines():
    text = "\n".join([
        "[fill in: police station name],",
        "This may amount to an offence under [fill in: BNS section, to be confirmed].",
        "My purse was taken. [fill in: items that were in the purse]",
        "[fill in: any other details, such as the time, if any]",
        "[Signature]",
        "Enclosures: [fill in: documents attached, if any]",
        "Enclosures: photo of the bag [fill in: documents attached, if any]",
    ])
    assert cl.for_print(text).split("\n") == [
        f"{cl.BLANK},",
        f"This may amount to an offence under {cl.BLANK}.",
        f"My purse was taken. {cl.BLANK}",
        cl.BLANK,
        "Enclosures: photo of the bag",
    ]


@pytest.mark.parametrize("line", ["[fill in: police station name", "[Fill In police station]",
                                  "[ fill in : the time ]"])
def test_for_print_catches_placeholders_the_user_half_edited(line):
    printed = cl.for_print(f"To, {line}")
    assert "fill in" not in printed.lower() and cl.BLANK in printed


def test_for_print_keeps_a_letter_with_nothing_to_fill_in():
    text = "To,\nThe Station House Officer,\n\nI [x] report: theft."
    assert cl.for_print(text) == text

