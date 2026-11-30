"""finops_common.text: SNS subject limit and shorten() (1.4.0, open issue 23)."""
import pytest

import finops_common
from finops_common.text import ELLIPSIS, SUBJECT_MAX_BYTES, shorten, sns_subject, utf8_len


def test_layer_version_and_limit():
    assert finops_common.__version__ == "1.4.0"
    assert SUBJECT_MAX_BYTES == 99                   # SNS: "less than 100 characters"
    assert utf8_len(ELLIPSIS) == 3


# Moved from tests/test_anomaly_processor.py (Step 3.7) with the function.
@pytest.mark.parametrize("text, max_bytes, expected", [
    ("Amazon EC2", 20, "Amazon EC2"),                 # fits: unchanged
    ("Amazon EC2", 10, "Amazon EC2"),                 # exactly fits
    ("Amazon EC2", 9, "Amazon…"),                     # cut; trailing space dropped before "…"
    ("Amazon Elastic Compute Cloud - Compute", 33, "Amazon Elastic Compute Cloud…"),  # no dangling " -"
    ("Amazon EC2", 3, "…"),
    ("Amazon EC2", 2, ""),                            # no room even for "…"
])
def test_shorten(text, max_bytes, expected):
    assert shorten(text, max_bytes) == expected


def test_shorten_never_splits_a_multibyte_character():
    # "é" is 2 bytes: 6 bytes leave room for "é" (2) + "…" (3), not "éé" (4) + "…"
    assert shorten("éééé", 6) == "é…"
    assert shorten("éééé", 7) == "éé…"


def test_short_subject_unchanged():
    s = "[finops] 2 new findings - ACTIVE (LAB)"
    assert sns_subject(s) == s


def test_subject_of_exactly_99_bytes_unchanged():
    s = "x" * 99
    assert sns_subject(s) == s


def test_subject_of_100_characters_is_cut_to_99_bytes():
    out = sns_subject("x" * 100)
    assert out == "x" * 96 + "…" and utf8_len(out) == 99


def test_multibyte_subject_under_100_characters_is_cut_by_bytes():
    # 60 characters but 120 bytes: [:100] would have passed it whole
    out = sns_subject("é" * 60)
    assert utf8_len(out) <= 99 and out.endswith("…") and len(out) < 60
