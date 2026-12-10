from __future__ import annotations

import json
from unittest.mock import MagicMock

from src.clients.gemini_client import (
    GeminiAPIError,
    GeminiClient,
    build_analysis_prompt,
    normalize_importance,
)
from src.clients.sharepoint_client import SharePointClient
from src.main import parse_args
from src.models import AppConfig, VideoAnalysisResult
from src.services.analyzer_service import AnalyzerService
from src.services.video_filter import DEFAULT_CATEGORIES


def _make_config(gemini_api_key: str = "dummy-gemini-key") -> AppConfig:
    return AppConfig(
        youtube_api_key="dummy-yt-key",
        azure_tenant_id="dummy-tenant",
        azure_client_id="dummy-client",
        azure_client_secret="dummy-secret",
        sharepoint_hostname="example.sharepoint.com",
        sharepoint_site_path="/sites/Test",
        sharepoint_list_name="YouTube動画管理",
        sharepoint_site_id="site-1",
        sharepoint_list_id="list-1",
        lookback_days=7,
        max_videos_per_channel=50,
        description_max_length=5000,
        channels=[],
        categories=DEFAULT_CATEGORIES,
        default_match_target="title_only",
        gemini_api_key=gemini_api_key,
        gemini_model="gemini-3.5-flash-lite",
    )


def test_normalize_importance() -> None:
    assert normalize_importance("高") == "高"
    assert normalize_importance("中") == "中"
    assert normalize_importance("低") == "低"
    assert normalize_importance("HIGH") == "高"
    assert normalize_importance("low") == "低"
    assert normalize_importance("unknown") == "中"


def test_gemini_client_parses_structured_json() -> None:
    fake_sdk = MagicMock()
    payload = {
        "summary_lines": [
            "生成AIエージェントの導入事例を3社分解説",
            "議事録・顧客対応の自動化で月40時間削減",
            "中小企業でも無料枠から段階導入が可能",
        ],
        "keywords": ["生成AI", "AIエージェント", "業務効率化", "自動化"],
        "categories": ["AI・生成AI", "ビジネス・業務効率化"],
        "importance": "高",
        "business_insight": "定型業務の自動化テンプレートとして社内手順書作成に応用できる。",
    }
    fake_sdk.models.generate_content.return_value = MagicMock(
        text=json.dumps(payload, ensure_ascii=False)
    )

    client = GeminiClient(api_key="dummy", model="gemini-3.5-flash-lite", client=fake_sdk)
    res = client.analyze_video(
        title="生成AIエージェント活用術",
        channel_name="PIVOT 公式チャンネル",
        description="中小企業のDX事例を紹介",
        category_candidates=["AI・生成AI", "テクノロジー・IT", "ビジネス・業務効率化"],
    )

    assert res.importance == "高"
    assert res.category == "AI・生成AI, ビジネス・業務効率化"
    assert "生成AI" in res.keywords
    assert res.summary.startswith("・生成AIエージェント")
    assert res.summary.count("\n") == 2
    assert "定型業務" in res.business_insight


def test_gemini_client_raises_on_invalid_json() -> None:
    fake_sdk = MagicMock()
    fake_sdk.models.generate_content.return_value = MagicMock(text="not-json")

    client = GeminiClient(api_key="dummy", client=fake_sdk)
    try:
        client.analyze_video(title="test", channel_name="CH", description="desc")
        assert False, "GeminiAPIError が発生すべき"
    except GeminiAPIError:
        pass


def test_sharepoint_list_unanalyzed_and_patch() -> None:
    auth = MagicMock()
    auth.get_access_token.return_value = "fake-token"
    session = MagicMock()

    get_resp = MagicMock(ok=True, status_code=200, text='{"value": []}')
    get_resp.json.return_value = {
        "value": [
            {
                "id": "10",
                "fields": {
                    "Title": "古い動画",
                    "VideoId": "v_old",
                    "PublishedAt": "2026-12-01T00:00:00Z",
                    "ProcessStatus": "未分析",
                },
            },
            {
                "id": "11",
                "fields": {
                    "Title": "新しい動画",
                    "VideoId": "v_new",
                    "PublishedAt": "2026-12-09T00:00:00Z",
                    "ProcessStatus": "未分析",
                },
            },
        ]
    }
    patch_resp = MagicMock(ok=True, status_code=200, text='{"ProcessStatus": "分析済み"}')
    patch_resp.json.return_value = {"ProcessStatus": "分析済み"}
    session.request.side_effect = [get_resp, patch_resp]

    sp = SharePointClient(auth_client=auth, site_id="site-1", list_id="list-1", session=session)
    items = sp.list_unanalyzed_video_items(limit=1)
    assert len(items) == 1
    assert items[0]["item_id"] == "11"  # 新しい順

    updated = sp.update_video_analysis("11", {"ProcessStatus": "分析済み", "Importance": "高"})
    assert updated["ProcessStatus"] == "分析済み"
    patch_call = session.request.call_args_list[1]
    assert patch_call.kwargs["method"] == "PATCH"
    assert patch_call.kwargs["url"].endswith("/items/11/fields")


def test_analyzer_service_updates_success_and_isolates_failure() -> None:
    cfg = _make_config()
    sp = MagicMock(spec=SharePointClient)
    gemini = MagicMock(spec=GeminiClient)
    gemini.model = "gemini-3.5-flash-lite"

    sp.list_unanalyzed_video_items.return_value = [
        {
            "item_id": "101",
            "video_id": "v1",
            "title": "AI導入の成功事例",
            "channel_name": "PIVOT",
            "description": "概要1",
            "video_url": "https://www.youtube.com/watch?v=v1",
            "category": "AI・生成AI",
        },
        {
            "item_id": "102",
            "video_id": "v2",
            "title": "失敗する動画",
            "channel_name": "NewsPicks",
            "description": "概要2",
            "video_url": "https://www.youtube.com/watch?v=v2",
            "category": "",
        },
    ]
    gemini.analyze_video.side_effect = [
        VideoAnalysisResult(
            summary="・要点1\n・要点2\n・要点3",
            keywords="AI, DX",
            category="AI・生成AI",
            importance="高",
            business_insight="社内業務へすぐ適用可能。",
        ),
        GeminiAPIError("mock error"),
    ]

    service = AnalyzerService(config=cfg, gemini_client=gemini, sharepoint_client=sp)
    summary = service.run(limit=10, dry_run=False, delay_seconds=0.0)

    assert summary.target_count == 2
    assert summary.analyzed_count == 1
    assert summary.error_count == 1
    assert sp.update_video_analysis.call_count == 2
    first_patch = sp.update_video_analysis.call_args_list[0].args
    assert first_patch[0] == "101"
    assert first_patch[1]["ProcessStatus"] == "分析済み"
    assert first_patch[1]["Importance"] == "高"

    second_patch = sp.update_video_analysis.call_args_list[1].args
    assert second_patch[0] == "102"
    assert second_patch[1] == {"ProcessStatus": "分析エラー"}


def test_analyzer_service_dry_run_does_not_patch_sharepoint() -> None:
    cfg = _make_config()
    sp = MagicMock(spec=SharePointClient)
    gemini = MagicMock(spec=GeminiClient)
    gemini.model = "gemini-3.5-flash-lite"

    sp.list_unanalyzed_video_items.return_value = [
        {
            "item_id": "201",
            "video_id": "v3",
            "title": "クラウド自動化の未来",
            "channel_name": "TBS CROSS DIG with Bloomberg",
            "description": "概要3",
            "video_url": "https://www.youtube.com/watch?v=v3",
            "category": "テクノロジー・IT",
        }
    ]
    gemini.analyze_video.return_value = VideoAnalysisResult(
        summary="・要点A",
        keywords="クラウド, 自動化",
        category="テクノロジー・IT",
        importance="中",
        business_insight="運用負荷削減の参考になる。",
    )

    service = AnalyzerService(config=cfg, gemini_client=gemini, sharepoint_client=sp)
    summary = service.run(limit=5, dry_run=True, delay_seconds=0.0)

    assert summary.analyzed_count == 1
    assert summary.error_count == 0
    assert sp.update_video_analysis.call_count == 0
    assert summary.results[0]["status"] == "分析予定(Dry-Run)"


def test_cli_parse_args_supports_analyze_flags() -> None:
    args = parse_args(["--analyze", "--analyze-limit", "20", "--retry-errors", "--analyze-delay", "2.5"])
    assert args.analyze is True
    assert args.analyze_only is False
    assert args.analyze_limit == 20
    assert args.retry_errors is True
    assert args.analyze_delay == 2.5


def test_build_analysis_prompt_contains_metadata() -> None:
    prompt = build_analysis_prompt(
        title="テストタイトル",
        channel_name="PIVOT",
        description="テスト概要",
        category_candidates=["AI・生成AI", "テクノロジー・IT"],
        existing_category="AI・生成AI",
    )
    assert "テストタイトル" in prompt
    assert "PIVOT" in prompt
    assert "AI・生成AI" in prompt
