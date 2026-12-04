from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

FIELDS = ("category", "priority", "handling_type", "assigned_team", "faq_id")

HANDOFF = "専門部署へ引き継ぎ"
FAQ_ANSWER = "FAQで回答"
TEAM_DESK = "窓口担当"
TEAM_DELIVERY = "配送センター担当"
TEAM_REPAIR = "修理・アフターサービス担当"

_HIGH_PRIORITY_KEYWORDS = (
    "使えない", "使えません", "ケガ", "怪我", "危ない", "危険", "子ども", "子供",
    "届かない", "届きません", "過ぎても",
)  # fmt: skip
_DATE_CHANGE_WORDS = ("変更", "早め", "早く", "遅らせ", "延期", "日程")

INQUIRY_TYPE_TO_CATEGORY = {
    "配送について": "配送関連",
    "商品の傷・不具合": "商品不良・破損",
    "組み立て・使い方": "組み立て・使い方",
    "注文の変更・キャンセル": "注文変更・キャンセル",
    "店舗・在庫": "店舗・在庫・その他",
}

_STRIP = re.compile(r"[\s、。，．,.!?！？「」『』（）()・\-ー〜~]+")


def normalize(text: str) -> str:
    return _STRIP.sub("", unicodedata.normalize("NFKC", text)).lower()


def ngrams(text: str, sizes: Sequence[int] = (2, 3)) -> Counter[str]:
    norm = normalize(text)
    grams: Counter[str] = Counter()
    for n in sizes:
        if len(norm) < n:
            if norm:
                grams[norm] += 1
            continue
        for i in range(len(norm) - n + 1):
            grams[norm[i : i + n]] += 1
    return grams


@dataclass(frozen=True)
class CaseRecord:
    text: str
    count: int
    labels: Mapping[str, Mapping[str, int]]
    notes: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class SimilarHit:
    case: CaseRecord
    similarity: float

    def top_label(self, key: str) -> str | None:
        counts = self.case.labels.get(key) or {}
        best = max(counts.items(), key=lambda kv: kv[1], default=None)
        if best is None or not best[0]:
            return None
        return best[0]


class CaseIndex:
    def __init__(self, cases: Iterable[CaseRecord]) -> None:
        self.cases: list[CaseRecord] = list(cases)
        doc_freq: Counter[str] = Counter()
        grams_list = [ngrams(c.text) for c in self.cases]
        for grams in grams_list:
            doc_freq.update(grams.keys())
        n_docs = max(len(self.cases), 1)
        self._idf = {g: math.log((1 + n_docs) / (1 + df)) + 1.0 for g, df in doc_freq.items()}
        self._vectors = [self._weigh(g) for g in grams_list]
        self.total_rows = sum(c.count for c in self.cases)

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> CaseIndex:
        cases = [
            CaseRecord(
                text=str(raw["text"]),
                count=int(raw.get("count", 1)),
                labels={k: dict(v) for k, v in (raw.get("labels") or {}).items()},
                notes=dict(raw.get("notes") or {}),
            )
            for raw in payload.get("cases", [])
        ]
        return cls(cases)

    def _weigh(self, grams: Counter[str]) -> dict[str, float]:
        vec = {g: tf * self._idf.get(g, 1.0) for g, tf in grams.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {g: v / norm for g, v in vec.items()}

    def search(
        self, text: str, top_k: int = 8, min_similarity: float = 0.2, exclude_text: str | None = None
    ) -> list[SimilarHit]:
        query = self._weigh(ngrams(text))
        hits: list[SimilarHit] = []
        for case, vec in zip(self.cases, self._vectors, strict=True):
            if exclude_text is not None and case.text == exclude_text:
                continue
            sim = sum(w * vec.get(g, 0.0) for g, w in query.items())
            if sim >= min_similarity:
                hits.append(SimilarHit(case=case, similarity=round(min(sim, 1.0), 4)))
        hits.sort(key=lambda h: (-h.similarity, -h.case.count, h.case.text))
        return hits[:top_k]


@dataclass
class FieldVote:
    value: str
    confidence: float
    source: str


@dataclass
class RuleNote:
    field: str
    value: str
    reason: str


@dataclass
class AssistResult:
    votes: dict[str, FieldVote]
    hits: list[SimilarHit]
    rule_notes: list[RuleNote]
    missing_information: list[str]


def vote(hits: Sequence[SimilarHit]) -> dict[str, FieldVote]:
    result: dict[str, FieldVote] = {}
    for key in FIELDS:
        scores: dict[str, float] = {}
        for hit in hits:
            counts = hit.case.labels.get(key) or {}
            total = sum(counts.values())
            if total == 0:
                continue
            weight = hit.similarity**3
            for value, n in counts.items():
                scores[value] = scores.get(value, 0.0) + weight * n / total
        if not scores:
            continue
        best, best_score = max(scores.items(), key=lambda kv: kv[1])
        if not best:
            continue
        total_score = sum(scores.values())
        result[key] = FieldVote(
            value=best, confidence=round(best_score / total_score, 3), source="過去事例"
        )
    return result


def _days_until(target: str | None, base: date) -> int | None:
    if not target:
        return None
    try:
        return (date.fromisoformat(target) - base).days
    except ValueError:
        return None


@dataclass(frozen=True)
class CategoryRule:
    name: str
    keywords: tuple[str, ...]
    team: str


def _stem(word: str) -> str:
    norm = normalize(word)
    return norm[:-1] if len(norm) >= 3 and norm[-1] in "くむるうつす" else norm


def keyword_category(description: str, rules: Sequence[CategoryRule]) -> tuple[CategoryRule, list[str]] | None:
    norm = normalize(description)
    scored = [(rule, [k for k in rule.keywords if k and _stem(k) in norm]) for rule in rules]
    scored = [(r, ws) for r, ws in scored if ws]
    if not scored:
        return None
    scored.sort(key=lambda x: -len(x[1]))
    if len(scored) > 1 and len(scored[0][1]) == len(scored[1][1]):
        return None
    return scored[0]


def _apply_rules_core(
    votes: dict[str, FieldVote],
    description: str,
    received_on: date,
    order: Mapping[str, Any] | None,
    category_rules: Sequence[CategoryRule] = (),
    best_similarity: float | None = None,
) -> list[RuleNote]:
    notes: list[RuleNote] = []

    def set_value(key: str, value: str, reason: str) -> None:
        current = votes.get(key)
        if current is not None and current.value == value:
            if "分類基準表" not in current.source:
                current.source = f"{current.source}＋分類基準表"
            notes.append(RuleNote(field=key, value=value, reason=reason))
            return
        votes[key] = FieldVote(value=value, confidence=1.0, source="分類基準表")
        notes.append(RuleNote(field=key, value=value, reason=reason))

    weak = best_similarity is None or best_similarity < 0.5 or (
        "category" in votes and votes["category"].confidence < 0.7
    )
    matched = keyword_category(description, category_rules) if weak else None
    if matched is not None:
        rule, words = matched
        if votes.get("category") is None or votes["category"].value != rule.name:
            set_value("category", rule.name, f"「{'」「'.join(words)}」は分類基準表で「{rule.name}」の見分けるキーワード")
            if rule.name == "商品不良・破損":
                set_value("handling_type", HANDOFF, "商品不良・破損は修理・アフターサービス担当へ引き継ぐ（分類基準表の対応先）")
                set_value("assigned_team", TEAM_REPAIR, "分類基準表の対応先")
                set_value("priority", "中", "分類基準表：小さな傷・ぐらつき・きしみは「中」")
                votes.pop("faq_id", None)
                set_value("faq_id", "FAQ-06", "FAQ-06：傷や破損の写真を送っていただき、修理担当から連絡")
            elif rule.team == TEAM_DESK:
                votes.pop("faq_id", None)
                set_value("handling_type", FAQ_ANSWER, f"「{rule.name}」は分類基準表の対応先が窓口担当（FAQで回答）")
                set_value("assigned_team", TEAM_DESK, "分類基準表の対応先")

    category = votes["category"].value if "category" in votes else None
    norm_desc = normalize(description)

    hit_words = [w for w in _HIGH_PRIORITY_KEYWORDS if normalize(w) in norm_desc]
    if hit_words:
        set_value(
            "priority",
            "高",
            f"内容に「{'」「'.join(hit_words)}」があるため（分類基準表：破損して使えない・"
            "ケガのおそれ・予定日を過ぎても届かない は「高」）",
        )

    if order is None:
        return notes

    status = str(order.get("shipping_status") or "")
    days = _days_until(order.get("delivery_date"), received_on)
    shipped = status in ("配送中", "配達完了")

    is_date_change = any(w in description for w in _DATE_CHANGE_WORDS)
    if category == "配送関連" and status == "出荷前" and days is not None and is_date_change:
        if days <= 2:
            set_value(
                "priority",
                "高",
                f"配送予定日（{order.get('delivery_date')}）まで{max(days, 0)}日のため"
                "（分類基準表：配送予定日まで2日以内の日程変更は「高」）",
            )
        if days < 3:
            set_value(
                "handling_type",
                HANDOFF,
                "配送予定日の3日前を過ぎているため（FAQ-04：それ以降の変更は配送センターから連絡）",
            )
            set_value("assigned_team", TEAM_DELIVERY, "配送予定日の3日前を過ぎた変更は配送センター担当")

    if category == "注文変更・キャンセル":
        if shipped:
            set_value(
                "handling_type",
                HANDOFF,
                f"注文管理システムで「{status}」のため（分類基準表：出荷後の変更・キャンセルは配送センター）",
            )
            set_value("assigned_team", TEAM_DELIVERY, "出荷後の変更・キャンセルは配送センター担当")
        elif status == "出荷前":
            notes.append(
                RuleNote(
                    field="handling_type",
                    value=votes["handling_type"].value if "handling_type" in votes else FAQ_ANSWER,
                    reason="注文管理システムで「出荷前」のため、窓口で変更・キャンセルできます（FAQ-10／FAQ-11）",
                )
            )
    return notes


_ORDER_RELATED = ("配送関連", "商品不良・破損", "注文変更・キャンセル")


def apply_rules(
    votes: dict[str, FieldVote],
    description: str,
    received_on: date,
    order: Mapping[str, Any] | None,
    category_rules: Sequence[CategoryRule] = (),
    best_similarity: float | None = None,
) -> list[RuleNote]:
    notes = _apply_rules_core(votes, description, received_on, order, category_rules, best_similarity)
    _align_team(votes, notes, category_rules)
    return notes


def _align_team(votes: dict[str, FieldVote], notes: list[RuleNote], category_rules: Sequence[CategoryRule]) -> None:
    handling = votes["handling_type"].value if "handling_type" in votes else None
    team = votes["assigned_team"].value if "assigned_team" in votes else None
    category = votes["category"].value if "category" in votes else None
    if handling == HANDOFF and team in (None, TEAM_DESK):
        rule = next((r for r in category_rules if r.name == category), None)
        target = rule.team if rule and rule.team and rule.team != TEAM_DESK else TEAM_REPAIR if category == "商品不良・破損" else TEAM_DELIVERY
        votes["assigned_team"] = FieldVote(value=target, confidence=1.0, source="分類基準表")
        notes.append(RuleNote(field="assigned_team", value=target,
                              reason=f"専門部署へ引き継ぐため、分類基準表の対応先（{target}）を担当にしました"))
    elif handling == FAQ_ANSWER and team not in (None, TEAM_DESK):
        votes["assigned_team"] = FieldVote(value=TEAM_DESK, confidence=1.0, source="分類基準表")
        notes.append(RuleNote(field="assigned_team", value=TEAM_DESK, reason="FAQで回答する件は窓口担当が対応します"))


def detect_missing_information(
    *,
    category: str | None,
    inquiry_type: str | None,
    order_number: str | None,
    order_found: bool,
    order_candidates: int,
    has_attachment: bool,
    best_similarity: float | None,
) -> list[str]:
    missing: list[str] = []
    needs_order = category is None or category in _ORDER_RELATED
    if not order_number and needs_order:
        if order_candidates:
            missing.append(
                f"注文番号が未記入です。お名前が一致する注文が{order_candidates}件あります（下の注文情報で確認してください）"
            )
        else:
            missing.append("注文番号が未記入です。お客様に注文番号を確認してください")
    elif order_number and not order_found:
        missing.append("注文番号が注文管理システムに見つかりません。番号の誤りがないかお客様に確認してください")
    if category == "商品不良・破損" and not has_attachment:
        missing.append("傷・破損の写真がありません（FAQ-06：写真を送っていただくよう案内）")
    expected = INQUIRY_TYPE_TO_CATEGORY.get(inquiry_type or "")
    if category and expected and expected != category:
        missing.append(
            f"お客様が選んだ種類（{inquiry_type}）と内容の分類案（{category}）が違います。本文で判断してください"
        )
    if best_similarity is None:
        missing.append("過去に似た問い合わせがありません。分類基準表で判断し、備考に理由を残してください")
    return missing
