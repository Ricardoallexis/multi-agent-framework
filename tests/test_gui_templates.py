# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""Every html`` template of the page closes its tags.

The page has no build step, so a tag closed twice is only found when somebody opens that part: the whole view then stays empty. Here each
template goes through the same htm the page uses, with neutral values in its gaps, and its tags are counted. Nothing is drawn."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

NODE = shutil.which("node")

CHECK = r"""
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
const root = process.argv[1];
const { html } = await import(pathToFileURL(path.join(root, "vendor", "htm-preact-standalone.module.js")).href);

// Every html`...` of a source as { line, parts }; the ones inside a gap come apart.
function templates(source) {
  const found = [];
  let at = 0;
  const text = (quote) => { at += 1; while (at < source.length && source[at] !== quote) at += source[at] === "\\" ? 2 : 1; at += 1; };
  const pattern = () => {
    let inClass = false;
    for (at += 1; at < source.length && (inClass || source[at] !== "/"); at += 1) {
      if (source[at] === "\\") at += 1;
      else if (source[at] === "[") inClass = true;
      else if (source[at] === "]") inClass = false;
    }
    at += 1;
  };
  const template = () => {
    const start = at;
    const isHtml = /(^|[^\w$.])html$/.test(source.slice(Math.max(0, at - 6), at));
    const parts = [""];
    at += 1;
    while (at < source.length && source[at] !== "`") {
      if (source[at] === "$" && source[at + 1] === "{") { at += 2; code(true); parts.push(""); continue; }
      const size = source[at] === "\\" ? 2 : 1;
      parts[parts.length - 1] += source.slice(at, at + size);
      at += size;
    }
    at += 1;
    if (isHtml) found.push({ line: source.slice(0, start).split("\n").length, parts });
  };
  function code(inGap) {
    let depth = 0;
    let before = "";
    while (at < source.length) {
      const char = source[at];
      if (inGap && char === "}" && depth === 0) { at += 1; return; }
      if (char === "/" && source[at + 1] === "/") { while (at < source.length && source[at] !== "\n") at += 1; continue; }
      if (char === "/" && source[at + 1] === "*") { at = source.indexOf("*/", at + 2) + 2; continue; }
      if (char === "/" && (!before || /[(,=:[!&|?{};>]/.test(before))) { pattern(); before = "x"; continue; }
      if (char === '"' || char === "'") { text(char); before = "x"; continue; }
      if (char === "`") { template(); before = "x"; continue; }
      if (char === "{") depth += 1;
      if (char === "}") depth -= 1;
      if (!/\s/.test(char)) before = char;
      at += 1;
    }
  }
  code(false);
  return found;
}

function problem(parts) {
  const Part = () => null;
  const values = parts.slice(1).map((_, index) => (/\.\.\.$/.test(parts[index]) ? {} : /<\/?$/.test(parts[index]) ? Part : "v"));
  const strings = [...parts];
  strings.raw = parts;
  try { html(strings, ...values); } catch (error) { return String(error.message || error); }
  const text = parts.map((part, index) => part + (index === values.length ? "" : /=$/.test(part) ? '"v"' : "v")).join("");
  let open = 0;
  for (const tag of text.replace(/<!--[^]*?-->/g, "").replace(/="[^"]*"/g, "").matchAll(/<(\/?)([^<>]*?)(\/?)>/g)) open += tag[1] ? -1 : tag[3] ? 0 : 1;
  return open === 0 ? "" : `${open > 0 ? open + " not closed" : -open + " closed too many times"}`;
}

const files = fs.readdirSync(root, { recursive: true }).map(String).filter((name) => /\.js$/.test(name) && !name.startsWith("vendor")).sort();
const bad = [];
let count = 0;
for (const name of files) {
  for (const { line, parts } of templates(fs.readFileSync(path.join(root, name), "utf8").replace(/\r\n/g, "\n"))) {
    count += 1;
    const said = problem(parts);
    if (said) bad.push(`${name.replaceAll("\\", "/")}:${line} ${said}`);
  }
}
console.log(JSON.stringify({ count, bad }));
"""


def check(folder) -> dict:
    done = subprocess.run([NODE, "--input-type=module", "-e", CHECK, "--", str(folder)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_every_template_of_the_page_closes_its_tags():
    out = check(STATIC_DIR)
    assert out["bad"] == []
    assert out["count"] > 2500      # the reader of the sources still finds them


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_check_sees_a_tag_closed_twice_and_one_left_open(tmp_path):
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    shutil.copy(STATIC_DIR / "vendor" / "htm-preact-standalone.module.js", vendor)
    (tmp_path / "page.js").write_text("\n".join([
        "const good = html`<p class=${a ? `x` : \"y\"}>${list.map((row) => html`<${Row} key=${row} ...${more} />`)}<br /></p>`;",
        "const twice = html`<div>${good}</div></div>`;",
        "const open = html`<div>${html`<p>`}</div>`;",
    ]), encoding="utf-8")
    out = check(tmp_path)
    assert out["count"] == 5
    assert [row.split(" ")[0] for row in out["bad"]] == ["page.js:2", "page.js:3"]
