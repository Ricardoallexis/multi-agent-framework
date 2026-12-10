# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T01b: navigation names stay consistent in the bar and Ctrl+K."""
from __future__ import annotations

import json
import re

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_ux_t01a import NODE, _draw, run_node


needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")
OLD_NAMES = re.compile(r"New session|Apps (?:and|&) agents|[\"'`][^\"'`$<]*Customize|Nueva sesión|Apps y agentes|Personalizar")


def test_no_old_visible_names_remain_in_static_text():
    for path in STATIC_DIR.rglob("*.js"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith(("//", "*", "/*")):
                continue
            if OLD_NAMES.search(re.sub(r"\s//.*$", "", line)):
                pytest.fail(f"{path.relative_to(STATIC_DIR)}:{number}: {line.strip()}")


@needs_node
@pytest.mark.parametrize("lang,names", [
    ("en", ("New chat", "Apps and models", "Settings")),
    ("es", ("Nuevo chat", "Apps y modelos", "Ajustes")),
])
def test_bar_and_palette_use_the_new_names_in_both_modes(lang, names):
    body = _draw("simple") + """
  const bar = () => ({
    newChat: controls(one("side-top")).map(text),
    apps: t("ext.apps.view"),
    footer: controls(one("side-footer-row") || one("side-footer")).map(text),
  });
  const simple = bar();
  draw("advanced");
  await ready();
  const advanced = bar();
  const { sectionEntries, searchPalette } = await import(__PALETTE__);
  const navigation = { primary: [], more: [{ id: "customize", label: t("main.customize"), mode: "simple" }] };
  const palette = searchPalette(sectionEntries(navigation, [], "simple"), t("main.customize")).map((entry) => entry.route);
  console.log(JSON.stringify({ simple, advanced, palette, shell: t("shell.new_session"), apps: t("ext.apps.view"), customize: t("main.customize") }));
"""
    from tests.test_ux_t01a import SCENE, _shell_dom_prelude
    apps_i18n = json.dumps((STATIC_DIR / "extensions" / "apps" / "i18n.js").as_uri())
    source = (_shell_dom_prelude() + f"await import({apps_i18n});\n" + SCENE.replace("__LANG__", json.dumps(lang))
              .replace("__GUI_MODE__", json.dumps("simple"))
              .replace("__CONNECTIONS__", json.dumps({"connections": []}))
              .replace("__PENDING__", "[]")
              .replace("__START__", json.dumps({"all_done": True, "pending": []}))
              .replace("__STORED__", "[]").replace("__NARROW__", "false") + body + "\n  render(null, root);\n")
    out = run_node(source)
    new_chat, apps, settings = names
    assert out["shell"] == new_chat and out["apps"] == apps
    for mode in ("simple", "advanced"):
        assert any(new_chat in label for label in out[mode]["newChat"])
        assert apps in out[mode]["newChat"]
        assert settings in out[mode]["footer"]
    assert out["customize"] == settings
    assert out["palette"] == [["customize", None]]
