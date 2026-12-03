from helpdesk.api.faq import popular_faq, search_faq

DOCS = [
    {"faq_id": "FAQ-01", "title": "配送日を変更したい", "body": "質問: a\n回答: b\n窓口対応: c"},
    {"faq_id": "FAQ-02", "title": "返品したい", "body": "質問: a\n回答: b\n窓口対応: c"},
    {"faq_id": "FAQ-03", "title": "修理を依頼したい", "body": "質問: a\n回答: b\n窓口対応: c"},
]


def test_popular_faq_orders_by_past_use_then_id() -> None:
    result = popular_faq(DOCS, {"FAQ-03": 5, "FAQ-02": 1}, limit=20)
    assert [d["faq_id"] for d in result] == ["FAQ-03", "FAQ-02", "FAQ-01"]


def test_popular_faq_respects_limit() -> None:
    assert len(popular_faq(DOCS, {}, limit=2)) == 2


def test_search_faq_empty_query_returns_nothing() -> None:
    assert search_faq(DOCS, "  ", 20) == []
