from __future__ import annotations

import json

import pytest

from conftest import mock_route, verdict
from tana_audit_harness.config import (
    ConfigError,
    load_claims,
    load_config,
    parse_claims,
    parse_config,
    parse_waiver_arg,
)


def base(**route_extra):
    r1 = {"name": "r1", "type": "openai", "base_url": "http://localhost:8000/v1", "model": "model-a",
          "api_key_env": "ROUTE_A_KEY"}
    r1.update(route_extra)
    return {"routes": [r1, mock_route("r2", default=verdict())]}


def test_valid_config():
    cfg = parse_config(base())
    assert cfg.route_names == ["r1", "r2"] and cfg.routes[0].api_key_env == "ROUTE_A_KEY"


@pytest.mark.parametrize(
    "field", ["api_key", "apiKey", "API-KEY", "key", "token", "access_token", "secret", "password",
              "authorization", "headers", "x-api-key"]
)
def test_literal_key_fields_rejected(field):
    data = base()
    data["routes"][0][field] = "anything"
    with pytest.raises(ConfigError, match="literal credentials") as ei:
        parse_config(data)
    assert "anything" not in str(ei.value)


def test_literal_key_at_top_level_rejected():
    data = base()
    data["api_key"] = "x"
    with pytest.raises(ConfigError, match="literal credentials"):
        parse_config(data)


def test_key_shaped_value_rejected_without_echo():
    data = base()
    value = "s" + "k-" + "abcdefghijklmnop"
    data["routes"][0]["model"] = value
    with pytest.raises(ConfigError, match="looks like a literal credential") as ei:
        parse_config(data)
    assert value not in str(ei.value)


def test_max_tokens_and_env_names_allowed():
    cfg = parse_config(base(max_tokens=64))
    assert cfg.routes[0].max_tokens == 64


@pytest.mark.parametrize("bad", ["not a var", "1ABC", "A-B", ""])
def test_api_key_env_must_be_a_name(bad):
    with pytest.raises(ConfigError, match="api_key_env"):
        parse_config(base(api_key_env=bad))


def test_url_with_userinfo_rejected():
    with pytest.raises(ConfigError, match="credentials in URLs"):
        parse_config(base(base_url="https://user:pw@api.example.com"))


@pytest.mark.parametrize(
    "mutate,match",
    [
        (lambda d: d["routes"][0].update(type="browser"), "type"),
        (lambda d: d["routes"][0].update(base_url="ftp://x"), "base_url"),
        (lambda d: d["routes"][0].pop("model"), "model"),
        (lambda d: d["routes"][0].update(name="bad name"), "name"),
        (lambda d: d["routes"][0].update(name="r2"), "unique"),
        (lambda d: d["routes"][0].update(timeout_s=0), "timeout_s"),
        (lambda d: d["routes"][0].update(colour="blue"), "unknown field"),
        (lambda d: d.update(extra=1), "unknown field"),
        (lambda d: d["routes"].pop(), "at least 2"),
        (lambda d: d["routes"][1].update(required=False), "at least 2"),
        (lambda d: d.update(routes=[]), "non-empty"),
    ],
)
def test_invalid_configs(mutate, match):
    data = base()
    mutate(data)
    with pytest.raises(ConfigError, match=match):
        parse_config(data)


def test_cli_route_needs_argv_list():
    with pytest.raises(ConfigError, match="argv"):
        parse_config({"routes": [{"name": "c", "type": "cli", "argv": "echo hi"}, mock_route("m")]})


def test_waivers_validation():
    data = base()
    data["waivers"] = [{"route": "r1", "reason": "  ", "approved_by": "x"}]
    with pytest.raises(ConfigError, match="reason"):
        parse_config(data)
    data["waivers"] = [{"route": "r1", "reason": "ok", "approved_by": ""}]
    with pytest.raises(ConfigError, match="approved_by"):
        parse_config(data)
    data["waivers"] = [{"route": "zz", "reason": "ok", "approved_by": "x"}]
    with pytest.raises(ConfigError, match="unknown route"):
        parse_config(data)
    data["waivers"] = [{"route": "r1", "reason": "a", "approved_by": "x"}] * 2
    with pytest.raises(ConfigError, match="duplicate"):
        parse_config(data)


def test_parse_waiver_arg():
    w = parse_waiver_arg("r1=outage = yes", "me")
    assert (w.route, w.reason, w.approved_by) == ("r1", "outage = yes", "me")
    with pytest.raises(ConfigError):
        parse_waiver_arg("r1", "me")
    with pytest.raises(ConfigError):
        parse_waiver_arg("r1=", "me")


def test_load_config_errors(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        load_config(tmp_path / "nope.json")
    (tmp_path / "bad.json").write_text("{")
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(tmp_path / "bad.json")


def test_claims_parsing(tmp_path):
    p = tmp_path / "claims.jsonl"
    p.write_text(
        "# comment\n\n"
        + json.dumps({"id": "a", "claim": "x", "arbiter": {"argv": ["true"]}}) + "\n"
        + json.dumps({"id": "b", "claim": "y", "proposed_by": "r1", "context": "ctx"}) + "\n"
    )
    claims = load_claims(p, default_arbiter_timeout=7)
    assert claims[0].arbiter.timeout_s == 7 and claims[0].proposed_by == "input"
    assert claims[1].proposed_by == "r1" and claims[1].context == "ctx"


@pytest.mark.parametrize(
    "items,match",
    [
        ([], "no claims"),
        ([{"id": "a", "claim": "x"}, {"id": "a", "claim": "y"}], "unique"),
        ([{"id": "", "claim": "x"}], "id"),
        ([{"id": "a", "claim": " "}], "claim"),
        ([{"id": "a", "claim": "x", "arbiter": {"argv": "true"}}], "argv"),
        ([{"id": "a", "claim": "x", "arbiter": {"argv": ["true"], "shell": True}}], "arbiter"),
        ([{"id": "a", "claim": "x", "extra": 1}], "unknown"),
    ],
)
def test_bad_claims(items, match):
    with pytest.raises(ConfigError, match=match):
        parse_claims(items)


def test_bad_claims_file(tmp_path):
    p = tmp_path / "c.jsonl"
    p.write_text("{oops\n")
    with pytest.raises(ConfigError, match="line 1"):
        load_claims(p)
