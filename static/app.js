const state = {
  apiConfigured: false,
  meetings: [],
  segmentsByMeeting: {},
  tasks: [],
  events: [],
  activeTab: "all",
  expandedGroups: {
    overdue: false,
    upcoming: false,
    nodue: false,
    events: false,
  },
  selectedMeetingId: null,
  transcriptExpanded: true,
  highlightedSegmentId: null,
  recordedBlob: null,
  mediaRecorder: null,
  recordedChunks: [],
  recTimerId: null,
  recSeconds: 0,
  chatMessages: [],
};

const PREVIEW_LIMIT = 2;
const todayISO = () => new Date().toISOString().slice(0, 10);
const daysAgoISO = (days) => {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return d.toISOString().slice(0, 10);
};

state.meetingFilterStart = daysAgoISO(10);
state.meetingFilterEnd = todayISO();

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtSecs(sec) {
  const m = String(Math.floor(sec / 60)).padStart(2, "0");
  const s = String(sec % 60).padStart(2, "0");
  return `${m}:${s}`;
}

function renderMarkdown(raw) {
  const lines = esc(raw || "").split(/\r?\n/);
  const out = [];
  let inUl = false;
  let inOl = false;

  const formatInline = (txt) =>
    txt
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>");

  const closeLists = () => {
    if (inUl) {
      out.push("</ul>");
      inUl = false;
    }
    if (inOl) {
      out.push("</ol>");
      inOl = false;
    }
  };

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      closeLists();
      continue;
    }
    const hMatch = line.match(/^(#{1,4})\s+(.*)$/);
    if (hMatch) {
      closeLists();
      const level = Math.min(hMatch[1].length + 2, 6);
      out.push(`<h${level} class="md-h">${formatInline(hMatch[2])}</h${level}>`);
      continue;
    }
    const ulMatch = line.match(/^[-*•]\s+(.*)$/);
    if (ulMatch) {
      if (inOl) {
        out.push("</ol>");
        inOl = false;
      }
      if (!inUl) {
        out.push('<ul class="md-list">');
        inUl = true;
      }
      out.push(`<li>${formatInline(ulMatch[1])}</li>`);
      continue;
    }
    const olMatch = line.match(/^\d+\.\s+(.*)$/);
    if (olMatch) {
      if (inUl) {
        out.push("</ul>");
        inUl = false;
      }
      if (!inOl) {
        out.push('<ol class="md-list">');
        inOl = true;
      }
      out.push(`<li>${formatInline(olMatch[1])}</li>`);
      continue;
    }
    closeLists();
    out.push(`<p class="md-p">${formatInline(line)}</p>`);
  }
  closeLists();
  return out.join("");
}

window.openModal = function (id) {
  const dlg = document.getElementById(id);
  if (dlg && typeof dlg.showModal === "function") dlg.showModal();
};

window.closeModal = function (id) {
  const dlg = document.getElementById(id);
  if (dlg && typeof dlg.close === "function") dlg.close();
};

window.toggleGroupExpand = function (groupKey) {
  state.expandedGroups[groupKey] = !state.expandedGroups[groupKey];
  renderTasksAndEvents();
};

async function fetchState() {
  const res = await fetch("api/state");
  const data = await res.json();
  state.apiConfigured = data.api_configured;
  state.meetings = data.meetings || [];
  state.segmentsByMeeting = data.segments_by_meeting || {};
  state.tasks = data.tasks || [];
  state.events = data.events || [];

  if (!state.selectedMeetingId && state.meetings.length > 0) {
    state.selectedMeetingId = state.meetings[0].id;
  }
  renderAll(data.vector_count || 0);
}

function renderAll(vectorCount) {
  const apiBadge = document.getElementById("api-badge");
  const apiBadgeText = document.getElementById("api-badge-text");
  const vectorBadge = document.getElementById("vector-badge");
  const addMtgTitle = document.getElementById("add-meeting-title");
  const addMtgNote = document.getElementById("add-meeting-api-note");
  const processBtn = document.getElementById("process-mtg-btn");
  const chatInput = document.getElementById("chat-input");
  const chatSendBtn = document.getElementById("chat-send-btn");
  const chatSub = document.getElementById("chat-subtitle");

  vectorBadge.textContent = `${vectorCount} vectors`;
  if (state.apiConfigured) {
    apiBadgeText.textContent = "Gemini Connected";
    apiBadge.className = "status-pill status-ok";
    addMtgTitle.textContent = "Record or Upload Meeting";
    addMtgNote.classList.add("hidden");
    processBtn.disabled = false;
    chatInput.disabled = false;
    chatSendBtn.disabled = false;
    chatSub.textContent = "Ask about tasks, deadlines, decisions, or events.";
  } else {
    apiBadgeText.textContent = "Offline Mode";
    apiBadge.className = "status-pill status-warn";
    addMtgTitle.textContent = "Record or Upload Meeting (API Key Required)";
    addMtgNote.classList.remove("hidden");
    processBtn.disabled = true;
    chatInput.disabled = true;
    chatSendBtn.disabled = true;
    chatSub.textContent = "Add GEMINI_API_KEY in .env to enable Q&A and Listen (TTS).";
  }

  document.querySelectorAll(".chip-btn").forEach((b) => {
    b.disabled = !state.apiConfigured;
  });

  document.getElementById("count-meetings").textContent = state.meetings.length;
  renderTasksAndEvents();
  renderMeetings();
  renderChat();
}

function daysUntil(isoDate) {
  if (!isoDate) return null;
  const now = new Date();
  const todayMidnight = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const parts = isoDate.split("-").map(Number);
  if (parts.length !== 3) return null;
  const target = new Date(parts[0], parts[1] - 1, parts[2]);
  return Math.round((target - todayMidnight) / 86400000);
}

function renderTaskRow(t, isOverdue = false) {
  const dueDisplay = t.due_date ? esc(t.due_date) : "—";
  const assigneeDisplay = t.assignee ? esc(t.assignee) : "Unassigned";
  const srcTs = t.source_timestamp ? ` @ ${esc(t.source_timestamp)}` : "";
  const sourceMeta = `${esc(t.meeting_title)}${srcTs}`;

  const diffDays = daysUntil(t.due_date);
  const isUrgentSoon = !isOverdue && t.status === "pending" && diffDays !== null && diffDays >= 0 && diffDays <= 2;

  let rowClass = "";
  let badgeHtml = "";
  if (isOverdue) {
    rowClass = "is-overdue";
    badgeHtml = `<span class="priority-tag tag-urgent">Urgent · Overdue</span>`;
  } else if (isUrgentSoon) {
    rowClass = "is-urgent-soon";
    badgeHtml = `<span class="priority-tag tag-soon">${diffDays === 0 ? "Due Today" : "Due Soon"}</span>`;
  } else if (t.status === "pending" && t.due_date) {
    rowClass = "is-upcoming";
  }

  return `
    <div class="item-row ${rowClass}">
      <div class="item-info">
        <div class="item-title-line">
          ${badgeHtml}
          <div class="item-title" title="${esc(t.description)}">${esc(t.description)}</div>
        </div>
        <div class="item-sub" title="${esc(sourceMeta)}">
          <strong>${assigneeDisplay}</strong> · Due: <strong>${dueDisplay}</strong> · ${sourceMeta}
        </div>
      </div>
      <div class="item-btns">
        <button class="btn btn-pill btn-glass btn-xs" type="button" onclick="openEditTask(${t.id})">Edit</button>
        ${t.status === "pending"
      ? `<button class="btn btn-pill btn-emerald btn-xs" type="button" onclick="completeTask(${t.id})">Done</button>`
      : ""
    }
      </div>
    </div>
  `;
}

function renderEventRow(ev) {
  const timePart = ev.event_time ? ` · ${esc(ev.event_time)}` : "";
  const notesPart = ev.notes ? ` — ${esc(ev.notes)}` : "";
  return `
    <div class="item-row is-event">
      <div class="item-info">
        <div class="item-title-line">
          <span class="priority-tag tag-event">Event</span>
          <div class="item-title" title="${esc(ev.title)}">${esc(ev.title)}</div>
        </div>
        <div class="item-sub" title="${esc(ev.notes || "")}"><strong>${esc(ev.event_date)}</strong>${timePart}${notesPart}</div>
      </div>
    </div>
  `;
}

function renderLimitedSection({ key, title, dotClass, items, emptyText, rowFn, limit = PREVIEW_LIMIT }) {
  const expanded = Boolean(state.expandedGroups[key]);
  const visible = expanded ? items : items.slice(0, limit);
  const hiddenCount = Math.max(0, items.length - limit);

  const toggleBtn =
    hiddenCount > 0
      ? `<button type="button" class="show-more-btn" onclick="toggleGroupExpand('${key}')">${expanded ? "Show less" : `Show more (+${hiddenCount})`
      }</button>`
      : "";

  return `
    <div>
      <div class="group-header">
        <div class="group-header-left">
          <span class="dot ${dotClass}"></span>
          <span class="group-title">${title} (${items.length})</span>
        </div>
        ${toggleBtn}
      </div>
      <div class="compact-list">
        ${visible.length ? visible.map(rowFn).join("") : `<div class="empty-box">${emptyText}</div>`}
      </div>
    </div>
  `;
}

function renderTasksAndEvents() {
  const today = todayISO();
  const pending = state.tasks.filter((t) => t.status === "pending");
  const completed = state.tasks.filter((t) => t.status === "completed");

  const overdue = pending.filter((t) => t.due_date && t.due_date < today);
  const upcoming = pending.filter((t) => t.due_date && t.due_date >= today);
  const nodue = pending.filter((t) => !t.due_date);

  document.getElementById("count-overdue").textContent = overdue.length;
  document.getElementById("count-upcoming").textContent = upcoming.length;
  document.getElementById("count-nodue").textContent = nodue.length;
  document.getElementById("count-events").textContent = state.events.length;
  document.getElementById("count-completed").textContent = completed.length;

  const container = document.getElementById("tasks-body");
  const tab = state.activeTab;

  if (tab === "all") {
    const leftHtml = [
      renderLimitedSection({
        key: "overdue",
        title: "Overdue",
        dotClass: "dot-rose",
        items: overdue,
        emptyText: "No overdue tasks.",
        rowFn: (t) => renderTaskRow(t, true),
      }),
      renderLimitedSection({
        key: "nodue",
        title: "No Deadline Set",
        dotClass: "dot-amber",
        items: nodue,
        emptyText: "No undated tasks.",
        rowFn: (t) => renderTaskRow(t, false),
      }),
    ].join(`<div style="height:6px;"></div>`);

    const rightHtml = [
      renderLimitedSection({
        key: "upcoming",
        title: "Upcoming Deadlines",
        dotClass: "dot-emerald",
        items: upcoming,
        emptyText: "No upcoming tasks.",
        rowFn: (t) => renderTaskRow(t, false),
      }),
      renderLimitedSection({
        key: "events",
        title: "Upcoming Events",
        dotClass: "dot-violet",
        items: state.events,
        emptyText: "No upcoming events.",
        rowFn: renderEventRow,
        limit: 1,
      }),
    ].join(`<div style="height:6px;"></div>`);

    container.innerHTML = `
      <div class="tasks-events-grid">
        <div class="surface-box">${leftHtml}</div>
        <div class="surface-box">${rightHtml}</div>
      </div>
    `;
    return;
  }

  if (tab === "overdue") {
    container.innerHTML = `<div class="surface-box">${renderLimitedSection({
      key: "overdue",
      title: "Overdue Tasks",
      dotClass: "dot-rose",
      items: overdue,
      emptyText: "No overdue tasks.",
      rowFn: (t) => renderTaskRow(t, true),
      limit: 50,
    })}</div>`;
  } else if (tab === "upcoming") {
    container.innerHTML = `<div class="surface-box">${renderLimitedSection({
      key: "upcoming",
      title: "Upcoming Tasks",
      dotClass: "dot-emerald",
      items: upcoming,
      emptyText: "No upcoming tasks.",
      rowFn: (t) => renderTaskRow(t, false),
      limit: 50,
    })}</div>`;
  } else if (tab === "nodue") {
    container.innerHTML = `<div class="surface-box">${renderLimitedSection({
      key: "nodue",
      title: "No Deadline Set",
      dotClass: "dot-amber",
      items: nodue,
      emptyText: "No undated tasks.",
      rowFn: (t) => renderTaskRow(t, false),
      limit: 50,
    })}</div>`;
  } else if (tab === "events") {
    container.innerHTML = `<div class="surface-box">${renderLimitedSection({
      key: "events",
      title: "Upcoming Events",
      dotClass: "dot-violet",
      items: state.events,
      emptyText: "No upcoming events.",
      rowFn: renderEventRow,
      limit: 50,
    })}</div>`;
  } else if (tab === "completed") {
    container.innerHTML = `<div class="surface-box">${renderLimitedSection({
      key: "completed",
      title: "Completed Tasks",
      dotClass: "dot-slate",
      items: completed,
      emptyText: "No completed tasks yet.",
      rowFn: (t) => renderTaskRow(t, false),
      limit: 50,
    })}</div>`;
  }
}

function getFilteredMeetings() {
  const start = state.meetingFilterStart;
  const end = state.meetingFilterEnd;
  return state.meetings.filter((m) => {
    if (start && m.meeting_date < start) return false;
    if (end && m.meeting_date > end) return false;
    return true;
  });
}

function renderMeetings() {
  const listEl = document.getElementById("meeting-list");
  const detailEl = document.getElementById("meeting-detail");
  const rangeCountEl = document.getElementById("mtg-range-count");

  const filtered = getFilteredMeetings();
  if (rangeCountEl) {
    rangeCountEl.textContent = `Showing ${filtered.length} of ${state.meetings.length} · newest first`;
  }

  if (!state.meetings.length) {
    listEl.innerHTML = `<div class="empty-box">No meetings yet.</div>`;
    detailEl.innerHTML = `<div class="empty-box">Click <strong>Load Demo Data</strong> or <strong>Record / Add Meeting</strong>.</div>`;
    return;
  }

  if (!filtered.length) {
    listEl.innerHTML = `<div class="empty-box">No meetings in this date range.</div>`;
    detailEl.innerHTML = `<div class="empty-box">No meetings match <strong>${esc(state.meetingFilterStart || "start")}</strong> to <strong>${esc(state.meetingFilterEnd || "end")}</strong>. Click <strong>All</strong> or adjust dates.</div>`;
    return;
  }

  listEl.innerHTML = filtered
    .map((m) => {
      const active = m.id === state.selectedMeetingId ? "active" : "";
      const turns = (state.segmentsByMeeting[m.id] || []).length;
      const badge =
        m.processing_status === "error"
          ? " ⚠️"
          : m.vector_status === "failed"
            ? " 🔁"
            : "";
      return `
        <button class="meeting-tab ${active}" type="button" onclick="selectMeeting('${esc(m.id)}', true, null)">
          <div class="meeting-tab-title" title="${esc(m.title)}">${esc(m.title)}${badge}</div>
          <div class="meeting-tab-meta">
            <span>${esc(m.meeting_date)}</span>
            <span>${turns} turns</span>
          </div>
        </button>
      `;
    })
    .join("");

  const selected =
    filtered.find((m) => m.id === state.selectedMeetingId) || filtered[0];
  state.selectedMeetingId = selected.id;
  const segs = state.segmentsByMeeting[selected.id] || [];
  const speakers = [...new Set(segs.map((s) => s.speaker_label))].sort();
  const decisions = selected.key_decisions || [];

  const retryProcBtn =
    selected.processing_status === "error" && selected.audio_path
      ? `<button class="btn btn-pill btn-glass btn-xs" type="button" ${!state.apiConfigured ? "disabled" : ""} onclick="retryProcessing('${esc(selected.id)}')">Retry processing</button>`
      : "";

  const retryIdxBtn =
    (selected.vector_status === "failed" || selected.vector_status === "pending") &&
      selected.processing_status === "completed"
      ? `<button class="btn btn-pill btn-glass btn-xs" type="button" ${!state.apiConfigured ? "disabled" : ""} onclick="retryIndexing('${esc(selected.id)}')">${selected.vector_status === "failed" ? "Retry indexing" : "Index vectors"
      }${!state.apiConfigured ? " (API key)" : ""}</button>`
      : "";

  detailEl.innerHTML = `
    <div class="mtg-detail-head">
      <div>
        <h3>${esc(selected.title)}</h3>
        <div class="muted-caption">
          Date: <strong>${esc(selected.meeting_date)}</strong> ·
          Status: <strong>${esc(selected.processing_status)}</strong> ·
          Vectors: <strong>${esc(selected.vector_status)}</strong>
        </div>
      </div>
      <div class="btn-row">${retryProcBtn}${retryIdxBtn}</div>
    </div>

    ${selected.error_message ? `<div class="notice-error">${esc(selected.error_message)}</div>` : ""}

    <div>
      <div class="group-title">Summary</div>
      <p class="mtg-summary">${esc(selected.summary || "No summary available yet.")}</p>
    </div>

    <div>
      <div class="group-title">Key Decisions</div>
      ${decisions.length
      ? `<ul class="decision-list">${decisions.map((d) => `<li>${esc(d)}</li>`).join("")}</ul>`
      : `<div class="muted-caption">No key decisions recorded.</div>`
    }
    </div>

    <details id="transcript-details" class="transcript-box" ${state.transcriptExpanded ? "open" : ""}>
      <summary>Speaker Transcript (${segs.length} turns)</summary>
      ${segs.length
      ? `
        <div class="rename-bar">
          <select id="old-speaker-select" style="max-width:140px;">
            ${speakers.map((sp) => `<option value="${esc(sp)}">${esc(sp)}</option>`).join("")}
          </select>
          <input type="text" id="new-speaker-input" placeholder="Rename speaker (e.g., Priya)" style="max-width:200px;" />
          <button type="button" class="btn btn-pill btn-violet btn-xs" onclick="renameSpeaker('${esc(selected.id)}')">Rename</button>
        </div>
        <div class="segment-list">
          ${segs
        .map((s) => {
          const hl = s.segment_id === state.highlightedSegmentId ? "highlighted" : "";
          return `
                <div id="seg-${esc(s.segment_id)}" class="segment-row ${hl}">
                  ${hl ? "📌 " : ""}<span class="segment-speaker">${esc(s.speaker_label)}</span>
                  <span class="segment-ts">[${esc(s.timestamp_label)}]</span>
                  <span>${esc(s.text)}</span>
                </div>
              `;
        })
        .join("")}
        </div>`
      : `<div class="empty-box" style="margin-top:0.45rem;">No transcript segments.</div>`
    }
    </details>
  `;

  const detailsEl = document.getElementById("transcript-details");
  if (detailsEl) {
    detailsEl.addEventListener("toggle", () => {
      state.transcriptExpanded = detailsEl.open;
    });
  }

  if (state.highlightedSegmentId) {
    const hlEl = document.getElementById(`seg-${state.highlightedSegmentId}`);
    if (hlEl) {
      hlEl.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }
}

function renderChat() {
  const box = document.getElementById("chat-messages");
  if (!state.chatMessages.length) {
    box.innerHTML = `
      <div class="chat-welcome">
        <div class="welcome-icon">✦</div>
        <div class="welcome-title">Ask anything about your meetings</div>
        <div class="welcome-sub">Answers query SQLite tasks &amp; hybrid transcript RAG, with clickable segment citations.</div>
        <div class="starter-list">
          <button type="button" class="starter-card" ${!state.apiConfigured ? "disabled" : ""} onclick="askQuestion(&quot;What's pending for Rahul, when was it assigned, and when is it due?&quot;)">
            💬 "What's pending for Rahul, when was it assigned, and when is it due?"
          </button>
          <button type="button" class="starter-card" ${!state.apiConfigured ? "disabled" : ""} onclick="askQuestion(&quot;What did Ananya and Rahul decide about Redis cache and Postgres?&quot;)">
            🔍 "What did Ananya and Rahul decide about Redis cache and Postgres?"
          </button>
          <button type="button" class="starter-card" ${!state.apiConfigured ? "disabled" : ""} onclick="askQuestion(&quot;What upcoming events and deadlines are due this week?&quot;)">
            📅 "What upcoming events and deadlines are due this week?"
          </button>
        </div>
      </div>`;
    return;
  }

  box.innerHTML = state.chatMessages
    .map((m, idx) => {
      if (m.role === "user") {
        return `<div class="chat-msg user">${esc(m.content)}</div>`;
      }

      const steps = m.steps || [];
      const stepsHtml = steps.length
        ? (() => {
          const isThinking = Boolean(m.isThinking);
          const summaryText = isThinking
            ? `<span class="thinking-pulse"></span> Analyzing &amp; searching databases...`
            : `✓ Searched &amp; reasoned (${steps.length} steps${m.elapsedSec ? ` · ${m.elapsedSec}s` : ""})`;
          const timeline = steps
            .map(
              (st) => `
                <div class="step-item ${st.status}">
                  <span class="step-icon">${st.status === "done" ? "✓" : ""}</span>
                  <div>
                    <div class="step-label">${esc(st.label)}</div>
                    ${st.detail ? `<div class="step-detail">${esc(st.detail)}</div>` : ""}
                  </div>
                </div>`
            )
            .join("");
          return `
              <details class="thinking-card" ${isThinking ? "open" : ""}>
                <summary class="thinking-toggle">${summaryText}</summary>
                <div class="step-timeline">${timeline}</div>
              </details>`;
        })()
        : "";

      const cits = (m.citations || [])
        .map(
          (c) => `
          <button
            class="citation-btn"
            type="button"
            onclick="selectMeeting('${esc(c.meeting_id)}', true, '${esc(c.segment_id)}')"
          >
            📎 ${esc(c.meeting_title)} · ${esc(c.meeting_date)} · ${esc(c.timestamp_label)} (${esc(c.speaker_label)})
          </button>`
        )
        .join("");

      const audioHtml = m.audioUrl
        ? `<audio controls autoplay src="${m.audioUrl}" style="height:28px;"></audio>`
        : "";

      const bodyHtml = m.isThinking
        ? ""
        : `
          <div class="chat-md">${renderMarkdown(m.content)}</div>
          ${cits ? `<div class="citations">${cits}</div>` : ""}
          <div class="tts-row">
            <button
              class="btn btn-pill btn-glass btn-xs"
              type="button"
              ${!state.apiConfigured ? "disabled" : ""}
              onclick="listenAnswer(${idx})"
            >
              🔊 Listen${!state.apiConfigured ? " (API key)" : ""}
            </button>
            ${audioHtml}
          </div>`;

      return `
        <div class="chat-msg assistant">
          ${stepsHtml}
          ${bodyHtml}
        </div>
      `;
    })
    .join("");
  box.scrollTop = box.scrollHeight;
}

window.selectMeeting = function (meetingId, expandTranscript, highlightSegmentId) {
  const inFiltered = getFilteredMeetings().some((m) => m.id === meetingId);
  if (!inFiltered && state.meetings.some((m) => m.id === meetingId)) {
    state.meetingFilterStart = "";
    state.meetingFilterEnd = "";
    document.getElementById("mtg-filter-start").value = "";
    document.getElementById("mtg-filter-end").value = "";
  }
  state.selectedMeetingId = meetingId;
  state.transcriptExpanded = Boolean(expandTranscript);
  state.highlightedSegmentId = highlightSegmentId || null;
  renderMeetings();
};

window.openEditTask = function (taskId) {
  const t = state.tasks.find((item) => item.id === taskId);
  if (!t) return;
  document.getElementById("edit-task-id").value = String(taskId);
  document.getElementById("edit-task-desc").textContent = t.description;
  document.getElementById("edit-task-assignee").value = t.assignee || "";
  document.getElementById("edit-task-due").value = t.due_date || "";
  openModal("edit-task-modal");
};

window.completeTask = async function (taskId) {
  await fetch(`api/tasks/${taskId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status: "completed" }),
  });
  await fetchState();
};

window.renameSpeaker = async function (meetingId) {
  const old_label = document.getElementById("old-speaker-select").value;
  const new_label = document.getElementById("new-speaker-input").value.trim();
  if (!new_label) return;
  await fetch(`api/meetings/${meetingId}/rename-speaker`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ old_label, new_label }),
  });
  await fetchState();
};

window.retryIndexing = async function (meetingId) {
  const res = await fetch(`api/meetings/${meetingId}/retry-indexing`, { method: "POST" });
  if (!res.ok) {
    const err = await res.json();
    alert(err.error || "Retry indexing failed");
  }
  await fetchState();
};

window.retryProcessing = async function (meetingId) {
  const mtg = state.meetings.find((m) => m.id === meetingId);
  if (!mtg) return;
  const fd = new FormData();
  fd.append("title", mtg.title);
  fd.append("meeting_date", mtg.meeting_date);
  fd.append("existing_meeting_id", meetingId);
  const res = await fetch("api/meetings/process", { method: "POST", body: fd });
  if (!res.ok) {
    const err = await res.json();
    alert(err.error || "Retry processing failed");
  }
  await fetchState();
};

window.listenAnswer = async function (msgIndex) {
  const msg = state.chatMessages[msgIndex];
  if (!msg) return;
  const res = await fetch("api/tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text: msg.content }),
  });
  if (!res.ok) {
    const err = await res.json();
    alert(err.error || "TTS failed");
    return;
  }
  const blob = await res.blob();
  msg.audioUrl = URL.createObjectURL(blob);
  renderChat();
};

window.askQuestion = async function (question) {
  state.chatMessages.push({ role: "user", content: question });
  const assistantMsg = {
    role: "assistant",
    content: "",
    citations: [],
    isThinking: true,
    steps: [{ label: "Analyzing query intent...", status: "active", detail: "" }],
    elapsedSec: null,
  };
  state.chatMessages.push(assistantMsg);
  renderChat();

  const startedAt = performance.now();
  try {
    const res = await fetch("api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    if (!res.ok || !res.body) {
      throw new Error("Streaming failed");
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n\n");
      buffer = lines.pop() || "";

      for (const block of lines) {
        const dataLine = block.split("\n").find((l) => l.startsWith("data: "));
        if (!dataLine) continue;
        const ev = JSON.parse(dataLine.slice(6));

        if (ev.type === "step") {
          assistantMsg.steps.forEach((s) => {
            if (s.status === "active") s.status = "done";
          });
          assistantMsg.steps.push({ label: ev.label, status: "active", detail: "" });
          renderChat();
        } else if (ev.type === "step_done") {
          const last = assistantMsg.steps[assistantMsg.steps.length - 1];
          if (last) {
            last.status = "done";
            last.detail = ev.detail || "";
          }
          renderChat();
        } else if (ev.type === "final") {
          assistantMsg.steps.forEach((s) => {
            s.status = "done";
          });
          assistantMsg.isThinking = false;
          assistantMsg.elapsedSec = ((performance.now() - startedAt) / 1000).toFixed(1);
          assistantMsg.content = ev.response.answer || "No response.";
          assistantMsg.citations = ev.response.citations || [];
          renderChat();
        } else if (ev.type === "error") {
          assistantMsg.steps.forEach((s) => {
            s.status = "done";
          });
          assistantMsg.isThinking = false;
          assistantMsg.content = `Error: ${ev.error || "Unknown error"}`;
          renderChat();
        }
      }
    }
  } catch (err) {
    assistantMsg.steps.forEach((s) => {
      s.status = "done";
    });
    assistantMsg.isThinking = false;
    assistantMsg.content = `Request failed: ${err.message}`;
    renderChat();
  }
}

document.querySelectorAll(".crm-tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".crm-tab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.activeTab = btn.dataset.tab;
    renderTasksAndEvents();
  });
});

document.getElementById("load-demo-btn").addEventListener("click", async () => {
  await fetch("api/demo", { method: "POST" });
  await fetchState();
});

document.getElementById("open-add-meeting-btn").addEventListener("click", () => {
  openModal("add-meeting-modal");
});

document.getElementById("open-add-event-btn").addEventListener("click", () => {
  openModal("add-event-modal");
});

document.getElementById("edit-task-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const taskId = document.getElementById("edit-task-id").value;
  const assignee = document.getElementById("edit-task-assignee").value;
  const due_date = document.getElementById("edit-task-due").value;
  await fetch(`api/tasks/${taskId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ assignee, due_date }),
  });
  closeModal("edit-task-modal");
  await fetchState();
});

document.getElementById("add-event-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const title = document.getElementById("ev-title").value.trim();
  const event_date = document.getElementById("ev-date").value;
  const event_time = document.getElementById("ev-time").value.trim();
  const notes = document.getElementById("ev-notes").value.trim();
  await fetch("api/events", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, event_date, event_time, notes }),
  });
  e.target.reset();
  document.getElementById("ev-date").value = todayISO();
  closeModal("add-event-modal");
  await fetchState();
});

const recStartBtn = document.getElementById("rec-start-btn");
const recStatusEl = document.getElementById("rec-status");
if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
  recStartBtn.disabled = true;
  recStatusEl.textContent = "Live mic needs HTTPS or localhost — drag & drop or upload audio on the right.";
}

const dropzone = document.getElementById("upload-dropzone");
const mtgFileInput = document.getElementById("mtg-file");
const uploadFileLabel = document.getElementById("upload-file-name");

function updateSelectedFileLabel(file) {
  if (!file) {
    uploadFileLabel.textContent = "WAV, MP3, M4A, OGG, FLAC, WEBM · up to 30 min";
    return;
  }
  const mb = (file.size / (1024 * 1024)).toFixed(2);
  uploadFileLabel.textContent = `Selected: ${file.name} (${mb} MB)`;
}

mtgFileInput.addEventListener("change", () => {
  updateSelectedFileLabel(mtgFileInput.files[0]);
});

dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("is-dragover");
});

dropzone.addEventListener("dragleave", () => {
  dropzone.classList.remove("is-dragover");
});

dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("is-dragover");
  const dropped = e.dataTransfer?.files?.[0];
  if (dropped) {
    const dt = new DataTransfer();
    dt.items.add(dropped);
    mtgFileInput.files = dt.files;
    updateSelectedFileLabel(dropped);
  }
});

recStartBtn.addEventListener("click", async () => {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    const errEl = document.getElementById("process-error");
    errEl.textContent = "Browser microphone recording requires HTTPS or localhost. Please upload an audio file instead.";
    errEl.classList.remove("hidden");
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    state.recordedChunks = [];
    const mr = new MediaRecorder(stream);
    state.mediaRecorder = mr;
    mr.ondataavailable = (ev) => {
      if (ev.data.size > 0) state.recordedChunks.push(ev.data);
    };
    mr.onstop = () => {
      clearInterval(state.recTimerId);
      const blob = new Blob(state.recordedChunks, { type: mr.mimeType || "audio/webm" });
      state.recordedBlob = blob;
      const preview = document.getElementById("rec-preview");
      preview.src = URL.createObjectURL(blob);
      preview.classList.remove("hidden");
      stream.getTracks().forEach((t) => t.stop());
      document.getElementById("rec-start-btn").classList.remove("is-recording");
      document.getElementById("rec-status").textContent = `Recorded (${fmtSecs(state.recSeconds)})`;
    };
    mr.start();
    state.recSeconds = 0;
    document.getElementById("rec-start-btn").disabled = true;
    document.getElementById("rec-start-btn").classList.add("is-recording");
    document.getElementById("rec-stop-btn").disabled = false;
    document.getElementById("rec-status").textContent = "Recording 00:00";
    state.recTimerId = setInterval(() => {
      state.recSeconds += 1;
      document.getElementById("rec-status").textContent = `Recording ${fmtSecs(state.recSeconds)}`;
    }, 1000);
  } catch (err) {
    const errEl = document.getElementById("process-error");
    errEl.textContent = `Microphone access failed: ${err.message}`;
    errEl.classList.remove("hidden");
  }
});

document.getElementById("rec-stop-btn").addEventListener("click", () => {
  if (state.mediaRecorder && state.mediaRecorder.state !== "inactive") {
    state.mediaRecorder.stop();
  }
  document.getElementById("rec-start-btn").disabled = false;
  document.getElementById("rec-stop-btn").disabled = true;
});

document.getElementById("add-meeting-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = document.getElementById("process-error");
  const statusEl = document.getElementById("process-status");
  errEl.classList.add("hidden");

  const title = document.getElementById("mtg-title").value.trim();
  const meeting_date = document.getElementById("mtg-date").value;
  const fileInput = document.getElementById("mtg-file");
  const file = fileInput.files[0];

  const fd = new FormData();
  fd.append("title", title);
  fd.append("meeting_date", meeting_date);
  if (state.recordedBlob) {
    fd.append("audio", state.recordedBlob, "mic_recording.webm");
  } else if (file) {
    fd.append("audio", file, file.name);
  } else {
    errEl.textContent = "Please record audio or upload an audio file.";
    errEl.classList.remove("hidden");
    return;
  }

  statusEl.textContent = "Transcribing, extracting tasks, and indexing...";
  document.getElementById("process-mtg-btn").disabled = true;
  try {
    const res = await fetch("api/meetings/process", { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      errEl.textContent = data.error || "Processing failed.";
      errEl.classList.remove("hidden");
    } else {
      state.recordedBlob = null;
      e.target.reset();
      document.getElementById("mtg-date").value = todayISO();
      document.getElementById("rec-preview").classList.add("hidden");
      document.getElementById("rec-status").textContent = "Ready to record";
      state.selectedMeetingId = data.meeting_id;
      state.transcriptExpanded = true;
      closeModal("add-meeting-modal");
      await fetchState();
    }
  } finally {
    statusEl.textContent = "";
    document.getElementById("process-mtg-btn").disabled = !state.apiConfigured;
  }
});

document.getElementById("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = document.getElementById("chat-input");
  const q = input.value.trim();
  if (!q) return;
  input.value = "";
  await askQuestion(q);
});

document.querySelectorAll(".chip-btn").forEach((btn) => {
  btn.addEventListener("click", () => askQuestion(btn.dataset.q));
});

const mtgStartInput = document.getElementById("mtg-filter-start");
const mtgEndInput = document.getElementById("mtg-filter-end");
mtgStartInput.value = state.meetingFilterStart;
mtgEndInput.value = state.meetingFilterEnd;

mtgStartInput.addEventListener("change", () => {
  state.meetingFilterStart = mtgStartInput.value;
  renderMeetings();
});

mtgEndInput.addEventListener("change", () => {
  state.meetingFilterEnd = mtgEndInput.value;
  renderMeetings();
});

document.getElementById("mtg-filter-10d").addEventListener("click", () => {
  state.meetingFilterStart = daysAgoISO(10);
  state.meetingFilterEnd = todayISO();
  mtgStartInput.value = state.meetingFilterStart;
  mtgEndInput.value = state.meetingFilterEnd;
  renderMeetings();
});

document.getElementById("mtg-filter-all").addEventListener("click", () => {
  state.meetingFilterStart = "";
  state.meetingFilterEnd = "";
  mtgStartInput.value = "";
  mtgEndInput.value = "";
  renderMeetings();
});

document.getElementById("ev-date").value = todayISO();
document.getElementById("mtg-date").value = todayISO();
fetchState();
