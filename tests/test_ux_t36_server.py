# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T36: a chat that goes on from another one carries what that chat had received, with the real services and a fake app."""

from __future__ import annotations

import hashlib
import json
import random
import re

import pytest

from test_chat_context import other_chat, set_task
from test_executor_services import RESULT, codex_out
from test_gui_executor_launch import GUI_LAUNCH, launch_body, post_launch, world  # noqa: F401
from test_model_privacy import SYNTHETIC, declare
from multiagent.secret_gate import scan_text
from multiagent.services.chat_context import CONTEXT_SEPARATOR, PREVIOUS_CHAT_MAX, ChatContextServices

LINKS = "/gui/api/executors/launch-links"
STRICT = {"executor_id": "claude_cli", "model": SYNTHETIC}      # an app and a model that take only some data (``strict``)


def ref(letter):
    return letter * 32


def chat_id(letter):
    return "gui-executor-" + ref(letter)


@pytest.fixture
def chats(world):  # noqa: F811
    world.configure({"codex_cli", "claude_cli"})
    return world


def begin(world, letter, message, answer="Done", *, executor_id="codex_cli", **extra):  # noqa: F811
    world.fake_cli.set("codex", stdout=codex_out({**RESULT, "summary": answer}))
    response = post_launch(world, launch_body(executor_id, task=message, launch_ref=ref(letter), **extra))
    assert response.status_code == 200 and response.json()["launch"]["outcome"] == "submitted", response.text
    return chat_id(letter)


def read(world, letter, *, executor_id="codex_cli", model=None):  # noqa: F811
    params = {key: value for key, value in {"executor_id": executor_id, "model": model}.items() if value}
    response = world.client.get(f"{GUI_LAUNCH}/{chat_id(letter)}/context", headers=world.auth, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def go_on(world, old, new, message, answer="Done", *, mode="full", text=None, **extra):  # noqa: F811
    """As the page does: it reads what the app may receive and sends that text with the message. Returns the text."""
    data = read(world, old, **{key: extra[key] for key in STRICT if key in extra})
    text = data[mode]["text"] if text is None else text
    begin(world, new, message, answer, previous_chat={
        "task_id": chat_id(old), "mode": mode, "text": text, "expected_revision": data["revision"]}, **extra)
    return text


def fresh(world, old, new, message, answer="Done"):  # noqa: F811
    """«Nothing»: the link is kept, and no text goes with the message."""
    linked = world.client.post(f"{GUI_LAUNCH}/{chat_id(old)}/continue-link", headers=world.auth, json={
        "launch_ref": ref(new), "mode": "none", "message_chars": len(message), "task": message,
        "executor_id": "codex_cli", "model": None, "expected_revision": read(world, old)["revision"]})
    assert linked.status_code == 200, linked.text
    return begin(world, new, message, answer)


def prompt(world, number):  # noqa: F811
    return world.fake_cli.calls()[number]["stdin"]


def received(world, number):  # noqa: F811
    """The text of the previous chat in the envelope that an app was given."""
    text = prompt(world, number)
    for start in re.finditer(r"\{", text):
        try:
            found, _ = json.JSONDecoder().raw_decode(text, start.start())
        except ValueError:
            continue
        if isinstance(found, dict) and "objective" in found:
            return (found.get("previous_chat") or {}).get("text")
    raise AssertionError("no task envelope")


def lose_text(world, letter):  # noqa: F811
    sha = world.services.tasks.get_task(chat_id(letter))["continuity"]["previous_chat"]["blob_sha256"]
    world.services.envelopes.store.blob_path(sha).unlink()


def link_of(world, letter):  # noqa: F811
    links = world.client.get(LINKS, headers=world.auth, params={"limit": 200}).json()["links"]
    return next(item for item in links if item["new_task_id"] == chat_id(letter))


# --------------------------------------------------------------------------- the whole conversation


def test_the_third_app_receives_the_first_request_once_and_in_order(chats):
    begin(chats, "a", "Paint the door green", "The door is green")
    go_on(chats, "a", "b", "Now the window", "The window is green")
    go_on(chats, "b", "c", "And the roof", "The roof is green")
    assert received(chats, 2) == ("Person: Paint the door green\n\nCodex: The door is green\n\n"
                                  "Person: Now the window\n\nCodex: The window is green")
    assert prompt(chats, 2).count("Paint the door green") == 1
    data = read(chats, "b")
    assert data["full"]["turns"] == 2 and data["full"]["chars"] == len(data["full"]["text"])      # the messages of that chat
    assert data["full"]["whole"] is True and data["summary"]["left_out"]["earlier_chat"] == 0 and data["masked"] == 0


def test_a_chain_of_four_repeats_nothing(chats):
    begin(chats, "a", "First request", "First answer")
    go_on(chats, "a", "b", "Second request", "Second answer")
    go_on(chats, "b", "c", "Third request", "Third answer")
    go_on(chats, "c", "d", "Fourth request")
    parts = [part for name in ("First", "Second", "Third") for part in (f"Person: {name} request", f"Codex: {name} answer")]
    assert received(chats, 3) == "\n\n".join(parts)
    assert [link_of(chats, letter)["whole"] for letter in "bcd"] == [True, True, True]


def test_a_summary_begins_with_the_earlier_chat_and_keeps_the_latest_request_and_answer(chats):
    begin(chats, "a", "Paint the door green", "The door is green")
    go_on(chats, "a", "b", "Now the window", "The window is green")
    go_on(chats, "b", "c", "And the roof", "The roof is green", mode="summary")
    sent = received(chats, 2)
    assert sent.startswith("Earlier chats: Person: Paint the door green\n\nCodex: The door is green\n\n")
    assert "Original request: Now the window" in sent and "Latest reply: The window is green" in sent
    assert read(chats, "b")["summary"]["left_out"]["earlier_chat"] == 0
    go_on(chats, "c", "d", "Last", mode="summary")
    assert received(chats, 3).count("Earlier chats: ") == 1 and "Paint the door green" in received(chats, 3)
    # What went as a summary is not the full conversation any more, however the next one goes.
    assert read(chats, "c")["full"]["whole"] is False
    assert [link_of(chats, letter)["whole"] for letter in "bcd"] == [True, None, None]


@pytest.mark.parametrize("changes", [0, 3])
def test_a_long_earlier_chat_has_its_own_limit_inside_the_summary(chats, monkeypatch, changes):
    long = "earlier words " * 200
    begin(chats, "a", long, "The door is green")
    go_on(chats, "a", "b", "first " * 200, "reply " * 160)
    for number in range(changes):
        follow = post_launch(chats, launch_body("codex_cli", task=f"change {number} " * 40, follow_up_of=chat_id("b")))
        assert follow.status_code == 200, follow.text
    details = {"decisions": ["d" * 400], "paths": ["src/one.py"]}
    monkeypatch.setattr(chats.services.envelopes, "get_result", lambda *args, **kwargs: details)
    summary = read(chats, "b")["summary"]
    assert summary["chars"] == len(summary["text"]) <= 2500
    assert summary["text"].startswith("Earlier chats: Person: earlier words") and summary["left_out"]["earlier_chat"] == 1
    pieces = ["\n\nOriginal request: first first", "\n\nLatest reply: reply reply", "\n\nDecisions and risks: ddd"]
    if changes:
        pieces[1:1] = ["\n\nRecent message: change 1", "\n\nRecent message: change 2"]
    places = [summary["text"].find(piece) for piece in pieces]
    assert -1 not in places and places == sorted(places)
    assert len(re.search(r"Latest reply: (.*?)\n\nDecisions", summary["text"], re.DOTALL).group(1)) >= 890


def test_what_was_before_a_fresh_start_does_not_travel(chats):
    begin(chats, "a", "Paint the door green", "The door is green")
    go_on(chats, "a", "b", "Now the window", "The window is green")
    fresh(chats, "b", "c", "A new matter", "New matter done")
    go_on(chats, "c", "d", "Go on")
    assert received(chats, 3) == "Person: A new matter\n\nCodex: New matter done"
    assert "Paint the door" not in prompt(chats, 3) and "the window" not in prompt(chats, 3)
    data = read(chats, "c")
    assert data["summary"]["left_out"]["earlier_chat"] == 0 and data["full"]["whole"] is True
    assert link_of(chats, "d")["whole"] is True


def test_a_conversation_too_long_goes_as_a_summary(chats):
    begin(chats, "a", "Paint the door green", "The door is green")
    go_on(chats, "a", "b", "Now the window", text="Person: " + "x" * (PREVIOUS_CHAT_MAX - 40))
    data = read(chats, "b")
    assert data["full"]["text"] is None and data["full"]["chars"] > PREVIOUS_CHAT_MAX
    assert data["summary"]["text"].startswith("Earlier chats: Person: xxx") and data["summary"]["left_out"]["earlier_chat"] == 1


# --------------------------------------------------------------------------- what cannot be read


def test_a_stored_text_that_cannot_be_read_never_stops_the_switch(chats):
    begin(chats, "a", "Paint the door green", "The door is green")
    go_on(chats, "a", "b", "Now the window", "The window is green")
    lose_text(chats, "b")
    data = read(chats, "b")
    assert data["can_switch"] == {"ok": True, "reason": None}
    assert data["full"]["text"] == "Person: Now the window\n\nCodex: The window is green" and data["full"]["whole"] is False
    assert "Earlier chats" not in data["summary"]["text"] and data["summary"]["left_out"]["earlier_chat"] == 1
    go_on(chats, "b", "c", "And the roof")
    assert received(chats, 2) == data["full"]["text"] and link_of(chats, "c")["whole"] is False


def test_a_lost_text_does_not_open_the_way_to_an_app_that_may_not_receive_the_chat(chats):
    declare(chats)
    classes = chats.services.system.catalog.executor_routing.setdefault("data_classifications", {})
    begin(chats, "a", "Paint the door green")
    go_on(chats, "a", "b", "Now the window")
    lose_text(chats, "b")
    assert read(chats, "b", **STRICT)["can_switch"]["reason"] == "data_not_allowed"         # it has no class
    classes["task:" + chat_id("b")] = "non_sensitive"
    assert read(chats, "b", **STRICT)["can_switch"]["ok"] is True
    classes["envelope:" + "0" * 64] = "restricted"            # it may be the one of that chat, and there is nothing to compare
    assert read(chats, "b", **STRICT)["can_switch"]["reason"] == "data_not_allowed"


# --------------------------------------------------------------------------- secrets


def linked(world, letter, old, text, message):  # noqa: F811
    """A chat that received this exact text: the secret gate of a real launch would stop it and ask."""
    link = {"task_id": chat_id(old), "mode": "full", "chars": len(text), "blob_sha256": hashlib.sha256(text.encode()).hexdigest()}
    ChatContextServices(world.services).store_previous_chat(text, link)
    other_chat(world, ref(letter), objective=message)
    set_task(world, chat_id(letter), execution={"continuity": {"previous_chat": link}})


@pytest.mark.parametrize("tail,secret", [
    ("Use this api_key:", "Zx9Kq2Lm8Pw4"),
    ("Tu contraseña:", "casa1234"),
    ("La contraseña es", "casa1234"),
])
def test_a_label_of_a_secret_at_the_end_of_a_chat_masks_the_value_at_the_start_of_the_next(chats, tail, secret):
    begin(chats, "a", "Paint the door green")
    linked(chats, "b", "a", f"Person: Paint the door green\n\nCodex: {tail}", secret)
    data = read(chats, "b")
    for kind in ("full", "summary"):
        text = data[kind]["text"]
        assert scan_text(text) == [] and "Paint the door green" in text
        assert "[REDACTED:secret_key:" in text and secret not in text
    assert "Person: [REDACTED:secret_key:" in data["full"]["text"]
    assert "Original request: [REDACTED:secret_key:" in data["summary"]["text"]
    assert data["masked"] == 1


def joined(parts, separator="\n\n"):
    return object.__new__(ChatContextServices)._joined(parts, separator, set())


def joined_before(parts, separator="\n\n"):
    """How the parts were screened before: as one text, with the headers between the words."""
    text = separator.join(part if isinstance(part, str) else "".join(part) for part in parts)
    for _ in range(3):
        text = ChatContextServices._mask(text, set())
    return text


ONE, TWO, BASIC = "Zorro2026Azul", "casa1234", "YWxhZGRpbjpvcGVuc2VzYW1l"


@pytest.mark.parametrize("parts,text", [
    ([("Codex: ", "Your password:"), ("Person: ", f"{ONE} and go on")],
     "Codex: Your [REDACTED:secret_key:1]\n\nPerson: [REDACTED:secret_key:1] and go on"),
    # one secret in three parts has one number, and the next secret has the next one
    ([("Codex: ", "Send Authorization:"), ("Person: ", "Basic"), ("Codex: ", BASIC), ("Person: ", "ok")],
     "Codex: Send [REDACTED:bearer:1]\n\nPerson: [REDACTED:bearer:1]\n\nCodex: [REDACTED:bearer:1]\n\nPerson: ok"),
    ([("Codex: ", "password"), ("Person: ", "="), ("Codex: ", TWO)],
     "Codex: [REDACTED:secret_key:1]\n\nPerson: [REDACTED:secret_key:1]\n\nCodex: [REDACTED:secret_key:1]"),
    ([("Codex: ", "Contraseña:"), ("Person: ", TWO), ("Codex: ", "La clave es"), ("Person: ", ONE)],
     "Codex: [REDACTED:secret_key:1]\n\nPerson: [REDACTED:secret_key:1]\n\n"
     "Codex: La [REDACTED:secret_key:2]\n\nPerson: [REDACTED:secret_key:2]"),
    ([("Codex: ", "Contraseña:"), ("Person: ", ""), ("Person: ", TWO)],
     "Codex: [REDACTED:secret_key:1]\n\nPerson: \n\nPerson: [REDACTED:secret_key:1]"),
    ([("Codex: ", "password:"), ("Codex: ", "**Contraseña:**"), ("Person: ", TWO)],
     "Codex: [REDACTED:secret_key:1]\n\nCodex: [REDACTED:secret_key:1]\n\nPerson: [REDACTED:secret_key:1]"),
    # the name of an added app that reads as a label, and one that is a key itself
    ([("Person: ", "Hello"), ("Token: ", ONE)], "Person: Hello\n\nToken: [REDACTED:secret_key:1]"),
    ([("Person: ", "Hello"), (f"password={ONE}: ", "ok")], "Person: Hello\n\n[REDACTED:secret_key:1] ok"),
    # with a blank after the name, the gate would take the header for the value: the name is covered and the header stays
    ([("Codex: ", "Contraseña:"), ("Person: ", "[tu contraseña]")], "Codex: [REDACTED:secret_key:1]\n\nPerson: [tu contraseña]"),
    ([("Codex: ", "Your password:"), ("Person: ", ", ok")], "Codex: Your [REDACTED:secret_key:1]\n\nPerson: , ok"),
    ([("Codex: ", "Hello"), ("Person: ", "La contraseña es obligatoria")], "Codex: Hello\n\nPerson: La contraseña es obligatoria"),
    (["password:", ONE], "[REDACTED:secret_key:1]"), ([], ""),
])
def test_a_secret_split_between_parts_is_covered_in_each_and_the_headers_stay(parts, text):
    assert joined(parts) == text and scan_text(text) == []


def test_joining_never_shows_a_secret_that_the_old_way_covered():
    rng = random.Random(20261231)
    words = ["password:", "password", ":", "=", "contraseña es", "Contraseña:", "La clave es", "PIN:", "api_key", "Authorization:",
             "Basic", "Bearer", "", ",", "[tu contraseña]", "________", "Hello", "**Contraseña:**"]
    headers = ["Person: ", "Codex: ", "Token: ", "Original request: ", "Changed files:\n", ""]
    fewer = 0
    for _ in range(4_000):
        secrets, parts = [], []
        for number in range(rng.randint(2, 5)):
            body = rng.choice(words)
            if rng.random() < 0.5:
                secrets.append(rng.choice(["Zorro{}Azul", "casa{}", "{}", "YWxhZGRpbjpvcGVuc2VzYW1l{}"]).format(4821 + number))
                body = " ".join(part for part in (body if rng.random() < 0.3 else "", secrets[-1], rng.choice(["", "ok"])) if part)
            body = ChatContextServices._mask(body, set())                   # each text comes screened on its own
            parts.append((rng.choice(headers), body) if rng.random() < 0.9 else body)
        old, new = joined_before(parts), joined(parts)
        shown = {secret for secret in secrets if secret in new}
        assert shown <= {secret for secret in secrets if secret in old}, parts
        assert scan_text(new) == [], parts
        fewer += len(shown) < sum(secret in old for secret in secrets)
    assert fewer > 100


def test_a_secret_in_what_a_chat_had_received_is_covered_and_counted(chats):
    secret = "AKIA" + "FAKE0123456789AB"
    begin(chats, "a", "Paint the door green")
    linked(chats, "b", "a", f"Person: Use {secret} here", "Now the window")
    data = read(chats, "b")
    assert secret not in json.dumps(data) and data["masked"] == 1
    assert data["full"]["text"].startswith("Person: Use [REDACTED:") and data["full"]["whole"] is True
    go_on(chats, "b", "c", "And the roof")
    assert secret not in prompt(chats, 1) and "Use [REDACTED:" in received(chats, 1)
    assert read(chats, "c")["masked"] == 0 and link_of(chats, "c")["whole"] is True      # covered in the text that it received


# --------------------------------------------------------------------------- a stricter earlier chat


@pytest.fixture
def strict(chats):
    """A model that takes only non-sensitive data, and the classes of the chats that a test names."""
    declare(chats)
    classes = chats.services.system.catalog.executor_routing.setdefault("data_classifications", {})
    chats.classify = lambda **letters: classes.update({"task:" + chat_id(key): value for key, value in letters.items()})
    return chats


def test_a_stricter_earlier_chat_does_not_reach_the_app_through_the_chain(strict):
    begin(strict, "a", "Paint the door green", "The door is green")
    go_on(strict, "a", "b", "Now the window", "The window is green")
    strict.classify(a="restricted", b="non_sensitive", c="non_sensitive")
    data = read(strict, "b", **STRICT)
    assert data["can_switch"]["ok"] is True
    assert "door" not in json.dumps([data["full"], data["summary"]])
    assert data["full"]["whole"] is False and data["summary"]["left_out"]["earlier_chat"] == 1
    go_on(strict, "b", "c", "And the roof", **STRICT)
    assert received(strict, 2) == "Person: Now the window\n\nCodex: The window is green"
    assert "door" not in prompt(strict, 2) and link_of(strict, "c")["whole"] is False
    strict.classify(a="non_sensitive")
    assert "door is green" in read(strict, "b", **STRICT)["full"]["text"]      # an app that may receive it still does


@pytest.mark.parametrize("refused, stays", [
    ("a", ["b"]), ("b", ["a"]), ("ab", []),
])
def test_only_the_refused_chat_is_taken_out_of_the_chain(strict, refused, stays):
    begin(strict, "a", "Text a", "Answer a")
    go_on(strict, "a", "b", "Text b", "Answer b")
    go_on(strict, "b", "c", "Text c", "Answer c")
    strict.classify(**{letter: "restricted" if letter in refused else "non_sensitive" for letter in "abc"})
    data = read(strict, "c", **STRICT)
    assert data["full"]["text"] == "\n\n".join(f"Person: Text {letter}\n\nCodex: Answer {letter}" for letter in [*stays, "c"])
    assert data["summary"]["left_out"]["earlier_chat"] == 1 and data["full"]["whole"] is False


def test_a_refused_chat_that_cannot_be_told_apart_takes_the_whole_text_with_it(strict):
    begin(strict, "a", "Text a", "Answer a")
    go_on(strict, "a", "b", "Text b", "Answer b")
    go_on(strict, "b", "c", "Text c", "Answer c", mode="summary")
    strict.classify(a="restricted", b="non_sensitive", c="non_sensitive")
    data = read(strict, "c", **STRICT)
    assert data["full"]["text"] == "Person: Text c\n\nCodex: Answer c" and "Text a" not in data["summary"]["text"]
    assert data["summary"]["left_out"]["earlier_chat"] == 1


@pytest.mark.parametrize("mode", ["full", "summary"])
def test_a_text_read_for_another_app_is_refused_when_it_carries_a_refused_chat(strict, mode):
    begin(strict, "a", "Paint the door green", "The door is green")
    go_on(strict, "a", "b", "Now the window", "The window is green")
    for_anyone = read(strict, "b")
    strict.classify(a="restricted", b="non_sensitive", c="non_sensitive")
    body = launch_body("claude_cli", task="And the roof", launch_ref=ref("c"), model=SYNTHETIC, previous_chat={
        "task_id": chat_id("b"), "mode": mode, "text": for_anyone[mode]["text"], "expected_revision": for_anyone["revision"]})
    response = post_launch(strict, body)
    assert response.status_code == 409 and response.json()["detail"]["code"] == "data_not_allowed"
    assert "door" not in response.text and len(strict.fake_cli.calls()) == 2
    text = "And the roof" + CONTEXT_SEPARATOR + for_anyone[mode]["text"]
    older = strict.client.post(f"{GUI_LAUNCH}/{chat_id('b')}/continue-link", headers=strict.auth, json={
        "launch_ref": ref("c"), "mode": mode, "message_chars": len("And the roof"), "task": text,
        **STRICT, "expected_revision": for_anyone["revision"]})
    assert older.status_code == 409 and older.json()["detail"]["code"] == "data_not_allowed"


# --------------------------------------------------------------------------- the older style, and the links


def test_the_older_style_carries_the_earlier_part_too(chats):
    begin(chats, "a", "Paint the door green", "The door is green")
    data = read(chats, "a")
    text = "Now the window" + CONTEXT_SEPARATOR + data["full"]["text"]
    linked = chats.client.post(f"{GUI_LAUNCH}/{chat_id('a')}/continue-link", headers=chats.auth, json={
        "launch_ref": ref("b"), "mode": "full", "message_chars": len("Now the window"), "task": text,
        "executor_id": "codex_cli", "model": None, "expected_revision": data["revision"]})
    assert linked.status_code == 200, linked.text
    begin(chats, "b", text, "The window is green")
    go_on(chats, "b", "c", "And the roof")
    assert received(chats, 2) == ("Person: Paint the door green\n\nCodex: The door is green\n\n"
                                  "Person: Now the window\n\nCodex: The window is green")
    assert [link_of(chats, letter)["whole"] for letter in "bc"] == [True, True]


def test_a_chain_made_before_the_earlier_part_travelled_says_so(chats):
    begin(chats, "a", "Paint the door green", "The door is green")
    go_on(chats, "a", "b", "Now the window", "The window is green")
    go_on(chats, "b", "c", "And the roof", "The roof is green", text="Person: Now the window\n\nCodex: The window is green")
    assert [link_of(chats, letter)["whole"] for letter in "bc"] == [True, False]
    assert read(chats, "c")["full"]["whole"] is False


def test_the_lists_read_as_many_links_as_the_page(chats, monkeypatch):
    """They ask without a number and the page asks for 200: with fewer links a row would have another title than its page."""
    monkeypatch.setattr(ChatContextServices, "links", lambda self, limit: [{"limit": limit}])
    asked = [chats.client.get(LINKS, headers=chats.auth, params=params).json()["links"] for params in ({}, {"limit": 200})]
    assert asked == [[{"limit": 200}]] * 2


def test_the_links_say_the_title_of_the_old_chat_without_its_secrets(chats):
    secret = "AKIA" + "FAKE0123456789AB"
    begin(chats, "a", "Paint the door green")
    linked(chats, "b", "a", "Person: Paint the door green", f"Use {secret} here")
    go_on(chats, "b", "c", "And the roof")
    fresh(chats, "c", "d", "Another thing")
    assert link_of(chats, "b")["old_title"] == "Paint the door green" and link_of(chats, "d")["old_title"] == "And the roof"
    assert link_of(chats, "c")["old_title"] == link_of(chats, "b")["new_title"] and secret not in json.dumps(link_of(chats, "c"))


def test_a_long_chain_reads_and_screens_each_text_a_fixed_number_of_times(chats, monkeypatch):
    letters = "abcdef0123456789"
    begin(chats, "a", "Text a", "Answer a")
    text = "Person: Text a\n\nCodex: Answer a"
    for old, new in zip(letters, letters[1:]):
        linked(chats, new, old, text, f"Text {new}")
        text += f"\n\nPerson: Text {new}"
    ids = [chat_id(letter) for letter in letters[1:]]
    chat = ChatContextServices(chats.services)
    everything = {task_id: chat._whole(chat._chain(chats.services.tasks.get_task(task_id))) for task_id in ids}
    store, reads, screens = chats.services.envelopes.store, [], []
    read_blob, mask = store.read_blob, ChatContextServices._mask
    monkeypatch.setattr(store, "read_blob", lambda sha: reads.append(sha) or read_blob(sha))
    monkeypatch.setattr(ChatContextServices, "_mask", staticmethod(lambda value, seen: screens.append(value) or mask(value, seen)))
    for order in (ids, ids[::-1]):                 # whichever chat is asked first
        chat, known = ChatContextServices(chats.services), {}
        reads.clear(), screens.clear()
        assert {task_id: chat._sent_whole(task_id, known) for task_id in order} == everything == dict.fromkeys(ids, True)
        assert len(reads) == len(ids) and len(screens) == len(ids) - 1
    lose_text(chats, "c")
    chat = ChatContextServices(chats.services)
    for _ in range(2):                             # an answer with a lost text on its way is asked again, once per round
        known = {}
        reads.clear()
        found = {task_id: chat._sent_whole(task_id, known) for task_id in ids}
        assert [found[task_id] for task_id in ids] == [True] + [False] * (len(ids) - 1) and len(reads) <= len(ids)
        assert found == {task_id: chat._whole(chat._chain(chats.services.tasks.get_task(task_id))) for task_id in ids}


def test_the_links_read_the_texts_of_a_chain_once(chats, monkeypatch):
    begin(chats, "a", "Paint the door green")
    go_on(chats, "a", "b", "Now the window")
    go_on(chats, "b", "c", "And the roof")
    chat, db, opened = ChatContextServices(chats.services), chats.services.tasks.store.db, []
    assert [item["whole"] for item in chat.links()] == [True, True]
    connect = type(db).connect
    monkeypatch.setattr(type(db), "connect", lambda self, *args, **kwargs: opened.append(1) or connect(self, *args, **kwargs))
    monkeypatch.setattr(chats.services.envelopes.store, "read_blob", lambda _sha: pytest.fail("the text was read again"))
    assert [item["whole"] for item in chat.links()] == [True, True]
    assert len(opened) == 1
