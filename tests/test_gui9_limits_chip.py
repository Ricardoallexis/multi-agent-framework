# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI4-T10: the limits chip of the sidebar footer. Synthetic connection payloads only; nothing reads a real quota file."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR
from tests.test_gui9_launch import DOM_PRELUDE

JS = STATIC_DIR / "js"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")

NOW = "2026-10-11T12:00:00Z"
PAYLOAD = {"connections": [
    {"id": "gemini", "kind": "model", "quota": None, "checked_at": NOW},
    {"id": "ollama", "kind": "model", "quota": None, "checked_at": NOW},
    {"id": "claude_cli", "kind": "executor", "quota": {"status": "ok", "windows": []}, "checked_at": NOW},
    {"id": "codex_cli", "kind": "executor", "checked_at": "2026-10-11T11:56:00Z",
     "quota": {"status": "ok", "windows": [
         {"window": "five_hour", "group": None, "used_percent": 45.0, "resets_at": "2026-10-11T17:00:00Z"},
         {"window": "weekly", "group": None, "used_percent": 10.0, "resets_at": "2026-10-15T00:00:00Z"}]}},
    {"id": "copilot_cli", "kind": "executor", "checked_at": "2026-10-11T11:56:00Z",
     "quota": {"status": "ok", "windows": [
         {"window": "monthly", "group": None, "used_percent": 72.0, "resets_at": "2026-10-11T21:00:00Z"}]}},
    {"id": "antigravity_cli", "kind": "executor", "checked_at": "2026-10-11T09:00:00Z",
     "quota": {"status": "ok", "windows": [
         {"window": "five_hour", "group": "Gemini", "used_percent": 100.0, "resets_at": None}]}},
]}
SCENE = {"areas": [
    {"id": "a", "members": [{"id": "m1", "kind": "agent", "name": "Codex reviewer", "role": "review"},
                            {"id": "m2", "kind": "person", "name": "Ana", "role": "owner"}]},
    {"id": "b", "members": [{"id": "m3", "kind": "agent", "name": "Writer", "role": "draft"}]},
]}


def run_node(script: str, lang: str = "es-MX") -> dict:
    prelude = (
        f"Object.defineProperty(globalThis, 'navigator', {{value: {{language: {json.dumps(lang)}}}, configurable: true}});\n"
        f'const m = await import({json.dumps((JS / "limits-chip-model.js").as_uri())});\n'
        "globalThis.fetch = () => { throw new Error('pure model must not use network'); };\n"
        f"const PAYLOAD = {json.dumps(PAYLOAD)}; const SCENE = {json.dumps(SCENE)}; const NOW = Date.parse({json.dumps(NOW)});\n"
    )
    done = subprocess.run([NODE, "--input-type=module", "-e", prelude + script], capture_output=True, text=True,
                          encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_rows_come_from_apps_that_report_a_percentage_and_one_is_the_closest_to_its_limit():
    out = run_node("""
      const rows = m.appLimitRows(PAYLOAD);
      console.log(JSON.stringify({ ids: rows.map((r) => r.id), used: rows.map((r) => r.used), chip: m.chipRow(rows)?.id,
        none: m.chipRow(m.appLimitRows({ connections: [{ id: "claude_cli", quota: null }] })),
        bad: m.appLimitRows(null).length, codexRemaining: rows[0].remaining }));
    """)
    # claude_cli has no window, gemini and ollama are not apps: no bar for them; the worst window of codex is the five hours.
    assert out["ids"] == ["codex_cli", "copilot_cli", "antigravity_cli"]
    assert out["used"] == [45, 72, 100]
    assert out["chip"] == "antigravity_cli"
    assert out["none"] is None and out["bad"] == 0 and out["codexRemaining"] == 55


@needs_node
def test_popover_bar_names_in_spanish_include_window_and_reset():
    out = run_node("""
      const rows = Object.fromEntries(m.appLimitRows(PAYLOAD).map((r) => [r.id, r]));
      console.log(JSON.stringify({ copilot: m.barAria(rows.copilot_cli, rows.copilot_cli.bars[0]),
        agy: m.barAria(rows.antigravity_cli, rows.antigravity_cli.bars[0]), aria: m.rowAria(rows.copilot_cli) }));
    """)
    assert out["copilot"] == "Copilot, Mes: 72 % usado, se reinicia a las 21:00"
    assert out["agy"] == "Antigravity, Gemini, Cinco horas: 100 % usado"
    assert out["aria"] == "Copilot: 72 % usado (queda 28 %)"


@needs_node
def test_popover_bar_names_follow_the_active_language():
    out = run_node("""
      const rows = Object.fromEntries(m.appLimitRows(PAYLOAD).map((r) => [r.id, r]));
      console.log(JSON.stringify({ copilot: m.barAria(rows.copilot_cli, rows.copilot_cli.bars[0]),
        agy: m.barAria(rows.antigravity_cli, rows.antigravity_cli.bars[0]) }));
    """, lang="en-US")
    assert out["copilot"] == "Copilot, Month: 72 % used, resets at 21:00"
    assert out["agy"] == "Antigravity, Gemini, Five hours: 100 % used"


@needs_node
def test_rows_carry_the_app_id_and_the_name_is_resolved_when_painting():
    out = run_node("""
      const row = m.appLimitRows(PAYLOAD)[1];
      console.log(JSON.stringify({ keys: Object.keys(row).sort(), name: m.appName(row.id), unknown: m.appName("zzz"),
        officeApi: Object.keys(m).filter((key) => /office|filter/i.test(key)) }));
    """)
    assert "name" not in out["keys"] and out["name"] == "Copilot" and out["unknown"] == "zzz"
    assert out["officeApi"] == []      # no filter by office until the scene names the real app of each seat


def test_the_office_filter_is_hidden_and_the_scene_is_not_read():
    chip = (JS / "limits-chip.js").read_text(encoding="utf-8")
    assert "filter" not in chip and "/scene" not in chip and "useRoute" not in chip and "limits.no_office_apps" not in chip


def test_the_token_is_read_like_pending_js_and_the_newest_reading_wins():
    chip = (JS / "limits-chip.js").read_text(encoding="utf-8")
    assert "useState(loadToken)" in chip and "loadToken" in (JS / "pending.js").read_text(encoding="utf-8")
    assert "++request.current" in chip and chip.count("mine === request.current") == 2


def test_esc_closes_only_the_popover_and_not_the_drawer():
    chip = (JS / "limits-chip.js").read_text(encoding="utf-8")
    assert 'event.key !== "Escape" || event.defaultPrevented' in chip and "event.preventDefault()" in chip
    shell = (JS / "shell.js").read_text(encoding="utf-8")
    handler = shell[shell.index("Esc closes the drawer"):shell.index("useEffect(() => { if (!narrow)")]
    assert ".limits:has(> .limits-popover:not([hidden]))" in handler and "GUI4-T10" in handler
    assert handler.index(".limits:has(") < handler.index("closeDrawer(true)")


def test_every_inner_button_has_help_or_says_why_it_has_none():
    chip = (JS / "limits-chip.js").read_text(encoding="utf-8")
    for button in re.findall(r"<button.*?>", chip, re.S):
        assert "helpFor(" in button or 'data-help-exempt="navigation"' in button, button


def test_slot_mounts_the_chip_and_the_chip_only_reads():
    shell = (JS / "shell.js").read_text(encoding="utf-8")
    slot = re.search(r"/\* GUI4-T10 \*/\s*const limitsSlot = html`(.*?)`;", shell, re.S)
    assert slot and 'data-slot="limits"' in slot[1] and "<${LimitsChip} />" in slot[1]
    for name in ("limits-chip.js", "limits-chip-model.js", "renewing-read.js"):   # USO-T18: the last one only reads again
        source = (JS / name).read_text(encoding="utf-8")
        assert "apiPost" not in source and "/probe" not in source and "/check" not in source and "setInterval" not in source, name
        assert "style=" not in source and "innerHTML" not in source, name
        assert "SPDX-License-Identifier: Apache-2.0" in source
    chip = (JS / "limits-chip.js").read_text(encoding="utf-8")
    assert chip.count('readRenewing("/gui/api/connections"') == 1 and "apiGet" not in chip and 'navigate("usage")' in chip
    model_imports = re.findall(r'from "(\./[^"]+)"', (JS / "limits-chip-model.js").read_text(encoding="utf-8"))
    assert sorted(model_imports) == ["./app-names.js", "./i18n.js", "./quota-text.js"]     # USO-T19: the one map of names


# --- UX-T35: one ring per app ----------------------------------------------------------------------------------------------------

@needs_node
def test_a_ring_is_the_worst_window_of_its_app_and_in_antigravity_the_group_with_the_most_room():
    out = run_node("""
      const quota = (id, windows, more = {}) => ({ connections: [{ id, quota: { windows }, ...more }] });
      const ring = (payload) => { const row = m.appLimitRows(payload)[0]; return { ...m.ringOf(row), aria: m.rowAria(row), full: row.bars.map((bar) => bar.limitReached) }; };
      const agy = (gemini, other) => [{ window: "five_hour", group: "Gemini Models", used_percent: gemini }, { window: "weekly", group: "Gemini Models", used_percent: 34 },
        { window: "five_hour", group: "Claude and GPT models", used_percent: other }, { window: "weekly", group: "Claude and GPT models", used_percent: 50 }];
      console.log(JSON.stringify({
        codex: ring(quota("codex_cli", [{ window: "five_hour", used_percent: 100 }, { window: "weekly", used_percent: 31 }], { reason: "limit_reached", limit: { code: "limit_reached" } })),
        oneGroup: ring(quota("antigravity_cli", agy(7, 100), { reason: "limit_reached" })),
        bothGroups: ring(quota("antigravity_cli", agy(100, 100))),
        paused: ring(quota("copilot_cli", [{ window: "monthly", used_percent: 96 }], { reason: "quota_below_pause_floor" })),
        empty: ring(quota("claude_cli", [{ window: "five_hour", used_percent: 0 }])),
      }));
    """)
    assert out["codex"] == {"used": 100, "limitReached": True, "full": [True, False],     # the week still has room: only the five hours are red
                            "aria": "Codex: 100 % usado (queda 0 %). Límite alcanzado"}
    assert out["oneGroup"]["used"] == 34 and out["oneGroup"]["limitReached"] is False      # Gemini can still work
    assert out["oneGroup"]["full"] == [False, False, True, False]
    assert out["bothGroups"]["used"] == 100 and out["bothGroups"]["limitReached"] is True
    assert out["paused"]["used"] == 96 and out["paused"]["limitReached"] is True and out["paused"]["full"] == [True]
    assert out["empty"] == {"used": 0, "limitReached": False, "full": [False], "aria": "Claude: 0 % usado (queda 100 %)"}


@needs_node
@pytest.mark.parametrize("lang,names,back", [
    ("es", ["5 horas", "Semana", "Semana por modelo", "Mes", "Gasto"], ["Vuelve a las 16:25", "Vuelve el vie, 1 ene, 07:00", "Límite alcanzado", "Límite alcanzado"]),
    ("en", ["5 hours", "Week", "Week by model", "Month", "Spend"], ["Back at 16:25", "Back Fri, Jan 1, 07:00", "Limit reached", "Limit reached"])])
def test_a_bar_has_a_short_name_and_a_used_up_one_says_when_it_comes_back(lang, names, back):
    out = run_node("""
      const now = new Date("2026-12-29T12:00:00Z");
      console.log(JSON.stringify({ names: ["five_hour", "weekly", "model_weekly", "monthly", "spend"].map((window) => m.barName({ window })),
        back: ["2026-12-29T16:25:00Z", "2027-01-01T07:00:00Z", null, "2026-12-29T11:00:00Z"].map((resetsAt) => m.backText({ resetsAt }, now)) }));
    """, lang=lang)
    assert out["names"] == names
    assert out["back"] == back             # a time that already passed is not promised


@needs_node
@pytest.mark.parametrize("lang", ["en", "es"])
def test_the_chip_draws_one_ring_per_app_with_no_percent_in_sight(lang):
    out = _drawn(lang, [
        {"id": "codex_cli", "reason": "limit_reached", "quota": {"windows": [{"window": "five_hour", "used_percent": 100}, {"window": "weekly", "used_percent": 31}]}},
        {"id": "claude_cli", "quota": {"windows": [{"window": "five_hour", "used_percent": 86}]}},
        {"id": "copilot_cli", "quota": {"windows": [{"window": "monthly", "used_percent": 0.4}]}},
        {"id": "antigravity_cli", "quota": None}])
    # USO-T19: each ring has the name of its app beside it; the figures are for screen readers and «Usage»
    assert out["text"] == ("Usage limits" if lang == "en" else "Límites de uso") + "CodexClaudeCopilot"
    assert [ring["app"] for ring in out["rings"]] == ["codex_cli", "claude_cli", "copilot_cli"]      # an app with no figure has no ring
    assert [ring["full"] for ring in out["rings"]] == [True, False, False] == [ring["mark"] for ring in out["rings"]]
    assert [ring["dash"] for ring in out["rings"]] == ["100 100", "86 100", "2 100"]                 # what was used is always seen
    assert all(ring["role"] == "img" and ring["name"] == ring["title"] for ring in out["rings"])
    assert out["rings"][1]["name"] == ("Claude: 86 % used (14 % left)" if lang == "en" else "Claude: 86 % usado (queda 14 %)")
    assert out["listed"] == [["codex_cli", "true", None], ["claude_cli", "true", None], ["copilot_cli", "true", None]]


@needs_node
def test_a_red_ring_is_read_again_when_its_limit_comes_back():
    out = run_node("""
      const row = (...bars) => ({ bars: bars.map(([limitReached, resetsAt]) => ({ limitReached, resetsAt })) });
      const now = Date.parse("2026-12-29T12:00:00Z");
      console.log(JSON.stringify([
        [row([true, "2026-12-29T12:10:00Z"], [false, "2026-12-29T12:01:00Z"]), row([true, "2026-12-29T12:05:00Z"])],
        [row([true, null]), row([true, "2026-12-29T11:00:00Z"])], [], [row([true, "2027-06-01T00:00:00Z"])],
      ].map((rows) => m.backInMs(rows, now))));
    """)
    assert out == [5 * 60 * 1000, None, None, 2 ** 31 - 1]
    drawn = _drawn("es", [{"id": "codex_cli", "quota": {"windows": [{"window": "five_hour", "used_percent": 100, "resets_at": "SOON"}]}}], again=True)
    assert [ring["full"] for ring in drawn["rings"]] == [True] and drawn["after"] == {"reads": 2, "full": [False]}


def test_every_app_has_its_own_ring_colour_and_the_limit_is_red():
    css = (STATIC_DIR / "panels.css").read_text(encoding="utf-8")
    colours = dict(re.findall(r'\.limits \[data-app="(\w+)"\] \{ --limit-color: var\((--[\w-]+)\); \}', css))
    assert colours == {"codex_cli": "--ns-codex", "copilot_cli": "--ns-copilot", "claude_cli": "--ns-claude", "antigravity_cli": "--ns-agy"}
    assert ".limit-ring.full[data-app] { color: var(--bad); }" in css and ".limit-bar.full { color: var(--bad); }" in css


def _drawn(lang: str, connections: list, again: bool = False) -> dict:
    script = DOM_PRELUDE + r"""
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setLanguage } = await import(__I18N__);
      const { LimitsChip } = await import(__CHIP__);
      const { render, html } = await import(__PREACT__);
      let rows = __ROWS__, reads = 0;
      const soon = new Date(Date.now() + 700).toISOString();
      for (const row of rows) for (const item of row.quota?.windows || []) if (item.resets_at === "SOON") item.resets_at = soon;
      globalThis.fetch = async () => { reads += 1; return { ok: true, status: 200, json: async () => ({ connections: rows }) }; };
      setLanguage(__LANG__);
      const root = document.createElement("div");
      render(html`<${LimitsChip} />`, root);
      const by = (name, scope = root) => allElements(scope).filter((node) => hasClass(node, name));
      await waitUntil(() => by("limit-chip-rings").length > 0, 5000, "the rings");
      const chip = by("limit-chip")[0];
      const words = (node) => node.localName === "title" || node.localName === "svg" ? "" : node.nodeType === 3 ? node.textContent : (node.childNodes || []).map(words).join("");
      const dash = (ring) => by("limit-ring-value", ring)[0]?.getAttribute("stroke-dasharray") ?? null;
      const rings = by("limit-ring", chip).map((ring) => ({ app: ring.getAttribute("data-app"), role: ring.getAttribute("role"), name: ring.getAttribute("aria-label"),
        title: allElements(ring).find((node) => node.localName === "title").textContent, full: hasClass(ring, "full"), mark: by("limit-ring-mark", ring).length > 0, dash: dash(ring) }));
      const listed = by("quota-title").map((title) => by("limit-ring", title)[0]).map((ring) => [ring.getAttribute("data-app"), ring.getAttribute("aria-hidden"), ring.getAttribute("role")]);
      let after = null;
      if (__AGAIN__) {                                         // the limit comes back while the page is open and nobody touches it
        rows = rows.map((row) => ({ ...row, quota: { windows: [{ window: "five_hour", used_percent: 2 }] } }));
        await waitUntil(() => reads === 2 && by("limit-ring", chip).every((ring) => !hasClass(ring, "full")), 5000, "the second reading");
        after = { reads, full: by("limit-ring", chip).map((ring) => hasClass(ring, "full")) };
      }
      console.log(JSON.stringify({ text: words(chip).trim(), rings, listed, after }));
      render(null, root);
    """
    for name, value in (("__I18N__", (JS / "i18n.js").as_uri()), ("__CHIP__", (JS / "limits-chip.js").as_uri()),
                        ("__PREACT__", (STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri()), ("__LANG__", lang), ("__ROWS__", connections), ("__AGAIN__", again)):
        script = script.replace(name, json.dumps(value))
    done = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                          encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_the_bars_are_progress_elements_and_the_rings_have_a_spoken_percentage():
    chip = (JS / "limits-chip.js").read_text(encoding="utf-8")
    assert chip.count("<progress") == 1 and "aria-label=${named ? rowAria(row) : null}" in chip and "aria-label=${label} title=${label}" in chip
    css = (STATIC_DIR / "panels.css").read_text(encoding="utf-8")
    block = css[css.index("/* GUI4-T10"):]
    assert ".limits-popover" in block and "100dvh" in block and "CanvasText" in block and "var(--panel)" in block and "min-height: var(--target)" in block and "style=" not in block
    assert "left: calc(100%" not in block      # the bar scrolls: a popover to its side would be clipped


def test_dictionaries_have_the_same_keys_and_are_loaded():
    keys = {}
    for lang in ("en", "es"):
        text = (STATIC_DIR / "i18n" / lang / "limits-chip.js").read_text(encoding="utf-8")
        keys[lang] = re.findall(r'^\s+"(limits\.[\w.]+)":', text, re.M)
    assert keys["en"] == keys["es"] and len(keys["en"]) > 20
    i18n = (JS / "i18n.js").read_text(encoding="utf-8")
    assert "limitsChipEn" in i18n and "limitsChipEs" in i18n
    used = set(re.findall(r't\("(limits\.[\w.]+)"', "".join((JS / n).read_text(encoding="utf-8")
                                                          for n in ("limits-chip.js", "limits-chip-model.js"))))
    assert used <= set(keys["en"])


@needs_node
def test_duda_10_bar_and_detail_quota_directions_in_en_and_es():
    preact = json.dumps((STATIC_DIR / "vendor" / "htm-preact-standalone.module.js").as_uri())
    limits_chip = json.dumps((JS / "limits-chip.js").as_uri())
    limits_model = json.dumps((JS / "limits-chip-model.js").as_uri())
    i18n_mod = json.dumps((JS / "i18n.js").as_uri())
    mode_mod = json.dumps((JS / "gui-mode.js").as_uri())
    script = DOM_PRELUDE + r"""
      document.addEventListener = () => {};
      document.removeEventListener = () => {};
      const { setLanguage } = await import(__I18N__);
      const { setCurrentMode } = await import(__MODE__);
      const { LimitsChip } = await import(__LIMITS_CHIP__);
      const { render, html } = await import(__PREACT__);
      const payload = { connections: [
        { id: "copilot_cli", kind: "executor", checked_at: "2026-10-11T11:56:00Z",
          quota: { status: "ok", windows: [{ window: "monthly", used_percent: 72.0, resets_at: "2026-10-11T21:00:00Z" }] } },
      ] };
      globalThis.fetch = async (path) => {
        if (path === "/gui/api/connections") return { ok: true, status: 200, json: async () => payload };
        throw new Error("Unexpected fetch: " + path);
      };
      const results = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        const bars = {};
        for (const mode of ["advanced", "simple"]) {   // UX-T35: the same ring in both modes
          setCurrentMode(mode);
          const root = document.createElement("div");
          render(html`<${LimitsChip} />`, root);
          await waitUntil(() => Boolean(allElements(root).find((node) => hasClass(node, "limit-ring"))),
            5000, "limits ring in " + lang + " " + mode);
          const value = allElements(root).find((node) => hasClass(node, "limit-ring")).getAttribute("aria-label");
          allElements(root).find((node) => hasClass(node, "limit-chip")).emit("click");
          await waitUntil(() => !allElements(root).find((node) => hasClass(node, "limits-popover")).hidden,
            5000, "limits popover in " + lang + " " + mode);
          const title = allElements(root).find((node) => hasClass(node, "quota-title"));
          bars[mode] = { value, row: title.childNodes.filter((node) => node.localName === "span")[0].textContent.trim() };
          render(null, root);
        }
        results[lang] = { barVal: bars.advanced.value, simpleVal: bars.simple.value,
          rowVal: bars.advanced.row, simpleRowVal: bars.simple.row };
      }
      console.log(JSON.stringify(results));
    """.replace("__PREACT__", preact).replace("__LIMITS_CHIP__", limits_chip) \
        .replace("__LIMITS_MODEL__", limits_model).replace("__I18N__", i18n_mod).replace("__MODE__", mode_mod)
    completed = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                               encoding="utf-8", timeout=60, env={**os.environ, "TZ": "UTC"})
    assert completed.returncode == 0, completed.stderr
    out = json.loads(completed.stdout)
    assert out["en"]["barVal"] == out["en"]["simpleVal"] == "Copilot: 72 % used (28 % left)"             # the standing rule
    assert out["es"]["barVal"] == out["es"]["simpleVal"] == "Copilot: 72 % usado (queda 28 %)"
    assert out["en"]["rowVal"] == out["en"]["simpleRowVal"] == "Copilot"
    assert out["es"]["rowVal"] == out["es"]["simpleRowVal"] == "Copilot"


# --- USO-T20 (screens): the groups of the ring ---------------------------------------------------------------------------

@needs_node
@pytest.mark.parametrize("app", ["antigravity_cli", "codex_cli", "copilot_cli", "claude_cli"])
def test_the_ring_tells_the_groups_of_any_app_apart_and_the_week_of_a_model_is_not_one(app):
    out = run_node("""
      const bar = (group, used_percent, window = "weekly") => ({ window, group, used_percent });
      const ring = (windows, more = {}) => m.ringOf(m.appLimitRows({ connections: [{ id: __APP__, quota: { windows }, ...more }] })[0]);
      const three = [bar("Alpha models", 100), bar("Beta models", 30), bar("Beta models", 20, "five_hour"), bar("Gamma", 100)];
      console.log(JSON.stringify({ three: ring(three), full: ring([bar("Alpha models", 100), bar("Beta models", 100), bar("Alpha One", 10, "model_weekly")]),
        week: ring([bar("Alpha models", 7), bar("Beta models", 40), bar("Alpha One", 100, "model_weekly")]), common: ring([...three, bar(null, 60, "monthly")]),
        stopped: ring([...three, bar(null, 100, "monthly")]), alone: ring([bar("Alpha One", 10, "model_weekly")]),
        names: m.appLimitRows({ connections: [{ id: __APP__, quota: { windows: three } }] })[0].bars.map((item) => item.group) }));
    """.replace("__APP__", json.dumps(app)))
    assert out["three"] == {"used": 30, "limitReached": False}                  # Beta can still work
    assert out["full"] == {"used": 100, "limitReached": True}                   # a model at 10 % does not make it calm
    assert out["week"] == {"used": 7, "limitReached": False}                    # one model without its week does not make it red
    assert out["common"] == {"used": 60, "limitReached": False} and out["stopped"] == {"used": 100, "limitReached": True}
    assert out["alone"] == {"used": 10, "limitReached": False}
    assert out["names"] == ["Alpha models", "Beta models", "Beta models", "Gamma"]
