"""evaluate_assist.py — 判定の案（類似事例＋分類基準表）が、人の判定とどれくらい一致するかを測る。

評価基準（fde_bob_kit の evaluation-criteria.md「C. AI 品質」）の「判定の一致率」を出す。

評価は 2 種類:
1. 過去事例の交差検証（leave-one-pattern-out）
   過去 4 か月の管理シートの「問い合わせ内容（要約）」1 パターンずつを、
   そのパターンを除いた残りだけで予測し、そのパターンで多数派だった判定と比べる。
   → 「初めて見る言い回しの問い合わせ」でどれくらい当たるか。件数で重み付けする。
2. 判定済みの管理シート（正解ラベル付き）
   assets のテンプレート（10/20 分）や、業務観察で受け取った 11/19 分など、
   担当者が判定済みの行を入力し、注文情報も使ったうえで判定と比べる。

Usage (sample_asset/ ディレクトリで実行):
    uv run python backend/scripts/evaluate_assist.py [判定済みの管理シート.xlsx ...] [--out docs/fde/ai_quality.md]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_SCRIPT_DIR = Path(__file__).resolve().parent
_BASE_DIR = _SCRIPT_DIR.parent.parent
sys.path.insert(0, str(_SCRIPT_DIR.parent / "src"))
sys.path.insert(0, str(_SCRIPT_DIR))

from helpdesk.api.faq import load_faq_documents  # noqa: E402
from helpdesk.domain.assist import (  # noqa: E402
    FIELDS,
    CaseIndex,
    CategoryRule,  # noqa: E402
    apply_rules,
    vote,
)
from helpdesk.domain.models import Ticket  # noqa: E402
from helpdesk.services.assist_service import (  # noqa: E402
    AssistService,
    OrderBook,
    load_case_index,
    load_category_rules,
)
from import_case_history import build_case_history, read_sheet_rows  # noqa: E402

LABEL = {
    "category": "カテゴリ",
    "priority": "緊急度",
    "handling_type": "対応区分",
    "assigned_team": "担当",
    "faq_id": "FAQ番号",
}
COLUMN = {"category": "カテゴリ", "priority": "緊急度", "handling_type": "対応区分", "assigned_team": "担当", "faq_id": "FAQ番号"}


def _majority(labels: dict[str, int]) -> str:
    return max(labels.items(), key=lambda kv: kv[1])[0] if labels else ""


def _predict(index: CaseIndex, text: str, rules: list[CategoryRule], exclude: str | None = None) -> dict[str, str]:
    hits = index.search(text, exclude_text=exclude)
    votes = vote(hits)
    apply_rules(
        votes, text, datetime.now(UTC).date(), None,
        category_rules=rules, best_similarity=hits[0].similarity if hits else None,
    )  # fmt: skip
    return {k: votes[k].value for k in votes}


def temporal_split(history_dir: Path, rules: list[CategoryRule], test_month: str = "2026-11") -> dict[str, Any]:
    """test_month より前の月だけを前例にして、test_month の問い合わせを予測する（現実に近い評価）。"""
    rows: list[dict[str, Any]] = []
    for path in sorted(history_dir.glob("*.xlsx")):
        rows.extend(read_sheet_rows(path))

    def month(r: dict[str, Any]) -> str:
        v = r.get("受付日時")
        return v.strftime("%Y-%m") if isinstance(v, datetime) else ""

    train = [r for r in rows if month(r) < test_month]
    test = [r for r in rows if month(r) == test_month]
    index = CaseIndex.from_payload({"cases": build_case_history(train)})
    seen = {c.text for c in index.cases}
    cache: dict[str, dict[str, str]] = {}
    hit: Counter[str] = Counter()
    n: Counter[str] = Counter()
    unseen = 0
    for r in test:
        text = str(r.get("問い合わせ内容（要約）") or "")
        if text not in cache:
            cache[text] = _predict(index, text, rules)
        unseen += text not in seen
        for key in FIELDS:
            truth = str(r.get(COLUMN[key]) or "")
            n[key] += 1
            hit[key] += cache[text].get(key, "") == truth
    return {
        "train_rows": len(train),
        "test_rows": len(test),
        "unseen_text_rate": round(unseen / len(test), 3) if test else None,
        "accuracy": {k: round(hit[k] / n[k], 3) if n[k] else None for k in FIELDS},
    }


def leave_one_pattern_out(index: CaseIndex, rules: list[CategoryRule]) -> dict[str, Any]:
    hit: Counter[str] = Counter()
    total = 0
    no_suggestion = Counter[str]()
    for case in index.cases:
        votes = _predict(index, case.text, rules, exclude=case.text)
        total += case.count
        for key in FIELDS:
            truth = _majority(dict(case.labels.get(key) or {}))
            pred = votes.get(key, "")
            if key not in votes:
                no_suggestion[key] += case.count
            if pred == truth:
                hit[key] += case.count
    return {
        "patterns": len(index.cases),
        "rows": total,
        "accuracy": {k: round(hit[k] / total, 3) for k in FIELDS},
        "no_suggestion_rate": {k: round(no_suggestion[k] / total, 3) for k in FIELDS},
    }


def _ticket_from_row(row: dict[str, Any]) -> Ticket:
    received = row.get("受付日時")
    if isinstance(received, str):
        received = datetime.fromisoformat(received.replace("/", "-"))
    if not isinstance(received, datetime):
        received = datetime.now(UTC)
    if received.tzinfo is None:
        from zoneinfo import ZoneInfo

        received = received.replace(tzinfo=ZoneInfo("Asia/Tokyo"))

    def clean(v: Any) -> str | None:
        return None if v is None or str(v).strip() in ("", "—") else str(v).strip()

    return Ticket(
        ticket_id=str(row["受付番号"]),
        title="評価用",
        description=str(row["問い合わせ内容（要約）"]),
        created_at=received,
        customer_name=clean(row.get("お客様名")) or "評価用",
        order_number=clean(row.get("注文番号")),
        product_name=clean(row.get("商品名")),
        status="未対応",
        has_attachment="写真" in str(row.get("備考") or ""),
    )


def labeled_sheets(service: AssistService, paths: list[Path]) -> dict[str, Any]:
    hit: Counter[str] = Counter()
    n: Counter[str] = Counter()
    misses: list[dict[str, str]] = []
    for path in paths:
        for row in read_sheet_rows(path):
            if not row.get("カテゴリ"):
                continue  # 未判定の行は正解がない
            ticket = _ticket_from_row(row)
            result = service.analyze(ticket)
            for key in FIELDS:
                truth = str(row.get(COLUMN[key]) or "")
                if key == "faq_id" and not truth:
                    continue
                pred = result.votes[key].value if key in result.votes else ""
                n[key] += 1
                if pred == truth:
                    hit[key] += 1
                else:
                    misses.append(
                        {"file": path.name, "text": ticket.description, "field": LABEL[key], "truth": truth, "pred": pred or "（案なし）"}
                    )
    return {
        "rows": max(n.values()) if n else 0,
        "accuracy": {k: (round(hit[k] / n[k], 3) if n[k] else None) for k in FIELDS},
        "counts": {k: f"{hit[k]}/{n[k]}" for k in FIELDS},
        "misses": misses,
    }


def to_markdown(
    loo: dict[str, Any], labeled: dict[str, Any] | None, stats: dict[str, Any], temporal: dict[str, Any] | None
) -> str:
    pct = lambda v: "—" if v is None else f"{v * 100:.0f}%"  # noqa: E731
    lines = [
        "# 判定の案の精度（自動生成）",
        "",
        f"生成日時: {datetime.now(UTC).astimezone().strftime('%Y-%m-%d %H:%M')}　／　"
        "生成コマンド: `uv run python backend/scripts/evaluate_assist.py <判定済みの管理シート...> "
        "--history-dir <過去分の問い合わせ管理シートのフォルダ>`（業務観察で受け取ったファイルを指定）",
        "",
        "判定の案は LLM を使わず、過去 4 か月の管理シート（前例）と分類基準表のルールで作る。"
        "案は担当者が確認して確定する（自動では確定しない）。",
        "",
    ]
    if temporal:
        lines += [
            "## 1. 翌月の問い合わせでの一致率（8〜10 月を前例にして 11 月を予測）",
            "",
            f"前例 {temporal['train_rows']} 件で、11 月の {temporal['test_rows']} 件を予測し、担当者の判定と比べた"
            f"（11 月の内容のうち、前例にまったく同じ言い回しがなかった割合: {pct(temporal['unseen_text_rate'])}）。"
            "FAQ番号は空欄の行（FAQ なし）も正解として比べている。",
            "",
            "| 項目 | 一致率 |",
            "|---|---|",
        ]
        for k in FIELDS:
            lines.append(f"| {LABEL[k]} | {pct(temporal['accuracy'][k])} |")
        lines.append("")
    lines += [
        "## 2. 初めて見る言い回しでの一致率（leave-one-pattern-out、厳しめの評価）",
        "",
        f"過去の管理シート {loo['rows']} 件（内容のパターン {loo['patterns']} 種類）で、"
        "1 パターンずつ『そのパターンを除いた前例』だけで予測し、担当者の判定（多数派）と比べた。件数で重み付け。",
        "",
        "| 項目 | 一致率 | 案を出さなかった割合 |",
        "|---|---|---|",
    ]
    for k in FIELDS:
        lines.append(f"| {LABEL[k]} | {pct(loo['accuracy'][k])} | {pct(loo['no_suggestion_rate'][k])} |")
    if labeled:
        lines += [
            "",
            "## 3. 判定済みの管理シートでの一致率（注文情報も使用）",
            "",
            f"担当者が判定済みの {labeled['rows']} 件（FAQ番号は記入がある行だけ）。",
            "",
            "| 項目 | 一致率 | 件数 |",
            "|---|---|---|",
        ]
        for k in FIELDS:
            lines.append(f"| {LABEL[k]} | {pct(labeled['accuracy'][k])} | {labeled['counts'][k]} |")
        if labeled["misses"]:
            lines += ["", "### 外れた例（改善の材料）", "", "| ファイル | 内容 | 項目 | 担当者の判定 | 案 |", "|---|---|---|---|---|"]
            for m in labeled["misses"]:
                lines.append(f"| {m['file']} | {m['text']} | {m['field']} | {m['truth']} | {m['pred']} |")
    lines += [
        "",
        "## 4. 前例データから分かったこと（件数のみ。個人情報は含まない）",
        "",
        f"- 1 日あたりの問い合わせ: 平均 {stats.get('avg_per_day')} 件（{stats.get('days')} 日分、{stats.get('total_rows')} 件）",
        f"- 窓口の営業時間（9〜18 時）の外に届いた割合: {pct(stats.get('outside_business_hours_rate'))}"
        " → 夜間・早朝の問い合わせは翌朝まで待つ。朝いちばんに『期限が近い順』で着手できることが FRT 短縮の鍵",
        f"- 注文番号の記入がない割合: {pct(stats.get('no_order_number_rate'))}"
        " → 注文管理システムでお名前から探す手間が発生（アプリではお名前が一致する注文を自動で表示）",
        f"- 備考に『FAQにない』と書かれた割合: {pct(stats.get('not_in_faq_rate'))} → FAQ 追加の候補",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("sheets", nargs="*", type=Path, help="判定済みの管理シート（xlsx）")
    parser.add_argument("--seed-dir", type=Path, default=_BASE_DIR / "data" / "seed")
    parser.add_argument("--out", type=Path, default=_BASE_DIR / "docs" / "fde" / "ai_quality.md")
    parser.add_argument("--history-dir", type=Path, help="過去分の管理シートのフォルダ（月別の評価に使う）")
    args = parser.parse_args()

    index = load_case_index(args.seed_dir / "case_history.json")
    payload = json.loads((args.seed_dir / "case_history.json").read_text(encoding="utf-8"))
    rules = load_category_rules(args.seed_dir / "masters.json")
    service = AssistService(
        case_index=index,
        order_book=OrderBook.load(args.seed_dir / "orders.json"),
        faq_documents=load_faq_documents(str(args.seed_dir)),
        signature="お客様窓口",
        category_rules=rules,
    )
    sheets = args.sheets or [_BASE_DIR / "assets" / "source" / "business_tools" / "inquiry_management.xlsx"]
    loo = leave_one_pattern_out(index, rules)
    labeled = labeled_sheets(service, sheets)
    temporal = temporal_split(args.history_dir, rules) if args.history_dir else None
    md = to_markdown(loo, labeled, payload.get("meta", {}).get("stats", {}), temporal)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(md, encoding="utf-8")
    print(json.dumps({"temporal": temporal, "leave_one_pattern_out": loo, "labeled": {k: v for k, v in labeled.items() if k != "misses"}}, ensure_ascii=False, indent=2))
    print(f"-> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
