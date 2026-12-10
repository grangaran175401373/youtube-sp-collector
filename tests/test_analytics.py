from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.services.analytics_service import (
    build_analytics_report,
    export_videos_csv_bytes,
    render_markdown_report,
)


def _sample_items() -> list[dict[str, str]]:
    return [
        {
            "item_id": "1",
            "video_id": "v1",
            "title": "AIエージェント最前線",
            "video_url": "https://www.youtube.com/watch?v=v1",
            "channel_name": "PIVOT 公式チャンネル",
            "published_at": "2026-12-09T10:00:00Z",
            "fetched_at": "2026-12-10T02:00:00Z",
            "category": "AI・生成AI, ビジネス・業務効率化",
            "process_status": "分析済み",
            "importance": "高",
            "keywords": "AIエージェント, 生成AI, DX",
            "summary": "・要点1\n・要点2\n・要点3",
            "business_insight": "社内業務へ導入可能。",
            "thumbnail_url": "https://i.ytimg.com/vi/v1/hqdefault.jpg",
        },
        {
            "item_id": "2",
            "video_id": "v2",
            "title": "クラウド内製化の戦略",
            "video_url": "https://www.youtube.com/watch?v=v2",
            "channel_name": "NewsPicks",
            "published_at": "2026-12-05T10:00:00Z",
            "fetched_at": "2026-12-06T02:00:00Z",
            "category": "テクノロジー・IT",
            "process_status": "分析済み",
            "importance": "中",
            "keywords": "クラウド, DX, 内製化",
            "summary": "・クラウド移行の解説",
            "business_insight": "ITコスト削減の参考。",
            "thumbnail_url": "https://i.ytimg.com/vi/v2/hqdefault.jpg",
        },
        {
            "item_id": "3",
            "video_id": "v3",
            "title": "未分析の過去動画",
            "video_url": "https://www.youtube.com/watch?v=v3",
            "channel_name": "PIVOT 公式チャンネル",
            "published_at": "2026-11-20T10:00:00Z",
            "fetched_at": "2026-11-23T02:00:00Z",
            "category": "AI・生成AI",
            "process_status": "未分析",
            "importance": "",
            "keywords": "",
            "summary": "",
            "business_insight": "",
            "thumbnail_url": "https://i.ytimg.com/vi/v3/hqdefault.jpg",
        },
    ]


def test_build_analytics_report_aggregates_counts_and_rankings() -> None:
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
    analytics = build_analytics_report(_sample_items(), now=now)

    assert analytics["total_count"] == 3
    assert analytics["analyzed_count"] == 2
    assert analytics["unanalyzed_count"] == 1
    assert analytics["analyzed_rate"] == 66.7
    assert analytics["recent_7d_count"] == 2
    assert analytics["importance_counts"]["高"] == 1
    assert analytics["importance_counts"]["中"] == 1
    assert analytics["channel_stats"][0]["channel_name"] == "PIVOT 公式チャンネル"
    assert analytics["channel_stats"][0]["total"] == 2
    assert analytics["channel_stats"][0]["high_importance"] == 1

    cat_map = dict(analytics["category_ranking"])
    assert cat_map["AI・生成AI"] == 2
    assert cat_map["テクノロジー・IT"] == 1

    kw_map = dict(analytics["keyword_ranking"])
    assert kw_map["DX"] == 2
    assert kw_map["AIエージェント"] == 1
    assert len(analytics["high_importance_items"]) == 1


def test_render_markdown_report_contains_sections_and_high_items() -> None:
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=timezone.utc)
    analytics = build_analytics_report(_sample_items(), now=now)
    md = render_markdown_report(analytics, generated_at=now)

    assert "# YouTube 動画トレンドレポート" in md
    assert "総動画数 | **3 件**" in md
    assert "AIエージェント最前線" in md
    assert "社内業務へ導入可能。" in md
    assert "| 1 | DX | 2 |" in md


def test_export_videos_csv_bytes_has_utf8_bom_and_headers() -> None:
    raw = export_videos_csv_bytes(_sample_items())
    assert raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    assert "公開日時,取得日時,チャンネル名,タイトル,分野,重要度" in text
    assert "AIエージェント最前線" in text


def test_sharepoint_column_formatter_jsons_are_valid() -> None:
    formatters_dir = Path(__file__).resolve().parent.parent / "sharepoint" / "formatters"
    expected_files = {
        "importance.json",
        "process_status.json",
        "category.json",
        "video_url.json",
        "thumbnail_url.json",
    }
    found_files = {p.name for p in formatters_dir.glob("*.json")}
    assert expected_files.issubset(found_files)

    for fname in expected_files:
        data = json.loads((formatters_dir / fname).read_text(encoding="utf-8"))
        assert data["$schema"] == "https://developer.microsoft.com/json-schemas/sp/v2/column-formatting.schema.json"
        assert "elmType" in data
