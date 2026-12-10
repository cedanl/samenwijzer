"""Tests voor de AppDeps.scope_actief-vlag (omkeerbare Gids-afbakening)."""

from app_fastapi.deps import AppDeps

_BASIS = {"SESSION_SECRET": "s", "ALGEMEEN_WACHTWOORD": "w"}


def test_scope_actief_default_true():
    deps = AppDeps.uit_env(_BASIS)
    assert deps.scope_actief is True


def test_scope_actief_uit_via_env():
    deps = AppDeps.uit_env({**_BASIS, "SCOPE_ACTIEF": "0"})
    assert deps.scope_actief is False
