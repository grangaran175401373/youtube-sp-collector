from __future__ import annotations

import logging
import time
from typing import Any, Callable

from src.clients.gemini_client import GeminiClient
from src.clients.sharepoint_client import SharePointClient
from src.models import AnalyzeSummary, AppConfig


ProgressCallback = Callable[[int, int, str], None]


class AnalyzerService:
    """SharePoint 上の未分析動画を Gemini API で分析し、結果を書き戻すサービス."""

    def __init__(
        self,
        config: AppConfig,
        gemini_client: GeminiClient,
        sharepoint_client: SharePointClient,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self.gemini_client = gemini_client
        self.sharepoint_client = sharepoint_client
        self.logger = logger or logging.getLogger(__name__)

    def run(
        self,
        limit: int = 15,
        include_errors: bool = False,
        dry_run: bool = False,
        delay_seconds: float = 4.0,
        on_progress: ProgressCallback | None = None,
    ) -> AnalyzeSummary:
        """未分析動画を最大 limit 件まで分析し、SharePoint リストを更新する."""
        summary = AnalyzeSummary()
        category_candidates = list(self.config.categories.keys())

        targets = self.sharepoint_client.list_unanalyzed_video_items(
            limit=limit,
            include_errors=include_errors,
        )
        summary.target_count = len(targets)

        if not targets:
            self.logger.info("AI分析対象の動画（未分析）は0件でした。")
            return summary

        self.logger.info(
            "AI分析開始: 対象=%d 件 (model=%s, dry_run=%s, include_errors=%s)",
            len(targets),
            self.gemini_client.model,
            dry_run,
            include_errors,
        )

        total = len(targets)
        for idx, item in enumerate(targets, start=1):
            item_id = str(item.get("item_id", ""))
            title = str(item.get("title", ""))
            channel_name = str(item.get("channel_name", ""))
            description = str(item.get("description", ""))
            existing_category = str(item.get("category", ""))

            if on_progress:
                on_progress(idx, total, title)

            try:
                result = self.gemini_client.analyze_video(
                    title=title,
                    channel_name=channel_name,
                    description=description,
                    category_candidates=category_candidates,
                    existing_category=existing_category,
                )

                if not dry_run:
                    update_fields: dict[str, Any] = {
                        "Summary": result.summary,
                        "Keywords": result.keywords,
                        "Category": result.category,
                        "Importance": result.importance,
                        "BusinessInsight": result.business_insight,
                        "ProcessStatus": "分析済み",
                    }
                    self.sharepoint_client.update_video_analysis(item_id, update_fields)

                summary.analyzed_count += 1
                summary.results.append(
                    {
                        "status": "分析予定(Dry-Run)" if dry_run else "分析済み",
                        "item_id": item_id,
                        "video_id": item.get("video_id", ""),
                        "channel_name": channel_name,
                        "title": title,
                        "video_url": item.get("video_url", ""),
                        "importance": result.importance,
                        "category": result.category,
                        "keywords": result.keywords,
                        "summary": result.summary,
                        "business_insight": result.business_insight,
                    }
                )
                self.logger.info(
                    "%sAI分析成功 (%d/%d): [重要度:%s][%s] %s",
                    "[DRY-RUN] " if dry_run else "",
                    idx,
                    total,
                    result.importance,
                    result.category,
                    title,
                )
            except Exception as exc:
                summary.error_count += 1
                err_msg = f"AI分析失敗 ({item_id} / {title}): {exc}"
                summary.errors.append(err_msg)
                summary.results.append(
                    {
                        "status": "分析エラー",
                        "item_id": item_id,
                        "video_id": item.get("video_id", ""),
                        "channel_name": channel_name,
                        "title": title,
                        "video_url": item.get("video_url", ""),
                        "importance": "",
                        "category": existing_category,
                        "keywords": "",
                        "summary": str(exc),
                        "business_insight": "",
                    }
                )
                self.logger.exception(err_msg)

                if not dry_run and item_id:
                    try:
                        self.sharepoint_client.update_video_analysis(
                            item_id,
                            {"ProcessStatus": "分析エラー"},
                        )
                    except Exception as status_exc:
                        self.logger.warning(
                            "ProcessStatus=分析エラー の書き戻しにも失敗しました (%s): %s",
                            item_id,
                            status_exc,
                        )

            # 無料枠レート制限対策としてリクエスト間に待機を入れる
            if delay_seconds > 0 and idx < total:
                time.sleep(delay_seconds)

        return summary
