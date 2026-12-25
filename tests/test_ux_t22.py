# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T22: a readable, scrollable one-column floor plan on narrow screens."""
from __future__ import annotations

import copy
import hashlib
import json

from edge_gate import needs_edge
from tests.test_gui9_floor_plan import example_scene, many_areas_scene, needs_node, overlaps, inside
from tests.test_ux_t18 import SCENE, run_app


DESKTOP_HASHES = {
    "0": "18d1ca680ca09d33ab4cf08db4a9e095dc7401c385019016d3ba80d03eab368e",
    "1": "9c64e6cd9c608d3329e67d5ae70ee27730bc07803824702178a1fced0d4c8d93",
    "3": "b71f0c25f8cfa88cf6743b1a4845a51afa1d4cb00e4d296510df634e97affb6c",
    "6": "7108beb9952afe721d41d86162b12bbf7275ef865969f50b51b750913d320385",
    "9": "7c677e943a5af2836beb102d0260d0924fc80072a6dab4543b1b5aa7fb3f15f3",
}


@needs_node
def test_narrow_geometry_and_unchanged_wide_layout():
    scenes = {str(n): many_areas_scene(n, 6) for n in (0, 1, 3, 6, 9)}
    from tests.test_gui9_floor_plan import run_node, url, FOLDER
    result = run_node(f"""
      const {{ layoutScene }} = await import({url(FOLDER / 'layout.js')});
      const scenes = {json.dumps(scenes)};
      console.log(JSON.stringify(Object.fromEntries(Object.entries(scenes).map(([key, scene]) =>
        [key, {{ legacy: layoutScene(scene), threshold: layoutScene(scene, 600),
          wide: layoutScene(scene, 1280), narrow: layoutScene(scene, 366) }}]))));
    """)
    for count, variants in result.items():
        for mode in ("legacy", "threshold", "wide"):
            digest = hashlib.sha256(json.dumps(variants[mode], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            assert digest == DESKTOP_HASHES[count]
        plan = variants["narrow"]
        assert plan["bounds"]["width"] == 366
        boxes = ([plan["coordinator"]] if plan["coordinator"] else []) + plan["zones"]
        assert all(inside(box, plan["bounds"]) for box in boxes)
        assert all(not overlaps(a, b) for i, a in enumerate(boxes) for b in boxes[i + 1:])
        assert plan["coordinator"] is None or plan["coordinator"]["y"] < min((z["y"] for z in plan["zones"]), default=10**9)
        for zone in plan["zones"]:
            assert all(zone["x"] <= node["x"] and zone["y"] <= node["y"]
                       and node["x"] + node["w"] <= zone["x"] + zone["w"]
                       and node["y"] + node["h"] <= zone["y"] + zone["h"] and node["h"] >= 44
                       for node in zone["nodes"])
            assert all(not overlaps(a, b) for i, a in enumerate(zone["nodes"]) for b in zone["nodes"][i + 1:])
        assert all("NaN" not in relation["d"] for relation in plan["relations"])


@needs_node
def test_narrow_connections_use_the_outer_lanes():
    from tests.test_gui9_floor_plan import run_node, url, FOLDER
    plan = run_node(f"""
      const {{ layoutScene }} = await import({url(FOLDER / 'layout.js')});
      console.log(JSON.stringify(layoutScene({json.dumps(example_scene())}, 320)));
    """)
    assert plan["bounds"]["width"] == 320
    assert len(plan["relations"]) == 7
    lanes = {"assignment": 14, "handoff": 294, "review": 302, "question": 310}
    for relation in plan["relations"]:
        assert f"L{lanes[relation['layer']]} " in relation["d"]
        assert relation["mid"]["x"] == lanes[relation["layer"]]


@needs_node
def test_narrow_relations_between_areas_never_hide_each_other():
    """Every kind, in both directions, between the same two areas; and a chain through a third one."""
    from tests.test_gui9_floor_plan import run_node, url, FOLDER
    scene = many_areas_scene(3, 0)
    pairs = [("a0", "a1"), ("a1", "a0"), ("a1", "a2")]
    scene["relations"] = [{"from": a, "to": b, "kind": kind} for a, b in pairs for kind in ("hands_off", "reviews", "consults")]
    plan = run_node(f"""
      const {{ layoutScene }} = await import({url(FOLDER / 'layout.js')});
      console.log(JSON.stringify(layoutScene({json.dumps(scene)}, 294)));
    """)
    zones = {zone["id"]: zone for zone in plan["zones"]}
    lines = [relation for relation in plan["relations"] if relation["layer"] != "assignment"]
    assert len(lines) == 9
    points = {line["key"]: [tuple(map(float, point.split())) for point in line["d"][1:].split("L")] for line in lines}
    for line in lines:
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points[line["key"]]
        start, end = zones[line["from"]], zones[line["to"]]
        assert x0 == start["x"] + start["w"] and x3 == end["x"] + end["w"] and y0 == y1 and y2 == y3
        assert x0 + 10 <= x1 == x2 <= plan["bounds"]["width"] - 8        # room for the arrow, and inside the canvas
        assert start["y"] + 24 <= y0 <= start["y"] + start["h"] - 24     # on the straight part of the border
        assert end["y"] + 24 <= y3 <= end["y"] + end["h"] - 24
    for i, one in enumerate(lines):
        for other in lines[i + 1:]:
            a, b = points[one["key"]], points[other["key"]]
            ends_apart = all(p != q for p in (a[0], a[3]) for q in (b[0], b[3]))
            if one["layer"] != other["layer"]:
                assert abs(a[1][0] - b[1][0]) >= 8 and ends_apart, (one, other)
            elif one["to"] == other["from"]:                             # an arrow that comes in and a line that goes out
                assert a[3] != b[0], (one, other)


@needs_node
def test_a_column_stays_a_column_when_the_page_scrollbar_goes_away():
    from tests.test_gui9_floor_plan import run_node, url, FOLDER
    out = run_node(f"""
      const {{ isColumn, layoutScene }} = await import({url(FOLDER / 'layout.js')});
      const scene = {json.dumps(example_scene())};
      const kept = layoutScene(scene, 610, isColumn(610, true));
      console.log(JSON.stringify({{ first: [599, 600].map((w) => isColumn(w)), kept: [610, 639, 640].map((w) => isColumn(w, true)),
        unknown: isColumn(null), column: kept.column, width: kept.bounds.width, wide: layoutScene(scene, 610).bounds.width }}));
    """)
    assert out == {"first": [True, False], "kept": [True, True, False], "unknown": False, "column": True, "width": 610, "wide": 900}


@needs_node
@needs_edge
def test_the_plan_does_not_alternate_between_two_layouts_near_the_limit(tmp_path):
    """A one-area column is shorter than the wide plan: the page scrollbar goes away with it and the canvas grows past 600 px."""
    scene = copy.deepcopy(SCENE)
    scene["areas"], scene["relations"] = scene["areas"][:1], []
    result = run_app(r"""
      await show("floor_plan/bakery", 1280, "en", 900, false);
      for (const width of [640, 650, 656, 664]) for (const height of [660, 700, 740]) {
        await send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor:1, mobile:false});
        await sleep(400);
        const seen = await send("Runtime.evaluate", {awaitPromise:true, returnByValue:true, expression:`new Promise((done) => {
          const widths = []; const start = performance.now();
          const tick = () => { widths.push(document.querySelector(".floor-plan-canvas").clientWidth);
            performance.now() - start < 500 ? requestAnimationFrame(tick) : done(widths); }; tick(); })`});
        const widths = seen.result.value;
        cases.push({width, height, frames: widths.length, changes: widths.filter((value, i) => i && value !== widths[i - 1]).length});
      }
    """, tmp_path, {"/gui/api/offices/bakery/scene": scene})
    assert len(result) == 12 and all(case["frames"] > 5 for case in result)
    assert [case for case in result if case["changes"]] == []


@needs_node
@needs_edge
def test_phone_readability_scroll_zoom_selection_and_rotation(tmp_path):
    shots = tmp_path / "shots"
    body = r"""
      await show("floor_plan/bakery", 390, "en", 844, false);
      await sleep(500);
      const first = await evaluate(`(() => {
        const canvas = document.querySelector(".floor-plan-canvas");
        const svg = document.querySelector(".floor-plan-svg");
        const nodes = [...document.querySelectorAll(".floor-plan-node")];
        const tools = document.querySelector(".floor-plan-tools").getBoundingClientRect();
        return {width: svg.getBoundingClientRect().width, height: svg.getBoundingClientRect().height,
          nodes: nodes.map(n => n.getBoundingClientRect().height), font: parseFloat(getComputedStyle(document.querySelector(".floor-plan-node-title")).fontSize),
          overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          touch: getComputedStyle(canvas).touchAction,
          covered: nodes.some(n => { const r = n.getBoundingClientRect(); return tools.left < r.right && r.left < tools.right && tools.top < r.bottom && r.top < tools.bottom; }),
          list: [...document.querySelectorAll(".floor-plan-canvas .sr-only li")].map(n => n.textContent),
          labels: nodes.map(n => n.getAttribute("aria-label"))}; })()`);
      await send("Emulation.setEmulatedMedia", {features:[{name:"prefers-color-scheme", value:"light"}]});
      await shot(__SHOTS__ + "/floor-plan-390-light.png");
      await send("Emulation.setEmulatedMedia", {features:[{name:"prefers-color-scheme", value:"dark"}]});
      await shot(__SHOTS__ + "/floor-plan-390-dark.png");
      await evaluate(`document.querySelector(".floor-plan-node:not(.is-coordinator) .floor-plan-node-shape").dispatchEvent(new MouseEvent("click", {bubbles:true}))`);
      await sleep(150);
      const selected = await evaluate(`document.querySelector(".floor-plan-node[aria-pressed=true]")?.getAttribute("aria-label") || null`);
      const pressed = await evaluate(`[...document.querySelectorAll(".floor-plan-node")].map(n => n.getAttribute("aria-pressed"))`);
      const touchPoint = await evaluate(`(() => {const r = document.querySelector(".floor-plan-svg").getBoundingClientRect();
        return {x:Math.round(r.left+r.width/2), y:Math.min(650,Math.round(r.top+400))};})()`);
      await send("Input.dispatchTouchEvent", {type:"touchStart", touchPoints:[touchPoint]});
      await send("Input.dispatchTouchEvent", {type:"touchMove", touchPoints:[{x:touchPoint.x,y:touchPoint.y-180}]});
      await send("Input.dispatchTouchEvent", {type:"touchEnd", touchPoints:[]});
      await sleep(350);
      const scrolled = await evaluate(`window.scrollY`);
      await evaluate(`window.scrollTo(0,0)`);
      await send("Input.dispatchTouchEvent", {type:"touchStart", touchPoints:[
        {x:touchPoint.x-25,y:touchPoint.y}, {x:touchPoint.x+25,y:touchPoint.y}]});
      await send("Input.dispatchTouchEvent", {type:"touchMove", touchPoints:[
        {x:touchPoint.x-55,y:touchPoint.y}, {x:touchPoint.x+55,y:touchPoint.y}]});
      await send("Input.dispatchTouchEvent", {type:"touchEnd", touchPoints:[]});
      await sleep(150);
      const pinched = await evaluate(`Boolean(document.querySelector(".floor-plan-canvas.is-zoomed"))`);
      await press(".floor-plan-zoom.is-fit");
      await sleep(100);
      await press(".floor-plan-zoom:not(.is-fit)");
      await sleep(100);
      const zoomTouch = await evaluate(`getComputedStyle(document.querySelector(".floor-plan-canvas")).touchAction`);
      const panBefore = await evaluate(`document.querySelector(".floor-plan-svg").getAttribute("viewBox")`);
      await send("Input.dispatchTouchEvent", {type:"touchStart", touchPoints:[touchPoint]});
      await send("Input.dispatchTouchEvent", {type:"touchMove", touchPoints:[{x:touchPoint.x,y:touchPoint.y-70}]});
      await send("Input.dispatchTouchEvent", {type:"touchEnd", touchPoints:[]});
      await sleep(150);
      const panAfter = await evaluate(`document.querySelector(".floor-plan-svg").getAttribute("viewBox")`);
      await send("Emulation.setDeviceMetricsOverride", {width:320,height:844,deviceScaleFactor:1,mobile:true});
      await sleep(450);
      const narrowOverflow = await evaluate(`document.documentElement.scrollWidth - document.documentElement.clientWidth`);
      await send("Emulation.setDeviceMetricsOverride", {width:844,height:900,deviceScaleFactor:1,mobile:false});
      await sleep(450);
      const wide = await evaluate(`({selected: document.querySelector(".floor-plan-node.is-selected")?.getAttribute("aria-label"),
        list: [...document.querySelectorAll(".floor-plan-canvas .sr-only li")].map(n => n.textContent),
        labels: [...document.querySelectorAll(".floor-plan-node")].map(n => n.getAttribute("aria-label")),
        pressed: [...document.querySelectorAll(".floor-plan-node")].map(n => n.getAttribute("aria-pressed")),
        fit: !document.querySelector(".floor-plan-canvas.is-zoomed")})`);
      await send("Emulation.setDeviceMetricsOverride", {width:1280,height:900,deviceScaleFactor:1,mobile:false});
      await sleep(400);
      await send("Emulation.setEmulatedMedia", {features:[{name:"prefers-color-scheme", value:"light"}]});
      await shot(__SHOTS__ + "/floor-plan-1280-light.png");
      await send("Emulation.setEmulatedMedia", {features:[{name:"prefers-color-scheme", value:"dark"}]});
      await shot(__SHOTS__ + "/floor-plan-1280-dark.png");
      cases.push({first, selected, pressed, scrolled, pinched, zoomTouch, panBefore, panAfter, narrowOverflow, wide});
    """
    result = run_app(body.replace("__SHOTS__", json.dumps(str(shots).replace("\\", "/"))), tmp_path)[0]
    assert min(result["first"]["nodes"]) >= 43.5
    assert result["first"]["font"] >= 11
    assert result["first"]["overflow"] <= 0 and result["narrowOverflow"] <= 0
    assert not result["first"]["covered"]
    assert result["scrolled"] > 0
    assert result["pinched"]
    assert "pan-y" in result["first"]["touch"] and result["zoomTouch"] == "none"
    assert result["panBefore"] != result["panAfter"]
    assert result.get("selected") and result["selected"] in result["first"]["labels"], result
    assert result["wide"]["selected"] == result["selected"] and result["wide"]["fit"]
    assert result["wide"]["list"] == result["first"]["list"]
    assert result["wide"]["labels"] == result["first"]["labels"] and result["wide"]["pressed"] == result["pressed"]


@needs_node
@needs_edge
def test_the_plan_keys_work_with_the_focus_on_a_zoom_button(tmp_path):
    result = run_app(r"""
      for (const width of [390, 1280]) {
        await show("floor_plan/bakery", width, "en", 900, false);
        const typed = async (name, code) => {
          await send("Input.dispatchKeyEvent", {type:"keyDown", key:name, text:name.length === 1 ? name : undefined, windowsVirtualKeyCode:code});
          await send("Input.dispatchKeyEvent", {type:"keyUp", key:name, windowsVirtualKeyCode:code});
          await sleep(150);
          return evaluate(`document.querySelector(".floor-plan-svg").getAttribute("viewBox")`);
        };
        const fit = await evaluate(`(document.querySelector(".floor-plan-zoom").focus(), document.querySelector(".floor-plan-svg").getAttribute("viewBox"))`);
        cases.push({fit, plus: await typed("+", 187), down: await typed("ArrowDown", 40), zero: await typed("0", 48)});
      }
    """, tmp_path)
    assert len(result) == 2
    for case in result:
        assert case["plus"] != case["fit"] and case["down"] != case["plus"] and case["zero"] == case["fit"], case
