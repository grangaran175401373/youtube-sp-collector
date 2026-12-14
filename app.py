from __future__ import annotations

import copy
import os
import uuid
from dataclasses import replace
from typing import Any

import pandas as pd
import streamlit as st

try:
    import streamlit.components.v2 as _st_components_v2
except Exception:
    _st_components_v2 = None

from src.clients.gemini_client import GeminiClient
from src.clients.graph_auth import GraphAuthClient
from src.clients.sharepoint_client import DuplicateVideoError, SharePointClient
from src.clients.youtube_client import YouTubeClient, extract_video_id
from src.config_loader import (
    DEFAULT_PROJECT_ROOT,
    build_config_from_raw,
    inject_secrets_to_env,
    load_config,
)
from src.models import AppConfig, ChannelConfig
from src.services.analytics_service import (
    build_analytics_report,
    export_videos_csv_bytes,
    render_markdown_report,
)
from src.services.analyzer_service import AnalyzerService
from src.services.collector_service import CollectorService
from src.services.config_store import (
    get_remote_config_path,
    load_synced_raw_config,
    save_synced_raw_config,
)
from src.services.video_filter import DEFAULT_CATEGORIES, detect_categories, evaluate_text
from src.utils.auth import (
    AUTH_STORAGE_KEY,
    DEFAULT_REMEMBER_DAYS,
    create_auth_token,
    verify_auth_token,
    verify_password,
)
from src.utils.logger import setup_logger

PROJECT_ROOT = DEFAULT_PROJECT_ROOT

MATCH_TARGET_LABELS = {
    "": "全体デフォルトに従う",
    "title_only": "タイトルのみ（推奨・ノイズ少）",
    "title_and_description": "タイトル＋概要欄",
}
DEFAULT_MATCH_LABELS = {
    "title_only": "タイトルのみ（推奨・ノイズ少）",
    "title_and_description": "タイトル＋概要欄",
}
EXCLUDE_SHORTS_LABELS = {
    "": "全体デフォルトに従う",
    "exclude": "ショート動画を除外する",
    "include": "ショート動画も含める",
}

MOBILE_FRIENDLY_CSS = """
<style>
/* iPhone / iPad タッチ操作・視認性最適化 */
.block-container {
    padding-top: 1.2rem;
    padding-bottom: 2.5rem;
    max-width: 1100px;
}
.stButton > button,
.stFormSubmitButton > button,
.stLinkButton > a {
    min-height: 44px;
    border-radius: 10px;
    font-weight: 600;
}
button[data-baseweb="tab"] {
    padding: 0.55rem 0.75rem;
    font-size: 0.95rem;
}
.video-card {
    border: 1px solid #E2E8F0;
    border-radius: 12px;
    padding: 0.85rem;
    margin-bottom: 0.75rem;
    background: #FFFFFF;
}
.badge {
    display: inline-block;
    padding: 0.15rem 0.5rem;
    border-radius: 999px;
    font-size: 0.78rem;
    font-weight: 600;
    margin-right: 0.35rem;
}
.badge-ok { background: #DCFCE7; color: #166534; }
.badge-out { background: #FEE2E2; color: #991B1B; }
.badge-cat { background: #DBEAFE; color: #1E40AF; }
.badge-imp-high { background: #FEF2F2; color: #B91C1C; border: 1px solid #FECACA; }
.badge-imp-mid { background: #FEF9C3; color: #854D0E; border: 1px solid #FEF08A; }
.badge-imp-low { background: #F1F5F9; color: #475569; border: 1px solid #CBD5E1; }
.badge-ai-done { background: #EDE9FE; color: #5B21B6; }
.ai-summary-box {
    background: #F8FAFC;
    border-left: 3px solid #6366F1;
    border-radius: 6px;
    padding: 0.6rem 0.75rem;
    margin: 0.5rem 0;
    font-size: 0.88rem;
}
@media (max-width: 768px) {
    .block-container {
        padding-left: 0.8rem;
        padding-right: 0.8rem;
        padding-top: 0.8rem;
    }
    h1, h2, h3 {
        font-size: 1.25rem !important;
    }
}
</style>
"""


def _parse_keywords(text: str) -> list[str]:
    normalized = text.replace("、", ",").replace("\n", ",")
    items = [p.strip() for p in normalized.split(",") if p.strip()]
    return list(dict.fromkeys(items))


def _bootstrap_secrets() -> None:
    """Streamlit Cloud の st.secrets を環境変数へ注入する（未設定ローカル環境でも安全）."""
    try:
        inject_secrets_to_env(st.secrets)
    except Exception:
        pass


_AUTH_STORAGE_JS = """
export default function(component) {
    const { data, setStateValue } = component;
    if (!data || !data.storageKey) {
        return;
    }

    const key = data.storageKey;
    const action = data.action || "idle";

    const readCookie = (name) => {
        try {
            const prefix = encodeURIComponent(name) + "=";
            const parts = (document.cookie || "").split(";");
            for (const raw of parts) {
                const part = raw.trim();
                if (part.startsWith(prefix)) {
                    return decodeURIComponent(part.slice(prefix.length));
                }
            }
        } catch (e) {}
        return "";
    };

    const writeCookie = (name, value, maxAgeSeconds) => {
        try {
            const secure = window.location.protocol === "https:" ? "; Secure" : "";
            document.cookie = `${encodeURIComponent(name)}=${encodeURIComponent(value)}; path=/; max-age=${maxAgeSeconds}; SameSite=Lax${secure}`;
        } catch (e) {}
    };

    const clearCookie = (name) => {
        try {
            const secure = window.location.protocol === "https:" ? "; Secure" : "";
            document.cookie = `${encodeURIComponent(name)}=; path=/; max-age=0; SameSite=Lax${secure}`;
        } catch (e) {}
    };

    const readLocal = (name) => {
        try {
            return window.localStorage.getItem(name) || "";
        } catch (e) {
            return "";
        }
    };

    const writeLocal = (name, value) => {
        try {
            window.localStorage.setItem(name, value);
        } catch (e) {}
    };

    const clearLocal = (name) => {
        try {
            window.localStorage.removeItem(name);
        } catch (e) {}
    };

    if (action === "save" && data.token) {
        const opId = data.opId || "save";
        if (window.__ytAuthLastOpId !== opId) {
            window.__ytAuthLastOpId = opId;
            const maxAge = Number(data.maxAge || 2592000);
            writeLocal(key, data.token);
            writeCookie(key, data.token, maxAge);
            setStateValue("ack", opId);
        }
        return;
    }

    if (action === "clear") {
        const opId = data.opId || "clear";
        if (window.__ytAuthLastOpId !== opId) {
            window.__ytAuthLastOpId = opId;
            clearLocal(key);
            clearCookie(key);
            setStateValue("ack", opId);
        }
        return;
    }

    if (action === "read") {
        const readId = data.opId || "read";
        if (window.__ytAuthLastReadId !== readId) {
            window.__ytAuthLastReadId = readId;
            const stored = readLocal(key) || readCookie(key) || "";
            setStateValue("stored", stored);
        }
    }
}
"""

_AUTH_STORAGE_CSS = """
:host {
    display: none !important;
    height: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
}
"""

_AUTH_STORAGE_COMPONENT = (
    _st_components_v2.component(
        "yt_auth_remember_storage",
        html="",
        css=_AUTH_STORAGE_CSS,
        js=_AUTH_STORAGE_JS,
    )
    if _st_components_v2 is not None
    else None
)


def _read_cookie_token() -> str:
    """リクエスト Cookie からログイン保持トークンを取得する."""
    try:
        cookies = st.context.cookies
        return str(cookies.get(AUTH_STORAGE_KEY, "") or "").strip()
    except Exception:
        return ""


def _sync_auth_storage(action: str, *, token: str = "", op_id: str = "") -> dict[str, Any]:
    """ブラウザの localStorage / Cookie とトークンを同期する."""
    if _AUTH_STORAGE_COMPONENT is None:
        return {}

    payload: dict[str, Any] = {
        "storageKey": AUTH_STORAGE_KEY,
        "action": action,
        "opId": op_id,
    }
    if action == "save" and token:
        payload["token"] = token
        payload["maxAge"] = DEFAULT_REMEMBER_DAYS * 86400

    result = _AUTH_STORAGE_COMPONENT(
        key="yt_auth_storage_bridge",
        data=payload,
        on_stored_change=lambda: None,
        on_ack_change=lambda: None,
    )
    return dict(result) if result else {}


def _require_login() -> bool:
    """APP_PASSWORD が設定されている場合、ログイン画面を表示して認証する."""
    expected = os.getenv("APP_PASSWORD", "").strip()
    if not expected:
        return True

    pending_op = st.session_state.get("_auth_storage_op")
    is_authenticated = st.session_state.get("authenticated") is True
    just_logged_out = st.session_state.get("_auth_just_logged_out") is True

    # 1) 認証済み: 保留中の保存・削除操作があればブラウザへ反映する
    if is_authenticated:
        if pending_op and pending_op.get("action") in ("save", "clear"):
            res = _sync_auth_storage(
                pending_op["action"],
                token=pending_op.get("token", ""),
                op_id=pending_op.get("opId", ""),
            )
            if res.get("ack") == pending_op.get("opId"):
                st.session_state.pop("_auth_storage_op", None)
        return True

    # 2) ログアウト直後: ブラウザ側の保存トークンを確実に削除する
    if pending_op and pending_op.get("action") == "clear":
        res = _sync_auth_storage("clear", op_id=pending_op.get("opId", ""))
        if res.get("ack") == pending_op.get("opId"):
            st.session_state.pop("_auth_storage_op", None)
    elif not just_logged_out:
        # 3) Cookie から最速で自動ログイン判定（ログイン画面のチラつきなし）
        cookie_token = _read_cookie_token()
        if verify_auth_token(cookie_token, expected):
            st.session_state["authenticated"] = True
            return True

        # 4) Cookie に無い場合はブラウザ localStorage 等から読み取り（iOS Safari ITP 対策）
        if not st.session_state.get("_auth_storage_checked"):
            read_op_id = st.session_state.setdefault(
                "_auth_read_op_id", f"read-{uuid.uuid4().hex[:8]}"
            )
            res = _sync_auth_storage("read", op_id=read_op_id)
            stored_token = res.get("stored")
            if stored_token is not None:
                st.session_state["_auth_storage_checked"] = True
                if verify_auth_token(str(stored_token), expected):
                    st.session_state["authenticated"] = True
                    # Cookie が期限切れだった場合も再発行して次回最速ログインを維持
                    refreshed = create_auth_token(expected, ttl_days=DEFAULT_REMEMBER_DAYS)
                    st.session_state["_auth_storage_op"] = {
                        "action": "save",
                        "token": refreshed,
                        "opId": uuid.uuid4().hex[:12],
                    }
                    st.rerun()

    st.markdown("### 🔐 YouTube 自動収集コントロールパネル")
    st.caption("iPhone / iPad / PC から安全に操作するためのログイン画面です。")

    with st.form("login_form"):
        entered = st.text_input(
            "パスワード",
            type="password",
            placeholder="パスワードを入力",
            autocomplete="current-password",
        )
        remember_me = st.checkbox(
            f"ログイン状態を記憶する（{DEFAULT_REMEMBER_DAYS}日間）",
            value=True,
            help="このブラウザに署名付き認証トークンを保存し、次回からパスワード入力を省略します（共有PCではチェックを外してください）。",
        )
        submitted = st.form_submit_button("ログイン", type="primary", width="stretch")
        if submitted:
            if verify_password(entered, expected):
                st.session_state["authenticated"] = True
                st.session_state["_auth_just_logged_out"] = False
                st.session_state["_auth_storage_checked"] = True
                op_id = uuid.uuid4().hex[:12]
                if remember_me:
                    token = create_auth_token(expected, ttl_days=DEFAULT_REMEMBER_DAYS)
                    st.session_state["_auth_storage_op"] = {
                        "action": "save",
                        "token": token,
                        "opId": op_id,
                    }
                else:
                    st.session_state["_auth_storage_op"] = {
                        "action": "clear",
                        "opId": op_id,
                    }
                st.rerun()
            else:
                st.error("パスワードが正しくありません。")
    return False


def _build_clients(cfg: AppConfig) -> tuple[YouTubeClient, SharePointClient]:
    logger = setup_logger()
    yt = YouTubeClient(api_key=cfg.youtube_api_key, logger=logger)
    auth = GraphAuthClient(
        tenant_id=cfg.azure_tenant_id,
        client_id=cfg.azure_client_id,
        client_secret=cfg.azure_client_secret,
    )
    sp = SharePointClient(
        auth_client=auth,
        site_id=cfg.sharepoint_site_id,
        list_id=cfg.sharepoint_list_id,
        logger=logger,
    )
    return yt, sp


def _load_cloud_config(force_refresh: bool = False) -> tuple[dict[str, Any], AppConfig, str]:
    """SharePoint 上の config.json を同期読み込みし、(raw, AppConfig, source) を返す."""
    base_cfg = load_config(PROJECT_ROOT, require_channel_ids=False)
    _, sp = _build_clients(base_cfg)

    if force_refresh or "synced_raw_config" not in st.session_state:
        with st.spinner("SharePoint から最新設定を同期中..."):
            raw, source = load_synced_raw_config(sp, project_root=PROJECT_ROOT, logger=setup_logger())
            st.session_state["synced_raw_config"] = raw
            st.session_state["synced_config_source"] = source

    raw_data = copy.deepcopy(st.session_state["synced_raw_config"])
    source = st.session_state.get("synced_config_source", "sharepoint")
    cfg = build_config_from_raw(raw_data, project_root=PROJECT_ROOT, require_channel_ids=False)
    return raw_data, cfg, source


def _save_cloud_config(raw: dict[str, Any], cfg: AppConfig) -> None:
    """設定を SharePoint ドキュメントライブラリへ保存し、セッションキャッシュを更新する."""
    _, sp = _build_clients(cfg)
    with st.spinner("SharePoint へ設定を保存中..."):
        save_synced_raw_config(raw, sp, project_root=PROJECT_ROOT, logger=setup_logger())
    st.session_state["synced_raw_config"] = copy.deepcopy(raw)
    st.session_state["synced_config_source"] = "sharepoint"


def _find_matching_channel(channel_name: str, channels: list[ChannelConfig]) -> ChannelConfig | None:
    lower = (channel_name or "").strip().lower()
    if not lower:
        return None
    for ch in channels:
        ch_lower = ch.name.strip().lower()
        if ch_lower == lower or ch_lower in lower or lower in ch_lower:
            return ch
    return None


def _render_sidebar(raw: dict[str, Any], cfg: AppConfig, source: str) -> None:
    st.sidebar.title("📺 YouTube 自動収集")

    if source in ("sharepoint", "sharepoint_seeded"):
        st.sidebar.success(f"☁️ SharePoint 設定同期中\n(`{get_remote_config_path()}`)")
    else:
        st.sidebar.warning("⚠️ ローカル設定モード（SharePoint未同期）")

    sp_web_url = f"https://{cfg.sharepoint_hostname}{cfg.sharepoint_site_path}/Lists/YouTube"
    st.sidebar.link_button("📂 SharePoint リストを開く", sp_web_url, width="stretch")

    if st.sidebar.button("🔄 SharePoint から設定を再読込", width="stretch"):
        st.session_state.pop("synced_raw_config", None)
        st.session_state.pop("sp_items_cache", None)
        st.rerun()

    st.sidebar.divider()
    st.sidebar.subheader("⚙️ 全体収集設定")

    with st.sidebar.form("global_settings_form"):
        lookback_days = st.number_input(
            "取得対象期間（直近〇日間）",
            min_value=1,
            max_value=60,
            value=int(raw.get("lookback_days", 7)),
            step=1,
        )
        max_videos = st.number_input(
            "1チャンネルあたりの最大取得件数",
            min_value=1,
            max_value=200,
            value=int(raw.get("max_videos_per_channel", 50)),
            step=5,
        )
        default_target = st.selectbox(
            "カテゴリー判定の対象テキスト",
            options=["title_only", "title_and_description"],
            index=0 if raw.get("default_match_target", "title_only") == "title_only" else 1,
            format_func=lambda k: DEFAULT_MATCH_LABELS[k],
            help="概要欄には定型文や他番組URLが入るため、通常は「タイトルのみ」がおすすめです。",
        )
        exclude_shorts = st.checkbox(
            "ショート動画を除外する",
            value=bool(raw.get("exclude_shorts", False)),
            help="指定秒数以下の短い動画や #shorts タグ付き動画を自動除外します（チャンネルごとに個別上書きも可）。",
        )
        shorts_max_seconds = st.number_input(
            "ショート判定の最大秒数（以下を除外）",
            min_value=15,
            max_value=300,
            value=int(raw.get("shorts_max_seconds", 60)),
            step=15,
            help="標準のショート除外は 60 秒、3分以内のショートも含めて除外したい場合は 180 秒が目安です。",
        )
        if st.form_submit_button("💾 全体設定を保存", width="stretch"):
            try:
                raw["lookback_days"] = int(lookback_days)
                raw["max_videos_per_channel"] = int(max_videos)
                raw["default_match_target"] = default_target
                raw["exclude_shorts"] = bool(exclude_shorts)
                raw["shorts_max_seconds"] = int(shorts_max_seconds)
                _save_cloud_config(raw, cfg)
                st.sidebar.success("全体設定を SharePoint へ保存しました。")
                st.rerun()
            except Exception as exc:
                st.sidebar.error(f"保存エラー: {exc}")

    st.sidebar.divider()
    enabled_count = sum(1 for c in raw.get("channels", []) if c.get("enabled", True))
    st.sidebar.metric("有効チャンネル数", f"{enabled_count} / {len(raw.get('channels', []))}")
    st.sidebar.caption("※ 保存した設定は iPhone / iPad / PC / 毎日 02:00 のクラウド自動収集にすべて即時反映されます。")

    if os.getenv("APP_PASSWORD", "").strip():
        if st.sidebar.button("🚪 ログアウト", width="stretch"):
            st.session_state["authenticated"] = False
            st.session_state["_auth_just_logged_out"] = True
            st.session_state["_auth_storage_checked"] = True
            st.session_state["_auth_storage_op"] = {
                "action": "clear",
                "opId": uuid.uuid4().hex[:12],
            }
            st.rerun()
    else:
        st.sidebar.info("💡 クラウド公開時は `APP_PASSWORD` を設定するとパスワード保護が有効になります。")


def _render_tab_channels(raw: dict[str, Any], cfg: AppConfig) -> None:
    st.subheader("📺 監視チャンネル ＆ カテゴリー絞り込み")
    st.caption(
        "例：PIVOT は「AI・生成AI」「テクノロジー・IT」だけ収集し、「政治・国際」「投資・金融」を除外する等、チャンネルごとに自由に設定できます。"
    )

    category_names = list(raw.get("categories", {}).keys())

    # 1. 新規チャンネル追加
    with st.expander("➕ 新しいチャンネルを追加（URL / @ハンドル / 動画URL）", expanded=False):
        with st.form("add_channel_form", clear_on_submit=True):
            url_input = st.text_input(
                "YouTube URL または @ハンドル",
                placeholder="https://www.youtube.com/@pivot00 や 動画URL",
            )
            new_inc_cats = st.multiselect(
                "収集したいカテゴリー（未選択＝全分野）",
                options=category_names,
                key="new_ch_inc_cats",
            )
            new_exc_cats = st.multiselect(
                "除外したいカテゴリー（興味のない分野）",
                options=category_names,
                key="new_ch_exc_cats",
            )
            c1, c2 = st.columns(2)
            with c1:
                new_inc_kws = st.text_input(
                    "追加の必須キーワード（任意・カンマ区切り）",
                    placeholder="例: Copilot, SharePoint",
                )
            with c2:
                new_exc_kws = st.text_input(
                    "追加の除外キーワード（任意・カンマ区切り）",
                    placeholder="例: 雑談, PR",
                )
            new_exclude_shorts = st.selectbox(
                "ショート動画の扱い",
                options=list(EXCLUDE_SHORTS_LABELS.keys()),
                index=0,
                format_func=lambda k: EXCLUDE_SHORTS_LABELS[k],
                key="new_ch_exclude_shorts",
            )

            if st.form_submit_button("🔍 URLを解析してチャンネル追加", type="primary", width="stretch"):
                if not url_input.strip():
                    st.error("URL またはハンドルを入力してください。")
                else:
                    try:
                        with st.spinner("YouTube API でチャンネル情報を解決中..."):
                            yt, _ = _build_clients(cfg)
                            info = yt.resolve_channel_from_input(url_input.strip())
                        existing_ids = {c.get("channel_id") for c in raw.get("channels", [])}
                        if info["channel_id"] in existing_ids:
                            st.warning(f"チャンネル「{info['title']}」は既に登録済みです。")
                        else:
                            raw.setdefault("channels", []).append(
                                {
                                    "name": info["title"],
                                    "handle": info.get("handle", ""),
                                    "channel_id": info["channel_id"],
                                    "enabled": True,
                                    "include_categories": new_inc_cats,
                                    "exclude_categories": new_exc_cats,
                                    "include_keywords": _parse_keywords(new_inc_kws),
                                    "exclude_keywords": _parse_keywords(new_exc_kws),
                                    "match_target": "",
                                    "exclude_shorts": new_exclude_shorts,
                                }
                            )
                            _save_cloud_config(raw, cfg)
                            st.success(f"「{info['title']}」を追加し、SharePoint へ同期しました！")
                            st.rerun()
                    except Exception as exc:
                        st.error(f"チャンネル追加に失敗しました: {exc}")

    st.divider()
    channels = raw.get("channels", [])
    if not channels:
        st.warning("監視対象チャンネルがまだ登録されていません。")
        return

    for idx, ch in enumerate(channels):
        status_icon = "✅" if ch.get("enabled", True) else "⏸️"
        inc_cats = [c for c in ch.get("include_categories", []) if c in category_names]
        exc_cats = [c for c in ch.get("exclude_categories", []) if c in category_names]
        inc_summary = ", ".join(inc_cats) if inc_cats else "全分野"
        exc_summary = f" / 除外: {', '.join(exc_cats)}" if exc_cats else ""
        ch_shorts_mode = ch.get("exclude_shorts", "")
        effective_shorts_exc = (
            True
            if ch_shorts_mode == "exclude"
            else False
            if ch_shorts_mode == "include"
            else bool(raw.get("exclude_shorts", False))
        )
        shorts_summary = " / 🚫ショート除外" if effective_shorts_exc else ""
        header = f"{status_icon} {ch.get('name', '(名称未設定)')} ｜ {inc_summary}{exc_summary}{shorts_summary}"

        with st.expander(header, expanded=(idx == 0)):
            ch_id = ch.get("channel_id", "")
            handle = ch.get("handle", "")
            st.caption(f"ID: `{ch_id}`" + (f" / `{handle}`" if handle else ""))

            with st.form(f"edit_channel_{idx}"):
                enabled = st.checkbox("自動収集の対象にする", value=bool(ch.get("enabled", True)))
                selected_inc_cats = st.multiselect(
                    "収集したいカテゴリー（絞りたい分野を選択・空欄なら全件）",
                    options=category_names,
                    default=inc_cats,
                )
                selected_exc_cats = st.multiselect(
                    "除外したいカテゴリー（興味のない分野を除外）",
                    options=category_names,
                    default=exc_cats,
                )
                c1, c2 = st.columns(2)
                with c1:
                    inc_kws_str = st.text_input(
                        "追加の必須キーワード（カンマ区切り）",
                        value=", ".join(ch.get("include_keywords", [])),
                    )
                with c2:
                    exc_kws_str = st.text_input(
                        "追加の除外キーワード（カンマ区切り）",
                        value=", ".join(ch.get("exclude_keywords", [])),
                    )

                current_target = ch.get("match_target", "")
                if current_target not in MATCH_TARGET_LABELS:
                    current_target = ""
                current_shorts = ch.get("exclude_shorts", "")
                if current_shorts not in EXCLUDE_SHORTS_LABELS:
                    current_shorts = ""
                opt_c1, opt_c2 = st.columns(2)
                with opt_c1:
                    match_target = st.selectbox(
                        "判定対象テキスト",
                        options=list(MATCH_TARGET_LABELS.keys()),
                        index=list(MATCH_TARGET_LABELS.keys()).index(current_target),
                        format_func=lambda k: MATCH_TARGET_LABELS[k],
                    )
                with opt_c2:
                    exclude_shorts_mode = st.selectbox(
                        "ショート動画の扱い",
                        options=list(EXCLUDE_SHORTS_LABELS.keys()),
                        index=list(EXCLUDE_SHORTS_LABELS.keys()).index(current_shorts),
                        format_func=lambda k: EXCLUDE_SHORTS_LABELS[k],
                    )

                btn_c1, btn_c2 = st.columns([3, 1])
                with btn_c1:
                    save_clicked = st.form_submit_button("💾 設定を保存（クラウド同期）", type="primary", width="stretch")
                with btn_c2:
                    delete_clicked = st.form_submit_button("🗑️ 削除", width="stretch")

                if save_clicked:
                    try:
                        raw["channels"][idx]["enabled"] = enabled
                        raw["channels"][idx]["include_categories"] = selected_inc_cats
                        raw["channels"][idx]["exclude_categories"] = selected_exc_cats
                        raw["channels"][idx]["include_keywords"] = _parse_keywords(inc_kws_str)
                        raw["channels"][idx]["exclude_keywords"] = _parse_keywords(exc_kws_str)
                        raw["channels"][idx]["match_target"] = match_target
                        raw["channels"][idx]["exclude_shorts"] = exclude_shorts_mode
                        _save_cloud_config(raw, cfg)
                        st.success(f"「{ch.get('name')}」の設定を SharePoint へ保存しました。")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"保存エラー: {exc}")

                if delete_clicked:
                    try:
                        removed_name = raw["channels"].pop(idx).get("name", "")
                        _save_cloud_config(raw, cfg)
                        st.warning(f"チャンネル「{removed_name}」を削除しました。")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"削除エラー: {exc}")


def _render_tab_categories(raw: dict[str, Any], cfg: AppConfig) -> None:
    st.subheader("🏷️ カテゴリーと判定キーワードの定義")
    st.caption("キーワードを追加・編集すると、チャンネル絞り込みと SharePoint「分野」列の自動分類に使われます。")

    categories: dict[str, list[str]] = raw.get("categories", {})

    with st.expander("➕ 新しいカテゴリーを追加", expanded=False):
        with st.form("add_category_form", clear_on_submit=True):
            new_cat_name = st.text_input("カテゴリー名", placeholder="例: 美容・サロン経営")
            new_cat_kws = st.text_area(
                "キーワード（カンマ区切りまたは改行区切り）",
                placeholder="美容室, サロン, 集客, リピート, 接客",
            )
            if st.form_submit_button("カテゴリーを追加して保存", type="primary", width="stretch"):
                name = new_cat_name.strip()
                kws = _parse_keywords(new_cat_kws)
                if not name or not kws:
                    st.error("カテゴリー名と1つ以上のキーワードを入力してください。")
                elif name in categories:
                    st.warning(f"カテゴリー「{name}」は既に存在します。")
                else:
                    categories[name] = kws
                    raw["categories"] = categories
                    _save_cloud_config(raw, cfg)
                    st.success(f"カテゴリー「{name}」を保存しました。")
                    st.rerun()

    for cat_name, kws in list(categories.items()):
        with st.expander(f"🏷️ {cat_name}（{len(kws)} 語）", expanded=False):
            with st.form(f"edit_cat_{cat_name}"):
                kw_text = st.text_area(
                    "キーワード（カンマまたは改行区切り）",
                    value=", ".join(kws),
                    height=110,
                )
                c1, c2 = st.columns([3, 1])
                with c1:
                    save_cat = st.form_submit_button("💾 保存", type="primary", width="stretch")
                with c2:
                    del_cat = st.form_submit_button("🗑️ 削除", width="stretch")

                if save_cat:
                    parsed = _parse_keywords(kw_text)
                    if not parsed:
                        st.error("キーワードを1つ以上指定してください。")
                    else:
                        categories[cat_name] = parsed
                        raw["categories"] = categories
                        _save_cloud_config(raw, cfg)
                        st.success(f"カテゴリー「{cat_name}」を更新しました。")
                        st.rerun()

                if del_cat:
                    categories.pop(cat_name, None)
                    for ch in raw.get("channels", []):
                        ch["include_categories"] = [c for c in ch.get("include_categories", []) if c != cat_name]
                        ch["exclude_categories"] = [c for c in ch.get("exclude_categories", []) if c != cat_name]
                    raw["categories"] = categories
                    _save_cloud_config(raw, cfg)
                    st.warning(f"カテゴリー「{cat_name}」を削除しました。")
                    st.rerun()

    st.divider()
    if st.button("🔄 初期プリセットカテゴリーを復元", width="stretch"):
        for k, v in DEFAULT_CATEGORIES.items():
            if k not in categories:
                categories[k] = copy.deepcopy(v)
        raw["categories"] = categories
        _save_cloud_config(raw, cfg)
        st.success("初期プリセットを復元しました。")
        st.rerun()


def _load_sp_items(cfg: AppConfig, force_refresh: bool = False) -> list[dict[str, Any]]:
    if force_refresh or "sp_items_cache" not in st.session_state:
        with st.spinner("SharePoint から動画一覧を取得中..."):
            _, sp = _build_clients(cfg)
            st.session_state["sp_items_cache"] = sp.list_video_items(limit=500)
    return st.session_state["sp_items_cache"]


def _render_tab_videos(raw: dict[str, Any], cfg: AppConfig) -> None:
    st.subheader("🎬 動画URLの手動追加 ＆ 登録済み動画の削除")

    # 1. 単発動画URLの手動追加
    with st.expander("➕ 個別の YouTube 動画URLを SharePoint へ追加", expanded=False):
        with st.form("add_single_video_form", clear_on_submit=True):
            urls_text = st.text_area(
                "YouTube 動画URL（複数行で一括追加OK）",
                placeholder="https://www.youtube.com/watch?v=xxxxxxxxxxx\nhttps://youtu.be/yyyyyyyyyyy",
                height=90,
            )
            cat_options = ["（タイトルから自動判定）"] + list(raw.get("categories", {}).keys())
            manual_cat = st.selectbox("分野（Category列）の指定", options=cat_options)
            if st.form_submit_button("📥 動画情報を取得して SharePoint へ登録", type="primary", width="stretch"):
                lines = [ln.strip() for ln in urls_text.splitlines() if ln.strip()]
                video_ids: list[str] = []
                invalid_lines: list[str] = []
                for ln in lines:
                    vid = extract_video_id(ln)
                    if vid:
                        video_ids.append(vid)
                    else:
                        invalid_lines.append(ln)

                if invalid_lines:
                    st.warning("URLを解析できなかった行: " + ", ".join(invalid_lines))

                if not video_ids:
                    st.error("有効な YouTube 動画URL が見つかりませんでした。")
                else:
                    try:
                        with st.spinner(f"{len(video_ids)} 件を取得・登録中..."):
                            yt, sp = _build_clients(cfg)
                            videos = yt.fetch_videos_by_ids(
                                video_ids=video_ids,
                                description_max_length=cfg.description_max_length,
                            )
                            created, skipped, failed = 0, 0, 0
                            for video in videos:
                                if manual_cat == "（タイトルから自動判定）":
                                    detected = detect_categories(video.title, cfg.categories)
                                    cat_val = ", ".join(detected) if detected else None
                                else:
                                    cat_val = manual_cat
                                enriched = replace(video, category=cat_val)
                                try:
                                    sp.create_video_item(enriched)
                                    created += 1
                                except DuplicateVideoError:
                                    skipped += 1
                                except Exception as exc:
                                    failed += 1
                                    st.error(f"登録エラー ({video.title}): {exc}")

                        st.success(f"完了: 新規登録 {created} 件 / 重複スキップ {skipped} 件 / エラー {failed} 件")
                        st.session_state.pop("sp_items_cache", None)
                        st.rerun()
                    except Exception as exc:
                        st.error(f"登録処理エラー: {exc}")

    st.divider()

    top_c1, top_c2 = st.columns([3, 1])
    with top_c2:
        if st.button("🔄 一覧を更新", width="stretch"):
            _load_sp_items(cfg, force_refresh=True)

    try:
        items = _load_sp_items(cfg, force_refresh=False)
    except Exception as exc:
        st.error(f"SharePoint からの一覧取得に失敗しました: {exc}")
        return

    with top_c1:
        st.markdown(f"#### 📋 登録済み動画一覧（全 {len(items)} 件）")

    if not items:
        st.info("登録済みの動画はありません。")
        return

    enriched_rows: list[dict[str, Any]] = []
    for item in items:
        matched_ch = _find_matching_channel(item["channel_name"], cfg.channels)
        if matched_ch:
            decision = evaluate_text(
                title=item["title"],
                description=item["description"],
                channel=matched_ch,
                categories=cfg.categories,
                default_match_target=cfg.default_match_target,
                default_exclude_shorts=cfg.exclude_shorts,
                shorts_max_seconds=cfg.shorts_max_seconds,
            )
            filter_state = "条件適合" if decision.matched else "条件外"
            filter_reason = decision.reason
            detected_cat = item["category"] or ", ".join(decision.matched_categories)
        else:
            filter_state = "監視外チャンネル"
            filter_reason = "単発追加または監視外"
            detected_cat = item["category"] or ", ".join(detect_categories(item["title"], cfg.categories))

        enriched_rows.append(
            {
                "削除": False,
                "item_id": item["item_id"],
                "公開日時": item["published_at"][:16].replace("T", " "),
                "チャンネル": item["channel_name"],
                "タイトル": item["title"],
                "分野": detected_cat,
                "重要度": item.get("importance", "") or "-",
                "処理ステータス": item.get("process_status", "") or "未分析",
                "AI要約": item.get("summary", ""),
                "キーワード": item.get("keywords", ""),
                "業務活用ポイント": item.get("business_insight", ""),
                "現在フィルタ判定": filter_state,
                "判定理由": filter_reason,
                "動画URL": item["video_url"],
                "サムネイルURL": item["thumbnail_url"],
                "動画ID": item["video_id"],
            }
        )

    # フィルタUI
    f1, f2 = st.columns(2)
    with f1:
        all_channels = sorted({r["チャンネル"] for r in enriched_rows if r["チャンネル"]})
        ch_filter = st.multiselect("チャンネル絞り込み", options=all_channels)
    with f2:
        state_filter = st.multiselect(
            "現在フィルタ判定で絞り込み",
            options=["条件適合", "条件外", "監視外チャンネル"],
            help="「条件外」を選ぶと、設定から外れた既存動画（政治・投資など）をまとめて削除できます。",
        )

    fa1, fa2 = st.columns(2)
    with fa1:
        status_filter = st.multiselect(
            "AI分析ステータス",
            options=["未分析", "分析済み", "分析エラー"],
        )
    with fa2:
        imp_filter = st.multiselect(
            "重要度",
            options=["高", "中", "低"],
        )

    f3, f4 = st.columns([2, 1])
    with f3:
        keyword_search = st.text_input("タイトル・分野・キーワード・要約検索", placeholder="キーワードで絞り込み")
    with f4:
        view_mode = st.radio(
            "表示形式",
            options=["📱 カード（スマホ向け）", "💻 テーブル（一括削除向け）"],
            horizontal=True,
        )

    filtered_rows = enriched_rows
    if ch_filter:
        filtered_rows = [r for r in filtered_rows if r["チャンネル"] in ch_filter]
    if state_filter:
        filtered_rows = [r for r in filtered_rows if r["現在フィルタ判定"] in state_filter]
    if status_filter:
        filtered_rows = [r for r in filtered_rows if r["処理ステータス"] in status_filter]
    if imp_filter:
        filtered_rows = [r for r in filtered_rows if r["重要度"] in imp_filter]
    if keyword_search.strip():
        q = keyword_search.strip().lower()
        filtered_rows = [
            r
            for r in filtered_rows
            if q in r["タイトル"].lower()
            or q in r["分野"].lower()
            or q in r["キーワード"].lower()
            or q in r["AI要約"].lower()
        ]

    st.caption(f"表示中: **{len(filtered_rows)} 件** / 全 {len(enriched_rows)} 件")
    if not filtered_rows:
        st.info("条件に一致する動画はありません。")
        return

    if view_mode.startswith("📱"):
        # iPhone / iPad で操作しやすいカード一覧（ページネーション付き）
        page_size = 20
        total_pages = max(1, (len(filtered_rows) + page_size - 1) // page_size)
        page = st.number_input("ページ", min_value=1, max_value=total_pages, value=1, step=1) if total_pages > 1 else 1
        start = (page - 1) * page_size
        page_rows = filtered_rows[start : start + page_size]

        for row in page_rows:
            with st.container(border=True):
                c_img, c_body = st.columns([1, 2])
                with c_img:
                    if row["サムネイルURL"]:
                        st.image(row["サムネイルURL"], width="stretch")
                with c_body:
                    badge_cls = "badge-ok" if row["現在フィルタ判定"] == "条件適合" else "badge-out"
                    cat_badge = f"<span class='badge badge-cat'>{row['分野']}</span>" if row["分野"] else ""
                    imp_val = row["重要度"]
                    imp_badge = ""
                    if imp_val == "高":
                        imp_badge = "<span class='badge badge-imp-high'>重要度: 高</span>"
                    elif imp_val == "中":
                        imp_badge = "<span class='badge badge-imp-mid'>重要度: 中</span>"
                    elif imp_val == "低":
                        imp_badge = "<span class='badge badge-imp-low'>重要度: 低</span>"
                    ai_badge = (
                        "<span class='badge badge-ai-done'>🤖 AI分析済</span>"
                        if row["処理ステータス"] == "分析済み"
                        else ""
                    )
                    st.markdown(
                        f"<span class='badge {badge_cls}'>{row['現在フィルタ判定']}</span>{cat_badge}{imp_badge}{ai_badge}",
                        unsafe_allow_html=True,
                    )
                    st.markdown(f"**{row['タイトル']}**")
                    st.caption(f"{row['チャンネル']} ｜ {row['公開日時']}")
                    if row["AI要約"]:
                        summary_html = row["AI要約"].replace("\n", "<br>")
                        insight_html = (
                            f"<br><b>💡 業務活用:</b> {row['業務活用ポイント']}"
                            if row["業務活用ポイント"]
                            else ""
                        )
                        kw_html = (
                            f"<br><small>🏷️ {row['キーワード']}</small>"
                            if row["キーワード"]
                            else ""
                        )
                        st.markdown(
                            f"<div class='ai-summary-box'>{summary_html}{insight_html}{kw_html}</div>",
                            unsafe_allow_html=True,
                        )
                    act1, act2 = st.columns(2)
                    with act1:
                        st.link_button("▶️ YouTubeで見る", row["動画URL"], width="stretch")
                    with act2:
                        if st.button("🗑️ SharePointから削除", key=f"del_card_{row['item_id']}", width="stretch"):
                            try:
                                _, sp = _build_clients(cfg)
                                sp.delete_video_item(str(row["item_id"]))
                                st.success("削除しました。")
                                st.session_state.pop("sp_items_cache", None)
                                st.rerun()
                            except Exception as exc:
                                st.error(f"削除失敗: {exc}")
    else:
        select_all_shown = st.checkbox("表示中の動画をすべて削除チェック")
        if select_all_shown:
            for r in filtered_rows:
                r["削除"] = True

        df = pd.DataFrame(filtered_rows)
        edited_df = st.data_editor(
            df,
            width="stretch",
            hide_index=True,
            column_order=["削除", "公開日時", "チャンネル", "タイトル", "分野", "重要度", "処理ステータス", "現在フィルタ判定", "動画URL", "AI要約"],
            disabled=["公開日時", "チャンネル", "タイトル", "分野", "重要度", "処理ステータス", "現在フィルタ判定", "動画URL", "AI要約"],
            column_config={
                "削除": st.column_config.CheckboxColumn("削除", width="small"),
                "動画URL": st.column_config.LinkColumn("動画URL", display_text="YouTubeを開く"),
                "タイトル": st.column_config.TextColumn("タイトル", width="large"),
            },
            key="sp_video_editor",
        )

        selected_df = edited_df[edited_df["削除"] == True]  # noqa: E712
        selected_count = len(selected_df)

        confirm_delete = st.checkbox(f"選択中の {selected_count} 件を SharePoint から完全削除することに同意する")
        if st.button(
            f"🗑️ 選択した {selected_count} 件を SharePoint から一括削除",
            type="primary",
            disabled=(selected_count == 0 or not confirm_delete),
            width="stretch",
        ):
            _, sp = _build_clients(cfg)
            deleted, failed = 0, 0
            progress = st.progress(0.0)
            target_rows = selected_df.to_dict(orient="records")
            for i, row in enumerate(target_rows, start=1):
                try:
                    sp.delete_video_item(str(row["item_id"]))
                    deleted += 1
                except Exception as exc:
                    failed += 1
                    st.error(f"削除失敗 ({row['タイトル']}): {exc}")
                progress.progress(i / len(target_rows))

            st.success(f"SharePoint から {deleted} 件を削除しました（失敗: {failed} 件）。")
            st.session_state.pop("sp_items_cache", None)
            st.rerun()


def _render_tab_runner(cfg: AppConfig) -> None:
    st.subheader("🚀 プレビュー（Dry-Run）＆ 収集実行")
    st.caption(
        "現在の絞り込み設定でどの動画が対象・除外になるかをプレビュー確認したり、iPhone/iPad から今すぐ本番収集を実行できます。"
    )

    c1, c2 = st.columns(2)
    with c1:
        run_dry = st.button("🔍 プレビュー確認（Dry-Run）", width="stretch")
    with c2:
        run_prod = st.button("▶️ 今すぐ本番収集を実行", type="primary", width="stretch")

    if run_dry or run_prod:
        is_dry = run_dry and not run_prod
        label = "プレビュー（Dry-Run）" if is_dry else "本番収集"
        try:
            with st.spinner(f"{label} を実行中..."):
                yt, sp = _build_clients(cfg)
                logger = setup_logger()
                service = CollectorService(
                    config=cfg,
                    youtube_client=yt,
                    sharepoint_client=sp,
                    logger=logger,
                )
                summary = service.run(dry_run=is_dry)
                st.session_state["last_run_result"] = {
                    "mode": label,
                    "summary": summary,
                }
                if not is_dry:
                    st.session_state.pop("sp_items_cache", None)
        except Exception as exc:
            st.error(f"{label} でエラーが発生しました: {exc}")

    last = st.session_state.get("last_run_result")
    if last:
        summary = last["summary"]
        st.markdown(f"#### 📊 実行結果（{last['mode']}）")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("取得総数", summary.fetched_count)
        m2.metric("対象 / 新規登録", summary.created_count)
        m3.metric("フィルタ除外", summary.filtered_out_count)
        m4.metric("登録済スキップ", summary.skipped_count)

        if summary.errors:
            for err in summary.errors:
                st.error(err)

        if summary.preview_items:
            p_df = pd.DataFrame(summary.preview_items)
            status_opts = list(p_df["status"].unique())
            selected_status = st.multiselect(
                "表示ステータス絞り込み",
                options=status_opts,
                default=status_opts,
            )
            show_df = p_df[p_df["status"].isin(selected_status)]
            st.dataframe(
                show_df,
                width="stretch",
                hide_index=True,
                column_config={
                    "video_url": st.column_config.LinkColumn("動画URL", display_text="開く"),
                },
            )

    log_path = PROJECT_ROOT / "logs" / "collector.log"
    if log_path.exists():
        with st.expander("📜 ローカル実行ログ（logs/collector.log）", expanded=False):
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            st.code("\n".join(lines[-80:]), language="text")


def _render_tab_analyzer(cfg: AppConfig) -> None:
    st.subheader("🤖 Gemini AI 分析（3行要約・重要度・業務活用ポイント）")
    st.caption(
        "SharePoint 上の「未分析」動画に対し、Gemini API（Google AI Studio 無料枠対応）で3行要約・キーワード・分野・重要度・業務活用ポイントを自動付与します。"
    )

    has_key = bool(cfg.gemini_api_key)
    if has_key:
        st.success(f"✅ Gemini API 接続設定済み（使用モデル: `{cfg.gemini_model}`）")
    else:
        st.warning("⚠️ `GEMINI_API_KEY` が未設定です。")
        with st.expander("🔑 GEMINI_API_KEY の設定手順（Google AI Studio 無料枠）", expanded=True):
            st.markdown(
                """
1. [Google AI Studio](https://aistudio.google.com/apikey) を開き、APIキーを作成します（無料枠利用可）。
2. 利用環境に合わせて `GEMINI_API_KEY` を登録します：
   - **ローカルPC**: `.env` に `GEMINI_API_KEY=あなたのキー` を追記
   - **Streamlit Community Cloud**: App settings → Secrets に `GEMINI_API_KEY = "あなたのキー"` を追記
   - **GitHub Actions（毎日02:00自動分析）**: Settings → Secrets and variables → Actions に `GEMINI_API_KEY` を登録
3. 任意でモデルを変更する場合は `GEMINI_MODEL = "gemini-3.5-flash-lite"` を指定します。
                """
            )

    try:
        items = _load_sp_items(cfg, force_refresh=False)
    except Exception as exc:
        st.error(f"SharePoint 動画状況の取得に失敗しました: {exc}")
        items = []

    unanalyzed_cnt = sum(1 for it in items if (it.get("process_status") or "未分析") == "未分析")
    done_cnt = sum(1 for it in items if it.get("process_status") == "分析済み")
    err_cnt = sum(1 for it in items if it.get("process_status") == "分析エラー")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("総動画数", len(items))
    m2.metric("未分析", unanalyzed_cnt)
    m3.metric("分析済み", done_cnt)
    m4.metric("分析エラー", err_cnt)

    st.divider()
    opt1, opt2, opt3 = st.columns([2, 2, 2])
    with opt1:
        max_limit = st.slider("1回の最大分析件数", min_value=1, max_value=30, value=10, step=1)
    with opt2:
        delay_sec = st.number_input(
            "APIリクエスト間隔（秒）",
            min_value=0.0,
            max_value=15.0,
            value=3.0,
            step=0.5,
            help="無料枠のレート制限（RPM）を回避するため、通常は 3〜4 秒を推奨します。",
        )
    with opt3:
        include_errors = st.checkbox("「分析エラー」の動画も再分析に含める", value=False)

    b1, b2 = st.columns(2)
    with b1:
        run_dry = st.button(
            "🔍 AI分析プレビュー（Dry-Run）",
            disabled=not has_key,
            width="stretch",
        )
    with b2:
        run_prod = st.button(
            "🤖 今すぐAI分析を実行（SharePoint更新）",
            type="primary",
            disabled=not has_key,
            width="stretch",
        )

    if run_dry or run_prod:
        is_dry = run_dry and not run_prod
        mode_label = "プレビュー（Dry-Run）" if is_dry else "本番AI分析"
        progress_bar = st.progress(0.0)
        status_placeholder = st.empty()

        def _on_progress(current: int, total: int, title: str) -> None:
            progress_bar.progress(min(1.0, (current - 1) / max(1, total)))
            status_placeholder.info(f"分析中 ({current}/{total}): {title[:60]}")

        try:
            _, sp = _build_clients(cfg)
            logger = setup_logger()
            gemini = GeminiClient(
                api_key=cfg.gemini_api_key,
                model=cfg.gemini_model,
                logger=logger,
            )
            analyzer = AnalyzerService(
                config=cfg,
                gemini_client=gemini,
                sharepoint_client=sp,
                logger=logger,
            )
            summary = analyzer.run(
                limit=int(max_limit),
                include_errors=include_errors,
                dry_run=is_dry,
                delay_seconds=float(delay_sec),
                on_progress=_on_progress,
            )
            progress_bar.progress(1.0)
            status_placeholder.success(
                f"{mode_label} 完了: 対象 {summary.target_count} 件 / 成功 {summary.analyzed_count} 件 / エラー {summary.error_count} 件"
            )
            st.session_state["last_analyze_result"] = {
                "mode": mode_label,
                "summary": summary,
            }
            if not is_dry and summary.analyzed_count > 0:
                st.session_state.pop("sp_items_cache", None)
        except Exception as exc:
            status_placeholder.empty()
            st.error(f"{mode_label} でエラーが発生しました: {exc}")

    last_ai = st.session_state.get("last_analyze_result")
    if last_ai:
        summary = last_ai["summary"]
        st.markdown(f"#### 🧠 AI分析結果（{last_ai['mode']}）")
        if summary.errors:
            for err in summary.errors:
                st.error(err)
        for res in summary.results:
            with st.container(border=True):
                imp = res.get("importance") or "-"
                st.markdown(f"**[{res['status']}] [重要度: {imp}] {res['title']}**")
                st.caption(f"{res['channel_name']} ｜ 分野: {res['category']} ｜ キーワード: {res['keywords']}")
                if res.get("summary"):
                    st.markdown(res["summary"].replace("\n", "  \n"))
                if res.get("business_insight"):
                    st.info(f"💡 業務活用ポイント: {res['business_insight']}")


def _render_tab_analytics(cfg: AppConfig) -> None:
    st.subheader("📊 トレンド分析 ＆ 重要動画ダイジェスト")
    st.caption(
        "Power BI Pro 等の有料ライセンス不要で、チャンネル別推移・分野ランキング・頻出キーワード・重要度「高」ダイジェストを確認できます。"
    )

    h1, h2 = st.columns([3, 1])
    with h2:
        if st.button("🔄 分析データを更新", key="refresh_analytics_btn", width="stretch"):
            _load_sp_items(cfg, force_refresh=True)

    try:
        items = _load_sp_items(cfg, force_refresh=False)
    except Exception as exc:
        st.error(f"SharePoint からのデータ取得に失敗しました: {exc}")
        return

    if not items:
        st.info("分析対象の動画データがありません。")
        return

    analytics = build_analytics_report(items)
    imp = analytics["importance_counts"]

    # 1. KPI メトリクス
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("総動画数", f"{analytics['total_count']} 件")
    k2.metric("AI分析済み", f"{analytics['analyzed_count']} 件", f"{analytics['analyzed_rate']}%")
    k3.metric("重要度「高」", f"{imp['高']} 件")
    k4.metric("直近7日新着", f"{analytics['recent_7d_count']} 件")

    # 2. エクスポート（Power BI Desktop / Obsidian 連携）
    dl1, dl2 = st.columns(2)
    with dl1:
        csv_bytes = export_videos_csv_bytes(items)
        st.download_button(
            "📥 Power BI / Excel 用 CSV をダウンロード",
            data=csv_bytes,
            file_name="youtube_videos.csv",
            mime="text/csv",
            width="stretch",
        )
    with dl2:
        md_report = render_markdown_report(analytics)
        st.download_button(
            "📝 Markdown トレンドレポートをダウンロード",
            data=md_report.encode("utf-8"),
            file_name="youtube_trend_report.md",
            mime="text/markdown",
            width="stretch",
        )

    st.divider()

    # 3. チャンネル別 ＆ 日別投稿数チャート
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("#### 📺 チャンネル別 動画数")
        ch_df = pd.DataFrame(analytics["channel_stats"])
        if not ch_df.empty:
            ch_chart_df = ch_df.rename(columns={"channel_name": "チャンネル", "total": "動画数", "high_importance": "重要度高"})
            st.bar_chart(ch_chart_df.set_index("チャンネル")[["動画数"]])
            st.dataframe(ch_chart_df, width="stretch", hide_index=True)

    with c2:
        st.markdown("#### 📅 日別 公開動画数の推移")
        daily = analytics["daily_counts"]
        if daily:
            daily_df = pd.DataFrame(
                [{"公開日": d, "動画数": c} for d, c in daily.items()]
            ).set_index("公開日")
            st.bar_chart(daily_df)
        else:
            st.info("公開日データがありません。")

    st.divider()

    # 4. 分野別ランキング ＆ AI抽出頻出キーワード
    r1, r2 = st.columns(2)
    with r1:
        st.markdown("#### 🏷️ 分野（Category）別ランキング")
        if analytics["category_ranking"]:
            cat_df = pd.DataFrame(
                [{"分野": k, "件数": v} for k, v in analytics["category_ranking"]]
            )
            st.bar_chart(cat_df.set_index("分野"))
            st.dataframe(cat_df, width="stretch", hide_index=True)
        else:
            st.info("分野データがありません。")

    with r2:
        st.markdown("#### 🔑 AI抽出 頻出キーワード（上位20語）")
        if analytics["keyword_ranking"]:
            kw_df = pd.DataFrame(
                [{"キーワード": k, "出現数": v} for k, v in analytics["keyword_ranking"][:20]]
            )
            st.dataframe(kw_df, width="stretch", hide_index=True)
        else:
            st.info("AI分析済みの動画が増えると頻出キーワードランキングが表示されます。")

    st.divider()

    # 5. 重要度「高」必視聴ダイジェスト
    st.markdown(f"#### 🔥 重要度「高」ピックアップ（{len(analytics['high_importance_items'])} 件）")
    high_items = analytics["high_importance_items"]
    if not high_items:
        st.info("まだ重要度「高」と判定された動画がありません。「🤖 AI分析」タブから分析を実行してください。")
        return

    for it in high_items[:15]:
        with st.container(border=True):
            pub = str(it.get("published_at", ""))[:10]
            cat_text = it.get("category") or "-"
            st.markdown(
                f"<span class='badge badge-imp-high'>重要度: 高</span>"
                f"<span class='badge badge-cat'>{cat_text}</span>",
                unsafe_allow_html=True,
            )
            st.markdown(f"**{it.get('title', '')}**")
            st.caption(f"{it.get('channel_name', '')} ｜ {pub}")
            if it.get("summary"):
                st.markdown(str(it["summary"]).replace("\n", "  \n"))
            if it.get("business_insight"):
                st.info(f"💡 業務活用ポイント: {it['business_insight']}")
            if it.get("video_url"):
                st.link_button("▶️ YouTubeで見る", str(it["video_url"]), width="stretch")


def main() -> None:
    st.set_page_config(
        page_title="YouTube 自動収集",
        page_icon="📺",
        layout="wide",
        initial_sidebar_state="auto",
    )
    st.markdown(MOBILE_FRIENDLY_CSS, unsafe_allow_html=True)
    _bootstrap_secrets()

    if not _require_login():
        return

    try:
        raw, cfg, source = _load_cloud_config(force_refresh=False)
    except Exception as exc:
        st.error(f"設定または認証情報の読み込みに失敗しました: {exc}")
        return

    _render_sidebar(raw, cfg, source)

    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
        [
            "📺 チャンネル",
            "🏷️ 分野",
            "🎬 動画",
            "🤖 AI分析",
            "📊 分析",
            "🚀 実行",
        ]
    )

    with tab1:
        _render_tab_channels(raw, cfg)
    with tab2:
        _render_tab_categories(raw, cfg)
    with tab3:
        _render_tab_videos(raw, cfg)
    with tab4:
        _render_tab_analyzer(cfg)
    with tab5:
        _render_tab_analytics(cfg)
    with tab6:
        _render_tab_runner(cfg)


if __name__ == "__main__":
    main()
