# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
"""UX-T33: one saved effort across models, chats and offices, from rules through launched requests."""
from __future__ import annotations

import json
import re

import pytest

from multiagent.executors.effort_levels import LEVEL_ORDER, fit_level
from multiagent.gui import STATIC_DIR
from tests.test_chat_switch import AGY, live_scene, switch_scene
from tests.test_gui5_t36 import FOUR_APPS, FOUR_OPTIONS, SCENE, _keys, needs_node, run_node
from tests.test_ofa_t11 import GOOD, run_node as office_node
from tests.test_ofa_t19a import TEXT, page as step_page
from tests.test_ofa_t13 import CLAUDE_LEVELS, CODEX, OLLAMA_OFF, page as create_page
from tests.test_ofa_t17 import BAKERY, kit as office_chat


JS = STATIC_DIR / "js"
EFFORT_KEY = "multiagent.gui.effort"
pytestmark = needs_node


def model_script(body: str) -> dict:
    script = r"""
      const { setLanguage } = await import(__I18N__);
      const m = await import(__MODEL__);
    """ + body
    return run_node(script)


def menu_scene(steps: str, *, connections: str = FOUR_APPS, executors: str = FOUR_OPTIONS) -> dict:
    mounted = SCENE.replace('node.getAttribute?.("role") === "menuitemradio"',
                            'Boolean(node.getAttribute?.("data-executor"))')
    return run_node(mounted.replace("__NARROW__", "false").replace("__CONNECTIONS__", connections)
                    .replace("__EXECUTORS__", executors) + steps + "\nrender(null, root);\n")


def test_fit_model_levels_and_notes_in_both_languages():
    out = model_script(r"""
      const fits = [
        [["low", "medium", "high"], "high"], [["low", "high"], "medium"],
        [["high", "max"], "low"], [["low", "high"], "surprise"],
        [["surprise", "high"], "medium"], [[], "high"]
      ].map(([levels, wanted]) => m.fitEffort(levels, wanted));
      const mapped = [
        m.modelLevels({model:"a", efforts:["low","medium","high","max"], modelEfforts:{a:["low","high"],b:["low","medium","high"]}}),
        m.modelLevels({model:"typed", efforts:["low","medium","high"], modelEfforts:{a:["low","high"],b:["low","medium","high"]}}),
        m.modelLevels({model:"a", efforts:["low","high"], modelEfforts:{a:["low","high"]}, refused:["high"]}),
        m.modelLevels({model:"a", efforts:["high","low"], modelEfforts:{}})
      ];
      const notes = {};
      for (const lang of ["en", "es"]) {
        setLanguage(lang);
        notes[lang] = [
          {levels:["high"], used:"high", wanted:"medium"},
          {levels:["low","high"], used:"high", wanted:"max"},
          {levels:["low","medium","max"], used:"medium", wanted:"high"},
          {levels:[], used:"", wanted:"high"},
          {levels:["low","ultra"], used:"ultra", wanted:"ultra"},
          {levels:["low","high"], used:"low", wanted:""}
        ].map((args) => m.effortNote(args));
      }
      console.log(JSON.stringify({fits, mapped, notes, order:m.EFFORT_ORDER}));
    """)
    assert out["fits"] == ["high", "low", "high", "low", "high", ""]
    assert out["mapped"] == [["low", "high"], ["low", "high"], ["low"], ["low", "high"]]
    assert out["notes"]["en"] == [
        "This model only has this level.", "This model goes up to High.",
        "This model does not have High. It uses Normal.",
        "This model does not let you choose the level: it uses its own.",
        "Ultra splits the work and uses much more quota.", ""]
    assert out["notes"]["es"] == [
        "Este modelo solo tiene este nivel.", "Este modelo llega hasta Alto.",
        "Este modelo no tiene Alto. Se usa Normal.",
        "Este modelo no deja elegir el nivel: usa el suyo.",
        "Ultra reparte el trabajo y gasta mucha más cuota.", ""]
    assert out["order"] == list(LEVEL_ORDER) == ["none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
    saved = (JS / "shell-state.js").read_text(encoding="utf-8")
    choices = re.search(r'const EFFORTS = (\[[^;]+\]);', saved)
    assert choices and set(json.loads(choices[1])) <= set(LEVEL_ORDER)


def test_browser_and_server_fit_the_same_table():
    cases = [
        (["low", "medium", "high"], "high", "high"),
        (["low", "high"], "medium", "low"),
        (["high", "max"], "low", "high"),
        (["minimal", "ultra"], "max", "minimal"),
        (["surprise", "high"], "medium", "high"),
        ([], "high", None),
    ]
    out = model_script("console.log(JSON.stringify({fits: " + json.dumps([
        {"levels": levels, "wanted": wanted} for levels, wanted, _ in cases
    ]) + ".map(({levels,wanted}) => m.fitEffort(levels,wanted))}));")
    assert out["fits"] == [expected or "" for _, _, expected in cases]
    assert [fit_level(levels, wanted) for levels, wanted, _ in cases] == [expected for _, _, expected in cases]


def test_settle_and_pick_follow_the_one_saved_level():
    out = model_script(r"""
      setLanguage("en");
      const codex = {executorId:"codex_cli", models:["gpt-small","gpt-large"],
        efforts:["low","medium","high","max","ultra"],
        modelEfforts:{"gpt-small":["low","medium","high","max"],"gpt-large":["low","medium","high","max","ultra"]},
        selected:{executorId:"codex_cli",model:"gpt-small",effort:"max"}, wanted:"ultra", available:true};
      const agy = {executorId:"antigravity_cli", models:["gemini-4-argon-low","gemini-4-argon-high"],
        variants:[{base:"gemini-4-argon",efforts:["low","high"]}],
        selected:{executorId:"antigravity_cli",model:"gemini-4-argon-low",effort:""}, wanted:"high", available:true};
      const own = {executorId:"claude_cli",models:[],efforts:["low","medium","high"],available:true,
        selected:{executorId:"claude_cli",model:"",effort:""},wanted:"medium"};
      const typed = {...codex, models:["gpt-small"], modelStates:{"gpt-small":"checked"},
        selected:{executorId:"codex_cli",model:"custom-v2",effort:""}};
      console.log(JSON.stringify({small:m.settleChoice(codex),large:m.settleChoice(codex,"gpt-large"),
        back:m.settleChoice(codex,"gpt-small"),agy:m.settleChoice(agy),own:m.settleChoice(own),
        typed:m.settleChoice(typed),model:m.pickExecutorChoice(codex,"model","gpt-large"),
        level:m.pickExecutorChoice(codex,"effort","max"),agyModel:m.pickExecutorChoice(agy,"model","gemini-4-argon"),
        agyLevel:m.pickExecutorChoice(agy,"effort","high"),typedModel:m.pickExecutorChoice(typed,"model","custom-v2")}));
    """)
    assert out["small"] == out["back"] == {"model": "gpt-small", "effort": "max", "base": "gpt-small", "level": "max"}
    assert out["large"] == {"model": "gpt-large", "effort": "ultra", "base": "gpt-large", "level": "ultra"}
    assert out["agy"] == {"model": "gemini-4-argon-high", "effort": "", "base": "gemini-4-argon", "level": "high"}
    assert out["own"] == {"model": "", "effort": "medium", "base": "", "level": "medium"}
    assert out["typed"] == {"model": "custom-v2", "effort": "max", "base": "custom-v2", "level": "max"}
    assert out["model"] == {"model": "gpt-large", "effort": "ultra", "level": "", "done": False}
    assert out["level"] == {"model": "gpt-small", "effort": "max", "level": "max", "done": True}
    assert out["agyModel"] == {"model": "gemini-4-argon-high", "effort": "", "level": "", "done": False}
    assert out["agyLevel"] == {"model": "gemini-4-argon-high", "effort": "", "level": "high", "done": True}
    assert out["typedModel"] == {"model": "custom-v2", "effort": "max", "level": "", "done": False}


def test_a_model_that_is_gone_sends_no_level_and_the_next_one_takes_the_saved_level():      # MOD-T11
    out = model_script(r"""
      setLanguage("en");
      const codex = {executorId:"codex_cli", models:["gpt-small"], efforts:["low","medium","high","max"], modelRetired:["gpt-old"],
        modelStates:{"gpt-small":"checked"}, selected:{executorId:"codex_cli",model:"gpt-old",effort:"max"}, wanted:"high", available:true};
      const agy = (models) => ({executorId:"antigravity_cli", models, variants:[...new Set(models.map((name) => name.replace(/-(low|high)$/, "")))].map((base) =>
        ({base, efforts:["low","high"].filter((level) => models.includes(base + "-" + level))})),
        selected:{executorId:"antigravity_cli",model:"gemini-4-argon-high",effort:""}, wanted:"high", available:true});
      const panel = m.executorPanel(codex), none = agy(["claude-opus-5-low"]), one = agy(["claude-opus-5-low","gemini-4-argon-low"]);
      console.log(JSON.stringify({chosen:m.settleChoice(codex), levels:panel.efforts, note:panel.note, level:m.pickExecutorChoice(codex,"effort","high"),
        next:m.pickExecutorChoice(codex,"model","gpt-small"), agyNone:m.settleChoice(none), agyOne:m.settleChoice(one), gone:[m.executorPanel(none).gone, m.executorPanel(one).gone]}));
    """)
    assert out["chosen"] == {"model": "gpt-old", "effort": "", "base": "gpt-old", "level": ""}
    assert out["levels"] == [] and out["note"] == "" and out["level"] is None
    assert out["next"] == {"model": "gpt-small", "effort": "high", "level": "", "done": False}
    assert out["agyNone"] == {"model": "gemini-4-argon-high", "effort": "", "base": "gemini-4-argon", "level": "high"}      # none of its levels is left
    assert out["agyOne"] == {"model": "gemini-4-argon-low", "effort": "", "base": "gemini-4-argon", "level": "low"}        # only that level is gone
    assert out["gone"] == ["gemini-4-argon is no longer in Antigravity. Choose another one.", ""]


def test_new_chat_menu_saves_launches_fits_and_reads_another_window():
    apps = '[{id:"claude_cli",enabled:true,available:true},{id:"codex_cli",enabled:true,available:true},{id:"copilot_cli",enabled:true,available:true}]'
    options = '[{executor_id:"claude_cli",available:true,models:["opus"],efforts:["low","medium","high"]},' \
              '{executor_id:"codex_cli",available:true,models:["gpt-small"],efforts:["low","medium"],model_efforts:{"gpt-small":["low","medium"]}},' \
              '{executor_id:"copilot_cli",available:true,models:["gpt-big"],efforts:["low","medium","high"]}]'
    out = menu_scene(r"""
      const before = {saved:shell.readEffort(), pill:trigger().textContent.trim()};
      await open();
      const effortColumnVisible = Boolean(byClass("ns-effort-col"));
      click(radio("effort","high"));
      await waitUntil(() => popover().hidden, 5000, "effort closes");
      const picked = {saved:saved.get("multiagent.gui.effort"),pill:trigger().textContent.trim()};
      await open(); click(rowOf("codex_cli"));
      await waitUntil(() => Boolean(radio("model","gpt-small")), 5000, "Codex model");
      click(radio("model","gpt-small"));
      await waitUntil(() => trigger().textContent.includes("gpt-small"), 5000, "Codex selected");
      const fitted = {pill:trigger().textContent.trim(),note:byClass("ns-effort-note")?.textContent.trim(),
        saved:shell.readEffort(),levels:radios("effort").map((node)=>node.getAttribute("data-value"))};
      click(trigger()); await waitUntil(() => popover().hidden, 5000, "menu closed");
      saved.set("multiagent.gui.effort","low");
      await open();
      const otherWindow = {checked:radios("effort").filter((node)=>node.checked).map((node)=>node.getAttribute("data-value")),
        pill:trigger().textContent.trim()};
      click(radio("effort","medium"));
      const input=byId("ns-composer-input"); input.value="Fix the title"; input.emit("input",{target:input,currentTarget:input});
      await waitUntil(()=>!byClass("ns-send").disabled,5000,"send ready");
      byClass("ns-composer").emit("submit",{target:byClass("ns-composer")});
      await waitUntil(()=>calls.some((call)=>call.path==="/gui/api/executors/launch"),5000,"launched");
      console.log(JSON.stringify({before,effortCol:effortColumnVisible,picked,fitted,otherWindow,body:calls.find((call)=>call.path==="/gui/api/executors/launch").body}));
    """, connections=apps, executors=options)
    assert out["before"]["saved"] == "medium" and "Normal" in out["before"]["pill"]
    assert out["effortCol"] is True
    assert out["picked"]["saved"] == "high" and "High" in out["picked"]["pill"]
    assert out["fitted"]["saved"] == "high" and out["fitted"]["levels"] == ["low", "medium"]
    assert "Normal" in out["fitted"]["pill"] and out["fitted"]["note"] == "This model goes up to Normal."
    assert out["otherWindow"]["checked"] == ["low"]
    assert out["body"]["executor_id"] == "codex_cli" and out["body"]["model"] == "gpt-small"
    assert out["body"]["effort"] == "medium"


def test_new_chat_keyboard_moves_from_model_to_effort_and_enter_saves():
    out = menu_scene(r"""
      await open(); press(document.activeElement,"ArrowDown"); press(document.activeElement,"ArrowRight");
      await waitUntil(()=>focused()==="model:gpt-a",5000,"Codex model focused");
      press(document.activeElement,"Enter");
      await waitUntil(()=>focused()==="effort:medium",5000,"effort focused");
      press(document.activeElement,"ArrowDown"); press(document.activeElement,"Enter");
      await waitUntil(()=>popover().hidden,5000,"effort chosen");
      console.log(JSON.stringify({saved:shell.readEffort(),pill:trigger().textContent.trim(),focus:focused()}));
    """)
    assert out == {"saved": "high", "pill": "gpt-a · High", "focus": "ns-executor-trigger"}


def test_launched_chat_card_uses_saved_effort_and_sends_its_change():
    out = switch_scene(r"""
      api.executors = options("codex_cli","copilot_cli").map((item)=>({...item,efforts:["low","medium","high"],
        ...(item.executor_id==="copilot_cli"?{model_efforts:{"gpt-6-luna":["low","high"]}}:{})}));
      const storedEffort=new Map();
      storage.getItem=(key)=>storedEffort.get(key)??null;
      storage.setItem=(key,value)=>storedEffort.set(key,String(value));
      window.localStorage.setItem("multiagent.gui.effort","high");
      const root=await open({lang:"en",mode:"simple"});
      await openCard(root,"copilot_cli","gpt-6-luna");
      const levels=allElements(byId(root,"ns-switch-effort")).filter((node)=>node.localName==="input")
        .map((node)=>node.getAttribute("data-value"));
      const cardEffort=(value)=>allElements(byId(root,"ns-switch-effort")).find((node)=>node.localName==="input" && node.getAttribute("data-value")===value);
      const before=allElements(byId(root,"ns-switch-effort")).filter((node)=>node.localName==="input")
        .map((node)=>[node.getAttribute("data-value"),node.checked]);
      click(cardEffort("low")); await pause(60);
      await put(root,"ns-switch-message","Finish the footer");
      click(sendCard(root));
      await waitUntil(()=>calls.some((call)=>call.path==="/gui/api/executors/launch"),5000,"switch launch");
      console.log(JSON.stringify({levels,before,saved:window.localStorage.getItem("multiagent.gui.effort"),
        body:calls.find((call)=>call.path==="/gui/api/executors/launch").body,errors:consoleProblems}));
      render(null,root);
    """)
    assert out["levels"] == ["low", "high"] and out["before"] == [["low", False], ["high", True]], out
    assert out["saved"] == "low" and out["body"]["model"] == "gpt-6-luna" and out["body"]["effort"] == "low"


def test_agy_switch_card_puts_its_level_in_the_model_id():
    out = switch_scene(AGY + r"""
      api.connections=[codexRow,agyRow("")];
      api.executors=[...options("codex_cli"),agyChoice];
      onContext(()=>reply(contextOf()),"antigravity_cli","gemini-3-pro-low");
      const root=await open({lang:"en",mode:"advanced"});
      await openCard(root,"antigravity_cli","gemini-3-pro","low");
      const pick=(value)=>allElements(byId(root,"ns-switch-effort")).find((node)=>node.localName==="input" && node.getAttribute("data-value")===value);
      const offered=allElements(byId(root,"ns-switch-effort")).filter((node)=>node.localName==="input").map((node)=>node.getAttribute("data-value"));
      click(pick("high")); await put(root,"ns-switch-message","Finish the footer"); click(sendCard(root));
      await waitUntil(()=>launches().length===1,5000,"agy launch");
      console.log(JSON.stringify({offered,body:launches()[0].body,errors:consoleProblems})); render(null,root);
    """)
    assert out["offered"] == ["low", "high"]
    assert out["body"]["executor_id"] == "antigravity_cli" and out["body"]["model"] == "gemini-3-pro-high"
    assert out["body"]["effort"] is None


def test_office_job_choose_who_sends_fitted_level_and_agy_id():
    options = [
        {"id": "copilot_cli", "kind": "app", "enabled": True, "available": True, "selectable": True,
         "models": ["gpt-small"], "efforts": ["low", "medium"], "model_efforts": {"gpt-small": ["low", "medium"]}},
        {"id": "antigravity_cli", "kind": "app", "enabled": True, "available": True, "selectable": True,
         "models": ["gemini-4-argon-low", "gemini-4-argon-high"], "efforts": []},
    ]
    out = step_page(r"""
      await show(); await has("Elige quién lo hace");
      await settle(150);
      const names=buttons();
      press("Copilot · gpt-small · Normal"); await waitUntil(()=>server.gate,4000,"job starts");
      done({names,posts:server.posts.filter(([url])=>url.endsWith("app-step"))});
    """, storage={EFFORT_KEY: "high"}, server={"options": options})
    assert out["names"][:2] == ["Copilot · gpt-small · Normal", "Antigravity · gemini-4-argon · Alto"], out
    assert out["posts"][0][1] == {"executor_id": "copilot_cli", "model": "gpt-small", "effort": "medium"}
    agy = step_page(r"""
      await show(); await waitUntil(()=>buttons().some((name)=>name.includes("Antigravity ·")),4000,"agy choice");
      press("Antigravity · gemini-4-argon · Alto");
      await waitUntil(()=>server.gate,4000,"agy starts");
      done({posts:server.posts.filter(([url])=>url.endsWith("app-step"))});
    """, storage={EFFORT_KEY: "high"}, server={"options": options})
    assert agy["posts"][0][1] == {"executor_id": "antigravity_cli", "model": "gemini-4-argon-high"}


def test_office_job_retry_keeps_the_level_it_started_with():
    out = step_page(r"""
      const first=step.startAppStep({runId:"run-1",executorId:"codex_cli",model:"gpt-small",effort:"high",token:"t"});
      await show(); await waitUntil(()=>server.gate,4000,"first launch");
      server.app.effort="high"; server.fail("timeout"); await first; await has("Intentar otra vez");
      window.localStorage.setItem("multiagent.gui.effort","low");
      press("Intentar otra vez"); await waitUntil(()=>server.gate,4000,"retry");
      done({saved:window.localStorage.getItem("multiagent.gui.effort"),posts:server.posts.filter(([url])=>url.endsWith("app-step"))});
    """)
    assert out["saved"] == "low"
    assert [body.get("effort") for _, body in out["posts"] if "approval_id" not in body] == ["high", "high"], out


@pytest.mark.parametrize("app,models,levels,button,body", [
    ("codex_cli", ["gpt-small"], ["low", "medium", "high"], "Codex · Alto",
     {"executor_id": "codex_cli", "model": None, "effort": "high"}),
    ("antigravity_cli", ["gemini-4-argon-low", "gemini-4-argon-high"], [], "Antigravity · gemini-4-argon · Alto",
     {"executor_id": "antigravity_cli", "model": "gemini-4-argon-high"}),
])
def test_first_office_step_sends_the_level_of_its_model(app, models, levels, button, body):
    office = {**BAKERY, "connections": [{"id": app, "enabled": True, "available": True}],
        "executors": [{"executor_id": app, "available": True, "models": models, "efforts": levels}],
        "options": [{"id": app, "kind": "app", "enabled": True, "available": True,
        "selectable": True, "models": models, "efforts": levels}]}
    out = office_chat(r"""
      storage.getItem=(key)=>key==="multiagent.gui.effort"?"high":null;
      const original=answer;
      answer=(call,options)=>{
        if(call.path.startsWith("/gui/api/app-step/support?")) return reply({supported:true,step_id:"draft"});
        if(call.path==="/gui/api/runs/preview") return reply({routing:{steps:[{step_id:"draft"}]},steps:[],missing_inputs:[],empty_optional_inputs:[]});
        if(call.path==="/gui/api/runs/run-1") return reply({status:"waiting_human",waiting:{reason:"execute_step",step_id:"draft",attempt:1}});
        return original(call,options);
      };
      await open(); await send("Ordena las entregas del martes"); await ready();
      const button=byId("ns-who-trigger")?.textContent.trim();
      const run=await launched();
      await waitUntil(()=>posts("/gui/api/runs/run-1/app-step").length>0,5000,"first app step");
      console.log(JSON.stringify({button,run,body:posts("/gui/api/runs/run-1/app-step")[0].body}));
    """, office)
    assert button in out["button"], out
    assert out["body"] == body, out


def test_office_labels_and_create_draft_review_share_the_saved_level():
    out = office_node(r"""
      const ui=await import(__I18N__); await import(__EXT_I18N__); ui.setLanguage("en");
      const m=await import(__CREATE_MODEL__);
      const chat=await import(new URL("../../js/office-chat-model.js",__CREATE_MODEL__).href);
      const codex={id:"codex_cli",kind:"app",selectable:true,enabled:true,available:true,models:["gpt-a"],
        efforts:["low","medium","high"],model_efforts:{"gpt-a":["low","medium","high"]}};
      const copilot={...codex,id:"copilot_cli",models:["gpt-b"],model_efforts:{"gpt-b":["low","medium","high"]}};
      const office=m.createOfficeDraft();
      await office.loadOptions(async()=>({options:[codex,copilot]}));
      office.choose("codex_cli"); office.chooseModel("gpt-a"); office.chooseEffort("high");
      const rows=[{id:"codex_cli",label:"Codex",models:["gpt-a"],needsModel:false,option:codex}];
      const label=chat.whoLabel(rows,{id:"codex_cli",model:"gpt-a"},office.state.effort);
      office.setText("Write a short welcome note");
      const sent=[]; const send=(path,body)=>new Promise((resolve)=>sent.push({path,body,resolve}));
      office.ask(send); const draft=sent[0].body;
      sent[0].resolve({reason:"",draft:__DRAFT__,executor_id:"codex_cli"});
      await new Promise((resolve)=>setTimeout(resolve,0));
      office.chooseEffort("low");
      office.chooseReviewer("copilot_cli"); office.chooseReviewerModel("gpt-b");
      office.review(send); const review=sent[1].body;
      console.log(JSON.stringify({label,draft,review,saved:(await import(new URL("../../js/shell-state.js",__CREATE_MODEL__).href)).readEffort(),
        after:m.chosen(office.state)}));
    """, DRAFT=GOOD)
    assert out["label"] == "Codex · gpt-a · High"
    assert out["draft"]["executor_id"] == "codex_cli" and out["draft"]["model"] == "gpt-a" and out["draft"]["effort"] == "high"
    assert out["review"]["executor_id"] == "copilot_cli" and out["review"]["model"] == "gpt-b" and out["review"]["effort"] == "low"
    assert out["saved"] == "low" and out["after"]["effort"] == "low"


def test_create_office_controls_save_draft_and_review_levels():
    out = create_page(r"""
      const saved=new Map(); storage.getItem=(key)=>saved.get(key)??null;
      storage.setItem=(key,value)=>saved.set(key,String(value));
      await start(); await choose("Claude");
      const pick=(id,value)=>allElements(allElements(root).find((node)=>node.id===id))
        .find((node)=>node.localName==="input" && node.getAttribute("data-value")===value);
      pick("offices-create-effort-tell","high").emit("click"); await settle();
      const draftSaved=saved.get("multiagent.gui.effort");
      press(text("create.send_app",{app:"Claude"})); await settle();
      const draft=calls.find((call)=>call.url==="/gui/api/offices/draft").body;
      waiting.at(-1).answer(app("First")); await settle();
      const reviewer=allElements(root).find((node)=>node.id==="offices-create-reviewer");
      reviewer.value="codex_cli"; reviewer.emit("change"); await settle();
      pick("offices-create-review-effort","low").emit("click"); await settle();
      const reviewSaved=saved.get("multiagent.gui.effort");
      press(text("create.review.ask")); await settle();
      const review=calls.find((call)=>call.url==="/gui/api/offices/draft/review").body;
      console.log(JSON.stringify({draftSaved,reviewSaved,draft,review}));
    """, options=[OLLAMA_OFF, CLAUDE_LEVELS, {**CODEX, "efforts": ["low", "medium", "high"]}])
    assert out["draftSaved"] == "high" and out["draft"]["executor_id"] == "claude_cli" and out["draft"]["effort"] == "high"
    assert out["reviewSaved"] == "low" and out["review"]["executor_id"] == "codex_cli" and out["review"]["effort"] == "low"


def test_new_text_keys_exist_and_retired_effort_keys_are_gone():
    required = {"model_picker.effort_low", "model_picker.effort_medium", "model_picker.effort_high",
                "model_picker.effort_xhigh", "model_picker.effort_max", "model_picker.effort_ultra",
                "new_session.effort_help", "new_session.effort_single", "new_session.effort_up_to",
                "new_session.effort_missing", "new_session.effort_own", "new_session.effort_ultra_note"}
    for lang in ("en", "es"):
        picker = (STATIC_DIR / "i18n" / lang / "model-picker.js").read_text(encoding="utf-8")
        picker_keys = set(re.findall(r'^\s*"([^"]+)":', picker, flags=re.M))
        assert required <= _keys(lang) | picker_keys
    for path in STATIC_DIR.rglob("*.js"):
        source = path.read_text(encoding="utf-8")
        assert "model_picker.single_effort" not in source
        assert "new_session.app_default_effort" not in source


@pytest.mark.parametrize("storage,effort", [({EFFORT_KEY: "high"}, "high"), ({}, "medium")])
def test_a_change_of_a_job_opened_after_a_restart_goes_with_the_level_of_the_person(storage, effort):
    # Neither the server nor this browser knows how the job started: only the text says which app and model wrote it.
    out = step_page(r"""
      await show(); await has("Pedir un cambio");
      await write("Hazlo más corto"); enter(); await waitUntil(()=>server.gate,4000,"the second try");
      done({posts:server.posts.filter(([url])=>url.endsWith("app-step"))});
    """, storage=storage, server={"reason": "review", "texts": [TEXT], "app": {"state": "idle"}})
    body = {"executor_id": "codex_cli", "model": "gpt-6-luna", "effort": effort}
    assert [sent for _, sent in out["posts"]] == [body, {**body, "approval_id": "ap-1"}]


@pytest.mark.parametrize("confirm", ['press(document.activeElement,"Enter")', 'click(radio("effort","medium"))'])
def test_confirming_the_nearest_level_closes_the_menu_and_keeps_the_one_the_person_wanted(confirm):
    apps = '[{id:"claude_cli",enabled:true,available:true},{id:"codex_cli",enabled:true,available:true}]'
    options = '[{executor_id:"claude_cli",available:true,models:["opus"],efforts:["low","medium","high"]},' \
              '{executor_id:"codex_cli",available:true,models:["gpt-small"],efforts:["low","medium"]}]'
    out = menu_scene(r"""
      saved.set("multiagent.gui.effort","high");
      await open(); press(document.activeElement,"ArrowDown"); press(document.activeElement,"ArrowRight");
      await waitUntil(()=>focused()==="model:gpt-small",5000,"Codex model"); press(document.activeElement,"Enter");
      await waitUntil(()=>focused()==="effort:medium",5000,"the nearest level has the focus");
      __CONFIRM__;
      await waitUntil(()=>popover().hidden,5000,"the menu closes");
      const confirmed={saved:shell.readEffort(),pill:trigger().textContent.trim()};
      await open(); click(rowOf("claude_cli"));
      await waitUntil(()=>Boolean(radio("model","opus")),5000,"Claude model");
      click(radio("model","opus")); await waitUntil(()=>/opus/i.test(trigger().textContent),5000,"Claude selected");
      console.log(JSON.stringify({confirmed,back:trigger().textContent.trim()}));
    """.replace("__CONFIRM__", confirm), connections=apps, executors=options)
    assert out == {"confirmed": {"saved": "high", "pill": "gpt-small · Normal"}, "back": "Opus · High"}


def test_a_locked_button_still_says_the_app_the_model_and_the_level():
    out = live_scene(r"""
      const { root } = await live({ status: { chain: chainOf({ rounds: 1 }), review: { task_id: REVIEWER, state: "running", executor_id: "copilot_cli", verdict: null } } });
      const button = executorPill(root);
      console.log(JSON.stringify({ text: button.textContent.trim(), title: button.getAttribute("title") }));
      render(null, root);
    """)
    name, reason = out["title"].split("\n")
    assert name.startswith("Codex · gpt-test") and out["text"] in name and "chat" in reason, out
