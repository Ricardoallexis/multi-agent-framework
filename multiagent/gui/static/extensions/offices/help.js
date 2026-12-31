// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Contextual help for the Offices view (VOF-T01).

export const HELP = {
  "offices.view": {
    "title": "Offices",
    "hint": "See your offices, their areas, and the status of each role.",
    "more": [
      "The coordinator, teams, and their areas show the status reported by the app.",
      "One notice for each office shows what is missing and how to fix it. The list updates every four seconds.",
      "Team permissions are declarations, not guarantees of what a team can do."
    ]
  },
  "offices.view_simple": {
    "title": "Offices",
    "hint": "See your offices, their areas, and the status of each role.",
    "more": [
      "The office, the teams, and their areas show the status reported by the app.",
      "One notice for each office shows what is missing and how to fix it. The list updates every four seconds.",
      "Team permissions are declarations, not guarantees of what a team can do."
    ]
  },
  "offices.plan": {
    "title": "Office plan",
    "hint": "Open the plan the coordinator shared with the areas.",
    "more": [
      "See each task, the area responsible for it, and its status.",
      "Opening the plan here does not change anything."
    ]
  },
  "offices.plan_simple": {
    "title": "Office plan",
    "hint": "Open the plan the office shared with its areas.",
    "more": [
      "See each task, the area responsible for it, and its status.",
      "Opening the plan here does not change anything."
    ]
  },
  "offices.member_state": {
    "title": "Role status",
    "hint": "The status shows what each role is doing now.",
    "more": [
      "Not working now means there is no active work for that role.",
      "The status changes when new data arrives."
    ]
  },
  "offices.degraded": {
    "title": "What is missing",
    "hint": "The notice gathers everything the office is missing and how to fix it.",
    "more": [
      "Each team is reviewed and approved on its own. An area may also need a connected app.",
      "If an office changed, review the notice and import it again."
    ]
  },
  "offices.declared": {
    "title": "Declared permissions",
    "hint": "A team can declare permissions, but that does not make them effective.",
    "more": [
      "The app does not enforce these permissions while work is running.",
      "Read the team description before relying on its declarations."
    ]
  },
  "offices.levels": {
    "title": "Area level",
    "hint": "The level shows how the use of area data is limited.",
    "more": [
      "Normal and Sensitive are different levels. Local only never leaves your computer.",
      "No level set means the area has not declared a level."
    ]
  },
  "offices.create": {
    "title": "Create an office",
    "hint": "Say what you do and an AI prepares the office for you to review.",
    "more": [
      "The draft shows each area, what you ask it for and what it gives you. You can correct it as many times as you want.",
      "Nothing is installed until you review the installation card and approve it.",
      "The draft is kept while the app is open. Closing or reloading the app clears it."
    ]
  },
  "offices.create_text": {
    "title": "What you write",
    "hint": "Describe your work and the jobs you want the team to handle.",
    "more": [
      "Everyday words are enough. You do not need to know how an office is built.",
      "Do not write passwords or keys. If the text looks like it has one, nothing is sent until you review it."
    ]
  },
  "offices.create_who": {
    "title": "Who prepares it",
    "hint": "Choose the app or the model that prepares the draft.",
    "more": [
      "Choosing sends nothing. The button names the app, and each press asks it once.",
      "An app receives only the texts of this panel, cannot change your files and counts toward your usage limit.",
      "Nobody is changed by itself. If one reaches its limit, you choose another."
    ]
  },
  "offices.create_model": {
    "title": "Model of the app",
    "hint": "Choose which of its models the app uses for this draft.",
    "more": [
      "Without a choice, the app uses its usual one. Copilot always needs you to choose.",
      "Some models use up your limit faster than others."
    ]
  },
  "offices.create_wait": {
    "title": "Stop waiting",
    "hint": "Go on without this answer.",
    "more": [
      "What you wrote and the current draft stay as they are.",
      "If the answer still arrives, it is left out. The model or the app does not stop: it may finish the work and use up your limit."
    ]
  },
  "offices.create_cloud": {
    "title": "Remote model",
    "hint": "A remote model receives the text and may cost money.",
    "more": [
      "Sending it asks the named model. Your corrections go to that same model until you close this panel.",
      "Cancel keeps the text on this computer."
    ]
  },
  "offices.create_change": {
    "title": "Correct the draft",
    "hint": "Say what should change and the AI prepares the draft again.",
    "more": [
      "There is no limit on corrections. The current draft stays in view until the new one arrives.",
      "An area marked as private stays private."
    ]
  },
  "offices.create_review": {
    "title": "Ask another app",
    "hint": "Choose a different app to suggest changes to this draft.",
    "more": [
      "Choosing an app sends nothing. Press Ask for another opinion to send your request and draft once.",
      "The app uses your usage limit and cannot see your folders. Its suggestions do not change the draft."
    ]
  },
  "offices.create_apply": {
    "title": "Apply a suggestion",
    "hint": "Put this suggestion in the correction box.",
    "more": [
      "The draft stays as it is. You can edit the words in the box.",
      "Sending the correction needs another press, with the app or model you choose for it."
    ]
  },
  "offices.create_previous": {
    "title": "The other draft",
    "hint": "Switch between this draft and the one before it.",
    "more": [
      "Going back sends nothing and installs nothing. Both drafts stay while the app is open.",
      "The last correction returns to its box, so you can say it another way."
    ]
  },
  "offices.create_use": {
    "title": "Use this draft",
    "hint": "Turn the draft into an office you can review and install.",
    "more": [
      "The installation card opens with the areas and what each one needs. You approve once, there.",
      "Going back to the draft installs nothing and keeps your text."
    ]
  },
  "offices.create_edit": {
    "title": "Edit an area",
    "hint": "Change the texts of this area yourself.",
    "more": [
      "Save changes keeps them in this draft. Nothing is sent and nothing is installed.",
      "The next correction starts from what you wrote. Private data has its own button, next to Edit."
    ]
  },
  "offices.create_private": {
    "title": "Private data",
    "hint": "Say whether an area handles data that must not leave this computer.",
    "more": [
      "Private data is, for example, the names, addresses, health or accounts of real people.",
      "Apps such as Codex or Claude and remote models do not work on a private area; a model on this computer does.",
      "Only you remove the mark: a correction from the AI never does. You can put it back here or, after installing, in Privacy.",
      "If you said there is no private data, your answer is kept when you correct the draft, as long as the area has the same name and you ask it for the same thing. If not, it may be marked again and you are asked."
    ]
  },
  "offices.create_tabs": {
    "title": "Conversation and office",
    "hint": "Switch between what you say and the office it makes.",
    "more": [
      "Conversation has your messages and what each answer changed.",
      "Office has the coordinator and the areas of the draft. The number says how many areas there are."
    ]
  },
  "offices.create_tabs_simple": {
    "title": "Conversation and office",
    "hint": "Switch between what you say and the office it makes.",
    "more": [
      "Conversation has your messages and what each answer changed.",
      "Office shows who takes your request and the areas of the draft. The number says how many areas there are."
    ]
  },
  "offices.create_open": {
    "title": "Open the office",
    "hint": "Go to your new office, ready to write to it.",
    "more": [
      "Opening it starts nothing: you write what you need and send it.",
      "Close leaves you here. You can open the office later from its own card."
    ]
  },
  "offices.import_office": {
    "title": "Import an office",
    "hint": "Choose a .zip file to review the office before installing it.",
    "more": [
      "You can also import an office again or add an area to an office you already have.",
      "In advanced mode, you can enter a local folder path. Browsers do not provide a safe folder picker.",
      "Reviewing or choosing a folder does not run office code."
    ]
  },
  "offices.card": {
    "title": "Office review card",
    "hint": "Review each area's workflows, valid YAML contracts, roles, and requirements.",
    "more": [
      "Installing also approves the teams shown on this card.",
      "A workflow without role: can run even if its team is only proposed. Workflows with roles need an approved team.",
      "The card reads functions.py and contracts.py without running them. It only recognizes static register_function calls and does not verify their contracts before approval.",
      "SkillSpector checks only a limited scope. If no scanner is installed, no scan was done; that does not mean there are no findings."
    ]
  },
  "offices.import_card_simple": {
    "title": "Office review card",
    "hint": "Review each area's jobs, what their results must bring, roles, and requirements.",
    "more": [
      "Installing also approves the teams shown on this card.",
      "A job without a declared role can run even if its team is only proposed; jobs with roles need an approved team.",
      "The card reads custom code files without running them, so it cannot confirm what they do before you approve.",
      "The automatic scan of the code checks only a limited scope. If no scanner is installed, no scan was done; that does not mean there are no findings."
    ]
  },
  "offices.install": {
    "title": "Install office",
    "hint": "The office is installed after you review this card.",
    "more": [
      "If needed, you can allow a security scan first.",
      "Accept the risks only after reviewing what the office includes."
    ]
  },
  "offices.export": {
    "title": "Export office or area",
    "hint": "Save an office or area as a .zip file.",
    "more": [
      "The file is prepared on this computer and downloaded here.",
      "Notices show what may not work on another computer."
    ]
  },
  "offices.tabs": {
    "title": "List and floor plan",
    "hint": "Switch between the list of offices and the floor plan.",
    "more": [
      "Both views show the same offices.",
      "Switching views does not change anything."
    ]
  },
  "offices.more": {
    "title": "More actions",
    "hint": "More actions for this office or area: export, privacy and removal.",
    "more": [
      "The menu lists the actions that are used less often.",
      "Choosing one does nothing until you confirm it."
    ]
  },
  "offices.include_code": {
    "title": "Include code",
    "hint": "Custom code is included only when exporting in advanced mode.",
    "more": [
      "The file may contain instructions that an active app can run.",
      "Review the code before sharing the file."
    ]
  },
  "offices.export_assistant": {
    "title": "Export with the assistant",
    "hint": "Say what to do with the office and review the package before you download it.",
    "more": [
      "A model drafts a summary from files that passed the fixed checks, with secrets and personal data masked.",
      "The checks look for known patterns and cannot promise that nothing sensitive remains. Review the package before sharing it.",
      "Nothing is downloaded until you press Download the package."
    ]
  },
  "offices.export_assistant_text": {
    "title": "Your request",
    "hint": "Write what you want to do with the office, for example who it is for or what to leave out.",
    "more": [
      "The model reads only the allowed office files, never runs, conversations, inputs, logs or databases.",
      "Drafting does not create a file."
    ]
  },
  "offices.export_assistant_cloud": {
    "title": "Remote model",
    "hint": "A remote model receives the screened office text and may cost money.",
    "more": [
      "Sending it asks the named model once. Cancel keeps the text on this computer.",
      "Your yes is for this text only: if you change it, you are asked again.",
      "An office with sensitive or local-only areas never goes to a remote model."
    ]
  },
  "offices.export_assistant_change": {
    "title": "Change something",
    "hint": "Say what should change and the model drafts the package again.",
    "more": [
      "Your correction is added to the request. You can change as many times as you need.",
      "The model only suggests what to leave out; the fixed checks decide what can be packaged."
    ]
  },
  "offices.export_assistant_download": {
    "title": "Download the package",
    "hint": "This is the only button that creates the file.",
    "more": [
      "The file is rebuilt on this computer from the office as installed and checked again before it is offered.",
      "If the checks find a secret or personal data, no file is created and you see where it is."
    ]
  },
  "offices.export_assistant_code": {
    "title": "Include code in the package",
    "hint": "Custom code is included only in advanced mode and only if you accept the risks.",
    "more": [
      "The file may contain instructions that an active app can run.",
      "Draft again after changing this option so the card matches it."
    ]
  },
  "offices.remove": {
    "title": "Remove office or area",
    "hint": "Removing it only takes it off the office list.",
    "more": [
      "Its data and saved copies are kept.",
      "You are asked to confirm before it is removed."
    ]
  },
  "offices.ask": {
    "title": "Ask for a job",
    "hint": "Open New chat with this office selected.",
    "more": [
      "Ask for a job lets the coordinator prepare a draft plan.",
      "Ask this area opens its options in Single session.",
      "Opening this screen does not save or run anything."
    ]
  },
  "offices.ask_simple": {
    "title": "Ask for a job",
    "hint": "Open New chat with this office selected.",
    "more": [
      "Ask for a job lets the office prepare a draft plan.",
      "Ask this area opens its options in Single session.",
      "Opening this screen does not save or run anything."
    ]
  },
  "offices.privacy": {
    "title": "Office privacy",
    "hint": "Set each area's level and permission to use cloud models.",
    "more": [
      "Raising a level or removing cloud permission takes effect right away.",
      "Lowering a level or allowing cloud models requires a one-time code.",
      "Sensitive and Local only areas never use the cloud, even when permission is on."
    ]
  },
  "offices.privacy_note": {
    "title": "What this setting does not allow",
    "hint": "The note explains which protections still apply.",
    "more": [
      "The area level and cloud permission are separate settings.",
      "This setting does not approve destinations or allow data to be sent to a specific destination."
    ]
  },
  "offices.lower": {
    "title": "Lower the level",
    "hint": "This change needs one-time approval.",
    "more": [
      "The level does not change until approval is complete.",
      "Cancel rejects the approval and keeps the current level."
    ]
  },
  "offices.level_question": {
    "title": "Privacy question",
    "hint": "The first request to an area without a level asks which setting to save.",
    "more": [
      "The chosen setting is saved, and the request is tried again once.",
      "If it fails again, you see the error and are not asked again."
    ]
  },
  "offices.import_assistant": {
    "title": "Explain this office",
    "hint": "Ask what the package does before you install it.",
    "more": [
      "The assistant describes each area, what each tool reads and writes, which inputs nobody asks for and what could not be verified.",
      "A model reads only files that passed the fixed checks, with secrets and personal data masked. Code files are never sent.",
      "It only explains: it does not change a finding, the risk box or the approval. You approve once, when you install."
    ]
  },
  "offices.import_assistant_question": {
    "title": "Your question",
    "hint": "Write what you want to know about the package, or leave it empty for a general summary.",
    "more": [
      "You can ask as many times as you like.",
      "The answer is shown here only. A model that says the office is safe changes nothing."
    ]
  },
  "offices.import_assistant_cloud": {
    "title": "Remote model",
    "hint": "A remote model receives the screened package text and may cost money.",
    "more": [
      "Sending asks the named model once. Cancel keeps the text on this computer.",
      "Your yes is for this question only: if you change it, you are asked again.",
      "An office with sensitive or local-only areas never goes to a remote model."
    ]
  },
  "offices.rehearse": {
    "title": "Try with example data",
    "hint": "Run the office once in a disposable copy with example data.",
    "more": [
      "It runs in a temporary folder that is deleted when it ends. Nothing is installed and your folder is not touched.",
      "Code you have not accepted is not run: those steps show as not tried.",
      "If the office writes files, you must try it before installing. A trial that fails does not block the install: read its result and decide.",
      "One trial runs at a time."
    ]
  }
};
