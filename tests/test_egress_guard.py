"""Synthetic, offline checks of the outbound boundary."""
from __future__ import annotations

from dataclasses import replace
import json
import random
import re
import time
import types

import pytest

import multiagent.egress_guard as egress_guard
from cmp_harness import make_system, get
from multiagent.adapters.fake import FakeAdapter
from multiagent.call_guards import CallContext, GuardEnvironment, Pause, Stop, build_call_guards
from multiagent.catalog import ModelSpec
from multiagent.contracts import ContentOutput, ModelTier, SocialPostRequest, TaskRequirements
from multiagent.model_router import ModelBinding, ModelRouter
from multiagent.run_service import PersonRequired
from multiagent.egress_guard import (
    EVENT_APPROVED, EVENT_RELEASED, EgressGuard, approval_from_pause, findings, redact,
)
from multiagent.secret_gate import masked_sample, scan_text
from multiagent.workflows import WorkflowStep
from multiagent.workflow_validation import structural_issues


TEXT = "Write to person@example.test using sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890."


def call(text=TEXT, *, tier="cloud", ordinal=1, replace_outgoing=None):
    spec = ModelSpec("synthetic", "lab", "synthetic", tier, True, False)
    return CallContext(model_id=spec.id, spec=spec, run_id="run", step_id="write", attempt=1,
                       ordinal=ordinal, outgoing_text=text, replace_outgoing=replace_outgoing)


def test_detectors_and_stable_redaction_without_reverse_map():
    text = TEXT + " Another person@example.test; Bearer ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    matches = findings(text)
    result = redact(text, matches)
    assert "person@example.test" not in result
    assert "sk-ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890" not in result
    assert "[REDACTED:email:1]" in result and "[REDACTED:email:2]" in result
    assert "[REDACTED:secret_key:1]" in result and "[REDACTED:bearer:1]" in result


@pytest.mark.parametrize("value", [
    "AIzaABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789abc", "sk_live_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234",
    "xoxb-123456789012-abcdefghijklmnopqrstuvwxyz", "github_pat_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456",
    "eyJabcdefghijk.eyJ1234567890.abcdefghijk", "Authorization: Basic YWxhZGRpbjpvcGVuc2VzYW1l",
    "aws_secret_access_key=syntheticSecretValue123456", "password=syntheticPassword123456",
    "-----BEGIN ENCRYPTED PRIVATE KEY-----\nsynthetic\n", "-----BEGIN PGP PRIVATE KEY-----\nsynthetic\n",
    "+34 612 345 678", "612345678", "123-45-6789", "ABCD010101XYZ", "ABCD010101HDFRRL09",
    "12345678Z", "ES9121000418450200051332", "4111 1111 1111 1111",
])
def test_synthetic_detector_families(value):
    matches = findings(value)
    assert matches, value
    assert value not in redact(value, matches)


def test_overlapping_findings_cover_the_union():
    value = "-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----person@example.test"
    assert value not in redact(value, findings(value))
    assert "person@example.test" not in redact(value, findings(value))
    assert redact("abcdefgh", [(0, 5, "first"), (3, 8, "second")]) == "[REDACTED:first:1]"


def test_long_token_ignores_framework_references_and_public_identifiers():
    values = [
        "blob:sha256:" + "a1" * 32,
        "sha256=" + "a1" * 32,
        "[resumido · blob:sha256:" + "a1" * 32 + "]",
        "a1" * 20,
        "1" * 64,
        "123e4567-e89b-12d3-a456-426614174000",
        "https://example.test/articles/a-public-article-slug-with-many-lowercase-words",
    ]
    for value in values:
        assert not findings(value, include_entropy=True), value
        assert EgressGuard({"action": "block"}).check(call(value), {"events": []}).__class__.__name__ == "Proceed"


@pytest.mark.parametrize("value", [
    "https://api.example.test/v1/AbcdEFGHijklMNOP1234567890qrstuvwxyz",
    "https://hooks.example.test/api/webhooks/T0AB/B0CD/AbcdEFGHijklMNOP1234567890qrstuvwxyz",
    "https://files.example.test/s/AbcdEFGHijklMNOP1234567890qrstuvwxyz",
])
def test_synthetic_long_token_in_url_path_blocks(value):
    assert any(kind == "long_token" for _, _, kind in findings(value, include_entropy=True))
    assert isinstance(EgressGuard({"action": "block"}).check(call(value), {"events": []}), Stop)


def test_excluded_hex_and_uuid_do_not_hide_other_detectors(monkeypatch):
    for value in ("12345678901234567890123456789012", "123e4567-e89b-12d3-a456-426614174000"):
        monkeypatch.setattr(egress_guard, "_PATTERNS", egress_guard._PATTERNS +
                            (("synthetic_detector", re.compile(re.escape(value))),))
        matches = findings(value, include_entropy=True)
        assert any(kind == "synthetic_detector" for _, _, kind in matches), value


@pytest.mark.parametrize("value", [
    "A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6",
    "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6",
    "QmFzZTY0U3ludGhldGljVG9rZW4xMjM0NTY3ODkw",
])
def test_obvious_synthetic_long_secrets_still_block(value):
    assert any(kind == "long_token" for _, _, kind in findings(value, include_entropy=True))
    assert isinstance(EgressGuard({"action": "block"}).check(call(value), {"events": []}), Stop)


def test_unknown_action_and_missing_text_fail_closed():
    for action in ("blokc", False):
        with pytest.raises(ValueError):
            EgressGuard({"action": action})
    for action in ("block", "escalate"):
        assert isinstance(EgressGuard({"action": action}).check(call(None), {"events": []}), Stop)
    assert findings("A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6", include_entropy=True)
    assert not findings("A1B2C3D4E5F6G7H8I9J0K1L2M3N4O5P6")
    changed = {"action": "block"}
    guard = EgressGuard(changed)
    changed["action"] = "allow"
    assert isinstance(guard.check(call(), {"events": []}), Stop)
    assert TEXT not in repr(call())


def test_each_action_and_local_scope():
    emitted = []
    outgoing = []
    state = {"events": []}
    assert EgressGuard({"action": "redact"}, emit=lambda k, p: emitted.append((k, p))).check(
        call(replace_outgoing=outgoing.append), state).__class__.__name__ == "Proceed"
    assert TEXT not in outgoing and "person@example.test" not in outgoing[0]
    assert "person@example.test" not in repr(emitted)
    assert isinstance(EgressGuard({"action": "block"}).check(call(), state), Stop)
    assert isinstance(EgressGuard({"action": "escalate"}).check(call(), state), Pause)
    assert EgressGuard({"action": "block"}).check(call(tier="local"), state).__class__.__name__ == "Proceed"
    assert isinstance(EgressGuard({"action": "block", "include_local": True}).check(call(tier="local"), state), Stop)


def test_approval_is_for_same_text_and_one_call_only():
    emitted = []
    guard = EgressGuard({"action": "escalate"}, emit=lambda k, p: emitted.append((k, p)))
    paused = guard.check(call(), {"events": []})
    assert isinstance(paused, Pause)
    approval = approval_from_pause({"step_id": "write", "attempt": 1, "model_id": "synthetic",
                                    "request": paused.request}, approval_id="synthetic-id", by="human", channel="cli")
    state = {"events": [{"event_type": EVENT_APPROVED, "payload": approval}]}
    assert guard.check(call(), state).__class__.__name__ == "Proceed"
    assert emitted[0][0] == EVENT_RELEASED
    with pytest.raises(Exception, match="Cannot record egress approval use"):
        EgressGuard({"action": "escalate"}).check(call(), state)
    assert isinstance(guard.check(call(TEXT + " changed"), state), Pause)
    assert isinstance(guard.check(call(ordinal=2), state), Pause)
    state["events"].append({"event_type": EVENT_RELEASED, "payload": emitted[0][1]})
    assert isinstance(guard.check(call(), state), Pause)


def test_without_egress_or_default_chain_has_no_egress_guard():
    assert "egress" not in build_call_guards(GuardEnvironment()).names


def test_step_policy_validation():
    base = WorkflowStep("write", "writer", "writer/base", 1, [], "text", "local_default", None,
                        False, None, False)
    assert not [i for i in structural_issues(type("Definition", (), {"id": "x", "max_iterations": 0,
                       "description": None, "inputs": [], "steps": [base]})()) if i.location.endswith("egress")]
    invalid = replace(base, egress={"action": "allow"})
    assert any(i.location.endswith("egress.action") for i in structural_issues(type("Definition", (), {"id": "x",
                       "max_iterations": 0, "description": None, "inputs": [], "steps": [invalid]})()))


def test_real_run_escalation_approval_and_rejection(tmp_path):
    system = make_system(tmp_path)
    system.settings.egress_default = "escalate"
    # The scripted provider is local in the fixture; classify it as cloud to exercise the catalog boundary.
    system.catalog.models["local_default"] = replace(system.catalog.models["local_default"], tier="cloud")
    def begin(topic):
        run = system.run_service.create_social_post(SocialPostRequest(
            project_name="synthetic", objective="Write a sample", topic=topic))
        system.worker.process_once()
        return run["id"]

    run_id = begin("person@example.test")
    run = get(system, run_id)
    assert run["waiting_reason"] == "egress_review"
    assert not system.ollama.prompts
    assert "person@example.test" not in repr([e for e in run["events"] if e["event_type"] == "call_paused"])
    try:
        system.run_service.approve(run_id, recorded_only=True)
    except PersonRequired:
        pass
    else:
        raise AssertionError("Unauthenticated approval must be refused")
    assert get(system, run_id)["waiting_reason"] == "egress_review"
    system.run_service.approve(run_id, by="tester", channel="cli")
    system.worker.process_once()
    assert system.ollama.prompts
    assert "egress_released" in [e["event_type"] for e in get(system, run_id)["events"]]

    second = begin("second@example.test")
    assert get(system, second)["waiting_reason"] == "egress_review"
    system.run_service.reject(second, "no", by="tester", channel="cli")
    assert get(system, second)["status"] == "failed"
    assert any(e["payload"].get("type") == "EgressBlocked" and
               e["payload"].get("code") == "egress_blocked" for e in get(system, second)["events"])


def test_real_run_redacts_before_provider_and_blocks_without_invoking(tmp_path):
    system = make_system(tmp_path)
    system.catalog.models["local_default"] = replace(system.catalog.models["local_default"], tier="cloud")

    def begin(topic):
        run = system.run_service.create_social_post(SocialPostRequest(
            project_name="synthetic", objective="Write a sample", topic=topic))
        system.worker.process_once()
        return get(system, run["id"])

    system.settings.egress_default = "redact"
    redacted = begin("person@example.test")
    assert "person@example.test" not in system.ollama.prompts[0]
    assert "[REDACTED:email:1]" in system.ollama.prompts[0]
    assert any(e["event_type"] == "egress_redacted" for e in redacted["events"])

    system.settings.egress_default = "block"
    before = len(system.ollama.prompts)
    blocked = begin("other@example.test")
    assert blocked["status"] == "failed"
    assert len(system.ollama.prompts) == before
    assert any(e["event_type"] == "egress_blocked" for e in blocked["events"])
    assert any(e["payload"].get("type") == "EgressBlocked" and
               e["payload"].get("code") == "egress_blocked" for e in blocked["events"])


def test_without_policy_real_run_keeps_original_text(tmp_path):
    system = make_system(tmp_path)
    system.catalog.models["local_default"] = replace(system.catalog.models["local_default"], tier="cloud")
    run = system.run_service.create_social_post(SocialPostRequest(
        project_name="synthetic", objective="Write a sample", topic="person@example.test"))
    system.worker.process_once()
    assert "person@example.test" in system.ollama.prompts[0]
    assert not any(e["event_type"].startswith("egress_") for e in get(system, run["id"])["events"])


def test_dry_run_uses_the_replaced_outgoing_prompt():
    class CaptureFake(FakeAdapter):
        sent = None

        def generate_structured(self, *, spec, prompt, output_schema, requires_web=False, effort=None):
            self.sent = prompt
            return super().generate_structured(spec=spec, prompt=prompt, output_schema=output_schema,
                                               requires_web=requires_web, effort=effort)

    fake = CaptureFake()
    router = ModelRouter(object(), {"fake": fake}, dry_run=True)
    router.execute(binding=ModelBinding("unused"),
                   requirements=TaskRequirements(requires_web=False, output_schema="ContentOutput", tier=ModelTier.CLOUD),
                   prompt="person@example.test", output_schema=ContentOutput,
                   before_call=lambda ctx: ctx.replace_outgoing("[REDACTED:email:1]"))
    assert fake.sent == "[REDACTED:email:1]"


# ---------- SEC-T20: a password, a PIN or a key named in plain words, in Spanish or in English ----------
KEY = "Zorro2026Azul"
EASY = "casa1234"
PIN = "4821"
EMAIL = "person@example.test"
LONG = "Zq7" * 14
JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJzeW50aGV0aWMifQ.FAKEsignature0123"


def in_a_form(phrase, *, ensure_ascii=False):
    """The phrase between two lines of a JSON text, as the steps of an office send it."""
    return json.dumps({"text": f"Nombre: Ana\n{phrase}\nModelo: Domo"}, ensure_ascii=ensure_ascii)


def kinds(text):
    return [kind for _, _, kind in egress_guard.outbound_findings(text, include_entropy=True)]


@pytest.mark.parametrize("phrase,secret", [
    (f"password: {KEY}", KEY),
    (f"contraseña: {KEY}", KEY),
    (f"contrasena: {KEY}", KEY),
    (f"CONTRASEÑA: {EASY}", EASY),
    (f"contraseña: {EASY}", EASY),
    (f"contraseña={EASY}", EASY),
    ("contraseña: sencilla", "sencilla"),
    (f"mi contraseña es {KEY}", KEY),
    (f"mi contrasena es {EASY}", EASY),
    (f"La contraseña es: {EASY}", EASY),
    ("La contraseña es: sencilla", "sencilla"),
    (f"the password is {EASY}", EASY),
    (f"The password is: {EASY}", EASY),
    (f"my password is {KEY}", KEY),
    (f"Contraseña del wifi: {EASY}", EASY),
    (f"la contraseña del wifi es {EASY}", EASY),
    (f"La clave es la contraseña: {EASY}", EASY),
    (f"token es clave: {KEY}", KEY),
    (f"password: contraseña: {EASY}", EASY),
    (f"contrasen\u0303a: {EASY}", EASY),                     # the accent typed as a mark of its own
    (f"Contraseña del teléfono: {EASY}", EASY),
    ("clave: Ñandú2026", "2026"),
    (f"PIN: {PIN}", PIN),
    (f"pin={PIN}", PIN),
    (f"mi pin es {PIN}", PIN),
    (f"my pin is {PIN}", PIN),
    (f"Mi PIN es {PIN}.", PIN),
    (f"Mi PIN es: {PIN}, no lo olvides", PIN),
    (f'PIN: "{PIN}"', PIN),
    (f"PIN: [{PIN}]", PIN),
    ("PIN: 123456", "123456"),
    (f"clave: {KEY}", KEY),
    (f"clave={KEY}", KEY),
    (f"mi clave es {KEY}", KEY),
    (f"clave de API: {KEY}", KEY),
    (f"clave de acceso: {KEY}", KEY),
    (f"la clave de acceso es {KEY}", KEY),
    (f"pwd: {KEY}", KEY),
    (f"pwd={KEY}", KEY),
    (f"pwd is {KEY}", KEY),
    (f"token: {KEY}", KEY),
    (f"token={KEY}", KEY),
    (f"token is {KEY}", KEY),
    (f"api key: {KEY}", KEY),
    (f"api key={KEY}", KEY),
    (f"the api key is {KEY}", KEY),
    # bold, quotes, a table and the tags of a page
    (f"**Contraseña:** {EASY}", EASY),
    (f"**Contraseña**: {EASY}", EASY),
    (f"Contraseña: **{EASY}**", EASY),
    (f"contraseña: ***{EASY}***", EASY),
    (f'contraseña: "{EASY}"', EASY),
    (f"clave: `{KEY}`", KEY),
    (f"| Contraseña: | {EASY} |", EASY),
    (f"<b>Contraseña:</b> {EASY}", EASY),
    (f"Contraseña:<br> {EASY}", EASY),
    (f"<p>Clave: {KEY}</p>", KEY),
    # a real value where a blank could be
    (f"Contraseña:\n- {EASY}", EASY),
    (f"contraseña: - {EASY}", EASY),
    (f"contraseña: [{KEY}]", KEY),
    (f"contraseña: [{EASY}]", EASY),
    (f"contraseña: <{KEY}>", KEY),
    (f"contraseña: [la del wifi {KEY}]", KEY),
    (f"clave: [{KEY}]", KEY),
    (f"clave: <la nueva {KEY}>", KEY),
    (f"contraseña: ________ contraseña: {EASY}", EASY),
])
def test_a_secret_named_in_plain_words_is_stopped_and_covered(phrase, secret):
    matches = findings(phrase)
    assert [kind for _, _, kind in matches] == ["secret_key"], phrase
    assert secret not in redact(phrase, matches)
    for text in (phrase, in_a_form(phrase), in_a_form(phrase, ensure_ascii=True)):
        assert kinds(text) == ["secret_key"], text
        assert secret not in redact(text, egress_guard.outbound_findings(text, include_entropy=True))
    verdict = EgressGuard({"action": "block"}).check(call(phrase), {"events": []})
    assert isinstance(verdict, Stop) and verdict.details["findings"] == {"secret_key": 1}


@pytest.mark.parametrize("phrase", [f"PIN: {PIN}", f"Mi PIN es {PIN}.", f"PIN del banco: {PIN}"])
def test_the_sample_of_a_pin_shows_none_of_its_digits(phrase):
    assert masked_sample(phrase, scan_text(phrase)) == "secret_key: ***"
    assert redact(phrase, scan_text(phrase)) == phrase.replace(PIN, "[REDACTED:secret_key:1]")


@pytest.mark.parametrize("phrase", [
    "Palabra clave: mantenimiento",
    "Palabra clave: Cámaras",
    "Fecha clave: 15/01/2026",
    "La clave es responder en 24 horas",
    "token: 4096",
    "Clave del producto: DS2CD1043",
    "clave: CAM-4MP-01",
    "Olvidé mi contraseña",
    "La contraseña es obligatoria",
    "La contraseña es obligatoria.",
    "The password is required",
    "El pin es de 4 dígitos",
    "PIN: 123",
    "PIN: 2026-01-15",
    # the tags of a page are not part of the value
    "<p>Clave del producto: DS2CD1043</p>",
    "<h2>La contraseña es obligatoria</h2>",
    "<td>token: 4096</td><td>Modelo</td>",
    # a blank that waits to be filled in, as an app is asked to leave (``services/office_app_step.py``)
    "contraseña: [tu contraseña]",
    "contraseña: [tu contraseña].",
    "contraseña: [tu contraseña], y el usuario",
    "La contraseña es: [tu contraseña]",
    "La contraseña es [contraseña de 8 caracteres]",
    "contraseña: [Contraseña de 8 caracteres]",
    "**Contraseña:** [tu contraseña]",
    "contraseña: **[tu contraseña]**",
    '"contraseña: [tu contraseña]"',
    "Contraseña del wifi: [pendiente]",
    "password del wifi: [your password]",
    "PIN: [your PIN]",
    "PIN: ____",
    "contraseña: ________",
    "contraseña: ________.",
    "contraseña:________",
    "contraseña: <clave>",
    "contraseña: <tu clave>;",
    "contraseña: ***",
    "contraseña: ***.",
    "contraseña: ...",
    "clave: [tu clave de API]",
    "clave: <clave>",
    "token: ***",
    "- Usuario:\n- Contraseña:\n- Botón de entrar",
    '{"etiqueta":"Contraseña:","ayuda":"Mínimo 8"}',
    # what a chat already had covered
    "contraseña: [REDACTED:bearer:1]",
    "mi clave es [REDACTED:long_token:12]",
    # known limits: words that are not only for secrets need capitals, small letters and digits
    "clave: casa1234",
    "clave: [casa1234]",
])
def test_ordinary_phrases_and_blanks_are_not_stopped(phrase):
    for text in (phrase, in_a_form(phrase), in_a_form(phrase, ensure_ascii=True)):
        assert findings(text) == [] == egress_guard.outbound_findings(text, include_entropy=True), text
        assert not isinstance(EgressGuard({"action": "block"}).check(call(text), {"events": []}), Stop)


@pytest.mark.parametrize("phrase", [
    "Wi-Fi password: [your password]", "password: [your password]", "password: ________",
    "api_key=<key>", "password: ***", "contraseña: [tu contraseña]", "clave: <clave>",
])
def test_sec_t21_blanks_are_not_secrets_even_after_strong_labels(phrase):
    assert kinds(phrase) == kinds(in_a_form(phrase)) == []


@pytest.mark.parametrize("phrase", [
    f"password: {EASY}", f"password: [{EASY}]", f"api_key=<{KEY}>",
    f"contraseña: [{KEY}]", f"clave: [{KEY}]",
    # The blank is still there and the value is after it, in the same line.
    f"password: [your password] {KEY}", f"password: ____ {KEY}", f"api_key=<key>: {KEY}", f"contraseña: [tu contraseña], {KEY}",
])
def test_sec_t21_real_values_are_still_secrets(phrase):
    assert kinds(phrase) == kinds(in_a_form(phrase)) == ["secret_key"]


@pytest.mark.parametrize("phrase", [
    "password: [your password] (at least 8 characters)", "Password: ________ Date: ________", "contraseña: [tu contraseña], 2.º piso",
    "password: [your password]\nRoom5A is open until ten", "password: ____\n\nWorkshop2026Room is free",
])
def test_sec_t21_what_follows_a_blank_is_not_a_secret_by_itself(phrase):
    assert kinds(phrase) == kinds(in_a_form(phrase)) == []


@pytest.mark.parametrize("text,kind", [
    (f"token: {JWT}", "bearer"), (f"mi clave es {JWT}", "bearer"), (f"token:\n{JWT}", "bearer"),
    ("token: " + LONG, "long_token"), ("token:\n" + LONG, "long_token"),
    (f"password: {JWT}", "secret_key"),
    ("token: \\u005Aorro2026\\u0061", "secret_key"),               # letters that need no escape, written as escapes
    ("token: sk-" + "FAKE0123" * 4, "secret_key"), ("clave: " + EMAIL, "email"), ("ana@example.token: " + KEY, "secret_key"),
])
def test_a_word_before_a_secret_does_not_change_the_kind_it_already_had(text, kind):
    assert kinds(text) == [kind]
    assert kinds(in_a_form(text)) == [kind]


def test_an_address_after_a_name_is_still_personal_data_when_only_that_is_asked():
    text = "contraseña: " + EMAIL
    assert kinds(text) == ["secret_key"]
    assert [kind for *_, kind in egress_guard.outbound_findings(text, kinds={"email", "phone"})] == ["email"]


def test_everything_that_was_stopped_stays_stopped_with_its_kind(monkeypatch):
    rng = random.Random(20261230)
    pieces = [KEY, EASY, PIN, JWT, EMAIL, "sk-" + "FAKE0123" * 4, LONG, "contraseña", "password", "api_key", "token", "clave",
              "PIN", " es ", " is ", ": ", ":", "=", " ", "\n", "\\", '"', "[", "]", "<", ">", "**", "***", "____", "|", ",", "Bearer ",
              "de API", "</p>", "\u0303", "ñ"]
    texts = []
    for _ in range(6_000):
        text = "".join(rng.choices(pieces, k=rng.randint(2, 9)))
        texts.append(json.dumps({"p": text}, ensure_ascii=rng.random() < 0.5) if rng.random() < 0.5 else text)
    read = lambda: [(findings(text, include_entropy=True), egress_guard.outbound_findings(text, include_entropy=True))  # noqa: E731
                    for text in texts]
    now = read()
    names = types.SimpleNamespace(spans=lambda text: (), _judged=egress_guard._LABELED._judged)
    monkeypatch.setattr(egress_guard, "_LABELED", names)
    before = read()
    assert before != now
    for text, olds, news in zip(texts, before, now):
        for old, new in zip(olds, news):
            assert all(one[1] <= two[0] for one, two in zip(new, new[1:])), text
            for start, end, kind in old:
                (first, last, name), = [match for match in new if match[0] <= start and end <= match[1]]
                inside = {match[2] for match in old if first <= match[0] and match[1] <= last}
                assert name in inside or not inside & egress_guard.SECRET_TYPES, text


@pytest.mark.parametrize("line", [
    "La contraseña es obligatoria. La clave es responder en 24 horas. ",
    "clave:", "contraseña de ", "contraseña: [", "token es ", "PIN: ", "contraseña</b>", "clave:" + " " * 50, "clave: a",
])
def test_a_long_text_without_secrets_stays_bounded(line):
    text = line * (1_000_000 // len(line))
    started = time.perf_counter()
    egress_guard.outbound_findings(text, include_entropy=True)
    assert time.perf_counter() - started < 5
