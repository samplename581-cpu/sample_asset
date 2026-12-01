"""import_case_history.py — 過去の問い合わせ管理シートと注文管理システムを Seed JSON へ変換する。

業務観察（Day2）で受け取った次の業務ツールを、アプリが読める形にする。

- 過去分の問い合わせ管理シート（月ごとの Excel、8〜11月分）
    → data/seed/case_history.json（判定の「前例」。類似事例からの判定提案に使う）
- 注文管理システム（研修用サンプル HTML）
    → data/seed/orders.json（注文番号・配送状況・配送予定日の照会に使う）

個人情報の扱い（ゲート G2）:
- case_history.json には お客様名・メールアドレス・注文番号・受付番号を入れない。
  「問い合わせ内容（要約）」ごとに、判定結果の件数だけを集計して保存する。
- orders.json は研修用の架空データ。お名前は「注文番号が未記入の問い合わせで候補を探す」
  ためだけに使い、LLM・ログには渡さない。電話番号は元データの時点で伏せ字。

Usage (sample_asset/ ディレクトリで実行):
    uv run python backend/scripts/import_case_history.py cases <過去分の問い合わせ管理シートのフォルダ>
    uv run python backend/scripts/import_case_history.py orders <注文管理システム.html>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import openpyxl

_BASE_DIR = Path(__file__).resolve().parent.parent.parent  # sample_asset/
DEFAULT_SEED_DIR = _BASE_DIR / "data" / "seed"
EMPTY_MARK = "—"

LABEL_COLUMNS = {
    "category": "カテゴリ",
    "priority": "緊急度",
    "handling_type": "対応区分",
    "assigned_team": "担当",
    "faq_id": "FAQ番号",
}


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == EMPTY_MARK:
        return None
    return text


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as tf:
        tf.write(text)
        temp_name = tf.name
    os.replace(temp_name, path)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# 過去の問い合わせ管理シート → case_history.json
# ---------------------------------------------------------------------------


def read_sheet_rows(path: Path) -> list[dict[str, Any]]:
    """管理シート1ファイルを読み、見出し名 → 値 の辞書のリストを返す（見出し行は自動検出）。"""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        header: list[str] | None = None
        rows: list[dict[str, Any]] = []
        for raw in ws.iter_rows(values_only=True):
            if header is None:
                if raw and "受付番号" in [str(v).strip() if v is not None else "" for v in raw]:
                    header = [str(v).strip() if v is not None else "" for v in raw]
                continue
            if not raw or _clean(raw[0]) is None:
                continue
            rows.append(dict(zip(header, raw, strict=False)))
        if header is None:
            raise ValueError(f"見出し行（受付番号）が見つかりません: {path.name}")
        return rows
    finally:
        wb.close()


def build_case_history(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """行を「問い合わせ内容（要約）」ごとに集計する。個人情報の列は読み捨てる。"""
    grouped: dict[str, dict[str, Any]] = {}
    label_counts: dict[str, dict[str, Counter[str]]] = defaultdict(lambda: defaultdict(Counter))
    note_counts: dict[str, Counter[str]] = defaultdict(Counter)
    product_counts: dict[str, Counter[str]] = defaultdict(Counter)
    month_counts: dict[str, Counter[str]] = defaultdict(Counter)

    for row in rows:
        text = _clean(row.get("問い合わせ内容（要約）"))
        if text is None:
            continue
        entry = grouped.setdefault(text, {"text": text, "count": 0})
        entry["count"] += 1
        for key, column in LABEL_COLUMNS.items():
            value = _clean(row.get(column))
            label_counts[text][key][value if value is not None else ""] += 1
        note = _clean(row.get("備考"))
        if note is not None:
            note_counts[text][note] += 1
        product = _clean(row.get("商品名"))
        if product is not None:
            product_counts[text][product] += 1
        received = row.get("受付日時")
        if isinstance(received, datetime):
            month_counts[text][received.strftime("%Y-%m")] += 1

    cases: list[dict[str, Any]] = []
    for text, entry in grouped.items():
        cases.append(
            {
                "text": text,
                "count": entry["count"],
                "labels": {
                    key: dict(counter.most_common()) for key, counter in label_counts[text].items()
                },
                "notes": dict(note_counts[text].most_common(5)),
                "products": dict(product_counts[text].most_common(5)),
                "months": dict(sorted(month_counts[text].items())),
            }
        )
    cases.sort(key=lambda c: (-int(c["count"]), str(c["text"])))
    return cases


def build_stats(rows: list[dict[str, Any]], open_hours: tuple[int, int] = (9, 18)) -> dict[str, Any]:
    """発表・評価で使う全体の傾向（件数のみ。個人情報は含まない）。"""
    hours: Counter[int] = Counter()
    days: Counter[str] = Counter()
    for row in rows:
        received = row.get("受付日時")
        if isinstance(received, datetime):
            hours[received.hour] += 1
            days[received.strftime("%Y-%m-%d")] += 1
    total = sum(hours.values())
    outside = sum(n for h, n in hours.items() if not open_hours[0] <= h < open_hours[1])
    no_order = sum(1 for row in rows if _clean(row.get("注文番号")) is None)
    not_in_faq = sum(1 for row in rows if "FAQにない" in (_clean(row.get("備考")) or ""))
    return {
        "total_rows": len(rows),
        "days": len(days),
        "avg_per_day": round(len(rows) / len(days), 1) if days else None,
        "arrivals_by_hour": {str(h): hours[h] for h in sorted(hours)},
        "outside_business_hours_rate": round(outside / total, 3) if total else None,
        "no_order_number_rate": round(no_order / len(rows), 3) if rows else None,
        "not_in_faq_rate": round(not_in_faq / len(rows), 3) if rows else None,
    }


def run_cases(source_dir: Path, seed_dir: Path) -> int:
    files = sorted(p for p in source_dir.glob("*.xlsx") if not p.name.startswith("~$"))
    if not files:
        print(f"xlsx が見つかりません: {source_dir}", file=sys.stderr)
        return 2
    rows: list[dict[str, Any]] = []
    for path in files:
        rows.extend(read_sheet_rows(path))
    payload = {
        "meta": {
            "description": "過去の問い合わせ管理シートを『問い合わせ内容（要約）』ごとに集計した前例データ。"
            "個人情報（お客様名・メールアドレス・注文番号・受付番号）は含まない。",
            "source_files": [{"name": p.name, "sha256": _sha256(p)} for p in files],
            "stats": build_stats(rows),
        },
        "cases": build_case_history(rows),
    }
    out = seed_dir / "case_history.json"
    _atomic_write_json(out, payload)
    print(f"cases: {len(payload['cases'])} entries from {len(rows)} rows -> {out}")
    return 0


# ---------------------------------------------------------------------------
# 注文管理システム（HTML サンプル）→ orders.json
# ---------------------------------------------------------------------------

_ORDERS_BLOCK = re.compile(r"const\s+ORDERS\s*=\s*(\[.*?\]);", re.DOTALL)
_JS_KEY = re.compile(r"(?<=[{,\s])([A-Za-z_][A-Za-z0-9_]*)\s*:")
_JS_SINGLE_QUOTED = re.compile(r"'([^'\\]*)'")

_ORDER_FIELDS = {
    "no": "order_number",
    "date": "ordered_on",
    "name": "customer_name",
    "kana": "customer_kana",
    "item": "product_name",
    "code": "product_code",
    "color": "color",
    "qty": "quantity",
    "channel": "channel",
    "ship": "shipping_status",
    "plan": "delivery_date",
    "setup": "assembly",
    "hist": "history",
}


def parse_orders_html(html: str, year: int = 2026) -> list[dict[str, Any]]:
    """注文管理システムの HTML から ORDERS 配列を取り出して正規化する。"""
    match = _ORDERS_BLOCK.search(html)
    if match is None:
        raise ValueError("ORDERS 配列が見つかりません")
    js = match.group(1)
    js = _JS_SINGLE_QUOTED.sub(lambda m: json.dumps(m.group(1), ensure_ascii=False), js)
    js = _JS_KEY.sub(r'"\1":', js)
    js = re.sub(r",\s*([}\]])", r"\1", js)  # 末尾カンマ
    raw_orders: list[dict[str, Any]] = json.loads(js)

    orders: list[dict[str, Any]] = []
    for raw in raw_orders:
        order = {new: raw.get(old) for old, new in _ORDER_FIELDS.items()}
        for key in ("ordered_on", "delivery_date"):
            value = order.get(key)
            if isinstance(value, str) and re.fullmatch(r"\d{1,2}/\d{1,2}", value):
                month, day = (int(v) for v in value.split("/"))
                order[key] = f"{year:04d}-{month:02d}-{day:02d}"
        orders.append(order)
    orders.sort(key=lambda o: str(o["order_number"]))
    return orders


def run_orders(html_path: Path, seed_dir: Path) -> int:
    orders = parse_orders_html(html_path.read_text(encoding="utf-8"))
    payload = {
        "meta": {
            "description": "研修用の注文管理システム（サンプル画面）の注文データ。架空の会社・架空のお客様。",
            "source_file": {"name": html_path.name, "sha256": _sha256(html_path)},
        },
        "orders": orders,
    }
    out = seed_dir / "orders.json"
    _atomic_write_json(out, payload)
    print(f"orders: {len(orders)} entries -> {out}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_cases = sub.add_parser("cases", help="過去の管理シートから case_history.json を作る")
    p_cases.add_argument("source_dir", type=Path)
    p_orders = sub.add_parser("orders", help="注文管理システム HTML から orders.json を作る")
    p_orders.add_argument("html_path", type=Path)
    for p in (p_cases, p_orders):
        p.add_argument("--seed-dir", type=Path, default=DEFAULT_SEED_DIR)
    args = parser.parse_args(argv)
    if args.command == "cases":
        return run_cases(args.source_dir, args.seed_dir)
    return run_orders(args.html_path, args.seed_dir)


if __name__ == "__main__":
    raise SystemExit(main())
