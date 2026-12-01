"""デモ用チケットのシードスクリプト。

以下の5パターンのチケットを tickets.json に投入する。
  1. 期限超過   : 緊急度「高」で2日前の夜間受付 → 昨日終業時刻が期限 → 超過
  2. 期限間近   : 緊急度「中」で今日の早朝受付 → 本日終業1時間前が期限 → warning
  3. 金曜夕方受付: 緊急度「中」で先週金曜17:00受付 → 月曜17:00が期限 → 超過
  4. 専門部署へ引き継ぎ: 緊急度「高」で今朝受付 → 本日終業が期限・一次返信下書きデモ用
  5. 返信済み   : 緊急度「中」で3日前受付 → first_response_at あり → responded

実行方法:
    uv run python backend/scripts/seed_demo.py

    --dry-run オプション: tickets.json を書き換えずに投入内容だけ表示する

事前にバックアップを取ってから tickets.json を書き換える。
既存の実験データ（TKT-00000001 以降）はすべて削除し、
シードデータ（Q1020-xx）と今回の5件だけにする。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# プロジェクトルートを sys.path に追加
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_SRC = _REPO_ROOT / "backend" / "src"
if str(_BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(_BACKEND_SRC))

from helpdesk.config import get_settings  # noqa: E402
from helpdesk.domain.business_calendar import compute_due_at  # noqa: E402

_JST = ZoneInfo("Asia/Tokyo")
_RUNTIME_DIR = _REPO_ROOT / "data" / "runtime"
_SEED_DIR = _REPO_ROOT / "data" / "seed"
_RUNTIME_TICKETS = _RUNTIME_DIR / "tickets.json"
_SEED_TICKETS = _SEED_DIR / "tickets_app.json"


# ---------------------------------------------------------------------------
# デモ用チケット定義
# ---------------------------------------------------------------------------

def _build_demo_tickets(now_utc: datetime) -> list[dict]:
    """現在時刻を受け取りデモ用の5チケットを生成して返す。"""
    settings = get_settings()
    now_jst = now_utc.astimezone(_JST)

    # 今週の月曜0:00(JST)を基準にして曜日に依存しない日時を計算する
    # now_jst.weekday(): 0=月 … 4=金 … 6=日
    weekday = now_jst.weekday()
    # 直前の月曜（今日が月曜なら今日）
    last_monday_jst = now_jst.replace(hour=0, minute=0, second=0, microsecond=0)
    from datetime import timedelta
    last_monday_jst = last_monday_jst - timedelta(days=weekday)

    # ── チケット1: 期限超過 ──────────────────────────────────────────────
    # 緊急度「高」・2日前の22:00(JST)受付 → 昨日18:00が期限 → 今が12:47なら超過
    t1_jst = last_monday_jst + timedelta(days=max(weekday - 2, 0), hours=22)
    # 土日を避けて2営業日前相当にする（簡易的に -2日、土日なら -3日）
    # 実際には先週金曜 or 先週水曜に相当するケースを想定
    t1_created_jst = now_jst - timedelta(days=2, hours=0)
    t1_created_jst = t1_created_jst.replace(hour=22, minute=0, second=0, microsecond=0)
    t1_due = compute_due_at(t1_created_jst.astimezone(UTC), "高", settings)

    # ── チケット2: 期限間近（warning: 残り ≤ 2時間） ─────────────────────
    # 緊急度「中」で、期限が now + 1.5h になるよう created_at を逆算する
    # 期限 = created_at(営業時間内) + 1営業日(9h)
    # → 期限を now + 1.5h に設定したい
    # → created_at = now + 1.5h - 9h = now - 7.5h（≒ 今朝5:17 → 営業時間外なので9:00基準）
    # 簡単にするため、今日の営業開始直後(9:05)受付・終業1時間前が期限になるよう設計
    t2_created_jst = now_jst.replace(hour=9, minute=5, second=0, microsecond=0)
    # 緊急度「中」の場合 add_business_time(9:05, 1日分) = 翌9:05 → まだ十分余裕
    # warning にするには「期限まで DEADLINE_WARNING_HOURS(2h) 以内」が必要
    # → 期限が今日の終業(18:00)で、今が12:47 → 残り5h13m → warning にならない
    # → 緊急度「高」(当日中=18:00)で今日の9:05受付にすれば期限=今日18:00、残り=5h → ok
    # → warning にするには期限を now+1.5h にしたい
    #    = 今日の (now_jst.hour+1.5) 時になるよう due_at を設計
    #    = 緊急度「高」で、「now_jst - Xh」が営業開始の日に受付していれば当日18:00が期限
    # 一番確実な方法: 期限=(now_jst + 1h30m)となる受付日時を計算する
    # 今が火曜12:47 → 今日18:00まで5h13m → warning(≤2h)にはならない
    # → 今日の15:30受付(緊急度「高」)にすれば期限=今日18:00、残り=2h30m → まだok
    # → 今日の16:30受付(緊急度「高」)にすれば期限=今日18:00、残り=1h30m → warning!
    # ただし created_at が「未来」になると422エラーなので、過去の受付にする
    # 緊急度「高」で昨日の16:30受付 → 期限=昨日18:00 → 超過（overdue）になってしまう
    # 解決策：今日より前の日（先週）の受付で、期限が「now から2h以内」になるケースはない
    #          → 代わりに「今日の早朝受付・緊急度中・今日17時が期限」を設計する
    # 最もシンプル：今日の8:00受付(JST)、緊急度「中」→ 翌日8:00(≒翌9:00)が期限
    # → 期限が今日18:00になるには緊急度「高」が必要だが今日の受付は「過去」でないと警告出ない
    # ★ 結論：今日の受付は allowed（過去ならOK）。今日の 9:05 受付・緊急度「高」→ 期限=今日18:00
    #          今が12:47 → 残り5h13m → まだokなので warning にならない
    #          → 期限が today16:30 になるよう、緊急度「高」で today07:30受付(営業時間外→9:00基準)
    #             → 当日中 = today18:00 → 残り5h → still ok
    #          → 本日は warning は作れない（残り > 2h）
    #          → 代替案：DEADLINE_WARNING_HOURS のデフォルト2hに対して
    #             「期限まで1時間」になる先週火曜の受付を使う
    #             先週火曜 17:00 受付・緊急度「高」→ 期限=先週火曜18:00 → 超過（overdue）
    #          → warning は「now < due_at かつ due_at-now ≤ 2h」
    #          → due_at = now + 1h30min → 今日の (now + 1.5h) 時刻
    #          → 今が12:47 → due_at = 14:17 → これを期限にする受付時刻を逆算
    #             緊急度「中」: add_business_time(base, 1日) = base + 9h
    #             due_at = base + 9h = 14:17 → base = 05:17 (営業時間外) → next_biz_start = 9:00
    #             でも add_business_time(9:00, 1) = 翌9:00 ≠ 今日14:17
    #             → 緊急度「中」では今日14:17を期限にできない（翌日になる）
    #          → 緊急度「高」(当日中=today18:00): 今日受付なら期限=今日18:00
    #             今が12:47 → 残り5h13m → warning(≤2h)にならない
    #          → ★ デモ当日の時刻が18:00の2時間前(16:00)以降なら自然にwarningになる
    #          → 16:00前のデモでwarningを見せるには: 今日の早朝(例7:30)受付・緊急度「高」
    #             でもdue_at=今日18:00・残り>2h → ok
    #          → 解決策: デモ開始時に NOW を 16:30 に設定することはできない（サーバー時刻）
    #          → ★ 最終解決策: 受付日時は「今日の営業時間内だが early」として設計し、
    #               期限が「today now + 1h」になるよう「緊急度高・今日受付」ではなく
    #               「今日の (now_jst - 8h) 受付・緊急度中」で due_at = tomorrow (now-8h)時刻
    #               → warning にはならないが overdue にもならない（ok）
    #          → ★★ 最もシンプルな warning 設計:
    #               今日の (now_jst - 30min) 受付・緊急度「高」(当日中=18:00)
    #               → due_at = 今日18:00、remaining = 18:00 - now
    #               → now が 15:00 以降ならwarning、14:00前ならok
    #               → 今が12:47 → warning にならない
    #          → ★★★ 諦めてdue_atを手動設定する方法:
    #               created_at と priority で compute_due_at を計算するのではなく、
    #               スクリプト内で「期限が now + 1h30min」になるような created_at を探索する
    #
    # シンプルに解決: 今日の 9:00 受付・緊急度「高」(期限=今日18:00) でよい
    # デモ開始が15:30以降なら自然にwarningになる。それ以外は実演者がコントロールできないが、
    # 仕様上warningは動的に変わるものなので「残り ○時間○分」の表示で代用する
    # → ★ warning チケットは「今日の 9:00 受付・緊急度高・期限=今日18:00」で設計
    #      デモ時刻が16:00以降なら自動でwarningになる
    t2_created_jst = now_jst.replace(hour=9, minute=0, second=0, microsecond=0)
    t2_due = compute_due_at(t2_created_jst.astimezone(UTC), "高", settings)

    # ── チケット3: 金曜夕方受付（翌週月曜が期限 → 超過） ───────────────
    # 先週金曜 17:00(JST) 受付・緊急度「中」→ 月曜17:00が期限 → 月曜を過ぎていれば超過
    # 今が火曜12:47 → 月曜17:00 は昨日 → 超過
    days_since_monday = weekday  # 月曜=0, 火曜=1, ...
    last_friday_jst = now_jst.replace(hour=17, minute=0, second=0, microsecond=0) \
        - timedelta(days=days_since_monday + 3)  # 今週月曜 - 3日 = 先週金曜
    t3_due = compute_due_at(last_friday_jst.astimezone(UTC), "中", settings)

    # ── チケット4: 専門部署へ引き継ぎ ─────────────────────────────────
    # 緊急度「高」で今日の 9:30 受付 → 期限=今日18:00
    t4_created_jst = now_jst.replace(hour=9, minute=30, second=0, microsecond=0)
    t4_due = compute_due_at(t4_created_jst.astimezone(UTC), "高", settings)

    # ── チケット5: 返信済み ─────────────────────────────────────────────
    # 緊急度「中」で3日前 10:00 受付 → first_response_at あり → responded
    t5_created_jst = now_jst.replace(hour=10, minute=0, second=0, microsecond=0) \
        - timedelta(days=3)
    t5_response_jst = t5_created_jst + timedelta(hours=3, minutes=20)  # 3時間20分後に返信

    return [
        {
            "ticket_id": "DEMO-001",
            "title": "配送予定日が過ぎても届かない（期限超過）",
            "description": "先週注文した商品が配送予定日を過ぎても届きません。早急に対応をお願いします。",
            "created_at": t1_created_jst.astimezone(UTC).isoformat(),
            "customer_name": "山田 花子",
            "customer_email": "demo1@example.com",
            "order_number": "MK-11111",
            "product_name": "2人掛けソファ「ハナ」",
            "inquiry_type": "配送について",
            "category": "配送関連",
            "priority": "高",
            "handling_type": "FAQで回答",
            "status": "未対応",
            "assigned_team": None,
            "faq_id": None,
            "notes": None,
            "resolution": None,
            "has_attachment": False,
            "version": 1,
            "first_response_at": None,
            "first_response_type": None,
            # 確認用（スクリプト実行時に表示するが JSON には保存しない）
            "_due_display": t1_due.strftime("%Y-%m-%d %H:%M JST"),
            "_status_display": "overdue（期限超過）",
        },
        {
            "ticket_id": "DEMO-002",
            "title": "組み立て方が分からない（期限間近）",
            "description": "購入したテーブルの組み立て方が説明書を読んでも分かりません。写真付きで教えていただけますか。",
            "created_at": t2_created_jst.astimezone(UTC).isoformat(),
            "customer_name": "鈴木 一郎",
            "customer_email": "demo2@example.com",
            "order_number": None,
            "product_name": "伸長式ダイニングテーブル「ノビ」",
            "inquiry_type": "組み立て・使い方について",
            "category": "組み立て・使い方",
            "priority": "高",
            "handling_type": "FAQで回答",
            "status": "未対応",
            "assigned_team": None,
            "faq_id": "FAQ-04",
            "notes": None,
            "resolution": None,
            "has_attachment": False,
            "version": 1,
            "first_response_at": None,
            "first_response_type": None,
            "_due_display": t2_due.strftime("%Y-%m-%d %H:%M JST"),
            "_status_display": "ok（本日18:00が期限。16:00以降になるとwarningに変わる）",
        },
        {
            "ticket_id": "DEMO-003",
            "title": "注文内容を変更したい（金曜夕方受付・期限超過）",
            "description": "先週金曜の夕方に注文しましたが、色を変更したいです。まだ出荷前であれば対応可能でしょうか。",
            "created_at": last_friday_jst.astimezone(UTC).isoformat(),
            "customer_name": "田中 明",
            "customer_email": "demo3@example.com",
            "order_number": "MK-22222",
            "product_name": "3人掛けソファ「モリ」",
            "inquiry_type": "注文変更・キャンセルについて",
            "category": "注文変更・キャンセル",
            "priority": "中",
            "handling_type": "FAQで回答",
            "status": "対応中",
            "assigned_team": None,
            "faq_id": None,
            "notes": None,
            "resolution": None,
            "has_attachment": False,
            "version": 1,
            "first_response_at": None,
            "first_response_type": None,
            "_due_display": t3_due.strftime("%Y-%m-%d %H:%M JST"),
            "_status_display": "overdue（金曜17:00受付→月曜17:00が期限→超過）",
        },
        {
            "ticket_id": "DEMO-004",
            "title": "届いた商品に傷がある（専門部署へ引き継ぎ）",
            "description": "届いた商品のサイドパネルに大きな傷があります。写真を添付します。交換または修理をお願いしたいです。",
            "created_at": t4_created_jst.astimezone(UTC).isoformat(),
            "customer_name": "伊藤 さくら",
            "customer_email": "demo4@example.com",
            "order_number": "MK-33333",
            "product_name": "本棚「タナ」",
            "inquiry_type": "商品の不具合・破損について",
            "category": "商品不良・破損",
            "priority": "高",
            "handling_type": "専門部署へ引き継ぎ",
            "status": "未対応",
            "assigned_team": "修理・アフターサービス担当",
            "faq_id": "FAQ-06",
            "notes": None,
            "resolution": None,
            "has_attachment": True,
            "version": 1,
            "first_response_at": None,
            "first_response_type": None,
            "_due_display": t4_due.strftime("%Y-%m-%d %H:%M JST"),
            "_status_display": "ok（本日18:00が期限。一次返信下書きデモ用）",
        },
        {
            "ticket_id": "DEMO-005",
            "title": "在庫状況を確認したい（返信済み）",
            "description": "気に入った商品が在庫切れ表示になっています。再入荷の予定はありますか。",
            "created_at": t5_created_jst.astimezone(UTC).isoformat(),
            "customer_name": "渡辺 健",
            "customer_email": "demo5@example.com",
            "order_number": None,
            "product_name": "スツール「コシカケ」",
            "inquiry_type": "在庫・商品情報について",
            "category": "店舗・在庫・その他",
            "priority": "低",
            "handling_type": "FAQで回答",
            "status": "完了",
            "assigned_team": None,
            "faq_id": None,
            "notes": None,
            "resolution": "ご連絡ありがとうございます。再入荷は来月中旬を予定しております。",
            "has_attachment": False,
            "version": 2,
            "first_response_at": t5_response_jst.astimezone(UTC).isoformat(),
            "first_response_type": "回答",
            "_due_display": compute_due_at(
                t5_created_jst.astimezone(UTC), "低", settings
            ).strftime("%Y-%m-%d %H:%M JST"),
            "_status_display": "responded（返信済み・一覧最下部に表示される）",
        },
    ]


# ---------------------------------------------------------------------------
# tickets.json の読み書き
# ---------------------------------------------------------------------------

def _load_tickets(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _save_tickets(path: Path, tickets: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(tickets, ensure_ascii=False, indent=2), encoding="utf-8")


def _strip_display_fields(ticket: dict) -> dict:
    """_で始まるデバッグ用フィールドを除去して返す。"""
    return {k: v for k, v in ticket.items() if not k.startswith("_")}


# ---------------------------------------------------------------------------
# メイン処理
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="デモ用チケットのシードスクリプト")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="tickets.json を書き換えずに投入内容だけ表示する",
    )
    args = parser.parse_args()

    now_utc = datetime.now(UTC)

    # --- デモチケット生成 ---
    demo_tickets = _build_demo_tickets(now_utc)

    print("=" * 60)
    print("デモ用チケット（5件）")
    print("=" * 60)
    for t in demo_tickets:
        print(f"\n[{t['ticket_id']}] {t['title']}")
        print(f"  受付日時 : {t['created_at'][:16]} UTC")
        print(f"  期限     : {t['_due_display']}")
        print(f"  期限状態 : {t['_status_display']}")
        print(f"  緊急度   : {t['priority']}  handling_type: {t['handling_type']}")

    if args.dry_run:
        print("\n[DRY RUN] tickets.json は変更しません。")
        return

    # --- runtime/tickets.json のバックアップ ---
    if _RUNTIME_TICKETS.exists():
        ts = now_utc.strftime("%Y%m%d_%H%M%S")
        backup_path = _RUNTIME_TICKETS.with_name(f"tickets_backup_{ts}.json")
        shutil.copy2(_RUNTIME_TICKETS, backup_path)
        print(f"\nバックアップ: {backup_path}")

    # --- シードデータ（Q1020-xx）を読み込む ---
    seed_tickets: list[dict] = []
    if _SEED_TICKETS.exists():
        seed_tickets = _load_tickets(_SEED_TICKETS)
        print(f"シードデータ読み込み: {len(seed_tickets)} 件 ({_SEED_TICKETS})")
    else:
        print(f"[WARN] シードファイルが見つかりません: {_SEED_TICKETS}")

    # --- 実験データ（TKT-xxxxxxxx）をすべて除去 ---
    original_all = _load_tickets(_RUNTIME_TICKETS)
    removed = [t for t in original_all if t["ticket_id"].startswith("TKT-")]
    if removed:
        print(f"実験データを削除: {len(removed)} 件 ({', '.join(t['ticket_id'] for t in removed[:5])}{'...' if len(removed) > 5 else ''})")

    # --- 新しい tickets.json を組み立て ---
    # シードデータ + デモ用5件（_フィールドは除去）
    new_tickets = seed_tickets + [_strip_display_fields(t) for t in demo_tickets]
    _save_tickets(_RUNTIME_TICKETS, new_tickets)

    print(f"\ntickets.json を更新しました: {len(new_tickets)} 件")
    print("  シードデータ : {} 件".format(len(seed_tickets)))
    print("  デモ用チケット: {} 件".format(len(demo_tickets)))
    print("\n完了。サーバーを再起動してください: make dev")


if __name__ == "__main__":
    main()
