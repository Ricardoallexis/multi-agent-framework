# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""GUI5-T34: on a phone the folder warnings fold into one line; on a desktop they stay open as before."""
from __future__ import annotations

import json
import os
import re
import subprocess

from edge_gate import needs_edge
from tests.test_gui5_t16 import STATIC, needs_node, run_edge
from tests.test_gui_project_folders import ALL_WARNINGS, FOLDER_SCENE, JS, NODE, WARNINGS

I18N = STATIC / "i18n"
SHORT = {
    "en": {
        "wide_folder": "Wide folder: agents can see every file",
        "cloud_synced": "Synced with a cloud service",
        "no_git_history": "No version history (git)",
        "framework_folder": "This folder is part of the framework",
        "contains_framework": "This folder contains the framework",
    },
    "es": {
        "wide_folder": "Carpeta amplia: los agentes ven todos los archivos",
        "cloud_synced": "Sincronizada con la nube",
        "no_git_history": "Sin historial de versiones (git)",
        "framework_folder": "Esta carpeta es parte del framework",
        "contains_framework": "Esta carpeta contiene el framework",
    },
}
COUNT = {"en": "5 folder warnings: ", "es": "5 avisos de la carpeta: "}


def run_scene(scene: str) -> dict:
    script = (FOLDER_SCENE + scene) \
        .replace("__GUI_MODE__", json.dumps((JS / "gui-mode.js").as_uri())) \
        .replace("__I18N__", json.dumps((JS / "i18n.js").as_uri())) \
        .replace("__MODEL__", json.dumps((JS / "new-session-model.js").as_uri())) \
        .replace("__PREACT__", json.dumps((STATIC / "vendor" / "htm-preact-standalone.module.js").as_uri())) \
        .replace("__NEW_SESSION__", json.dumps((JS / "new-session.js").as_uri()))
    result = subprocess.run([NODE, "--input-type=module", "-e", script], capture_output=True, text=True,
                            encoding="utf-8", timeout=120, env=os.environ.copy())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _keys(lang: str) -> dict[str, str]:
    text = (I18N / lang / "new-session.js").read_text(encoding="utf-8")
    return dict(re.findall(r'^\s*"(new_session\.folder_warning[^"]*)":\s*"((?:[^"\\]|\\.)*)"', text, re.M))


def test_short_texts_exist_in_english_and_spanish_with_the_same_keys():
    en, es = _keys("en"), _keys("es")
    short_en = {k for k in en if k.startswith("new_session.folder_warning_short_")}
    assert short_en == {k for k in es if k.startswith("new_session.folder_warning_short_")}
    assert len(short_en) == 5
    assert "{count}" in en["new_session.folder_warnings_count"] and "{count}" in es["new_session.folder_warnings_count"]


def test_the_folder_warning_markup_has_no_inner_html_or_style_attribute():
    source = (STATIC / "js" / "new-session.js").read_text(encoding="utf-8")
    assert "innerHTML" not in source and "style=" not in source


@needs_node
def test_each_code_has_a_short_text_in_both_languages():
    out = run_scene(r"""
      const m = await import(__MODEL__);
      const results = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        const each = {};
        for (const code of ["wide_folder", "cloud_synced", "no_git_history", "framework_folder", "contains_framework"]) {
          each[code] = m.folderWarningShort({ warnings: [{ code }] });
        }
        results[lang] = { each,
          dup: m.folderWarningShort({ warnings: [{ code: "wide_folder" }, { code: "wide_folder" }, { code: "unknown_code" }] }),
          none: m.folderWarningShort({ warnings: [] }), nothing: m.folderWarningShort(null) };
      }
      console.log(JSON.stringify(results));
    """)
    for lang in ("en", "es"):
        assert out[lang]["each"] == {code: [SHORT[lang][code]] for code in ALL_WARNINGS}, lang
        assert out[lang]["dup"] == [SHORT[lang]["wide_folder"]] and out[lang]["none"] == [] and out[lang]["nothing"] == []
        assert all(len(text) <= 60 for text in SHORT[lang].values())


@needs_node
def test_warnings_are_a_closed_details_on_a_phone_and_open_on_a_desktop_with_the_same_text():
    out = run_scene(r"""
      const results = {};
      const pick = async (root, ...codes) => {
        api.pick = () => reply({ cancelled: false, folder: folder("fld-" + codes.length, "workspace", { warnings: warn(...codes) }) });
        await openMenu(root);
        click(byClass(root, "ns-folder-choose"));
        await waitUntil(() => Boolean(byClass(root, "ns-perm-pill")), 5000, "picked");
      };
      const isOpen = (node) => (node.open !== undefined ? node.open : node.getAttribute("open") !== null);
      for (const lang of ["en", "es"]) {
        const view = {};
        for (const phone of [true, false]) {
          window.matchMedia = (query) => ({ matches: phone && query.includes("599.98"), addEventListener() {}, removeEventListener() {} });
          const root = await mount(lang);
          await pick(root, "wide_folder", "cloud_synced", "no_git_history", "framework_folder", "contains_framework");
          const warn = byClass(root, "ns-folder-warn");
          const summary = allElements(warn).find((node) => node.localName === "summary");
          view[phone ? "phone" : "desktop"] = { tag: warn.localName, role: warn.getAttribute("role"), aria: warn.getAttribute("aria-label"),
            open: isOpen(warn), summary: summary?.textContent, paragraphs: paragraphs(warn),
            hasStyle: allElements(warn).some((node) => node.getAttribute("style") !== null) };
          render(null, root);
        }
        // One warning: the summary is only the short text.
        window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
        const root = await mount(lang);
        await pick(root, "cloud_synced");
        view.single = allElements(byClass(root, "ns-folder-warn")).find((node) => node.localName === "summary")?.textContent;
        render(null, root);
        results[lang] = view;
      }
      console.log(JSON.stringify(results));
    """)
    for lang in ("en", "es"):
        full = [WARNINGS[lang][code] for code in ALL_WARNINGS]
        first = SHORT[lang]["wide_folder"]
        for kind, opened in (("phone", False), ("desktop", True)):
            case = out[lang][kind]
            assert case["tag"] == "details" and case["role"] == "note" and case["aria"], (lang, kind)
            assert case["open"] is opened, (lang, kind)
            assert case["summary"] == COUNT[lang] + first and "\n" not in case["summary"], (lang, kind)
            assert case["paragraphs"] == full and case["hasStyle"] is False, (lang, kind)
        assert out[lang]["single"] == SHORT[lang]["cloud_synced"], lang


@needs_node
def test_a_choice_to_open_or_close_the_warnings_is_kept_while_the_person_stays_on_the_screen():
    out = run_scene(r"""
      window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
      const isOpen = (node) => (node.open !== undefined ? node.open : node.getAttribute("open") !== null);
      const root = await mount("en");
      api.pick = () => reply({ cancelled: false, folder: folder("fld-1", "workspace", { warnings: warn("wide_folder", "cloud_synced") }) });
      await openMenu(root);
      click(byClass(root, "ns-folder-choose"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-warn")), 5000, "picked");
      const before = isOpen(byClass(root, "ns-folder-warn"));
      const details = byClass(root, "ns-folder-warn");
      details.open = true;                       // the person opens it (the browser sets the property, then fires «toggle»)
      details.emit("toggle", { target: details });
      type(root, "hello");                       // any re-render of the screen
      await pause(60);
      const afterOpen = isOpen(byClass(root, "ns-folder-warn"));
      const again = byClass(root, "ns-folder-warn");
      again.open = false;
      again.emit("toggle", { target: again });
      type(root, "hello again");
      await pause(60);
      console.log(JSON.stringify({ before, afterOpen, afterClose: isOpen(byClass(root, "ns-folder-warn")) }));
      render(null, root);
    """)
    assert out == {"before": False, "afterOpen": True, "afterClose": False}


@needs_node
def test_the_write_note_and_the_unavailable_notice_stay_outside_the_fold():
    out = run_scene(r"""
      window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
      const inside = (node, ancestor) => { for (let n = node; n; n = n.parentNode) if (n === ancestor) return true; return false; };
      const root = await mount("en");
      api.folders = [folder("fld-1", "site-web", { warnings: warn("framework_folder", "no_git_history") })];
      await chooseRow(root, 1, "site-web");
      click(byClass(root, "ns-perm-pill"));
      await waitUntil(() => Boolean(byClass(root, "ns-folder-confirm")), 5000, "confirmation");
      const warn_ = byClass(root, "ns-folder-warn");
      const confirm = byClass(root, "ns-folder-confirm");
      const write = buttonNamed(confirm, "Let agents edit site-web");
      render(null, root);
      const gone = await mount("en");
      api.folders = [folder("fld-2", "gone", { available: false, unavailable_reason: "missing", warnings: warn("no_git_history") })];
      await chooseRow(gone, 1, "gone");
      const warnGone = byClass(gone, "ns-folder-warn");
      const note = byClass(gone, "ns-folder-unavailable");
      console.log(JSON.stringify({ confirmInside: inside(confirm, warn_), buttonInside: inside(write, warn_), hasButton: Boolean(write),
        noteExists: Boolean(note), noteInside: note ? inside(note, warnGone) : null, confirmTag: confirm.localName }));
      render(null, gone);
    """)
    assert out["hasButton"] is True and out["confirmInside"] is False and out["buttonInside"] is False
    assert out["noteExists"] is True and out["noteInside"] is False and out["confirmTag"] == "div"


def _markup(texts, details_open):
    return f"""const texts = {json.dumps(texts, ensure_ascii=False)};
      const withWarnings = (lang, open) => {{
        const t = texts[lang];
        const paragraphs = t.full.map(text => `<p>${{text}}</p>`).join("");
        const warn = `<details class="ns-folder-warn" role="note" aria-label="warnings"${{open ? " open" : ""}}><summary><span class="ns-folder-warn-line">${{t.summary}}</span></summary>${{paragraphs}}</details>`;
        return warn;
      }};"""


@needs_edge
def test_phone_block_grows_at_most_52px_with_five_warnings_and_desktop_shows_all_five_in_edge(tmp_path):
    texts = {lang: {"summary": COUNT[lang] + SHORT[lang]["wide_folder"], "full": [WARNINGS[lang][code] for code in ALL_WARNINGS]}
             for lang in ("en", "es")}
    body = _markup(texts, None) + r"""
      const helpOn = '<div class="help-block compact"><div class="hint-row"><span class="hint-text" hidden>Short hint.</span><button type="button" class="help-toggle">?</button></div><div class="help-more" hidden>More.</div></div>';
      for (const [width, height] of [[390, 844], [1280, 800]]) {
        await resize(width, height);
        for (const lang of ["en", "es"]) {
          const folderRow = '<div class="ns-folder-bar"><div class="ns-folder-wrap"><button type="button" class="ns-folder-btn"><span class="ns-folder-btn-label">Folder: workspace</span><span class="ns-folder-chevron" aria-hidden="true"></span></button></div></div>';
          const context = `<div class="ns-composer-context"><div class="ns-box-select ns-mode-select"><label class="sr-only" for="ns-mode-select">Mode</label><select id="ns-mode-select"><option>Single session</option></select>${helpOn}</div></div>`;
          const form = `<form class="ns-composer"><textarea id="ns-composer-input"></textarea><div class="ns-box-controls"><button type="button" class="ns-plus">＋</button><button type="submit" class="btn ns-send">↑</button></div></form>`;
          for (const warnings of [false, true]) {
            const open = width >= 600;
            const warn = warnings ? withWarnings(lang, open) : "";
            await load(`<main class="content"><div class="ns"><div class="ns-composer-shell"><div class="ns-folder">${warn}${folderRow}</div>${context}${form}</div></div></main>`, ".ns-folder-bar");
            const result = await evaluate(`(() => {
              const box = el => el.getBoundingClientRect();
              const shell = document.querySelector('.ns-composer-shell');
              const summary = document.querySelector('.ns-folder-warn summary');
              const ps = [...document.querySelectorAll('.ns-folder-warn p')];
              return {shell:box(shell).height, scroll:document.documentElement.scrollWidth - innerWidth,
                summaryHeight:summary ? box(summary).height : null,
                summaryCut:summary ? (line => line.scrollWidth > line.clientWidth + .5 && getComputedStyle(line).textOverflow !== "ellipsis")(summary.querySelector('.ns-folder-warn-line')) : false,
                visible:ps.filter(p => p.checkVisibility() && p.offsetHeight > 0).length, total:ps.length,
                summaryOneLine:summary ? [...summary.getClientRects()].length === 1 && box(summary).height <= 48 : null};
            })()`);
            cases.push({width, lang, warnings, ...result});
          }
        }
      }
    """
    cases = run_edge(body, tmp_path)
    assert len(cases) == 8
    for width in (390, 1280):
        for lang in ("en", "es"):
            without = next(c for c in cases if (c["width"], c["lang"], c["warnings"]) == (width, lang, False))
            with_ = next(c for c in cases if (c["width"], c["lang"], c["warnings"]) == (width, lang, True))
            assert with_["scroll"] <= 0 and without["scroll"] <= 0, (width, lang)
            if width == 390:
                assert with_["shell"] - without["shell"] <= 52, (lang, with_, without)
                assert with_["visible"] == 0 and with_["total"] == 5, (lang, with_)
                assert with_["summaryOneLine"] is True and with_["summaryCut"] is False, (lang, with_)
                assert with_["summaryHeight"] >= 44, (lang, with_)
            else:
                assert with_["visible"] == 5 and with_["total"] == 5, (lang, with_)
