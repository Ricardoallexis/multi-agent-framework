// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// Help texts of the apps extension: English fallback content for registered topics.

export const HELP = {
  "apps.view": {
    "title": "Apps and models",
    "hint": "See each model and app status, and only the step that is missing.",
    "more": [
      "See whether each tool is installed, signed in or configured with a key, enabled, and using its permission template.",
      "Each app appears once, with its status, quota, models and ways to use it; the technical data is in “Technical details”.",
      "You can save a Gemini or OpenAI key here. An app starts only when you activate it."
    ]
  },
  "apps.box": {
    "title": "App",
    "hint": "Open or fold the box of this app: its status, quota, models and ways to use it.",
    "more": [
      "Each app appears once, with every way it can be used. The recommended way is the first one.",
      "A box opens by itself when something waits for you; folding it stops nothing and turns nothing off."
    ]
  },
  "apps.box_models": {
    "title": "Models of this app",
    "hint": "Show every model of this app, or only the first ones.",
    "more": [
      "The app is the program; the model is the engine it uses to answer.",
      "You choose the model in each chat or office. Nothing changes here."
    ]
  },
  "apps.box_models_refresh": {
    "title": "Refresh app models",
    "hint": "Read again which models this app offers right now.",
    "more": [
      "Reads only this app without touching the rest.",
      "If the reading fails, the saved list stays until another reading succeeds."
    ]
  },
  "apps.box_key": {
    "title": "Use it with a key",
    "hint": "Go to the card of this service, where its key is saved.",
    "more": [
      "It is the same provider with another account: it does not use the plan of the app and it may cost money.",
      "The key is written only in that card, never in this box."
    ]
  },
  "apps.box_open_app": {
    "title": "Open its own app",
    "hint": "Open this app on your computer with your click.",
    "more": [
      "The app opens for you. No job, conversation or folder is sent to it.",
      "If it is not installed, its installer may open."
    ]
  },
  "apps.box_details": {
    "title": "Technical details",
    "hint": "Show the version, permissions, checks and other actions of each way.",
    "more": [
      "Each way has its own part: turning one off does not change the other ones.",
      "Here you also check an app again, choose its program file or turn it off."
    ]
  },
  "apps.box_lift_pause": {
    "title": "Lift the pause",
    "hint": "Let this app work again before its pause ends.",
    "more": [
      "The pause ends now, even if its end time has not come yet or is not known.",
      "The jobs that waited for this app will be ready to continue. If the usage limit still applies, the app will be paused again."
    ]
  },
  "apps.details": {"title": "Details", "hint": "Show the technical data and additional actions for this app.", "more": ["This includes checks, tests, and file choices.", "Open this group to check the app again."]},
  "apps.draft_model": {
    "title": "Who prepares the drafts",
    "hint": "Choose the app or the model that writes your drafts.",
    "more": [
      "An app is left marked in advance for offices and projects. You can choose another one there, and nothing is sent until you press the button.",
      "If that app cannot be used, it is not changed for another one: you see the reason and you choose.",
      "The model you had stays saved and prepares what an app does not. A draft that is running ends with the model it started with.",
      "A cloud model may cost money and asks in each chat before your text is sent. Choosing it here is not that permission."
    ]
  },
  "apps.draft_app_clear": {
    "title": "Do not mark any app",
    "hint": "Take the mark off: offices and projects propose as they did before.",
    "more": [
      "The app stays active and signed in.",
      "The model you had saved does not change."
    ]
  },
  "apps.draft_off": {
    "title": "Not set up",
    "hint": "Show the models that cannot be used now, each with its reason.",
    "more": [
      "They leave this group when they respond or when you add what they need.",
      "The key and the check of each one are in its card, on this same page."
    ]
  },
  "apps.draft_model_clear": {
    "title": "Use the configured model",
    "hint": "Clear your choice and go back to the model of the configuration.",
    "more": [
      "It applies from the next draft on, without a restart.",
      "It deletes no key and does not change the configuration file."
    ]
  },
  "apps.other_services": {"title": "Other services", "hint": "Show local and cloud models.", "more": ["These services stay available in this folded group.", "Open it when you need a local or cloud model."]},
  "apps.signin_step": {"title": "How to sign in", "hint": "Open Details, where the console step to sign in is.", "more": ["Signing in from a console still asks for your confirmation.", "Check the app again afterwards."]},
  "apps.install_step": {"title": "How to install", "hint": "Open the installation instructions for this app.", "more": ["Installing in a console still asks for your confirmation.", "You can also install it yourself and check again."]},
  "apps.refresh": {
    "title": "Refresh the list",
    "hint": "Read the saved connection and template status again.",
    "more": [
      "This does not use model quota or open a console.",
      "To check one tool again, use its check button."
    ]
  },
  "apps.executors": {
    "title": "Apps",
    "hint": "Command-line apps and the status of their templates.",
    "more": [
      "Includes Claude, Codex, Copilot, and Antigravity, with their version, sign-in, and permissions.",
      "Each app shows only the action for its first missing step."
    ]
  },
  "apps.models": {
    "title": "Models",
    "hint": "Gemini, OpenAI, and Ollama use the same layout.",
    "more": [
      "For Gemini and OpenAI, you can save a key on this computer. Its value is never read back into the page.",
      "For Ollama, it shows whether the local service responds and its version."
    ]
  },
  "apps.recheck": {
    "title": "Check again",
    "hint": "Check this tool's current status again.",
    "more": [
      "Checks installation, sign-in, local response, or quota without generating model output.",
      "Use it after installing, signing in, or restarting after a settings change."
    ]
  },
  "apps.open_console": {
    "title": "Open a console",
    "hint": "Open a visible console on this computer with the official command.",
    "more": [
      "It asks first and allows only one console at a time.",
      "The window explains what to do and tells you when you can close it. The server never runs a hidden installation.",
      "While it is open, this screen waits without repeating the button. When you close it, the app is checked automatically and only marked ready if the check passes."
    ]
  },
  "apps.probe": {
    "title": "Test the connection",
    "hint": "Make a request that does not generate text to see whether the provider responds.",
    "more": [
      "It asks Gemini or OpenAI for the model list, or checks Ollama's health. It does not use generation quota.",
      "It runs only when you click it. “Check again” does not contact Gemini or OpenAI.",
      "If a certificate check fails, the card offers a button to use system certificates."
    ]
  },
  "apps.tls_fix": {
    "title": "Provider certificates",
    "hint": "Choose which certificates Gemini, OpenAI, and Ollama use to check the connection.",
    "more": [
      "An antivirus or proxy that inspects TLS can make verification fail. With system certificates, the connection uses this computer's certificate store.",
      "This is your choice and is recorded. It applies to all providers, not apps.",
      "“Use the usual certificates” restores the certificates included with the clients. Choosing your own certificate file is an advanced setting."
    ]
  },
  "apps.advanced_step": {
    "title": "Advanced-mode steps",
    "hint": "This step changes a settings file, so it is available in advanced mode.",
    "more": [
      "Enabling a model changes a file on this computer.",
      "Turn on advanced mode in Settings to see the exact line. Provider keys can be saved here in either mode."
    ]
  },
  "apps.provider_key": {
    "title": "Provider API key",
    "hint": "Enter a Gemini or OpenAI key to save it on this computer.",
    "more": ["The key stays on this computer and is never sent back by the app.", "It is cleared from this field when you save or close the card. Restart the app to use it."]
  },
  "apps.enable_openai": {
    "title": "Enable OpenAI",
    "hint": "Choose explicitly whether saving this key also enables OpenAI.",
    "more": ["Leaving this option off keeps the current OpenAI setting. Turn it on to enable OpenAI when you save.", "Restart the app after saving."]
  },
  "apps.save_provider_key": {
    "title": "Save key",
    "hint": "Save the typed key on this computer.",
    "more": ["Only the chosen provider key is changed. The key is never shown again after saving.", "Restart the app before checking the connection."]
  },
  "apps.copy": {
    "title": "Copy lines",
    "hint": "Copy these lines to the clipboard so you can paste them yourself.",
    "more": [
      "The server never edits the catalog or local file by itself.",
      "If you choose to enable this tool, paste the lines where they belong and restart the app. Activate an app with “Activate”."
    ]
  },
  "apps.activate": {
    "title": "Activate an app",
    "hint": "Read a fixed notice. If you accept it, the framework can start this app.",
    "more": [
      "Only you can activate it here, one at a time. No other program, plan, or agent can do this.",
      "Activation is saved in a local setting outside the repository. The catalog stays off.",
      "You can deactivate it at any time."
    ]
  },
  "apps.activation_note": {
    "title": "Activation notice",
    "hint": "It says which app and account will be used, and what activation means.",
    "more": [
      "Each launch uses your subscription and quota. The agent can read and write in the work folder, and the provider's terms apply.",
      "The notice button is your approval. Its one-time code lasts two minutes. If it expires, click “Activate” again.",
      "“Cancel” closes the notice without activating anything."
    ]
  },
  "apps.deactivate": {
    "title": "Deactivate",
    "hint": "Turn off this app now, without a notice.",
    "more": [
      "The framework cannot start it again until you activate it.",
      "This button does not stop anything already running. Use “Turn all off” for that."
    ]
  },
  "apps.stop_all": {
    "title": "Turn all off",
    "hint": "Stop running work and pause all apps.",
    "more": [
      "It asks first. Afterward, activate each app again by hand, one at a time.",
      "For Antigravity, it also writes a switch-off file. If the app did not create that file, it leaves it alone."
    ]
  },
  "apps.paused": {
    "title": "App paused",
    "hint": "It is paused and must be reviewed before you activate it again.",
    "more": [
      "This happens if the app path, major version, or account changed, or if you clicked “Turn all off”.",
      "“Review and activate” shows the notice again. A new minor version does not pause it."
    ]
  },
  "apps.discovery": {
    "title": "Search for apps on this computer",
    "hint": "Allow one look for the apps you have, their version, whether they have a session and the models they offer.",
    "more": [
      "Until you answer, this screen measures nothing and every app says “Not searched yet”.",
      "It only runs the read-only commands for the version, the session and the models each app offers. It never installs, signs in, activates an app, reads credentials or spends quota.",
      "Your answer and the models each app offers are saved on this computer. You can withdraw it here at any time: the searching stops and the saved models are deleted."
    ]
  },
  "apps.discovery_accept": {
    "title": "Search once",
    "hint": "Allow the search and look for the apps now.",
    "more": [
      "After this, “Refresh” and “Check again” measure again without asking.",
      "Installing an app is a separate step with its own confirmation."
    ]
  },
  "apps.discovery_decline": {
    "title": "Not now",
    "hint": "Keep the search off. Nothing is measured.",
    "more": [
      "Every app keeps saying “Not searched yet”.",
      "You can choose “Search once” later from this same card."
    ]
  },
  "apps.discovery_withdraw": {
    "title": "Withdraw consent",
    "hint": "Stop searching for apps from now on.",
    "more": [
      "Apps you already activated stay activated.",
      "The rows go back to “Not searched yet” until you allow the search again."
    ]
  },
  "apps.help_read": {
    "title": "Read the effort levels in the help",
    "hint": "Allow reading the help of Codex and Copilot to learn which effort levels they list.",
    "more": [
      "It runs “codex --help” and “copilot --help” once for each new version, only while the search for apps is on.",
      "The help text is never saved, shown or sent to a model. Only the names of the levels are kept, not checked yet.",
      "The search for apps does not include this reading: it has its own answer."
    ]
  },
  "apps.help_read_accept": {
    "title": "Read the help",
    "hint": "Allow the reading and read the help of the apps found now.",
    "more": [
      "After this, each new version of Codex or Copilot is read once without asking.",
      "It spends no quota and changes no setting of the apps."
    ]
  },
  "apps.help_read_decline": {
    "title": "Not now",
    "hint": "Keep the help reading off. Nothing is read.",
    "more": [
      "The effort levels come only from the catalog.",
      "You can allow it later from this same card."
    ]
  },
  "apps.help_read_withdraw": {
    "title": "Stop reading the help",
    "hint": "Do not read the help of the apps from now on.",
    "more": [
      "The levels already read stay recorded.",
      "The search for apps keeps its own answer."
    ]
  },
  "apps.choose_file": {
    "title": "Choose file",
    "hint": "Choose the program of this app yourself when it is installed outside the usual places.",
    "more": [
      "The file window of this computer opens. Only a file with the exact program name works, outside the working folder and this app's folders.",
      "It is checked with “--version” before it is saved. If it does not answer, nothing is saved.",
      "The path is saved for this installation only. If the app was active, it is paused until you activate it again."
    ]
  },
  "apps.clear_file": {
    "title": "Remove chosen path",
    "hint": "Forget the program you chose and look for it in the usual places again.",
    "more": [
      "No file on this computer is deleted: only the saved path is removed.",
      "If the app was active, it is paused until you activate it again."
    ]
  },
  "apps.acp_install": {
    "title": "Install the adapter",
    "hint": "See the exact command, its version and its license.",
    "more": [
      "The app never runs the command. You copy it and run it in your own console.",
      "When it finishes, press “Check again” so the app notices the adapter."
    ]
  },
  "apps.acp_probe": {
    "title": "Check the adapter",
    "hint": "Ask the installed adapter to introduce itself.",
    "more": [
      "It only checks that the adapter is compatible. It does not activate it or sign in.",
      "Run it again after installing or changing the adapter."
    ]
  },
  "apps.acp_area": {
    "title": "Office and area",
    "hint": "Choose the area whose folder Codex may work in during a live conversation.",
    "more": [
      "The consent and the conversation belong to the area you choose here.",
      "The server finds the office and the area from the package; this page never sends them."
    ]
  },
  "apps.acp_consent": {
    "title": "Area consent",
    "hint": "Decide once what the agent may do in this area.",
    "more": [
      "Without it, every permission request of the agent is denied.",
      "It does not activate apps, allow paid usage, or expand the working folder."
    ]
  },
  "apps.acp_write": {
    "title": "Allow file writes",
    "hint": "Let the agent write files inside this area's folder.",
    "more": [
      "Reading and searching are allowed with the consent; writing needs this switch.",
      "The agent can never write outside the folder of the area."
    ]
  },
  "apps.acp_start": {
    "title": "Start the conversation",
    "hint": "Open a live conversation with Codex in this area.",
    "more": [
      "It needs the adapter checked and activated, and an area chosen.",
      "If the live conversation is not available, nothing else starts by itself: you choose."
    ]
  },
  "apps.acp_cli": {
    "title": "Use the installed app",
    "hint": "Go to a new session and use the app installed on this computer.",
    "more": [
      "It is the usual way and handles work without a live conversation.",
      "This link only opens the new session screen."
    ]
  },
  "apps.acp_history": {
    "title": "Saved conversations",
    "hint": "The live conversations with Codex this device kept, newest first.",
    "more": [
      "Open one to read it. A saved conversation cannot be continued.",
      "They live in the data folder of this device, not in the area folder, and an office export does not carry them.",
      "Recognized secrets are redacted before saving, using patterns."
    ]
  },
  "apps.acp_keep_history": {
    "title": "Keep the history",
    "hint": "Choose whether the conversations of this area are saved.",
    "more": [
      "Areas marked as ordinary save by default; sensitive, local-only and unmarked areas do not until you turn it on.",
      "Changing it closes the open conversations of this area; what was saved stays.",
      "Turning it off stops saving and offers to delete what was already saved."
    ]
  },
  "apps.acp_offer_delete": {
    "title": "Delete this area's conversations",
    "hint": "Remove the conversations already saved for this area.",
    "more": [
      "Nothing is deleted unless you press this.",
      "It deletes each saved conversation of the area, one by one, and it cannot be undone."
    ]
  },
  "apps.acp_delete_all": {
    "title": "Delete all conversations",
    "hint": "Remove every saved conversation from this device.",
    "more": [
      "It asks you to confirm first, and it cannot be undone.",
      "Conversations that are open now are closed too."
    ]
  },
  "apps.agents": {
    "title": "Your own agents",
    "hint": "Declare a program of your own and use it for conversations.",
    "more": [
      "This is an advanced option. An agent you add starts disabled.",
      "You check it, activate it and remove it yourself. Nothing here runs by itself.",
      "It serves conversations in the app, not workflow steps."
    ]
  },
  "apps.agent_name": {
    "title": "Agent name",
    "hint": "The name you will see in the list and in the conversation.",
    "more": [
      "Use 1 to 60 characters on one line.",
      "The name also gives the agent its internal id, so a name already used is refused."
    ]
  },
  "apps.agent_program": {
    "title": "Program (full path)",
    "hint": "The full path of the program that speaks ACP.",
    "more": [
      "Use the program itself, not a script that needs a shell and not a folder where an area can write.",
      "If it runs on Node or Python, choose node or python and put the script's full path in the arguments."
    ]
  },
  "apps.agent_args": {
    "title": "Arguments",
    "hint": "Fixed arguments for the program, one per line.",
    "more": [
      "Arguments are literal: they cannot contain placeholders or shell syntax.",
      "The text of your tasks never goes here. It travels only inside the conversation.",
      "Empty lines at the end are ignored."
    ]
  },
  "apps.agent_add": {
    "title": "Add the agent",
    "hint": "Save the program as an agent. It starts disabled.",
    "more": [
      "Adding does not start the program or activate it.",
      "After adding, use Check and then Activate."
    ]
  },
  "apps.agent_save": {
    "title": "Save the changes",
    "hint": "Save the new name, program or arguments.",
    "more": [
      "Changing the program or its arguments pauses the activation and clears the check.",
      "Changing only the name keeps both."
    ]
  },
  "apps.agent_check": {
    "title": "Check the agent",
    "hint": "Start the program once so it introduces itself over ACP.",
    "more": [
      "This runs the program you declared, and it only sends the greeting. No conversation or task is opened.",
      "Check again after you change the program or its arguments."
    ]
  },
  "apps.agent_edit": {
    "title": "Edit the agent",
    "hint": "Change its name, program or arguments.",
    "more": [
      "Changing the program or its arguments pauses the activation and clears the check.",
      "You review it and activate it again yourself."
    ]
  },
  "apps.agent_remove": {
    "title": "Remove the agent",
    "hint": "Delete this agent after you confirm.",
    "more": [
      "It closes its open conversations and deletes its activation.",
      "Saved conversations stay until you delete them."
    ]
  },
  "apps.agent_note": {
    "title": "Activation notice",
    "hint": "It says what activating this agent means.",
    "more": [
      "The program is yours: whoever wrote it decides what it does. ACP is a protocol, not isolation.",
      "The notice button is your approval, and its one-time code lasts two minutes.",
      "“Cancel” closes the notice without activating anything."
    ]
  },
  "apps.agent_start": {
    "title": "Start a conversation",
    "hint": "Choose an area and open a live conversation with this agent.",
    "more": [
      "It needs the agent active and checked.",
      "Without the consent of the area, every permission the agent asks for is denied."
    ]
  },
  "apps.agent_area": {
    "title": "Office and area",
    "hint": "Choose the area whose folder this agent may work in.",
    "more": [
      "The consent and the conversation belong to this area.",
      "This page only opens the conversation: you write the first message there."
    ]
  },
  "apps.effort_check": {
    "title": "Check efforts",
    "hint": "Read a plan for unchecked levels of this active app.",
    "more": ["Opening this panel does not spend quota or start an app.", "Only the button that asks for approval can start a check."]
  },
  "apps.effort_check_model": {
    "title": "Model",
    "hint": "Choose one model to check.",
    "more": ["The plan is read again when you change the model. Only its unchecked levels are listed.", "Nothing runs when you change the model."]
  },
  "apps.effort_check_run": {
    "title": "Check levels",
    "hint": "Ask for one-use approval and then run one short check per level.",
    "more": ["Only your click requests approval. Each run spends app quota and reads no personal folder.", "The approval works once and only for this plan."]
  },
  "apps.effort_check_stop": {
    "title": "Stop checking",
    "hint": "Stop between levels; the level already running will finish.",
    "more": ["No further level starts after the current one finishes.", "The result of each level that ran stays in the panel."]
  },
  "apps.recipe_add": {
    "title": "Add a command-line app",
    "hint": "Give the new app a name; it starts empty and switched off.",
    "more": [
      "Add only creates an empty recipe card with that name.",
      "Nothing is run, and no program is chosen for you."
    ]
  },
  "apps.recipe_program": {
    "title": "Choose program",
    "hint": "Pick the program file on this computer that the app will run.",
    "more": [
      "Your click opens a file picker and only saves the path you choose.",
      "The program is not started by choosing it."
    ]
  },
  "apps.recipe_help": {
    "title": "Read help and check again",
    "hint": "Ask the program for its own help text, only after you click.",
    "more": [
      "Only your click runs the program, and only with the help flag.",
      "The flags it lists help fill in the recipe. Check again reads them once more."
    ]
  },
  "apps.recipe_draft": {
    "title": "Draft with AI",
    "hint": "Ask an assistant to propose the recipe from the help text.",
    "more": [
      "The draft is only a proposal that you can read and correct before saving.",
      "Anything that looks like a secret is held back for your review.",
      "A cloud model is used only if you tick the box that confirms it."
    ]
  },
  "apps.recipe_fields": {
    "title": "Recipe fields",
    "hint": "The plain text that describes how this app is called.",
    "more": [
      "Each field is plain text that you can edit before saving.",
      "Never put keys or passwords in these fields.",
      "Nothing here runs until you save and activate the recipe."
    ]
  },
  "apps.recipe_save": {
    "title": "Save the recipe",
    "hint": "Save the recipe and show what each flag allows.",
    "more": [
      "Saving checks the recipe and lists each flag with a short warning.",
      "It does not start the program or activate the app."
    ]
  },
  "apps.recipe_activate": {
    "title": "Activate or deactivate",
    "hint": "Switch the app on or off, with a one-use approval.",
    "more": [
      "Activation asks for a one-use approval that only your click can give.",
      "Deactivate switches the app off again.",
      "No agent can turn an app on for you."
    ]
  },
  "apps.recipe_remove": {
    "title": "Remove the recipe",
    "hint": "Delete this recipe after you confirm.",
    "more": [
      "You are asked to confirm before anything is removed.",
      "The program file on your computer is never deleted."
    ]
  },
  "apps.guide_me": {
    "title": "Guide me",
    "hint": "Show a short step-by-step guide with automatic checks.",
    "more": [
      "Follow three or four short steps, one at a time.",
      "After each step, the app checks again and offers official help if it is still missing."
    ]
  },
  "apps.guide_next": {
    "title": "Next step",
    "hint": "Check the app again and move to the next step.",
    "more": [
      "Each press runs the existing check for this app.",
      "At the end, if it is still not ready, you get a link to the official support page."
    ]
  },
  "apps.where_to_ask": {
    "title": "Where to ask",
    "hint": "Open the official support or documentation page for this app in your browser.",
    "more": [
      "Links only point to the official vendor website.",
      "Nothing on this button sends data or runs commands."
    ]
  },
  "apps.install_catalog": {
    "title": "Apps you can install",
    "hint": "Install any missing assistant or local runner from the default list.",
    "more": [
      "Each card tells you whether it has a free plan or is paid, which account it uses, and any Windows notes.",
      "Nothing installs until you confirm “Do it for me” or follow “Guide me”."
    ]
  }
};
