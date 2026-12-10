from __future__ import annotations

import json
import logging
from typing import Any, Literal

from pydantic import BaseModel, Field
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from src.models import VideoAnalysisResult


DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
VALID_IMPORTANCE = {"高", "中", "低"}


class TransientGeminiError(RuntimeError):
    """リトライ対象の一時的な Gemini API エラー（429 / 5xx）."""


class GeminiAPIError(RuntimeError):
    """Gemini API 呼び出しエラー."""


class _VideoAnalysisSchema(BaseModel):
    """Gemini Structured Outputs 用スキーマ."""

    summary_lines: list[str] = Field(
        description="動画の要点を日本語の簡潔な箇条書き3点（各40〜80文字程度）でまとめる",
        min_length=1,
        max_length=5,
    )
    keywords: list[str] = Field(
        description="検索・トレンド分析に役立つ重要キーワードを3〜7語抽出する",
        min_length=1,
        max_length=10,
    )
    categories: list[str] = Field(
        description="提示されたカテゴリー候補から最も当てはまるものを1〜2個選ぶ（該当なしなら最も近い分野名を1つ）",
        min_length=1,
        max_length=2,
    )
    importance: Literal["高", "中", "低"] = Field(
        description=(
            "ビジネス・DX・AI活用・業務効率化の観点での重要度。"
            "高: すぐ試すべき実践ノウハウや重大な技術・市場変化 / "
            "中: 知っておくと有益な事例・トレンド / "
            "低: 一般論や限定的・優先度が低い内容"
        )
    )
    business_insight: str = Field(
        description="実務（業務効率化・AI活用・マーケティング・経営改善等）にどう活かせるかを日本語で2〜3文で具体的に記載する"
    )


def _is_transient_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    transient_markers = (
        "429",
        "resource_exhausted",
        "rate limit",
        "quota",
        "500",
        "502",
        "503",
        "504",
        "unavailable",
        "deadline exceeded",
        "timeout",
    )
    return any(m in msg for m in transient_markers)


def normalize_importance(value: str) -> str:
    """SharePoint Choice 列の許容値（高/中/低）へ正規化する."""
    text = (value or "").strip()
    if text in VALID_IMPORTANCE:
        return text
    lower = text.lower()
    if "高" in text or "high" in lower:
        return "高"
    if "低" in text or "low" in lower:
        return "低"
    return "中"


def format_analysis_result(
    parsed: _VideoAnalysisSchema,
    fallback_category: str = "",
) -> VideoAnalysisResult:
    """スキーマ出力を SharePoint 保存用データクラスへ整形する."""
    clean_lines = [
        line.strip().lstrip("・-•*0123456789. ")
        for line in parsed.summary_lines
        if line and line.strip()
    ][:3]
    summary_text = "\n".join(f"・{line}" for line in clean_lines) if clean_lines else "・要約を生成できませんでした。"

    clean_keywords = list(dict.fromkeys(kw.strip() for kw in parsed.keywords if kw and kw.strip()))[:8]
    keywords_text = ", ".join(clean_keywords)

    clean_cats = list(dict.fromkeys(c.strip() for c in parsed.categories if c and c.strip()))[:2]
    category_text = ", ".join(clean_cats) if clean_cats else (fallback_category or "その他")
    category_text = category_text[:255]

    importance = normalize_importance(parsed.importance)
    insight = (parsed.business_insight or "").strip()

    return VideoAnalysisResult(
        summary=summary_text,
        keywords=keywords_text,
        category=category_text,
        importance=importance,
        business_insight=insight,
    )


def build_analysis_prompt(
    title: str,
    channel_name: str,
    description: str,
    category_candidates: list[str],
    existing_category: str = "",
) -> str:
    """動画メタデータから Gemini 向け分析プロンプトを構築する."""
    desc_trimmed = (description or "").strip()[:2500]
    cats_text = "、".join(category_candidates) if category_candidates else "AI・生成AI、テクノロジー・IT、ビジネス・業務効率化"
    existing_note = f"\n- 既存の自動判定分野: {existing_category}" if existing_category else ""

    return (
        "あなたは企業のDX推進・生成AI活用・経営改善を支援する情報キュレーターです。\n"
        "以下のYouTube動画情報（タイトル・チャンネル名・概要欄）を分析し、指定されたJSONスキーマに従って日本語で回答してください。\n"
        "概要欄が短い・情報が少ない場合でも、タイトルから読み取れる範囲で誠実に分析し、推測の飛躍や事実の捏造は避けてください。\n\n"
        f"- チャンネル名: {channel_name}\n"
        f"- 動画タイトル: {title}{existing_note}\n"
        f"- 分野候補: {cats_text}\n"
        f"- 概要欄:\n{desc_trimmed or '（概要欄なし）'}\n"
    )


class GeminiClient:
    """google-genai SDK を用いた YouTube 動画メタデータ分析クライアント."""

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_GEMINI_MODEL,
        client: Any | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = (model or DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
        self.logger = logger or logging.getLogger(__name__)
        self._client = client

        if self._client is None:
            if not self.api_key:
                raise ValueError("GEMINI_API_KEY が設定されていません。")
            try:
                from google import genai
            except ImportError as exc:
                raise RuntimeError(
                    "google-genai パッケージが未インストールです。`pip install google-genai` を実行してください。"
                ) from exc
            self._client = genai.Client(api_key=self.api_key)

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=2, min=2, max=20),
        retry=retry_if_exception_type(TransientGeminiError),
    )
    def _generate_json(self, prompt: str) -> str:
        try:
            from google.genai import types

            config = types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=_VideoAnalysisSchema,
                temperature=0.2,
            )
        except ImportError:
            config = {
                "response_mime_type": "application/json",
                "response_schema": _VideoAnalysisSchema,
                "temperature": 0.2,
            }

        try:
            response = self._client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=config,
            )
        except Exception as exc:
            if _is_transient_error(exc):
                raise TransientGeminiError(f"Gemini API 一時エラー: {exc}") from exc
            raise GeminiAPIError(f"Gemini API 呼び出しエラー: {exc}") from exc

        text = getattr(response, "text", None)
        if not text:
            parsed_obj = getattr(response, "parsed", None)
            if parsed_obj is not None:
                if hasattr(parsed_obj, "model_dump_json"):
                    return parsed_obj.model_dump_json()
                return json.dumps(parsed_obj, ensure_ascii=False)
            raise GeminiAPIError("Gemini API から空のレスポンスが返却されました。")
        return str(text)

    def analyze_video(
        self,
        title: str,
        channel_name: str,
        description: str,
        category_candidates: list[str] | None = None,
        existing_category: str = "",
    ) -> VideoAnalysisResult:
        """動画メタデータを Gemini で分析し、構造化された分析結果を返す."""
        prompt = build_analysis_prompt(
            title=title,
            channel_name=channel_name,
            description=description,
            category_candidates=category_candidates or [],
            existing_category=existing_category,
        )
        raw_json = self._generate_json(prompt)
        try:
            parsed = _VideoAnalysisSchema.model_validate_json(raw_json)
        except Exception as exc:
            raise GeminiAPIError(f"Gemini 応答のJSONパースに失敗しました: {exc} / raw={raw_json[:200]}") from exc

        return format_analysis_result(parsed, fallback_category=existing_category)
