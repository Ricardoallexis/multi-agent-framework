"""SEC-T16: ordinary file paths do not trigger the long-token screen."""
from __future__ import annotations

from collections import Counter
import json
import math
from pathlib import Path
import random
import subprocess

import pytest

from multiagent import egress_guard


ROUTES = (
    "SITIO/en/homes-and-apartments/index",
    "SITIO/casas-y-departamentos/fotos/index",
)


def _previous_long_token(value: str) -> bool:
    """The SEC-T15 token decision, kept here as a regression oracle."""
    if egress_guard._HEX.fullmatch(value) or egress_guard._UUID.fullmatch(value):
        return False
    if egress_guard._has_mixed_case_digits(value):
        return True
    counts = Counter(value)
    entropy = -sum((count / len(value)) * math.log2(count / len(value)) for count in counts.values())
    return entropy >= 4.0


@pytest.mark.parametrize("route", ROUTES)
def test_ordinary_paths_pass_in_each_outbound_context(route: str) -> None:
    texts = (route, f"Open {route} for review.", json.dumps({"text": f"Review\n{route}\nnext"}))
    for text in texts:
        assert egress_guard.outbound_findings(text, include_entropy=True) == [], text


def test_random_detected_tokens_stay_detected() -> None:
    source = random.Random(16)
    alphabets = (
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/",
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_",
        "abcdefghijklmnopqrstuvwxyz0123456789/",
    )
    detected = 0
    for index in range(200_001):
        alphabet = alphabets[index % len(alphabets)]
        value = "".join(source.choices(alphabet, k=(32, 40, 64)[(index // 3) % 3]))
        if egress_guard._LONG_TOKEN.fullmatch(value) and _previous_long_token(value):
            detected += 1
            assert egress_guard._looks_secret_token(value), value
    assert detected > 100_000


def test_named_key_inside_a_path_still_wins() -> None:
    path = "docs/AKIA" + "A" * 16 + "/index"
    assert any(kind == "secret_key" for _, _, kind in egress_guard.outbound_findings(path, include_entropy=True))


def test_slashless_token_keeps_its_previous_decision() -> None:
    value = "correct-horse-battery-staple-again-now"
    assert egress_guard._looks_secret_token(value) == _previous_long_token(value)


def test_random_path_segments_stay_detected() -> None:
    for mixed in ("fotos/x7Kq9LmZ2pRtW4bN/index-de-la-casa-azul",
                  "SITIO/en/homes-2026/fotos/casa-12/index"):
        assert any(kind == "long_token" for _, _, kind in egress_guard.outbound_findings(mixed, include_entropy=True))
    grouped = "claves/totp/ABCDEFGH-JKLMNPQR/mi-cuenta"                  # a recovery code in two groups, without digits
    assert any(kind == "long_token" for _, _, kind in egress_guard.outbound_findings(grouped, include_entropy=True))
    guarded = 0
    source = random.Random(160)
    for _ in range(25_000):
        code = "".join(source.choices("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", k=16))
        path = f"claves/totp/{code}/mi-cuenta"
        if _previous_long_token(path):
            guarded += 1
            assert any(kind == "long_token" for _, _, kind in
                       egress_guard.outbound_findings(path, include_entropy=True)), path
    assert guarded > 20_000


def test_repository_path_false_alarms_have_a_fixed_ceiling() -> None:
    result = subprocess.run(["git", "ls-files", "-z"], cwd=Path(__file__).resolve().parents[1], capture_output=True, check=False)
    if result.returncode:
        pytest.skip("git ls-files is unavailable")
    paths = [path.decode("utf-8", "surrogateescape") for path in result.stdout.split(b"\0") if path]
    assert len(paths) > 500
    before = sum(any(_previous_long_token(match.group()) for match in egress_guard._LONG_TOKEN.finditer(path))
                 for path in paths)
    after = sum(any(kind == "long_token" for _, _, kind in egress_guard.outbound_findings(path, include_entropy=True))
                for path in paths)
    assert before > 50 and after < before * 0.6, (before, after)      # 132 and 63 of 1311 paths when this was written
