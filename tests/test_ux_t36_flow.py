# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T36, whole: a person stops the app three times and goes on writing in the same box. The real page in Edge, the real GUI
server and a fake app: one conversation with one title and one row, everything before it at hand, and an app that receives it all."""
from __future__ import annotations

from test_orq_t71b import world  # noqa: F401  (the fixtures are used by name)
from test_orq_t73a_backend import agy, result  # noqa: F401
from tests.test_chat_switch_flow import edge, envelope, person, prompts, pytestmark  # noqa: F401
from tests.test_gui5_t68 import live  # noqa: F401
from tests.test_gui5_t74 import SIZES, photo

SAID = ["Write a price list for a bakery with all the breads, the cakes and the drinks of the week", "Only the bread, please",
        "Add the price of each one", "Now sort them by price"]
STOP = ".ns-stop-round > .ns-send"
# What a phone needs from the blocks: nothing out of the page or of the block around it, and a target of 44 px for each thing to press.
BLOCKS = r"""(() => { const all = [...document.querySelectorAll(".ns-before")].filter(person.shown);
  const box = (node) => node.getBoundingClientRect();
  const past = (node, outer) => box(node).left < box(outer).left - .5 || box(node).right > box(outer).right + .5;
  return { overflow: Math.max(0, document.documentElement.scrollWidth - innerWidth),
    out: all.filter((node) => box(node).left < 0 || box(node).right > innerWidth + .5 || (node.parentElement.closest(".ns-before") && past(node, node.parentElement.closest(".ns-before")))).length,
    small: all.flatMap((node) => [...node.querySelectorAll("summary, a.btn")]).filter(person.shown).map((node) => [node.innerText, box(node).width, box(node).height])
      .filter(([, wide, high]) => wide < 44 || high < 44) }; })()"""


def test_a_chat_that_was_stopped_three_times_is_one_conversation(agy, live, person, tmp_path):  # noqa: F811
    server = live()
    hold = tmp_path / "hold"
    server.hold(hold)                                     # the app works until the person stops it
    page = person(server, "es")
    page.get("location.hash = '#new'")
    page.press("#ns-executor-trigger")
    page.press('[data-executor="antigravity_cli"]')
    page.press('input[data-kind="model"][data-value="gemini-4-hydrogen"]')
    page.press("#ns-executor-trigger")
    page.until("!person.shown(document.querySelector('#ns-executor-popover'))")
    chats = []
    for number, text in enumerate(SAID):
        page.write("#ns-composer-input", text)
        if number == len(SAID) - 1:
            hold.unlink()                                 # the last one ends by itself
        page.enter()
        known = "[" + ", ".join(repr(chat) for chat in chats) + "]"
        chats.append(page.until("location.hash.startsWith('#new/exec/') && !" + known + ".includes(location.hash.split('/').pop()) && location.hash.split('/').pop()"))
        if number < len(SAID) - 1:
            page.press(STOP)
            page.press(".ns-stop-confirm .btn")
            page.until("!document.querySelector('.ns-stop-round') && !document.querySelector('#ns-composer-input').disabled")
            page.until("/Detenida/.test(person.text('.ns-track') || '')")
    page.until("person.shown(document.querySelector('.ns-executor-response'))")

    def whole():
        """The conversation as the person sees it: its title, its blocks and its row."""
        page.until("document.querySelectorAll('.ns-before-earlier').length === 1 && document.querySelector('.ns-before:not(.ns-before-earlier) > details[open] .ns-msg')")
        assert page.get("document.querySelector('.ns-title[title]').innerText.trim()").startswith(SAID[0][:40])      # a long one is cut
        assert page.get("person.said().at(-1)") == SAID[-1]
        assert page.get("person.text('.ns-before-earlier > details > summary')") == "Antes en esta conversación · 2 chats"
        assert page.get("document.querySelector('.ns-before-earlier > details').open") is False
        assert SAID[2] in page.get("[...document.querySelectorAll('.ns-before:not(.ns-before-earlier) > details[open] .ns-msg')].map(person.words).join('|')")
        rows = page.until("(() => { const found = person.all('.side-item').filter((text) => /bakery|bread|price/.test(text)); "
                          "return found.length && !found.some((text) => text.includes('Trabajando')) ? found : null; })()")
        assert len(rows) == 1 and "Write a price list" in rows[0], rows

    whole()
    told = envelope(prompts(agy, "antigravity_cli")[-1])
    assert SAID[-1] in told["objective"] and all(text in str(told["previous_chat"]) for text in SAID[:-1])     # all of it, in order
    assert [str(told["previous_chat"]).index(text) for text in SAID[:-1]] == sorted(str(told["previous_chat"]).index(text) for text in SAID[:-1])

    page.get("location.reload()")
    page.until("person.shown(document.querySelector('.ns-executor-response'))")
    whole()
    page.press(".ns-before-earlier > details > summary")
    page.press(".ns-before-earlier .ns-before > details > summary")
    page.until("document.querySelector('.ns-before-earlier .ns-before .ns-msg')")
    assert SAID[0] in page.get("person.words(document.querySelector('.ns-before-earlier .ns-before .ns-msg'))")
    for width, height in SIZES:
        for scheme in ("light", "dark"):
            page.look(width, height, scheme)
            page.until(f"innerWidth === {width} && !document.getAnimations().some((item) => item instanceof CSSTransition)")
            page.get("document.querySelector('.ns-before-earlier').scrollIntoView({ block: 'start', behavior: 'instant' })")
            photo(page, tmp_path, f"earlier-{width}-{scheme}")
            assert page.get(BLOCKS) == {"overflow": 0, "out": 0, "small": []}, (width, scheme)
    assert page.problems() == []
