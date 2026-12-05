"""
Test del pin di versione API del servizio (A1b, programma Shopify API 2026-10).

Copre: la costante, Config.from_env (env assente / uguale / diversa), il rifiuto
di avvio di app.py, i due passi (prodotti e lag-check) sulla stessa versione.
"""

import importlib

import pytest

from src import config as config_module
from src.config import (
    NEW_MODEL_COLLECTIONS_API_VERSION,
    SHOPIFY_API_VERSION,
    Config,
    resolve_api_version,
)

REQUIRED_ENV = {
    "SHOPIFY_DOMAIN": "shop.example.com",
    "SHOPIFY_TOKEN": "tok",
    "DB_HOST": "h",
    "DB_USER": "u",
    "DB_PASS": "p",
    "DB_NAME": "n",
}


@pytest.fixture
def env(monkeypatch):
    for k, v in REQUIRED_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("SHOPIFY_API_VERSION", raising=False)
    return monkeypatch


class TestPinConstant:
    def test_constant_is_the_target(self):
        assert SHOPIFY_API_VERSION == "2026-10"

    def test_new_model_constant_is_separate_and_unchanged(self):
        assert NEW_MODEL_COLLECTIONS_API_VERSION == "2026-10"
        # separate constant: a different service pin must not move the A1 pass
        assert Config(
            shop_domain="s", access_token="t", api_version="2099-01",
            db_host="h", db_user="u", db_pass="p", db_name="n",
        ).new_model_collections_graphql_url() == "https://s/admin/api/2026-10/graphql.json"

    def test_no_old_pin_left_in_config_source(self):
        src = open(config_module.__file__, encoding="utf-8").read()
        assert "2024-04" not in src


class TestResolveApiVersion:
    def test_env_absent_uses_constant(self, env):
        assert resolve_api_version() == SHOPIFY_API_VERSION

    def test_env_empty_or_blank_uses_constant(self, env):
        env.setenv("SHOPIFY_API_VERSION", "   ")
        assert resolve_api_version() == SHOPIFY_API_VERSION

    def test_env_equal_is_accepted(self, env):
        env.setenv("SHOPIFY_API_VERSION", SHOPIFY_API_VERSION)
        assert resolve_api_version() == SHOPIFY_API_VERSION

    @pytest.mark.parametrize("bad", ["2024-04", "2026-01", "2026-07", "2099-01", "unstable"])
    def test_env_different_is_refused_with_a_clear_message(self, env, bad):
        env.setenv("SHOPIFY_API_VERSION", bad)
        with pytest.raises(ValueError) as exc:
            resolve_api_version()
        assert bad in str(exc.value)
        assert SHOPIFY_API_VERSION in str(exc.value)


class TestFromEnv:
    def test_env_absent_pins_constant(self, env):
        cfg = Config.from_env()
        assert cfg.api_version == SHOPIFY_API_VERSION
        assert cfg.api_url("products.json").startswith(
            f"https://shop.example.com/admin/api/{SHOPIFY_API_VERSION}/"
        )
        assert cfg.graphql_url() == f"https://shop.example.com/admin/api/{SHOPIFY_API_VERSION}/graphql.json"

    def test_env_equal_ok(self, env):
        env.setenv("SHOPIFY_API_VERSION", SHOPIFY_API_VERSION)
        assert Config.from_env().api_version == SHOPIFY_API_VERSION

    def test_env_different_exits_and_logs_the_cause(self, env, capsys):
        env.setenv("SHOPIFY_API_VERSION", "2024-04")
        with pytest.raises(SystemExit) as exc:
            Config.from_env()
        assert exc.value.code == 1
        assert "SHOPIFY_API_VERSION=2024-04" in capsys.readouterr().out


class TestServiceRefusesToStart:
    """app.py e' il punto di avvio di gunicorn: una env obsoleta = import fallito."""

    def test_stale_env_makes_app_import_fail_with_a_log_line(self, env, capsys):
        import app as app_module

        env.setenv("SHOPIFY_API_VERSION", "2024-04")
        with pytest.raises(RuntimeError):
            importlib.reload(app_module)
        out = capsys.readouterr().out
        assert "Avvio rifiutato" in out
        assert "SHOPIFY_API_VERSION=2024-04" in out

    def test_env_absent_or_equal_starts(self, env):
        import app as app_module

        importlib.reload(app_module)
        env.setenv("SHOPIFY_API_VERSION", SHOPIFY_API_VERSION)
        importlib.reload(app_module)
        assert app_module.app is not None


class _Resp:
    status_code = 200

    def json(self):
        return {"data": {"products": {"edges": [], "pageInfo": {"hasNextPage": False}}}}


class _Session:
    def __init__(self):
        self.urls = []
        self.headers = {}

    def post(self, url, json=None, **kw):
        self.urls.append(url)
        return _Resp()


class TestBothQueriesUseThePin:
    def test_sync_and_lag_check_queries_hit_the_pinned_version(self, env):
        from datetime import datetime, timezone

        from src.shopify_client import ShopifyClient

        client = ShopifyClient(Config.from_env())
        client._session = _Session()
        list(client.get_products_graphql(status="active", location_name="Magazzino"))
        client.get_recently_updated_products_graphql(datetime.now(timezone.utc))
        expected = f"https://shop.example.com/admin/api/{SHOPIFY_API_VERSION}/graphql.json"
        assert client._session.urls == [expected, expected]
