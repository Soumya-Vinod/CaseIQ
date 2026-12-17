"""When an answer also offers to take the incident date."""
import pytest

from app.services.retrieval import implies_past_incident


@pytest.mark.parametrize("query", [
    "Someone broke into my house",
    "My phone was stolen yesterday",
    "He threatened me",
    "I was cheated two years ago",
])
def test_past_incident(query):
    assert implies_past_incident(query)


@pytest.mark.parametrize("query", [
    "My husband beats me",                        # happening now, not "beat"
    "What is the meaning of whitening a record",  # "me" in meaning, "hit" in whitening
    "Can the army be attacked",                   # "my" in army
    "What is the punishment for theft?",
    "Someone was murdered yesterday",             # not the person's own situation
])
def test_not_a_past_incident(query):
    assert not implies_past_incident(query)
