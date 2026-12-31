// Copyright 2026 Ricardoallexis and contributors
// SPDX-License-Identifier: Apache-2.0
// UX-T12: the page of a registered folder, "#folder/<folder id>". It opens from the folder's name in «Projects» (simple mode).
//   - header: the folder's name, whether agents may only read or may edit there, «+ New chat here» (the one primary button) and a
//     «⋯» menu with «Link a board» and «Remove the link»;
//   - «Chats»: always, the chats of the folder (the rows of the sidebar group, with the same routes; GUI5-T75: a chat that continued
//     in another app stands under the new one, with the reviews and analyses, as in the sidebar);
//   - «Progress»: only when the folder's `project_name` is the key of a board that has at least one stage; the board's own view
//     (extensions/project) is drawn inside, with no selector of its own;
//   - «Tasks»: only when the folder has at least one task group; the tasks view (extensions/tasks) is drawn inside.
// The «?» of «+ New chat here» and of «⋯» sit before their buttons: a «?» at the end of a row would overflow a 390 px screen by its touch target.
// Linking a board is the person's click: it saves the board's key as the folder's `project_name` with the PATCH the folder
// already has (project_folders_api.py). No agent changes it. Names and titles are untrusted text and are drawn as text only.
import { html, useEffect, useRef, useState } from "../vendor/htm-preact-standalone.module.js";
import { apiGet, apiPatch } from "./api.js";
import { registeredViews } from "./extensions.js";
import { modeKey } from "./gui-mode.js";
import { Help, helpFor } from "./help.js";
import { t } from "./i18n.js";
import { NEW_SECTION, navigate, routeHref } from "./route.js";
import { relativeTime } from "./session-text.js";
import { writeNewSessionFolder } from "./shell-state.js";
import { SubRows } from "./sidebar.js";   // GUI5-T75
import { appLabel, buildGroups, chatLinks, chatRoute, folderRows, launchItems, LINKS_PATH, projectRows, runItems, sessionItems } from "./sidebar-model.js";
import { StatusChip } from "./ui/status-chip.js";
import { Tabs } from "./ui/tabs.js";

const FOLDERS_PATH = "/gui/api/project-folders";
const enc = encodeURIComponent;

// Lower case without accents: the same rule that makes two folder names one group in the sidebar.
const plain = (text) => String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

// The id of the registered folder a group of «Projects» stands for (the group is named after the folder), or "".
export function folderIdOfGroup(group, folders) {
  const key = plain(group?.name);
  const found = key ? (Array.isArray(folders) ? folders : []).find((folder) => folder && folder.id && plain(folder.name) === key) : null;
  return found ? found.id : "";
}

const permissionText = (folder) => folder?.available === false ? t("new_session.folder_unavailable")
  : folder?.permission === "write" ? t("new_session.folder_can_edit") : t("new_session.folder_read_only");

const viewOf = (id) => registeredViews().find((view) => view.id === id)?.component || null;

function ChatRow({ item, now }) {
  const route = chatRoute(item);
  const meta = appLabel(item.app) + " · " + relativeTime(item.updatedAt, now);
  return html`<li>
    <a class="side-item project-page-chat" href=${routeHref(route[0], route[1])} title=${item.folder || item.title}>
      <${StatusChip} status=${item.dot} labels="dot" variant="dot" detail=${item.detail} />
      <span class="side-text"><span class="side-title">${item.title}</span><span class="side-meta">${meta}</span></span>
    </a>
    ${item.children && item.children.length > 0 && html`<${SubRows} item=${item} idPrefix="folder-sub-" />`}
  </li>`;
}

export function ProjectPage({ token, folderId }) {
  const [state, setState] = useState({ folders: null, failed: false });   // folders: the raw rows of GET /project-folders
  const [chats, setChats] = useState({ sessions: [], launches: [], links: [], runs: [] });
  const [boards, setBoards] = useState([]);                               // the rows of GET /projects (id, title, stages)
  const [taskGroups, setTaskGroups] = useState(0);
  const [now, setNow] = useState(Date.now());
  const [tab, setTab] = useState("chats");
  const [menu, setMenu] = useState({ open: false, picking: false });
  const [linkError, setLinkError] = useState("");
  const [busy, setBusy] = useState(false);
  const ticket = useRef(0);
  const moreButton = useRef(null);   // UX-T18: Esc closes the «⋯» menu and gives the focus back to it

  async function load() {
    const mine = ++ticket.current;
    const [folders, sessions, runs, launches, links, projects, groups] = await Promise.allSettled([
      apiGet(FOLDERS_PATH, token),
      apiGet("/gui/api/sessions?limit=100", token),
      apiGet("/gui/api/runs?limit=50", token),
      apiGet("/gui/api/executors/launches?limit=50", token),
      apiGet(LINKS_PATH, token),   // GUI5-T75: when it fails the chats are listed one by one, with no notice
      apiGet("/gui/api/projects", token),
      apiGet("/gui/api/task-groups?folder_id=" + enc(folderId || ""), token),
    ]);
    if (mine !== ticket.current) return;
    const ok = (result) => result.status === "fulfilled";
    setNow(Date.now());
    setState({ folders: ok(folders) && Array.isArray(folders.value?.folders) ? folders.value.folders : [], failed: !ok(folders) });
    setChats({
      sessions: ok(sessions) && Array.isArray(sessions.value?.sessions) ? sessions.value.sessions : [],
      runs: ok(runs) && Array.isArray(runs.value) ? runs.value : [],
      launches: ok(launches) && Array.isArray(launches.value?.launches) ? launches.value.launches : [],
      links: (ok(links) && chatLinks(links.value)) || [],
    });
    setBoards(ok(projects) && Array.isArray(projects.value?.projects) ? projects.value.projects.filter((row) => row && row.id !== undefined && row.id !== null) : []);
    setTaskGroups(ok(groups) && Array.isArray(groups.value?.groups) ? groups.value.groups.length : 0);
  }
  useEffect(() => { if (folderId) load(); else setState({ folders: [], failed: false }); return () => { ticket.current += 1; }; }, [token, folderId]);

  const folder = state.folders === null ? null : state.folders.find((row) => row && row.id === folderId) || null;
  if (state.folders === null) return html`<section class="project-page" aria-label=${t("shell.folder_page")}>
    <p class="muted" role="status">${t("shell.folder_loading")}</p></section>`;
  if (!folder) return html`<section class="project-page" aria-label=${t("shell.folder_page")}>
    <p class="project-page-missing" role="alert">${state.failed ? t("shell.folder_read_failed") : t("shell.folder_not_found")}</p>
    <a class="btn project-page-new-link" href=${routeHref(NEW_SECTION)} ...${helpFor("shell.folder_new_chat")}>${t("shell.new_session")}</a>
    <${Help} topic="shell.folder_new_chat" compact=${true} /></section>`;

  const registered = folderRows(state.folders);
  const mine = registered.find((row) => row.id === folder.id);
  const name = mine?.name || folder.name || folder.path || folder.id;
  const items = sessionItems(chats.sessions, { launches: chats.launches, folders: registered })
    .concat(launchItems(chats.launches, registered, chats.links), runItems(chats.runs, "simple"));
  const group = buildGroups(items).find((entry) => entry.folderId === folder.id);   // GUI5-T48: groups of a registered folder are keyed by its id
  const rows = group ? group.items : [];

  const linked = typeof folder.project_name === "string" ? folder.project_name.trim() : "";
  const board = linked ? boards.find((row) => String(row.id) === linked && Number(row.stages) >= 1) : null;
  const Board = board ? viewOf("project") : null;
  const Tasks = taskGroups > 0 ? viewOf("tasks") : null;
  const tabs = [{ id: "chats", label: t("shell.folder_tab_chats") }]
    .concat(Board ? [{ id: "progress", label: t("shell.folder_tab_progress") }] : [])
    .concat(Tasks ? [{ id: "tasks", label: t("shell.folder_tab_tasks") }] : []);
  const shown = tabs.some((entry) => entry.id === tab) ? tab : "chats";

  const newChat = () => { writeNewSessionFolder(folder.id); navigate(NEW_SECTION); };
  // The one write of this page: the person's click saves the board's key (or null) as the folder's project name.
  const saveLink = async (value) => {
    if (busy) return;
    setBusy(true); setLinkError("");
    try {
      const answer = await apiPatch(FOLDERS_PATH + "/" + enc(folder.id), token, { project_name: value });
      const updated = answer?.folder && answer.folder.id === folder.id ? answer.folder : { ...folder, project_name: value };
      setState((previous) => ({ ...previous, folders: (previous.folders || []).map((row) => (row.id === folder.id ? { ...row, ...updated } : row)) }));
      setMenu({ open: false, picking: false });
    } catch (_) {
      setLinkError(t("shell.folder_link_failed"));
    } finally {
      setBusy(false);
    }
  };

  return html`<section class="project-page" aria-label=${t("shell.folder_page")}>
    <div class="project-page-head">
      <div class="project-page-id">
        <h3 class="project-page-title">${name}</h3>
        <p class="muted small project-page-meta">${permissionText(folder)}</p>
      </div>
      <${Help} topic="shell.folder_new_chat" compact=${true} />
      <button type="button" class="btn project-page-new" ...${helpFor("shell.folder_new_chat")} onClick=${newChat}><span aria-hidden="true">+ </span>${t("shell.new_chat_here")}</button>
      <div class="project-page-more" onKeyDown=${(event) => {
        if (event.key !== "Escape" || !menu.open || event.defaultPrevented) return;
        event.preventDefault();
        setMenu({ open: false, picking: false });
        moreButton.current?.focus();
      }}>
        <${Help} topic="shell.folder_more" compact=${true} />
        <button type="button" class="btn secondary project-page-more-btn" ref=${moreButton} ...${helpFor("shell.folder_more")} aria-label=${t("shell.folder_more")}
          title=${t("shell.folder_more")} aria-haspopup="true" aria-expanded=${menu.open ? "true" : "false"}
          onClick=${() => setMenu((previous) => ({ open: !previous.open, picking: false }))}><span aria-hidden="true">⋯</span></button>
        ${menu.open && html`<div class="project-page-menu" role="group" aria-label=${t("shell.folder_more")}>
          <p class="muted small">${t(modeKey("shell.folder_more_note"))}</p>
          <button type="button" class="btn secondary small project-page-link" ...${helpFor("shell.folder_link_board")} disabled=${busy}
            aria-expanded=${menu.picking ? "true" : "false"} onClick=${() => setMenu((previous) => ({ ...previous, picking: !previous.picking }))}>${t("shell.link_board")}</button>
          <${Help} topic="shell.folder_link_board" compact=${true} />
          ${menu.picking && (boards.length === 0 ? html`<p class="muted small project-page-no-boards">${t("shell.folder_no_boards")}</p>`
            : html`<ul class="project-page-boards" aria-label=${t("shell.folder_pick_board")}>${projectRows(boards).map((row) => html`<li key=${row.id}>
              <button type="button" class="btn secondary small project-page-board" ...${helpFor("shell.folder_board_row", { scope: String(row.id) })} disabled=${busy}
                aria-pressed=${row.id === linked ? "true" : "false"} onClick=${() => saveLink(row.id)}>${row.name}</button>
              <${Help} topic="shell.folder_board_row" scope=${String(row.id)} compact=${true} /></li>`)}</ul>`)}
          <button type="button" class="btn secondary small project-page-unlink" ...${helpFor("shell.folder_unlink_board")} disabled=${busy || !linked}
            onClick=${() => saveLink(null)}>${t("shell.unlink_board")}</button>
          <${Help} topic="shell.folder_unlink_board" compact=${true} />
        </div>`}
      </div>
    </div>
    ${linkError && html`<p class="message error small" role="alert">${linkError}</p>`}
    <${Tabs} id="folder" label=${t("shell.folder_page")} tabs=${tabs} selected=${shown} onSelect=${setTab} ...${helpFor("shell.folder_tabs")}
      after=${html`<${Help} topic="shell.folder_tabs" compact=${true} />`}>
      ${shown === "chats" ? (rows.length === 0 ? html`<p class="muted project-page-empty">${t("shell.folder_no_chats")}</p>`
        : html`<ul class="group-items project-page-chats">${rows.map((item) => html`<${ChatRow} key=${item.key} item=${item} now=${now} />`)}</ul>`)
        : shown === "progress" && Board ? html`<${Board} key=${linked} token=${token} embedded=${linked} route=${null} />`
        : shown === "tasks" && Tasks ? html`<${Tasks} token=${token} embedded=${folder.id} route=${null} />` : null}
    <//>
  </section>`;
}
