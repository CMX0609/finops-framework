"""Text limits shared by every function that publishes to SNS (1.4.0, open issue 23).

SNS Publish: "Subjects must be UTF-8 text with no line breaks or control
characters, and less than 100 characters long." AWS doesn't say whether that
counts characters or bytes, so subjects are kept to 99 UTF-8 bytes, which
satisfies both readings even with the 3-byte ellipsis.

shorten() came from finops-anomaly-processor (Step 3.7). finops-remediator
used to cut its subjects with [:100], one over the limit and by characters.
"""

SUBJECT_MAX_BYTES = 99
ELLIPSIS = "…"        # the single character "…" (3 bytes in UTF-8)


def utf8_len(text):
    """Length of text in UTF-8 bytes."""
    return len(text.encode("utf-8"))


def shorten(text, max_bytes):
    """text unchanged if it fits in max_bytes (UTF-8), else cut and ended with '…'.

    Cuts whole characters only, so a multi-byte character is never split.
    """
    if utf8_len(text) <= max_bytes:
        return text
    room = max_bytes - utf8_len(ELLIPSIS)
    if room < 0:                             # not even "…" fits
        return ""
    cut = text
    while cut and utf8_len(cut) > room:
        cut = cut[:-1]
    return cut.rstrip(" -,") + ELLIPSIS      # no dangling space or separator before "…"


def sns_subject(text):
    """An SNS subject of at most SUBJECT_MAX_BYTES, ended with '…' if it was cut."""
    return shorten(text, SUBJECT_MAX_BYTES)
