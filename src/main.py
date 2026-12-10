from __future__ import annotations

import argparse
import sys

from src.clients.gemini_client import GeminiClient
from src.clients.graph_auth import GraphAuthClient
from src.clients.sharepoint_client import SharePointClient
from src.clients.youtube_client import YouTubeClient
from src.config_loader import build_config_from_raw, load_config
from src.services.analyzer_service import AnalyzerService
from src.services.collector_service import CollectorService
from src.services.config_store import load_synced_raw_config
from src.utils.logger import setup_logger


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="YouTube新着動画を収集し、SharePoint Onlineリストへ登録・Gemini AI分析します。"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="SharePointへの書き込みを行わず、登録予定・分析予定の結果のみログ出力します。",
    )
    parser.add_argument(
        "--local-config-only",
        action="store_true",
        help="SharePoint上の設定ファイルを参照せず、ローカルの config.json のみを使用します。",
    )
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="動画収集後に未分析動画の Gemini AI分析を実行します（GEMINI_API_KEY 未設定時は安全にスキップ）。",
    )
    parser.add_argument(
        "--analyze-only",
        action="store_true",
        help="YouTube 動画収集をスキップし、SharePoint 上の未分析動画の Gemini AI分析のみ実行します。",
    )
    parser.add_argument(
        "--analyze-limit",
        type=int,
        default=15,
        help="1回の実行で Gemini AI分析する最大動画件数（デフォルト: 15）。",
    )
    parser.add_argument(
        "--retry-errors",
        action="store_true",
        help="ProcessStatus が「分析エラー」の動画も再分析対象に含めます。",
    )
    parser.add_argument(
        "--analyze-delay",
        type=float,
        default=4.0,
        help="Gemini API リクエスト間の待機秒数（無料枠レート制限対策、デフォルト: 4.0秒）。",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logger = setup_logger()
    logger.info("========== YouTube新着動画自動収集バッチ開始 ==========")

    try:
        base_config = load_config(require_channel_ids=False)
    except Exception as exc:
        logger.error("設定読み込みエラー: %s", exc)
        return 1

    auth_client = GraphAuthClient(
        tenant_id=base_config.azure_tenant_id,
        client_id=base_config.azure_client_id,
        client_secret=base_config.azure_client_secret,
    )
    sharepoint_client = SharePointClient(
        auth_client=auth_client,
        site_id=base_config.sharepoint_site_id,
        list_id=base_config.sharepoint_list_id,
        logger=logger,
    )

    if args.local_config_only:
        config = base_config
        logger.info("設定ソース: ローカル config.json（--local-config-only）")
    else:
        synced_raw, source = load_synced_raw_config(sharepoint_client, logger=logger)
        try:
            config = build_config_from_raw(synced_raw)
        except Exception as exc:
            logger.error("同期設定の読み込みエラー: %s", exc)
            return 1
        logger.info("設定ソース: %s（監視チャンネル数=%d）", source, len(config.channels))

    has_partial_error = False

    # 1. YouTube 新着動画収集フェーズ
    if not args.analyze_only:
        youtube_client = YouTubeClient(api_key=config.youtube_api_key, logger=logger)
        service = CollectorService(
            config=config,
            youtube_client=youtube_client,
            sharepoint_client=sharepoint_client,
            logger=logger,
        )

        try:
            summary = service.run(dry_run=args.dry_run)
        except Exception as exc:
            logger.exception("致命的なエラーにより収集バッチが中断されました: %s", exc)
            return 1

        logger.info(
            "========== 収集サマリー: 処理チャンネル=%d, 失敗チャンネル=%d, 取得=%d, 新規登録=%d, フィルタ除外=%d, スキップ=%d, エラー=%d ==========",
            summary.channels_processed,
            summary.channels_failed,
            summary.fetched_count,
            summary.created_count,
            summary.filtered_out_count,
            summary.skipped_count,
            summary.error_count,
        )
        if summary.error_count > 0:
            has_partial_error = True

    # 2. Gemini AI 分析フェーズ（--analyze または --analyze-only 指定時）
    if args.analyze or args.analyze_only:
        if not config.gemini_api_key:
            if args.analyze_only:
                logger.error("GEMINI_API_KEY が未設定のため AI分析を実行できません。")
                return 1
            logger.warning(
                "GEMINI_API_KEY が未設定のため AI分析フェーズをスキップします（収集のみ完了）。"
            )
        else:
            try:
                gemini_client = GeminiClient(
                    api_key=config.gemini_api_key,
                    model=config.gemini_model,
                    logger=logger,
                )
                analyzer = AnalyzerService(
                    config=config,
                    gemini_client=gemini_client,
                    sharepoint_client=sharepoint_client,
                    logger=logger,
                )
                analyze_summary = analyzer.run(
                    limit=max(1, args.analyze_limit),
                    include_errors=args.retry_errors,
                    dry_run=args.dry_run,
                    delay_seconds=max(0.0, args.analyze_delay),
                )
                logger.info(
                    "========== AI分析サマリー: 対象=%d, 分析完了=%d, エラー=%d ==========",
                    analyze_summary.target_count,
                    analyze_summary.analyzed_count,
                    analyze_summary.error_count,
                )
                if analyze_summary.error_count > 0:
                    has_partial_error = True
            except Exception as exc:
                logger.exception("致命的なエラーにより AI分析フェーズが中断されました: %s", exc)
                return 1

    if has_partial_error:
        logger.warning("一部エラーが発生しました。詳細は上記ログを確認してください。")
        return 2

    logger.info("========== YouTube新着動画自動収集バッチ正常終了 ==========")
    return 0


if __name__ == "__main__":
    sys.exit(main())
