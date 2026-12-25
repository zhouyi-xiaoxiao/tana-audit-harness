from __future__ import annotations

import json
import sys

import pytest

from conftest import FAKE_KEY, make_claims, make_config, mock_route, verdict
from tana_audit_harness.adapters import (
    AdapterError,
    AdapterTimeout,
    InvalidResponse,
    build_adapter,
    build_prompt,
    extract_first_json_object,
    json_objects,
    parse_reply,
)
from tana_audit_harness.config import ConfigError, parse_config
from tana_audit_harness.engine import dispatch, run_audit

CLAIM = make_claims({"id": "c1", "claim": "x holds"})[0]


def http_config(url, kind, timeout_s=5, key_env="TANA_TEST_KEY", model="model-a"):
    route = {"name": "r1", "type": kind, "base_url": url, "model": model, "timeout_s": timeout_s}
    if key_env:
        route["api_key_env"] = key_env
    return parse_config({"routes": [route, mock_route("m2", default=verdict())]})


# --------------------------------------------------------------------------- parse_reply


def test_parse_reply_strict_json():
    out = parse_reply(json.dumps(verdict("REFUTED", "medium", "counterexample n=3")))
    assert out == {"verdict": "REFUTED", "confidence": "medium", "reasoning": "counterexample n=3", "model": None}


def test_parse_reply_takes_the_first_object_with_a_verdict():
    text = 'For {"n": 3}:\n```json\n{"verdict": "holds", "confidence": "High", "reasoning": "ok"}\n``` {"verdict": "HOLDS"}'
    out = parse_reply(text)
    assert out["verdict"] == "HOLDS" and out["confidence"] == "high"


def test_parse_reply_rejects_two_different_verdicts():
    first, second = json.dumps(verdict("REFUTED", "high")), json.dumps(verdict("HOLDS", "high"))
    with pytest.raises(InvalidResponse, match="invalid_response: different verdicts in one reply"):
        parse_reply(f"{first}\n\nWait, that is not right. The claim holds.\n\n{second}")


@pytest.mark.parametrize("raw, read", [
    (r"$E = 37 \Rightarrow$ not 36", r"$E = 37 \Rightarrow$ not 36"),  # LaTeX, backslash not doubled
    (r"$E = 37 \\Rightarrow$ not 36", r"$E = 37 \Rightarrow$ not 36"),  # LaTeX, correct JSON
    (r"C:\users \u00e9 \" \q", 'C:\\users \u00e9 " \\q'),
    ("two\nlines", "two\nlines"),  # a line break that is not written as \\n
])
def test_parse_reply_accepts_stray_backslashes_and_line_breaks(raw, read):
    out = parse_reply('{"verdict": "REFUTED", "confidence": "high", "reasoning": "' + raw + '"}')
    assert (out["verdict"], out["reasoning"]) == ("REFUTED", read)


@pytest.mark.parametrize("rest", [
    '{"n": ' + "1" * 5000 + "}",  # Python refuses to read integers of this length
    '{"n": ' + "[" * 200_000,
    '{"n": ' * 200_000,
], ids=["long integer", "nested lists", "nested objects"])
def test_parse_reply_survives_json_that_python_cannot_read(rest):
    answer = json.dumps(verdict("HOLDS", "high"))
    assert parse_reply(answer + "\n" + rest)["verdict"] == "HOLDS"
    with pytest.raises(InvalidResponse):
        parse_reply(rest)


def test_parse_reply_rejects_a_verdict_that_is_not_text():
    answer = json.dumps(verdict("HOLDS", "high"))
    nested = '{"verdict": ' + "[" * 900 + "]" * 900 + "}"
    with pytest.raises(InvalidResponse):
        parse_reply(nested)
    with pytest.raises(InvalidResponse, match="different verdicts"):
        parse_reply(answer + nested)


def test_extract_skips_non_json_braces():
    assert extract_first_json_object('f(x) = {x} then {"a": 1}') == {"a": 1}
    assert extract_first_json_object("no braces") is None


def test_json_objects_does_not_look_inside_an_object():
    assert list(json_objects('{"a": {"b": 1}} and {"c": 2}')) == [{"a": {"b": 1}}, {"c": 2}]


@pytest.mark.parametrize(
    "text",
    [
        "no json here",
        json.dumps({"verdict": "MAYBE", "confidence": "high"}),
        json.dumps({"verdict": "MISSING", "confidence": "high"}),  # models may not claim MISSING
        json.dumps({"verdict": "HOLDS"}),  # confidence required
        json.dumps({"verdict": "HOLDS", "confidence": "certain"}),
        json.dumps({"verdict": "HOLDS", "confidence": "high", "reasoning": 42}),
        json.dumps(["HOLDS"]),
        "",
    ],
)
def test_parse_reply_invalid_raises(text):
    with pytest.raises(InvalidResponse, match="invalid_response"):
        parse_reply(text)


def test_parse_reply_non_text():
    with pytest.raises(InvalidResponse):
        parse_reply(None)


# --------------------------------------------------------------------------- OpenAI-compatible


def test_openai_success_and_auth_header(server, fake_key):
    cfg = http_config(server.url + "/v1", "openai")
    ad = build_adapter(cfg.routes[0])
    reply = ad.complete(build_prompt(CLAIM), CLAIM)
    assert json.loads(reply.text)["verdict"] == "HOLDS"
    assert reply.model == "model-x-served"
    req = server.requests[-1]
    assert req["path"] == "/v1/chat/completions"
    assert req["headers"]["authorization"] == "Bearer " + FAKE_KEY
    assert req["body"]["model"] == "model-a"
    assert req["body"]["messages"][0]["role"] == "system"
    assert "x holds" in req["body"]["messages"][1]["content"]


def test_openai_no_key_env_sends_no_auth(server):
    cfg = http_config(server.url, "openai", key_env=None)
    build_adapter(cfg.routes[0]).complete(build_prompt(CLAIM), CLAIM)
    assert "authorization" not in server.requests[-1]["headers"]


def test_missing_env_var_is_error_naming_variable_only(server, monkeypatch):
    monkeypatch.delenv("TANA_TEST_KEY", raising=False)
    cfg = http_config(server.url, "openai")
    with pytest.raises(AdapterError, match="TANA_TEST_KEY is not set"):
        build_adapter(cfg.routes[0]).complete(build_prompt(CLAIM), CLAIM)
    assert server.requests == []


def test_openai_http_500_is_missing_and_key_redacted(server, fake_key, tmp_path):
    server.behaviour = "500"
    cfg = http_config(server.url, "openai")
    with pytest.raises(AdapterError) as ei:
        build_adapter(cfg.routes[0]).complete(build_prompt(CLAIM), CLAIM)
    assert "HTTP 500" in str(ei.value)
    # The raw adapter error contains the echoed key; the engine must redact it.
    res = run_audit(cfg, [CLAIM], tmp_path)
    rv = res.records[0]["route_verdicts"]["r1"]
    assert rv["verdict"] == "MISSING"
    assert "HTTP 500" in rv["error"]
    assert "[REDACTED]" in rv["error"]
    for p in tmp_path.iterdir():
        assert FAKE_KEY not in p.read_text()
    assert FAKE_KEY not in json.dumps(res.summary)


def test_openai_malformed_json_is_missing(server, fake_key):
    server.behaviour = "malformed"
    cfg = http_config(server.url, "openai")
    out = dispatch({"r1": build_adapter(cfg.routes[0])}, CLAIM, [])
    assert out["r1"]["verdict"] == "MISSING"
    assert "invalid_response" in out["r1"]["error"]


def test_openai_unexpected_shape_is_missing(server, fake_key):
    server.behaviour = "badshape"
    cfg = http_config(server.url, "openai")
    out = dispatch({"r1": build_adapter(cfg.routes[0])}, CLAIM, [])
    assert out["r1"]["verdict"] == "MISSING"
    assert "choices" in out["r1"]["error"]


def test_openai_model_reply_not_a_verdict_is_missing(server, fake_key):
    server.reply_text = "I think it is probably fine."
    cfg = http_config(server.url, "openai")
    out = dispatch({"r1": build_adapter(cfg.routes[0])}, CLAIM, [])
    assert out["r1"]["verdict"] == "MISSING"
    assert out["r1"]["error"].startswith("InvalidResponse: invalid_response")


def test_openai_slow_response_times_out(server, fake_key):
    server.delay_s = 2.0
    cfg = http_config(server.url, "openai", timeout_s=0.3)
    with pytest.raises(AdapterTimeout):
        build_adapter(cfg.routes[0]).complete(build_prompt(CLAIM), CLAIM)
    out = dispatch({"r1": build_adapter(cfg.routes[0])}, CLAIM, [])
    assert out["r1"]["verdict"] == "MISSING"
    assert "timeout" in out["r1"]["error"].lower()


def test_connection_refused_is_missing(fake_key):
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    cfg = http_config(f"http://127.0.0.1:{port}", "openai", timeout_s=2)
    out = dispatch({"r1": build_adapter(cfg.routes[0])}, CLAIM, [])
    assert out["r1"]["verdict"] == "MISSING"
    assert "connection_error" in out["r1"]["error"]


def test_route_model_recorded_from_api(server, fake_key, tmp_path):
    cfg = http_config(server.url, "openai")
    res = run_audit(cfg, [CLAIM], tmp_path)
    rv = res.records[0]["route_verdicts"]["r1"]
    assert rv["model"] == "model-x-served" and rv["model_source"] == "api"
    route = [r for r in res.summary["routes"] if r["name"] == "r1"][0]
    assert route["configured_model"] == "model-a"
    assert route["reported_models"] == ["model-x-served"]
    assert route["model_mismatch"] is True
    assert res.summary["model_mismatch_routes"] == ["r1"]


# --------------------------------------------------------------------------- Anthropic-compatible


def test_anthropic_success_and_headers(server, fake_key):
    cfg = http_config(server.url, "anthropic")
    reply = build_adapter(cfg.routes[0]).complete(build_prompt(CLAIM), CLAIM)
    assert json.loads(reply.text)["verdict"] == "HOLDS"
    req = server.requests[-1]
    assert req["path"] == "/v1/messages"
    assert req["headers"]["x-api-key"] == FAKE_KEY
    assert req["headers"]["anthropic-version"] == "2023-06-01"
    assert "authorization" not in req["headers"]
    assert req["body"]["system"].startswith("You are one of several")
    assert req["body"]["messages"][0]["role"] == "user"
    assert req["body"]["max_tokens"] == 1024


def test_anthropic_500_key_redacted(server, fake_key, tmp_path):
    server.behaviour = "500"
    cfg = http_config(server.url, "anthropic")
    res = run_audit(cfg, [CLAIM], tmp_path)
    rv = res.records[0]["route_verdicts"]["r1"]
    assert rv["verdict"] == "MISSING" and FAKE_KEY not in rv["error"]
    assert FAKE_KEY not in (tmp_path / "verdicts.jsonl").read_text()


def test_anthropic_bad_shape_is_invalid(server, fake_key):
    server.behaviour = "badshape"
    cfg = http_config(server.url, "anthropic")
    with pytest.raises(InvalidResponse):
        build_adapter(cfg.routes[0]).complete(build_prompt(CLAIM), CLAIM)


def test_anthropic_timeout(server, fake_key):
    server.delay_s = 2.0
    cfg = http_config(server.url, "anthropic", timeout_s=0.3)
    out = dispatch({"r1": build_adapter(cfg.routes[0])}, CLAIM, [])
    assert out["r1"]["verdict"] == "MISSING" and "timeout" in out["r1"]["error"].lower()


# --------------------------------------------------------------------------- CLI adapter


def cli_cfg(code, timeout_s=10, model=None):
    route = {"name": "c", "type": "cli", "argv": [sys.executable, "-c", code], "timeout_s": timeout_s}
    if model:
        route["model"] = model
    return parse_config({"routes": [route, mock_route("m2", default=verdict())]})


def test_cli_adapter_reads_stdin_and_parses_stdout():
    code = (
        "import sys, json; p = sys.stdin.read(); "
        "print(json.dumps({'verdict': 'HOLDS' if 'x holds' in p else 'REFUTED', "
        "'confidence': 'medium', 'reasoning': 'saw prompt', 'model': 'model-cli-reported'}))"
    )
    cfg = cli_cfg(code, model="model-c")
    out = dispatch({"c": build_adapter(cfg.routes[0])}, CLAIM, [])
    assert out["c"]["verdict"] == "HOLDS"
    assert out["c"]["model"] == "model-cli-reported" and out["c"]["model_source"] == "reply"


def test_cli_adapter_falls_back_to_configured_model_label():
    code = "import json; print(json.dumps({'verdict': 'UNSURE', 'confidence': 'low'}))"
    out = dispatch({"c": build_adapter(cli_cfg(code, model="model-c").routes[0])}, CLAIM, [])
    assert out["c"]["model"] == "model-c" and out["c"]["model_source"] == "config"


def test_cli_adapter_nonzero_exit_is_missing():
    out = dispatch({"c": build_adapter(cli_cfg("import sys; sys.stderr.write('bad'); sys.exit(3)").routes[0])}, CLAIM, [])
    assert out["c"]["verdict"] == "MISSING"
    assert "exit code 3" in out["c"]["error"] and "bad" in out["c"]["error"]


def test_cli_adapter_timeout_is_missing():
    ad = build_adapter(cli_cfg("import time; time.sleep(5)", timeout_s=0.3).routes[0])
    with pytest.raises(AdapterTimeout):
        ad.complete(build_prompt(CLAIM), CLAIM)
    out = dispatch({"c": ad}, CLAIM, [])
    assert out["c"]["verdict"] == "MISSING" and "timeout" in out["c"]["error"].lower()


def test_cli_adapter_spawn_failure_is_missing(tmp_path):
    cfg = parse_config(
        {
            "routes": [
                {"name": "c", "type": "cli", "argv": [str(tmp_path / "does-not-exist")]},
                mock_route("m2", default=verdict()),
            ]
        }
    )
    out = dispatch({"c": build_adapter(cfg.routes[0])}, CLAIM, [])
    assert out["c"]["verdict"] == "MISSING" and "spawn_error" in out["c"]["error"]


def test_cli_adapter_never_uses_shell(tmp_path):
    marker = tmp_path / "pwned"
    # If a shell were used, the ';' would run a second command creating the marker.
    cfg = cli_cfg("import json; print(json.dumps({'verdict':'HOLDS','confidence':'low'}))")
    cfg.routes[0].argv = [sys.executable, "-c", "print(1)", f"; touch {marker}"]
    dispatch({"c": build_adapter(cfg.routes[0])}, CLAIM, [])
    assert not marker.exists()


# --------------------------------------------------------------------------- mock adapters


def test_callable_must_back_mock_route():
    cfg = cli_cfg("print(1)")
    with pytest.raises(ConfigError):
        build_adapter(cfg.routes[0], {"c": lambda p, c: "x"})


def test_scripted_mock_raw_and_missing_script():
    cfg = make_config([mock_route("a", script={"c1": {"raw": "garbage"}}), mock_route("b")])
    out = dispatch({r.name: build_adapter(r) for r in cfg.routes}, CLAIM, [])
    assert out["a"]["verdict"] == "MISSING" and "invalid_response" in out["a"]["error"]
    assert out["b"]["verdict"] == "MISSING" and "no scripted reply" in out["b"]["error"]
