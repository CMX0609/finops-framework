"""finops_common.tokens: signing, verification, links and the cached key."""
from urllib.parse import parse_qs, urlparse

import boto3
import pytest

from finops_common import tokens

KEY = "k" * 64


def test_new_tokens_are_unique_and_url_safe():
    seen = {tokens.new_token() for _ in range(200)}
    assert len(seen) == 200
    assert all(len(t) == 32 and all(ch.isalnum() or ch in "-_" for ch in t) for t in seen)


def test_sign_and_verify_round_trip():
    t = tokens.new_token()
    assert tokens.verify(KEY, t, tokens.sign(KEY, t))


@pytest.mark.parametrize("token, sig", [
    ("other-token", None),          # signature of a different token
    (None, "x"), ("", "x"), ("t", ""), ("t", None),
])
def test_verify_rejects_wrong_or_missing_values(token, sig):
    good = tokens.sign(KEY, "real-token")
    assert not tokens.verify(KEY, token, sig if sig is not None else good)


def test_verify_rejects_signature_from_another_key():
    t = tokens.new_token()
    assert not tokens.verify(KEY, t, tokens.sign("another-key", t))


def test_link_carries_token_and_signature():
    link = tokens.approval_link("https://abc.lambda-url.ap-southeast-1.on.aws", "tok", "sig")
    parsed = urlparse(link)
    assert parsed.path == "/" and parse_qs(parsed.query) == {"t": ["tok"], "s": ["sig"]}


def test_load_key_reads_secret_once(aws):
    tokens.clear_key_cache()
    sm = boto3.client("secretsmanager")
    arn = sm.create_secret(Name="finops/approval-signing-key", SecretString=KEY)["ARN"]
    assert tokens.load_key(arn, client=sm) == KEY
    sm.update_secret(SecretId=arn, SecretString="changed")
    assert tokens.load_key(arn, client=sm) == KEY      # cached for the container's life
    tokens.clear_key_cache()
