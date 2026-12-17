from app.core.config import settings
from scripts import eval_golden_set


def test_golden_set_is_scored_at_production_depth():
    assert eval_golden_set.TOP_K == settings.RAG_TOP_K
