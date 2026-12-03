import { apiFetch, escapeHtml, formatDateTime, riskBadgeClass, showToast } from "/static/js/api.js";

const loginCard = document.getElementById("login-card");
const loginForm = document.getElementById("login-form");
const loginError = document.getElementById("login-error");
const dashboardView = document.getElementById("dashboard-view");
const logoutBtn = document.getElementById("logout-btn");
const openCreateExamBtn = document.getElementById("open-create-exam-btn");
const wsStatusBadge = document.getElementById("ws-status-badge");

const sessionsTbody = document.getElementById("sessions-tbody");
const filterTabs = document.getElementById("filter-tabs");

const inspectorEmpty = document.getElementById("inspector-empty");
const inspectorContent = document.getElementById("inspector-content");
const inspName = document.getElementById("insp-name");
const inspMeta = document.getElementById("insp-meta");
const inspIdBadge = document.getElementById("insp-id-badge");
const inspRiskBadge = document.getElementById("insp-risk-badge");
const inspBreakdownChart = document.getElementById("insp-breakdown-chart");
const inspSnapshots = document.getElementById("insp-snapshots");
const inspEvents = document.getElementById("insp-events");
const warnInput = document.getElementById("warn-input");
const sendWarnBtn = document.getElementById("send-warn-btn");
const terminateBtn = document.getElementById("terminate-btn");
const exportReportBtn = document.getElementById("export-report-btn");
const proctorNotesInput = document.getElementById("proctor-notes");
const saveNotesBtn = document.getElementById("save-notes-btn");

const createExamModal = document.getElementById("create-exam-modal");
const closeExamModal = document.getElementById("close-exam-modal");
const createExamForm = document.getElementById("create-exam-form");
const addQuestionBtn = document.getElementById("add-question-btn");
const newQuestionsList = document.getElementById("new-questions-list");

let proctorToken = sessionStorage.getItem("eyesight_proctor_token");
let sessions = [];
let selectedSessionId = null;
let statusFilter = "";
let ws = null;
let refreshTimer = null;
let wsRefreshDebounce = null;

function scheduleRefresh() {
  if (wsRefreshDebounce) return;
  wsRefreshDebounce = setTimeout(() => {
    wsRefreshDebounce = null;
    loadSessions();
  }, 1500);
}

function proctorHeaders(extra = {}) {
  return {
    Authorization: `Bearer ${proctorToken}`,
    ...extra,
  };
}

function showDashboard() {
  loginCard.classList.add("hidden");
  dashboardView.classList.remove("hidden");
  logoutBtn.classList.remove("hidden");
  openCreateExamBtn.classList.remove("hidden");
  loadSessions();
  connectProctorWs();
  if (refreshTimer) clearInterval(refreshTimer);
  refreshTimer = setInterval(loadSessions, 8000);
}

function showLogin() {
  sessionStorage.removeItem("eyesight_proctor_token");
  proctorToken = null;
  if (ws) ws.close();
  if (refreshTimer) clearInterval(refreshTimer);
  dashboardView.classList.add("hidden");
  logoutBtn.classList.add("hidden");
  openCreateExamBtn.classList.add("hidden");
  loginCard.classList.remove("hidden");
  wsStatusBadge.className = "badge badge-neutral";
  wsStatusBadge.textContent = "Disconnected";
}

function updateKPIs() {
  const active = sessions.filter((s) => s.status === "in_progress").length;
  const flagged = sessions.filter((s) => ["HIGH", "CRITICAL"].includes(s.risk_level)).length;
  const graded = sessions.filter((s) => s.score_percent !== null && s.score_percent !== undefined);
  const avg = graded.length
    ? `${(graded.reduce((acc, s) => acc + s.score_percent, 0) / graded.length).toFixed(1)}%`
    : "—";

  document.getElementById("kpi-active").textContent = String(active);
  document.getElementById("kpi-total").textContent = String(sessions.length);
  document.getElementById("kpi-flagged").textContent = String(flagged);
  document.getElementById("kpi-avg-score").textContent = avg;
}

function renderSessionsTable() {
  if (sessions.length === 0) {
    sessionsTbody.innerHTML = `<tr><td colspan="6" class="muted">No exam sessions found.</td></tr>`;
    return;
  }

  sessionsTbody.innerHTML = sessions
    .map((s) => {
      const activeRow = s.id === selectedSessionId ? "active-row" : "";
      const thumbHtml = s.latest_snapshot_url
        ? `<img class="thumb" src="${escapeHtml(s.latest_snapshot_url)}" alt="Snapshot" />`
        : `<div class="thumb" style="display:grid;place-items:center;color:#94a3b8;font-size:0.7rem;">No Cam</div>`;
      const statusBadge =
        s.status === "in_progress"
          ? "badge-info"
          : s.status === "submitted"
            ? "badge-success"
            : "badge-danger";
      const scoreText = s.score_percent !== null && s.score_percent !== undefined ? `${s.score_percent}%` : "—";
      const barColor =
        s.risk_score >= 70
          ? "#dc2626"
          : s.risk_score >= 40
            ? "#ef4444"
            : s.risk_score >= 15
              ? "#f59e0b"
              : "#16a34a";

      return `
        <tr class="${activeRow}" data-session-id="${escapeHtml(s.id)}" style="cursor:pointer;">
          <td>${thumbHtml}</td>
          <td>
            <div style="font-weight:600;">${escapeHtml(s.student_name)}</div>
            <div class="small muted">${escapeHtml(s.exam_title)}</div>
          </td>
          <td><span class="badge ${statusBadge}">${escapeHtml(s.status)}</span></td>
          <td>
            <div class="small" style="font-weight:600;">${escapeHtml(s.gaze_status.replaceAll("_", " "))}</div>
            <div class="small muted">cam: ${escapeHtml(s.camera_status)}</div>
          </td>
          <td>
            <div style="display:flex;align-items:center;gap:0.45rem;">
              <span class="badge ${riskBadgeClass(s.risk_level)}">${s.risk_score}</span>
              <span class="small muted">(${s.violation_count})</span>
            </div>
            <div class="progress-track" style="margin-top:0.25rem;">
              <div class="progress-fill" style="width:${Math.min(100, s.risk_score)}%;background:${barColor};"></div>
            </div>
          </td>
          <td><strong>${scoreText}</strong></td>
        </tr>
      `;
    })
    .join("");

  sessionsTbody.querySelectorAll("tr[data-session-id]").forEach((row) => {
    row.addEventListener("click", () => {
      selectedSessionId = row.dataset.sessionId;
      renderSessionsTable();
      loadSessionDetail(selectedSessionId);
    });
  });
}

async function loadSessions() {
  if (!proctorToken) return;
  try {
    const query = statusFilter ? `?status_filter=${encodeURIComponent(statusFilter)}` : "";
    sessions = await apiFetch(`/api/proctor/sessions${query}`, {
      headers: proctorHeaders(),
    });
    updateKPIs();
    renderSessionsTable();
    if (selectedSessionId && sessions.some((s) => s.id === selectedSessionId)) {
      loadSessionDetail(selectedSessionId);
    }
  } catch (err) {
    if (err.message.includes("401") || err.message.toLowerCase().includes("token")) {
      showLogin();
    }
  }
}

async function loadSessionDetail(sessionId) {
  try {
    const detail = await apiFetch(`/api/proctor/sessions/${sessionId}`, {
      headers: proctorHeaders(),
    });

    inspectorEmpty.classList.add("hidden");
    inspectorContent.classList.remove("hidden");

    inspName.textContent = detail.student_name;
    inspMeta.textContent = `${detail.student_email} • ${detail.exam_title} • Started ${formatDateTime(detail.started_at)}`;
    const idPct = Math.round((detail.identity_similarity ?? 1) * 100);
    inspIdBadge.textContent = `Biometric ID: ${idPct}%`;
    inspIdBadge.className = idPct < 78 ? "badge badge-danger" : "badge badge-info";
    inspRiskBadge.className = `badge ${riskBadgeClass(detail.risk_level)}`;
    inspRiskBadge.textContent = `Risk ${detail.risk_score} (${detail.risk_level})`;

    const counts = {};
    detail.events.forEach((ev) => {
      if (ev.risk_delta > 0) {
        counts[ev.event_type] = (counts[ev.event_type] || 0) + 1;
      }
    });
    const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
    if (entries.length === 0) {
      inspBreakdownChart.innerHTML = `<div class="small muted">Clean session — 0 integrity violations recorded.</div>`;
    } else {
      const maxVal = Math.max(...entries.map(([, c]) => c), 1);
      inspBreakdownChart.innerHTML = entries
        .map(([type, count]) => {
          const pct = Math.round((count / maxVal) * 100);
          return `
            <div class="chart-bar-row">
              <span class="small" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(type)}</span>
              <div class="chart-bar-track"><div class="chart-bar-fill" style="width:${pct}%"></div></div>
              <strong style="text-align:right;">${count}</strong>
            </div>
          `;
        })
        .join("");
    }

    const isLive = detail.status === "in_progress";
    sendWarnBtn.disabled = !isLive;
    terminateBtn.disabled = !isLive;
    proctorNotesInput.value = detail.proctor_notes || "";

    if (detail.snapshots.length === 0) {
      inspSnapshots.innerHTML = `<div class="small muted">No webcam snapshots uploaded yet.</div>`;
    } else {
      inspSnapshots.innerHTML = detail.snapshots
        .map(
          (snap) => `
          <div class="snap-card ${snap.is_flagged ? "flagged" : ""}">
            <img src="${escapeHtml(snap.url)}" alt="Webcam snapshot" loading="lazy" />
            <div class="snap-meta">
              <div style="font-weight:700;">${escapeHtml(snap.gaze_status.replaceAll("_", " "))}</div>
              <div class="muted">${snap.is_flagged ? "FLAGGED" : "OK"} • ${new Date(snap.created_at).toLocaleTimeString()}</div>
            </div>
          </div>
        `
        )
        .join("");
    }

    if (detail.events.length === 0) {
      inspEvents.innerHTML = `<div class="small muted">No proctoring events logged.</div>`;
    } else {
      inspEvents.innerHTML = detail.events
        .map(
          (ev) => `
          <div class="event-item">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:0.5rem;">
              <strong>${escapeHtml(ev.event_type)}</strong>
              <span class="badge badge-${escapeHtml(ev.severity)}">${escapeHtml(ev.severity)} (+${ev.risk_delta})</span>
            </div>
            <div>${escapeHtml(ev.message)}</div>
            <div class="small muted">${formatDateTime(ev.created_at)}</div>
          </div>
        `
        )
        .join("");
    }
  } catch (err) {
    showToast(`Could not load session detail: ${err.message}`, "danger");
  }
}

function connectProctorWs() {
  if (!proctorToken) return;
  if (ws) ws.close();

  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${window.location.host}/ws/proctor?token=${encodeURIComponent(proctorToken)}`);

  ws.addEventListener("open", () => {
    wsStatusBadge.className = "badge badge-success";
    wsStatusBadge.textContent = "Live Stream Connected";
  });

  ws.addEventListener("close", () => {
    wsStatusBadge.className = "badge badge-warning";
    wsStatusBadge.textContent = "Stream Reconnecting";
  });

  ws.addEventListener("message", (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "proctoring_event" && msg.severity !== "info") {
      showToast(`${msg.student_name}: ${msg.message}`, msg.severity === "high" ? "danger" : "warn");
    } else if (msg.type === "frame_analyzed" && msg.is_flagged) {
      showToast(`${msg.student_name}: ${msg.summary}`, "warn");
    }
    scheduleRefresh();
  });
}

loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  loginError.classList.add("hidden");
  const passcode = document.getElementById("proctor-passcode").value;

  try {
    const res = await apiFetch("/api/proctor/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ passcode }),
    });
    proctorToken = res.token;
    sessionStorage.setItem("eyesight_proctor_token", proctorToken);
    showDashboard();
  } catch (err) {
    loginError.textContent = err.message;
    loginError.classList.remove("hidden");
  }
});

logoutBtn.addEventListener("click", showLogin);

filterTabs.querySelectorAll("button").forEach((btn) => {
  btn.addEventListener("click", () => {
    statusFilter = btn.dataset.status || "";
    filterTabs.querySelectorAll("button").forEach((b) => {
      b.className = b === btn ? "btn btn-primary btn-sm" : "btn btn-secondary btn-sm";
    });
    loadSessions();
  });
});

sendWarnBtn.addEventListener("click", async () => {
  if (!selectedSessionId) return;
  const message = warnInput.value.trim();
  if (!message) {
    showToast("Enter a warning message first.", "warn");
    return;
  }
  try {
    await apiFetch(`/api/proctor/sessions/${selectedSessionId}/warn`, {
      method: "POST",
      headers: proctorHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ message }),
    });
    warnInput.value = "";
    showToast("Warning sent to candidate.");
    loadSessionDetail(selectedSessionId);
  } catch (err) {
    showToast(`Failed to send warning: ${err.message}`, "danger");
  }
});

terminateBtn.addEventListener("click", async () => {
  if (!selectedSessionId) return;
  if (!confirm("Terminate this candidate's exam session immediately?")) return;
  try {
    await apiFetch(`/api/proctor/sessions/${selectedSessionId}/terminate`, {
      method: "POST",
      headers: proctorHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ reason: "Session terminated by proctor during live review" }),
    });
    showToast("Session terminated.", "warn");
    loadSessions();
  } catch (err) {
    showToast(`Termination failed: ${err.message}`, "danger");
  }
});

saveNotesBtn.addEventListener("click", async () => {
  if (!selectedSessionId) return;
  try {
    await apiFetch(`/api/proctor/sessions/${selectedSessionId}/notes`, {
      method: "PUT",
      headers: proctorHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ notes: proctorNotesInput.value }),
    });
    showToast("Proctor notes saved.");
  } catch (err) {
    showToast(`Failed to save notes: ${err.message}`, "danger");
  }
});

exportReportBtn.addEventListener("click", async () => {
  if (!selectedSessionId) return;
  try {
    const report = await apiFetch(`/api/proctor/sessions/${selectedSessionId}/report`, {
      headers: proctorHeaders(),
    });
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `forensic_report_${selectedSessionId.slice(0, 8)}.json`;
    a.click();
    URL.revokeObjectURL(url);
    showToast("Forensic audit report downloaded.");
  } catch (err) {
    showToast(`Export failed: ${err.message}`, "danger");
  }
});

// Create Exam Modal logic
function appendQuestionBuilder() {
  const idx = newQuestionsList.children.length + 1;
  const wrapper = document.createElement("div");
  wrapper.className = "card";
  wrapper.style.padding = "0.85rem";
  wrapper.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.5rem;">
      <strong class="small">Question ${idx}</strong>
      <button type="button" class="btn btn-secondary btn-sm remove-q-btn">Remove</button>
    </div>
    <div class="form-group">
      <input type="text" class="input q-prompt" required placeholder="Question prompt..." />
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.45rem;margin-bottom:0.5rem;">
      <input type="text" class="input q-opt" required placeholder="Option A" />
      <input type="text" class="input q-opt" required placeholder="Option B" />
      <input type="text" class="input q-opt" required placeholder="Option C" />
      <input type="text" class="input q-opt" required placeholder="Option D" />
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.5rem;">
      <select class="select q-correct">
        <option value="0">Correct: Option A</option>
        <option value="1">Correct: Option B</option>
        <option value="2">Correct: Option C</option>
        <option value="3">Correct: Option D</option>
      </select>
      <input type="number" class="input q-points" min="1" max="20" value="2" placeholder="Points" />
    </div>
  `;
  wrapper.querySelector(".remove-q-btn").addEventListener("click", () => {
    if (newQuestionsList.children.length > 1) wrapper.remove();
  });
  newQuestionsList.appendChild(wrapper);
}

openCreateExamBtn.addEventListener("click", () => {
  if (newQuestionsList.children.length === 0) appendQuestionBuilder();
  createExamModal.classList.remove("hidden");
});

closeExamModal.addEventListener("click", () => {
  createExamModal.classList.add("hidden");
});

addQuestionBtn.addEventListener("click", appendQuestionBuilder);

createExamForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const questions = Array.from(newQuestionsList.children).map((card) => ({
    prompt: card.querySelector(".q-prompt").value.trim(),
    options: Array.from(card.querySelectorAll(".q-opt")).map((i) => i.value.trim()),
    correct_index: Number(card.querySelector(".q-correct").value),
    points: Number(card.querySelector(".q-points").value) || 1,
  }));

  try {
    await apiFetch("/api/exams", {
      method: "POST",
      headers: proctorHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        title: document.getElementById("new-exam-title").value.trim(),
        description: document.getElementById("new-exam-desc").value.trim(),
        duration_minutes: Number(document.getElementById("new-exam-duration").value),
        passing_score: Number(document.getElementById("new-exam-pass").value),
        require_webcam: true,
        require_fullscreen: true,
        shuffle_questions: document.getElementById("new-exam-shuffle-q").checked,
        shuffle_options: document.getElementById("new-exam-shuffle-opt").checked,
        questions,
      }),
    });
    createExamModal.classList.add("hidden");
    createExamForm.reset();
    newQuestionsList.innerHTML = "";
    showToast("New exam published!");
  } catch (err) {
    showToast(`Could not create exam: ${err.message}`, "danger");
  }
});

if (proctorToken) {
  showDashboard();
}
