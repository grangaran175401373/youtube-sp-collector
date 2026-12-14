from __future__ import annotations

import pytest

from src.utils.auth import (
    DEFAULT_REMEMBER_DAYS,
    create_auth_token,
    verify_auth_token,
    verify_password,
)


def test_verify_password() -> None:
    assert verify_password("secret-123", "secret-123") is True
    assert verify_password("wrong", "secret-123") is False
    assert verify_password("", "") is False


def test_create_and_verify_auth_token_valid() -> None:
    now = 1_760_000_000
    token = create_auth_token("my-pass", ttl_days=DEFAULT_REMEMBER_DAYS, now=now)

    # 平文パスワードが含まれないこと
    assert "my-pass" not in token
    assert verify_auth_token(token, "my-pass", now=now + 60) is True
    assert verify_auth_token(token, "my-pass", now=now + DEFAULT_REMEMBER_DAYS * 86400 - 1) is True


def test_verify_auth_token_rejects_expired() -> None:
    now = 1_760_000_000
    token = create_auth_token("my-pass", ttl_days=1, now=now)

    assert verify_auth_token(token, "my-pass", now=now + 86400) is False
    assert verify_auth_token(token, "my-pass", now=now + 86400 + 10) is False


def test_verify_auth_token_invalidated_when_password_changes() -> None:
    now = 1_760_000_000
    token = create_auth_token("old-pass", ttl_days=30, now=now)

    assert verify_auth_token(token, "new-pass", now=now + 10) is False


def test_verify_auth_token_rejects_tampered_or_malformed() -> None:
    now = 1_760_000_000
    token = create_auth_token("my-pass", ttl_days=30, now=now)
    expires_str, sig = token.split(".")

    # 有効期限の改ざん
    tampered_expiry = f"{int(expires_str) + 86400}.{sig}"
    assert verify_auth_token(tampered_expiry, "my-pass", now=now) is False

    # 署名の改ざん
    tampered_sig = f"{expires_str}.{'0' * len(sig)}"
    assert verify_auth_token(tampered_sig, "my-pass", now=now) is False

    # 不正フォーマット
    for bad in ("", None, "invalid", "abc.def", "123.", ".abc", "1.2.3"):
        assert verify_auth_token(bad, "my-pass", now=now) is False


def test_create_auth_token_validation() -> None:
    with pytest.raises(ValueError):
        create_auth_token("")
    with pytest.raises(ValueError):
        create_auth_token("pass", ttl_days=0)


def test_app_login_remember_me_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    """Streamlit ランタイム上でログイン・記憶ON/OFF・自動ログインがエラーなく動作すること."""
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("APP_PASSWORD", "unit-test-pw")

    def _run_login_only() -> None:
        import app as yt_app

        yt_app._require_login()

    at = AppTest.from_function(_run_login_only, default_timeout=15).run()
    assert not at.exception
    assert len(at.text_input) == 1
    assert len(at.checkbox) == 1
    assert at.checkbox[0].value is True

    # 誤パスワードは拒否
    at.text_input[0].set_value("wrong-pw")
    at.button[0].click().run()
    assert not at.exception
    assert len(at.error) == 1
    assert "authenticated" not in at.session_state or not at.session_state["authenticated"]

    # 正パスワード＋記憶ON -> 認証成功＆save操作が発行される
    at.text_input[0].set_value("unit-test-pw")
    at.checkbox[0].set_value(True)
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state["authenticated"] is True
    op = at.session_state["_auth_storage_op"]
    assert op["action"] == "save"
    assert verify_auth_token(op["token"], "unit-test-pw") is True


def test_app_login_without_remember_clears_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    """記憶チェックOFFでログインした場合はブラウザ保存をクリアする操作が発行される."""
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("APP_PASSWORD", "unit-test-pw")

    def _run_login_only() -> None:
        import app as yt_app

        yt_app._require_login()

    at = AppTest.from_function(_run_login_only, default_timeout=15).run()
    assert not at.exception

    at.text_input[0].set_value("unit-test-pw")
    at.checkbox[0].set_value(False)
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state["authenticated"] is True
    op = at.session_state["_auth_storage_op"]
    assert op["action"] == "clear"


def test_app_auto_login_via_cookie(monkeypatch: pytest.MonkeyPatch) -> None:
    """有効な Cookie トークンがあればログイン画面をスキップして自動ログインすること."""
    from streamlit.testing.v1 import AppTest
    import app as yt_app

    monkeypatch.setenv("APP_PASSWORD", "unit-test-pw")
    valid_token = create_auth_token("unit-test-pw")
    monkeypatch.setattr(yt_app, "_read_cookie_token", lambda: valid_token)

    def _run_login_only() -> None:
        import app as app_mod

        app_mod._require_login()

    at = AppTest.from_function(_run_login_only, default_timeout=15).run()
    assert not at.exception
    assert at.session_state["authenticated"] is True
    assert len(at.text_input) == 0


def test_app_auto_login_via_browser_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cookie が無くても localStorage の有効トークンで自動ログインし Cookie を再発行すること."""
    from streamlit.testing.v1 import AppTest
    import app as yt_app

    monkeypatch.setenv("APP_PASSWORD", "unit-test-pw")
    valid_token = create_auth_token("unit-test-pw")
    monkeypatch.setattr(yt_app, "_read_cookie_token", lambda: "")
    monkeypatch.setattr(
        yt_app,
        "_sync_auth_storage",
        lambda action, **kwargs: {"stored": valid_token} if action == "read" else {},
    )

    def _run_login_only() -> None:
        import app as app_mod

        app_mod._require_login()

    at = AppTest.from_function(_run_login_only, default_timeout=15).run()
    assert not at.exception
    assert at.session_state["authenticated"] is True
    op = at.session_state["_auth_storage_op"]
    assert op["action"] == "save"
    assert verify_auth_token(op["token"], "unit-test-pw") is True

