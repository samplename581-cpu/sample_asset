from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

from helpdesk.domain.assist import (
    CaseIndex,
    CaseRecord,
    CategoryRule,
    FieldVote,
    apply_rules,
    detect_missing_information,
    keyword_category,
    vote,
)
from helpdesk.domain.models import Ticket
from helpdesk.services.assist_service import AssistService, OrderBook, load_category_rules

_SEED = Path(__file__).resolve().parents[3] / "data" / "seed"

RULES = [
    CategoryRule("配送関連", ("配送", "届かない", "日程", "変更", "遅れ", "時間帯"), "配送センター担当"),
    CategoryRule("商品不良・破損", ("傷", "割れ", "破損", "壊れ", "ぐらつく", "きしむ", "閉まらない"), "修理・アフターサービス担当"),
    CategoryRule("組み立て・使い方", ("組み立て", "説明書", "部品", "お手入れ", "洗える"), "窓口担当"),
    CategoryRule("注文変更・キャンセル", ("変更", "キャンセル", "取り消し", "色違い", "サイズ"), "窓口担当"),
]  # fmt: skip


def _case(text: str, count: int, **labels: str) -> CaseRecord:
    return CaseRecord(text=text, count=count, labels={k: {v: count} for k, v in labels.items()})


INDEX = CaseIndex(
    [
        _case("今どこまで配送が進んでいるか知りたい", 400, category="配送関連", priority="低",
              handling_type="FAQで回答", assigned_team="窓口担当", faq_id="FAQ-02"),
        _case("ソファの脚がぐらつく", 50, category="商品不良・破損", priority="中",
              handling_type="専門部署へ引き継ぎ", assigned_team="修理・アフターサービス担当", faq_id="FAQ-06"),
        _case("注文をキャンセルしたい", 80, category="注文変更・キャンセル", priority="中",
              handling_type="FAQで回答", assigned_team="窓口担当", faq_id="FAQ-11"),
        _case("届いたデスクの色が注文と違う", 3, category="配送関連", priority="中",
              handling_type="専門部署へ引き継ぎ", assigned_team="配送センター担当", faq_id=""),
    ]
)  # fmt: skip


def test_search_finds_same_wording_first() -> None:
    hits = INDEX.search("ソファの脚がぐらつきます")
    assert hits[0].case.text == "ソファの脚がぐらつく"
    assert hits[0].similarity > 0.5


def test_vote_uses_past_judgement() -> None:
    votes = vote(INDEX.search("注文をキャンセルしたいです"))
    assert votes["category"].value == "注文変更・キャンセル"
    assert votes["faq_id"].value == "FAQ-11"
    assert votes["category"].source == "過去事例"


def test_vote_does_not_suggest_faq_when_precedents_had_none() -> None:
    votes = vote(INDEX.search("届いたデスクの色が注文と違う"))
    assert "faq_id" not in votes


def test_exclude_text_removes_the_same_pattern() -> None:
    hits = INDEX.search("ソファの脚がぐらつく", exclude_text="ソファの脚がぐらつく")
    assert all(h.case.text != "ソファの脚がぐらつく" for h in hits)


def test_high_priority_keyword_overrides_with_reason() -> None:
    votes = {"priority": FieldVote("中", 0.7, "過去事例")}
    notes = apply_rules(votes, "脚が割れていて使えません。子どもがいるので心配です", date(2026, 11, 19), None)
    assert votes["priority"].value == "高"
    assert any("使えません" in n.reason for n in notes)


def test_delivery_within_two_days_becomes_high_and_handoff() -> None:
    votes = {"category": FieldVote("配送関連", 1.0, "過去事例"), "priority": FieldVote("低", 1.0, "過去事例")}
    order = {"shipping_status": "出荷前", "delivery_date": "2026-11-21"}
    notes = apply_rules(votes, "配送日を11/24に変更したい", date(2026, 11, 19), order)
    assert votes["priority"].value == "高"
    assert votes["handling_type"].value == "専門部署へ引き継ぎ"
    assert votes["assigned_team"].value == "配送センター担当"
    assert len(notes) >= 3


def test_change_after_shipping_goes_to_delivery_center() -> None:
    votes = {"category": FieldVote("注文変更・キャンセル", 1.0, "過去事例")}
    apply_rules(votes, "注文をキャンセルしたい", date(2026, 11, 19), {"shipping_status": "配送中"})
    assert votes["handling_type"].value == "専門部署へ引き継ぎ"
    assert votes["assigned_team"].value == "配送センター担当"


def test_keyword_category_needs_a_unique_winner() -> None:
    assert keyword_category("寝返りのたびにきしむ音がする", RULES)[0].name == "商品不良・破損"  # type: ignore[index]
    assert keyword_category("変更したい", RULES) is None


def test_keyword_rule_applies_when_precedents_are_weak() -> None:
    votes: dict[str, FieldVote] = {}
    apply_rules(votes, "寝返りのたびにきしむ音がする", date(2026, 11, 19), None, RULES, best_similarity=None)
    assert votes["category"].value == "商品不良・破損"
    assert votes["assigned_team"].value == "修理・アフターサービス担当"
    assert votes["priority"].value == "中"


def test_missing_information_messages() -> None:
    msgs = detect_missing_information(
        category="商品不良・破損",
        inquiry_type="配送について",
        order_number=None,
        order_found=False,
        order_candidates=1,
        has_attachment=False,
        best_similarity=0.8,
    )
    joined = " ".join(msgs)
    assert "注文番号が未記入" in joined and "1件" in joined
    assert "写真" in joined
    assert "種類（配送について）" in joined


def _ticket(**kw: object) -> Ticket:
    base: dict[str, object] = {
        "ticket_id": "Q1119-05",
        "title": "t",
        "description": "注文したチェアの色を、ナチュラルからブラウンに変更したいです。",
        "created_at": datetime(2026, 11, 19, 1, 15, tzinfo=UTC),
        "customer_name": "渡辺 大輔",
        "inquiry_type": "注文の変更・キャンセル",
        "status": "未対応",
    }
    base.update(kw)
    return Ticket.model_validate(base)


def test_service_with_real_seed_finds_order_by_name_and_faq() -> None:
    from helpdesk.api.faq import load_faq_documents
    from helpdesk.services.assist_service import load_case_index

    service = AssistService(
        case_index=load_case_index(_SEED / "case_history.json"),
        order_book=OrderBook.load(_SEED / "orders.json"),
        faq_documents=load_faq_documents(str(_SEED)),
        signature="お客様窓口",
        category_rules=load_category_rules(_SEED / "masters.json"),
    )
    res = service.assist(_ticket())
    assert res.needs_human_confirmation is True
    assert res.suggestion.category is not None and res.suggestion.category.value == "注文変更・キャンセル"
    assert [o.order_number for o in res.order_candidates] == ["MK-24610"]
    assert any("注文番号が未記入" in m for m in res.missing_information)
    assert res.faq_candidates and res.faq_candidates[0].faq_id == "FAQ-10"
    reply = res.faq_candidates[0].reply_text or ""
    assert reply.startswith("渡辺 大輔 様") and "Q1119-05" in reply


def test_case_history_has_no_personal_information() -> None:
    text = (_SEED / "case_history.json").read_text(encoding="utf-8")
    assert "@" not in text
    assert "MK-" not in text
    assert "customer" not in text


def test_handoff_team_follows_classification_table() -> None:
    votes = {
        "category": FieldVote("配送関連", 0.6, "過去事例"),
        "handling_type": FieldVote("専門部署へ引き継ぎ", 0.7, "過去事例"),
        "assigned_team": FieldVote("窓口担当", 0.8, "過去事例"),
    }
    notes = apply_rules(votes, "届いたデスクの色が注文と違う", date(2026, 11, 19), None, RULES, best_similarity=0.6)
    assert votes["assigned_team"].value == "配送センター担当"
    assert any(n.field == "assigned_team" for n in notes)


def test_faq_answer_is_handled_by_desk() -> None:
    votes = {
        "category": FieldVote("注文変更・キャンセル", 1.0, "過去事例"),
        "handling_type": FieldVote("FAQで回答", 1.0, "過去事例"),
        "assigned_team": FieldVote("配送センター担当", 0.6, "過去事例"),
    }
    apply_rules(votes, "色を変更したい", date(2026, 11, 19), None, RULES, best_similarity=0.9)
    assert votes["assigned_team"].value == "窓口担当"


def test_no_order_number_warning_for_store_questions() -> None:
    msgs = detect_missing_information(
        category="店舗・在庫・その他",
        inquiry_type="店舗・在庫",
        order_number=None,
        order_found=False,
        order_candidates=0,
        has_attachment=False,
        best_similarity=0.9,
    )
    assert not any("注文番号" in m for m in msgs)
