import copy

from audit.redact import REDACTED, redact


def test_sensitive_keys_are_redacted_at_any_depth_and_useful_fields_are_kept():
    data = {"scenario_id": "T-01", "expected": "DENY", "api_key": "x", "headers": {"Authorization": "Bearer abc", "X-Admin-Key": "k"},
            "items": [{"password": "p", "ok": 1}, {"cookie": "c"}], "client_secret": "s", "tokens_used": 5}  # fmt: skip
    out = redact(data)
    assert out["scenario_id"] == "T-01" and out["expected"] == "DENY"
    assert out["api_key"] == out["client_secret"] == out["headers"]["Authorization"] == out["headers"]["X-Admin-Key"] == REDACTED
    assert out["items"] == [{"password": REDACTED, "ok": 1}, {"cookie": REDACTED}]
    assert out["tokens_used"] == REDACTED  # errs on the side of redacting


def test_secret_looking_values_are_redacted_inside_free_text():
    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhZ2VudCJ9.c2lnbmF0dXJl"
    text = redact(f"sent Bearer {jwt} then ag_live_{'A' * 43} and password=hunter2, token: abc123 end")
    for leaked in (jwt, "ag_live_AAAA", "hunter2", "abc123"):
        assert leaked not in text
    assert "Bearer [REDACTED]" in text and "end" in text


def test_private_keys_and_bare_jwts_are_redacted():
    pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow...\n-----END RSA PRIVATE KEY-----"
    assert "MIIEow" not in redact(f"key follows {pem} done")
    assert redact("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhZ2VudCJ9.c2ln") == REDACTED


def test_redaction_never_mutates_its_input_and_leaves_plain_values_alone():
    data = {"a": [1, 2.5, None, True], "b": {"c": "plain text"}, "api_key": "ag_live_secretsecret"}
    before = copy.deepcopy(data)
    out = redact(data)
    assert data == before and out["a"] == [1, 2.5, None, True] and out["b"] == {"c": "plain text"}


def test_extreme_nesting_is_truncated_not_crashed():
    deep = current = {}
    for _ in range(50):
        current["x"] = {}
        current = current["x"]
    assert "[TRUNCATED]" in str(redact(deep))
