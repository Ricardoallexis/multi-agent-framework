# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""SEC-T15: the outbound screen looks for emails in time that grows with the text, and finds the same ones as before."""
from __future__ import annotations

import random
import re
import time

import pytest

from multiagent import egress_guard

BEFORE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)      # the pattern of before, word for word
EMAILS = dict(egress_guard._PATTERNS)["email"]


def spans(pattern, text: str) -> list[tuple[int, int]]:
    return [m.span() for m in pattern.finditer(text)]


@pytest.mark.parametrize("text", [
    "", "@", "a@b", "a@b.c", "a@b.com", "%20a@b.com", "ñabc@b.com", "ñ.abc@b.com", "a@b.com@c.org", "a@b.com-x@c.org",
    "@b.com-x@c.org", "a@b.com_x@c.org", "a@b.co1", "a@b.com.", "...@b.com", "x...@b.com", "a@@b.com", "a@.b.com", "a b@c.dd,e@f.gg",
    "mailto:first.last+tag@sub.example.test?x=1", "a_b@c-d.ee", "KELVIN\u212a@b.com", "\u0131@b.com", "a@b.\u017f\u017f",
])
def test_the_cases_with_an_edge_read_as_before(text):
    assert spans(EMAILS, text) == spans(BEFORE, text)


def test_random_text_reads_as_before():
    source = random.Random(15)
    pieces = ["a", "B", "7", ".", "-", "_", "%", "+", "@", "@b.com", ".com", " ", "\n", "ñ", "\u212a", "/", "\\n", '"']
    found = 0
    for _ in range(20_000):
        text = "".join(source.choices(pieces, k=source.randint(1, 24)))
        expected = spans(BEFORE, text)
        assert spans(EMAILS, text) == expected, repr(text)
        found += len(expected)
    assert found > 5_000                                                      # the texts do hold emails


@pytest.mark.parametrize("word", ["%20a", "a.", "a-", "1-", "sk-"])
def test_a_long_word_without_an_email_is_read_at_once(word):
    size = 200_000                                                            # 25 times the time of 40 KB, where it took seconds
    for text in (word * (size // len(word)), "write to a@b.com " + word * (size // len(word))):
        started = time.perf_counter()
        spans(EMAILS, text)
        assert time.perf_counter() - started < 5                              # milliseconds; minutes before


def test_the_screen_still_hides_an_email_and_a_key_in_an_address():
    text = "Ask ana@example.test or open https://user:sk-" + "a1B2" * 8 + "@example.test/x"
    kinds = [kind for _, _, kind in egress_guard.outbound_findings(text)]
    assert kinds == ["email", "secret_key"]
    assert "ana@" not in egress_guard.redact(text, egress_guard.outbound_findings(text))
