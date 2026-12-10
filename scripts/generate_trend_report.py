r"""SharePoint リスト「YouTube動画管理」からトレンドレポート（Markdown）および Power BI Desktop 用 CSV を生成するスクリプト.

使い方:
    .\.venv\Scripts\python.exe scripts\generate_trend_report.py
    .\.venv\Scripts\python.exe scripts\generate_trend_report.py --output-dir exports --obsidian-dir "C:\path\to\Obsidian\Folder"
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.clients.graph_auth import GraphAuthClient
from src.clients.sharepoint_client import SharePointClient
from src.config_loader import load_config
from src.services.analytics_service import (
    build_analytics_report,
    export_videos_csv_bytes,
    render_markdown_report,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="SharePoint動画一覧からトレンドレポート(Markdown)とPower BI Desktop用CSVを出力します。"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "exports",
        help="CSV・Markdownの出力先ディレクトリ（デフォルト: exports/）",
    )
    parser.add_argument(
        "--obsidian-dir",
        type=Path,
        default=None,
        help="指定すると、同じ Markdown レポートを Obsidian フォルダへもコピー出力します。",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=2000,
        help="SharePoint から取得する最大動画件数（デフォルト: 2000）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args(argv)
    cfg = load_config(PROJECT_ROOT, require_channel_ids=False)
    auth = GraphAuthClient(
        tenant_id=cfg.azure_tenant_id,
        client_id=cfg.azure_client_id,
        client_secret=cfg.azure_client_secret,
    )
    sp = SharePointClient(
        auth_client=auth,
        site_id=cfg.sharepoint_site_id,
        list_id=cfg.sharepoint_list_id,
    )

    items = sp.list_video_items(limit=max(1, args.limit))
    jst = timezone(timedelta(hours=9))
    now_jst = datetime.now(jst)
    date_tag = now_jst.strftime("%Y-%m-%d")

    analytics = build_analytics_report(items, now=now_jst)
    md_text = render_markdown_report(analytics, generated_at=now_jst)
    csv_bytes = export_videos_csv_bytes(items)

    out_dir: Path = args.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    csv_path = out_dir / "youtube_videos.csv"
    md_path = out_dir / f"trend_report_{date_tag}.md"

    csv_path.write_bytes(csv_bytes)
    md_path.write_text(md_text, encoding="utf-8")

    print(f"[OK] 総動画数: {analytics['total_count']} 件（分析済み: {analytics['analyzed_count']} 件 / 重要度高: {analytics['importance_counts']['高']} 件）")
    print(f"[OK] Power BI / Excel 用 CSV 出力: {csv_path}")
    print(f"[OK] Markdown トレンドレポート出力: {md_path}")

    if args.obsidian_dir is not None:
        args.obsidian_dir.mkdir(parents=True, exist_ok=True)
        obs_path = args.obsidian_dir / f"YouTubeトレンドレポート_{date_tag}.md"
        obs_path.write_text(md_text, encoding="utf-8")
        print(f"[OK] Obsidian レポート出力: {obs_path}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
