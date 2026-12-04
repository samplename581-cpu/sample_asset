"""過去の問い合わせ（担当者が付けた分類）を正解にして、AIの分類提案の一致率を測る。

使い方: uv run python backend/scripts/eval_classification.py --month 2026_11 --per-level 10

- 緊急度（高・中・低）ごとに同じ件数を選ぶ（低が多いので、無作為だと一致率が高く見えすぎる）。
- 答え合わせ中の問い合わせと同じ題名の過去事例は、AIに渡す参考から外す（答えを見ながら解かせない）。
- 個人情報（お客様名・メール・注文番号）は読まない・出さない。注文番号は有無だけ使う。
- watsonx を1件につき1回呼ぶ（有料）。
"""
from __future__ import annotations

import argparse
import asyncio
import random
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import openpyxl
from helpdesk.adapters.factory import create_llm
from helpdesk.api.rag import _suggestion_choices
from helpdesk.config import get_settings
from helpdesk.main import _load_rag_service
from helpdesk.services.rag_service import RagService

SOURCE_DIR = Path(__file__).resolve().parents[2] / "assets" / "source" / "inquiry_history"
# 見出し名 -> 使う項目（お客様名・メールアドレスは読まない）
COLS = {"受付番号": "id", "受付日時": "received", "注文番号": "order", "商品名": "product",
        "問い合わせ内容（要約）": "summary", "カテゴリ": "category", "緊急度": "priority",
        "対応区分": "handling", "担当": "team", "FAQ番号": "faq"}
FIELDS = ("priority", "category", "handling", "team", "faq")
SUGGEST_KEY = {"priority": "priority", "category": "category", "handling": "handling_type",
               "team": "assigned_team", "faq": "faq_id"}
DAYS = "月火水木金土日"


def read_rows(month: str) -> list[dict[str, str]]:
    ws = openpyxl.load_workbook(SOURCE_DIR / f"inquiry_history_{month}.xlsx",
                                read_only=True, data_only=True)["問い合わせ一覧"]
    rows = list(ws.iter_rows(values_only=True))
    header_idx = next(i for i, r in enumerate(rows[:10]) if r and "受付番号" in r)
    pos = {COLS[h]: j for j, h in enumerate(rows[header_idx]) if h in COLS}
    out, seen = [], set()
    for r in rows[header_idx + 1:]:
        if not r or not r[pos["id"]]:
            continue
        rec = {k: r[j] for k, j in pos.items()}
        key = (rec["product"], rec["summary"])
        if key in seen:  # 同じ題名は1件だけ（取り込み時と同じ考え方）
            continue
        seen.add(key)
        out.append(rec)
    return out


def norm(v: object) -> str | None:
    s = str(v).strip() if v is not None else ""
    return s if s and s != "—" else None


def facts(rec: dict) -> str:
    d = rec["received"]
    if not isinstance(d, datetime):
        d = datetime.fromisoformat(str(d).replace("/", "-"))
    order = "登録済み（番号は担当者が確認できる）" if norm(rec["order"]) else "未登録"
    return (f"受付日: {d:%Y/%m/%d}（{DAYS[d.weekday()]}）\n注文番号: {order}\n"
            "写真の添付: 記録なし（担当者がメールで確認する）")


def exclude_self(rag: RagService, title: str, ticket_id: str) -> None:
    """この問い合わせ自身と同じ題名の過去事例を、検索結果から外す。"""
    original = RagService._search_vector

    def patched(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        res = original(self, *args, **kwargs)
        items = [i for i in res.items
                 if i.document_id != f"past_case:{ticket_id}" and i.title.strip() != title]
        return res.model_copy(update={"items": items})

    rag._search_vector = patched.__get__(rag)  # type: ignore[method-assign]


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--month", default="2026_11")
    ap.add_argument("--per-level", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1204)
    args = ap.parse_args()

    settings = get_settings()
    rag = _load_rag_service(settings)
    if rag is None:
        sys.exit("索引が読めません（make index が必要）")
    llm = create_llm(settings)
    choices = _suggestion_choices(settings)

    by_level: dict[str, list[dict]] = defaultdict(list)
    for rec in read_rows(args.month):
        if norm(rec["priority"]) in ("高", "中", "低"):
            by_level[norm(rec["priority"])].append(rec)
    rng = random.Random(args.seed)
    sample = [r for lv in ("高", "中", "低")
              for r in rng.sample(by_level[lv], min(args.per_level, len(by_level[lv])))]

    hit: Counter[str] = Counter()
    total: Counter[str] = Counter()
    per_level: dict[str, Counter[str]] = defaultdict(Counter)
    confusion: Counter[tuple[str, str]] = Counter()
    for n, rec in enumerate(sample, 1):
        product, summary = norm(rec["product"]), norm(rec["summary"]) or ""
        title = f"{product}: {summary}" if product else summary
        query = (f"商品名: {product}\n" if product else "") + f"問い合わせ内容: {summary}"
        rag_n = RagService(embedding=rag._embedding, store=rag._store)
        exclude_self(rag_n, title, str(rec["id"]))
        try:
            res = await rag_n.draft_answer(llm=llm, query=query, top_k=5, request_id=f"eval-{n}",
                                           settings=settings, ticket_facts=facts(rec),
                                           order_registered=bool(norm(rec["order"])),
                                           allowed_values=choices)
        except Exception as exc:  # 1件の失敗で全体を止めない
            print(f"{n:>2} {rec['id']} 失敗: {exc.__class__.__name__}")
            continue
        s = res.classification_suggestion
        row = []
        for f in FIELDS:
            want, got = norm(rec[f]), (getattr(s, SUGGEST_KEY[f]) if s else None)
            if want is None:
                continue
            total[f] += 1
            # 過去の「店舗・在庫・その他」は、今は「店舗・在庫」と「その他」に分かれている
            ok = want == got or (want == "店舗・在庫・その他" and got in ("店舗・在庫", "その他"))
            hit[f] += ok
            row.append(f"{f}:{'○' if ok else '×'}({want}/{got})")
        lv = norm(rec["priority"])
        per_level[lv]["total"] += 1
        per_level[lv]["hit"] += (s is not None and s.priority == lv)
        confusion[(lv, (s.priority if s else None) or "なし")] += 1
        print(f"{n:>2} {rec['id']} " + " ".join(row), flush=True)

    print("\n== 一致率（過去の担当者の分類との一致） ==")
    for f in FIELDS:
        if total[f]:
            print(f"{f:9} {hit[f]}/{total[f]} = {hit[f] / total[f]:.0%}")
    print("\n== 緊急度の段階ごと（正解の段階 → AIが同じ段階を付けた割合） ==")
    for lv in ("高", "中", "低"):
        c = per_level[lv]
        if c["total"]:
            print(f"{lv}: {c['hit']}/{c['total']} = {c['hit'] / c['total']:.0%}")
    print("\n== 緊急度の対応表（正解 → AI） ==")
    for (want, got), c in sorted(confusion.items()):
        print(f"{want} → {got}: {c}")


if __name__ == "__main__":
    asyncio.run(main())
