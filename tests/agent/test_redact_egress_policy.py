"""Redaction policy for text sent to remote readers."""

import pytest


@pytest.fixture(autouse=True)
def enable_secret_redaction(monkeypatch):
    monkeypatch.setattr("agent.redact._REDACT_ENABLED", True)


class TestRedactForEgress:
    """``redact_for_egress`` is the single scrub every remote-reader surface (gateway chat, A2A, monitoring)
    calls; there is no second pattern list to keep in sync."""

    def test_opaque_bearer_without_vendor_prefix_is_masked(self):
        from agent.redact import redact_for_egress
        out = redact_for_egress("curl -H 'Authorization: Bearer opaque0123456789abcdef' https://x.example")
        assert "opaque0123456789abcdef" not in out
        assert "https://x.example" in out

    def test_bearer_sweep_masks_real_tokens_not_the_english_word(self):
        from agent.redact import redact_for_egress
        prose = "I'm the bearer of bad news: the deploy failed"
        assert redact_for_egress(prose) == prose
        assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in redact_for_egress("Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9")

    def test_egress_withholds_text_when_redactor_raises(self, monkeypatch):
        from agent import redact as R
        monkeypatch.setattr(R, "redact_sensitive_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        text = "credential-value"
        assert R.redact_for_egress(text) == R.REDACTION_UNAVAILABLE

    def test_forced_copy_scrubs_secrets_when_normal_egress_is_disabled(self, monkeypatch):
        from agent import redact as R

        monkeypatch.setattr(R, "_REDACT_ENABLED", False)
        token = "opaque0123456789abcdef"
        text = f"Authorization: Bearer {token}"
        assert R.redact_for_egress(text) == text
        assert token not in R.redact_for_egress(text, force=True)

    def test_registered_vault_value_is_scrubbed_with_redaction_disabled(self, monkeypatch):
        from agent import redact as R

        monkeypatch.setattr(R, "_REDACT_ENABLED", False)
        value = "test-vault-value-with-no-credential-prefix"
        R.register_vault_redaction_value(value)
        try:
            assert value not in R.redact_for_egress(f"output: {value}")
        finally:
            R.clear_vault_redaction_values()

    def test_forced_copy_withholds_text_when_redactor_raises(self, monkeypatch):
        from agent import redact as R

        def unavailable(*args, **kwargs):
            raise RuntimeError("redactor unavailable")

        monkeypatch.setattr(R, "redact_sensitive_text", unavailable)
        assert R.redact_for_egress("credential-value", force=True) == R.REDACTION_UNAVAILABLE
