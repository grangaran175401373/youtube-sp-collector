from __future__ import annotations

import csv
import io
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any


CSV_COLUMNS: list[tuple[str, str]] = [
    ("published_at", "公開日時"),
    ("fetched_at", "取得日時"),
    ("channel_name", "チャンネル名"),
    ("title", "タイトル"),
    ("category", "分野"),
    ("importance", "重要度"),
    ("process_status", "処理ステータス"),
    ("keywords", "キーワード"),
    ("summary", "AI要約"),
    ("business_insight", "業務活用ポイント"),
    ("video_url", "動画URL"),
    ("video_id", "動画ID"),
    ("thumbnail_url", "サムネイルURL"),
]


def _parse_iso_dt(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _split_tags(raw: str) -> list[str]:
    if not raw:
        return []
    normalized = raw.replace("、", ",").replace("／", ",").replace("\n", ",")
    return [part.strip() for part in normalized.split(",") if part.strip()]


def build_analytics_report(
    items: list[dict[str, Any]],
    now: datetime | None = None,
    top_keywords: int = 25,
) -> dict[str, Any]:
    """SharePoint 動画アイテム一覧から分析・可視化用の集計結果を生成する."""
    ref_now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    seven_days_ago = ref_now - timedelta(days=7)

    total_count = len(items)
    status_counts = Counter((it.get("process_status") or "未分析") for it in items)
    analyzed_count = status_counts.get("分析済み", 0)
    unanalyzed_count = status_counts.get("未分析", 0)
    error_count = status_counts.get("分析エラー", 0)
    analyzed_rate = round((analyzed_count / total_count) * 100, 1) if total_count else 0.0

    importance_counts = Counter((it.get("importance") or "未設定") for it in items)
    channel_counts: Counter[str] = Counter()
    channel_high_counts: Counter[str] = Counter()
    daily_counts: Counter[str] = Counter()
    monthly_counts: Counter[str] = Counter()
    category_counts: Counter[str] = Counter()
    keyword_counts: Counter[str] = Counter()

    recent_7d_items: list[dict[str, Any]] = []
    high_importance_items: list[dict[str, Any]] = []

    for it in items:
        ch = (it.get("channel_name") or "(不明)").strip()
        channel_counts[ch] += 1

        imp = (it.get("importance") or "").strip()
        if imp == "高":
            channel_high_counts[ch] += 1
            high_importance_items.append(it)

        pub_dt = _parse_iso_dt(str(it.get("published_at", "")))
        if pub_dt is not None:
            daily_counts[pub_dt.strftime("%Y-%m-%d")] += 1
            monthly_counts[pub_dt.strftime("%Y-%m")] += 1
            if pub_dt >= seven_days_ago:
                recent_7d_items.append(it)

        for cat in _split_tags(str(it.get("category", ""))):
            category_counts[cat] += 1

        for kw in _split_tags(str(it.get("keywords", ""))):
            keyword_counts[kw] += 1

    high_importance_items.sort(key=lambda r: str(r.get("published_at", "")), reverse=True)
    recent_7d_items.sort(key=lambda r: str(r.get("published_at", "")), reverse=True)

    channel_stats = [
        {
            "channel_name": ch,
            "total": cnt,
            "high_importance": channel_high_counts.get(ch, 0),
        }
        for ch, cnt in channel_counts.most_common()
    ]

    return {
        "generated_at": ref_now.isoformat(),
        "total_count": total_count,
        "analyzed_count": analyzed_count,
        "unanalyzed_count": unanalyzed_count,
        "error_count": error_count,
        "analyzed_rate": analyzed_rate,
        "recent_7d_count": len(recent_7d_items),
        "importance_counts": {
            "高": importance_counts.get("高", 0),
            "中": importance_counts.get("中", 0),
            "低": importance_counts.get("低", 0),
            "未設定": importance_counts.get("未設定", 0),
        },
        "channel_stats": channel_stats,
        "daily_counts": dict(sorted(daily_counts.items())),
        "monthly_counts": dict(sorted(monthly_counts.items())),
        "category_ranking": category_counts.most_common(),
        "keyword_ranking": keyword_counts.most_common(top_keywords),
        "high_importance_items": high_importance_items,
        "recent_7d_items": recent_7d_items,
    }


def render_markdown_report(
    analytics: dict[str, Any],
    generated_at: datetime | None = None,
) -> str:
    """Obsidian 等のノート環境でそのまま閲覧できる Markdown トレンドレポートを生成する."""
    jst = timezone(timedelta(hours=9))
    dt = (generated_at or datetime.now(jst)).astimezone(jst)
    date_str = dt.strftime("%Y-%m-%d")
    ts_str = dt.strftime("%Y-%m-%d %H:%M JST")

    imp = analytics["importance_counts"]
    lines: list[str] = [
        "---",
        f"title: YouTube技術・ビジネス動画トレンドレポート（{date_str}）",
        f"created: {date_str}",
        "tags:",
        "  - YouTubeAPI",
        "  - トレンド分析",
        "  - GeminiAPI",
        "---",
        "",
        f"# YouTube 動画トレンドレポート（{date_str}）",
        "",
        f"> 生成日時: {ts_str}",
        "",
        "## 1. 全体サマリー",
        "",
        "| 指標 | 件数 / 値 |",
        "| :--- | :---: |",
        f"| 総動画数 | **{analytics['total_count']} 件** |",
        f"| AI分析済み | **{analytics['analyzed_count']} 件**（{analytics['analyzed_rate']}%） |",
        f"| 未分析 / 分析エラー | {analytics['unanalyzed_count']} 件 / {analytics['error_count']} 件 |",
        f"| 直近7日間の新着 | **{analytics['recent_7d_count']} 件** |",
        f"| 重要度内訳（高 / 中 / 低） | 高: **{imp['高']}** / 中: {imp['中']} / 低: {imp['低']} |",
        "",
        "## 2. チャンネル別集計",
        "",
        "| チャンネル名 | 動画数 | 重要度「高」 |",
        "| :--- | :---: | :---: |",
    ]
    for row in analytics["channel_stats"]:
        lines.append(f"| {row['channel_name']} | {row['total']} | {row['high_importance']} |")

    lines.extend(["", "## 3. 分野（Category）別ランキング", ""])
    if analytics["category_ranking"]:
        lines.extend(["| 順位 | 分野 | 件数 |", "| :---: | :--- | :---: |"])
        for idx, (cat, cnt) in enumerate(analytics["category_ranking"], start=1):
            lines.append(f"| {idx} | {cat} | {cnt} |")
    else:
        lines.append("- データなし")

    lines.extend(["", "## 4. AI抽出 頻出キーワード（上位20語）", ""])
    if analytics["keyword_ranking"]:
        lines.extend(["| 順位 | キーワード | 出現数 |", "| :---: | :--- | :---: |"])
        for idx, (kw, cnt) in enumerate(analytics["keyword_ranking"][:20], start=1):
            lines.append(f"| {idx} | {kw} | {cnt} |")
    else:
        lines.append("- （AI分析済みの動画が増えると自動で頻出キーワードが集計されます）")

    lines.extend(["", "## 5. 重要度「高」ピックアップ（必視聴ダイジェスト）", ""])
    high_items = analytics["high_importance_items"]
    if high_items:
        for it in high_items[:20]:
            pub = str(it.get("published_at", ""))[:10]
            title = str(it.get("title", "")).strip()
            url = str(it.get("video_url", "")).strip()
            ch = str(it.get("channel_name", "")).strip()
            cat = str(it.get("category", "")).strip()
            kws = str(it.get("keywords", "")).strip()
            summary = str(it.get("summary", "")).strip()
            insight = str(it.get("business_insight", "")).strip()

            title_md = f"[{title}]({url})" if url else title
            lines.append(f"### {title_md}")
            lines.append(f"- **チャンネル**: {ch} ｜ **公開日**: {pub} ｜ **分野**: {cat or '-'}")
            if kws:
                lines.append(f"- **キーワード**: {kws}")
            if summary:
                lines.append("- **AI要約**:")
                for s_line in summary.splitlines():
                    if s_line.strip():
                        lines.append(f"  {s_line.strip()}")
            if insight:
                lines.append(f"- **💡 業務活用ポイント**: {insight}")
            lines.append("")
    else:
        lines.append("- 重要度「高」と判定された動画はまだありません。")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def export_videos_csv_bytes(items: list[dict[str, Any]]) -> bytes:
    """Power BI Desktop / Excel で文字化けせず読み込める UTF-8 BOM付き CSV バイト列を返す."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([label for _, label in CSV_COLUMNS])
    for it in items:
        writer.writerow([str(it.get(key, "") or "") for key, _ in CSV_COLUMNS])
    return buf.getvalue().encode("utf-8-sig")
