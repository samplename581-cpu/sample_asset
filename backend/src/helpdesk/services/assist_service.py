from __future__ import annotations

import json
import logging
import unicodedata
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from helpdesk.api.faq import _extract_answer
from helpdesk.domain.assist import (
    FIELDS,
    AssistResult,
    CaseIndex,
    CategoryRule,
    apply_rules,
    detect_missing_information,
    vote,
)
from helpdesk.domain.models import (
    AssistSuggestion,
    FaqCandidate,
    FieldSuggestion,
    OrderInfo,
    RuleNoteOut,
    SimilarCase,
    Ticket,
    TicketAssistResponse,
)

logger = logging.getLogger(__name__)

_JST = ZoneInfo("Asia/Tokyo")


def _name_key(name: str | None) -> str:
    return "".join(unicodedata.normalize("NFKC", name or "").split())


class OrderBook:
    def __init__(self, orders: list[dict[str, Any]]) -> None:
        self._by_number = {str(o["order_number"]): o for o in orders if o.get("order_number")}
        self._orders = orders

    @classmethod
    def load(cls, path: Path) -> OrderBook:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            logger.warning("orders.json が見つかりません（注文照会は使えません）")
            return cls([])
        return cls(list(payload.get("orders", [])))

    def __len__(self) -> int:
        return len(self._orders)

    def get(self, order_number: str | None) -> dict[str, Any] | None:
        if not order_number:
            return None
        return self._by_number.get(order_number.strip().upper())

    def find_by_name(self, name: str | None) -> list[dict[str, Any]]:
        key = _name_key(name)
        if not key:
            return []
        return [o for o in self._orders if _name_key(o.get("customer_name")) == key]


def load_case_index(path: Path) -> CaseIndex:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        logger.warning("case_history.json が見つかりません（類似事例の提案は使えません）")
        return CaseIndex([])
    index = CaseIndex.from_payload(payload)
    logger.info("case history loaded: patterns=%d rows=%d", len(index.cases), index.total_rows)
    return index


def load_category_rules(masters_path: Path) -> list[CategoryRule]:
    try:
        data = json.loads(masters_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    rules: list[CategoryRule] = []
    for c in data.get("categories", []):
        words = tuple(w.strip() for w in str(c.get("example_keywords") or "").replace(",", "、").split("、") if w.strip())
        rules.append(CategoryRule(name=str(c["category_name"]), keywords=words, team=str(c.get("support_team") or "")))
    return rules


def render_reply(ticket: Ticket, body: str, signature: str) -> str:
    return (
        f"{ticket.customer_name} 様\n\n"
        "お問い合わせいただき、ありがとうございます。\n"
        f"（受付番号：{ticket.ticket_id}）\n\n"
        f"{body.strip()}\n\n"
        "ご不明な点がございましたら、お気軽にお問い合わせください。\n\n"
        f"{signature}"
    )


def _order_out(order: dict[str, Any]) -> OrderInfo:
    return OrderInfo.model_validate({k: v for k, v in order.items() if k in OrderInfo.model_fields})


class AssistService:
    def __init__(
        self,
        case_index: CaseIndex,
        order_book: OrderBook,
        faq_documents: list[dict[str, Any]],
        signature: str,
        category_rules: list[CategoryRule] | None = None,
    ) -> None:
        self._category_rules = category_rules or []
        self._quick_cache: dict[tuple[object, ...], tuple[str | None, str | None]] = {}
        self._cases = case_index
        self._orders = order_book
        self._faqs = {str(d.get("faq_id")): d for d in faq_documents if d.get("faq_id")}
        self._signature = signature

    def quick_suggest(self, ticket: Ticket) -> tuple[str | None, str | None]:
        key = (ticket.description, ticket.order_number, ticket.created_at.date())
        cached = self._quick_cache.get(key)
        if cached is None:
            votes = self.analyze(ticket).votes
            cached = (
                votes["category"].value if "category" in votes else None,
                votes["priority"].value if "priority" in votes else None,
            )
            if len(self._quick_cache) > 5000:
                self._quick_cache.clear()
            self._quick_cache[key] = cached
        return cached

    def analyze(self, ticket: Ticket) -> AssistResult:
        hits = self._cases.search(ticket.description)
        votes = vote(hits)
        order = self._orders.get(ticket.order_number)
        candidates = [] if ticket.order_number else self._orders.find_by_name(ticket.customer_name)
        received_on = ticket.created_at.astimezone(_JST).date()
        rule_order = order if order is not None else (candidates[0] if len(candidates) == 1 else None)
        rule_notes = apply_rules(
            votes,
            ticket.description,
            received_on,
            rule_order,
            category_rules=self._category_rules,
            best_similarity=hits[0].similarity if hits else None,
        )
        if order is None and rule_order is not None:
            for note in rule_notes:
                note.reason = f"（お名前が一致する注文 {rule_order.get('order_number')} の情報による）{note.reason}"
        category = votes["category"].value if "category" in votes else None
        missing = detect_missing_information(
            category=category,
            inquiry_type=ticket.inquiry_type,
            order_number=ticket.order_number,
            order_found=order is not None,
            order_candidates=len(candidates),
            has_attachment=ticket.has_attachment,
            best_similarity=hits[0].similarity if hits else None,
        )
        return AssistResult(votes=votes, hits=hits, rule_notes=rule_notes, missing_information=missing)

    def assist(self, ticket: Ticket) -> TicketAssistResponse:
        result = self.analyze(ticket)
        order = self._orders.get(ticket.order_number)
        candidates = [] if ticket.order_number else self._orders.find_by_name(ticket.customer_name)

        suggestion = AssistSuggestion(
            **{
                key: FieldSuggestion(value=v.value, confidence=v.confidence, source=v.source)
                for key, v in result.votes.items()
                if key in FIELDS
            }
        )
        similar = [
            SimilarCase(
                text=h.case.text,
                count=h.case.count,
                similarity=h.similarity,
                category=h.top_label("category"),
                priority=h.top_label("priority"),
                handling_type=h.top_label("handling_type"),
                assigned_team=h.top_label("assigned_team"),
                faq_id=h.top_label("faq_id"),
                notes=list(h.case.notes.keys())[:3],
            )
            for h in result.hits[:5]
        ]
        logger.info(
            "assist: ticket_id=%s similar=%d rules=%d missing=%d",
            ticket.ticket_id,
            len(result.hits),
            len(result.rule_notes),
            len(result.missing_information),
        )
        return TicketAssistResponse(
            ticket_id=ticket.ticket_id,
            suggestion=suggestion,
            basis_rows=sum(h.case.count for h in result.hits),
            similar_cases=similar,
            rule_notes=[RuleNoteOut(field=n.field, value=n.value, reason=n.reason) for n in result.rule_notes],
            missing_information=result.missing_information,
            order=_order_out(order) if order else None,
            order_candidates=[_order_out(o) for o in candidates],
            faq_candidates=self._faq_candidates(ticket, result),
        )

    def _faq_candidates(self, ticket: Ticket, result: AssistResult) -> list[FaqCandidate]:
        shares: dict[str, float] = {}
        total = 0.0
        for hit in result.hits:
            counts = hit.case.labels.get("faq_id") or {}
            n_total = sum(counts.values()) or 1
            weight = hit.similarity**3
            for faq_id, n in counts.items():
                if faq_id:
                    shares[faq_id] = shares.get(faq_id, 0.0) + weight * n / n_total
            total += weight
        ranked = [kv for kv in sorted(shares.items(), key=lambda kv: -kv[1]) if total and kv[1] / total >= 0.2][:3]
        out: list[FaqCandidate] = []
        for faq_id, score in ranked:
            doc = self._faqs.get(faq_id)
            if doc is None:
                continue
            answer = _extract_answer(str(doc.get("body") or ""))
            out.append(
                FaqCandidate(
                    faq_id=faq_id,
                    title=str(doc.get("title") or ""),
                    answer=answer,
                    completion_policy=doc.get("completion_policy"),
                    share=round(score / total, 3) if total else None,
                    reply_text=render_reply(ticket, answer, self._signature) if answer else None,
                )
            )
        return out
