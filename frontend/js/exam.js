import { apiFetch, escapeHtml, formatTimeRemaining, riskBadgeClass, showToast } from "/static/js/api.js";
import { AudioDisturbanceMonitor, EyeTrackingOverlay } from "/static/js/eye_tracker.js";

const rawSession = sessionStorage.getItem("eyesight_session");
if (!rawSession) {
  window.location.href = "/";
}

const sessionData = JSON.parse(rawSession);
const sessionId = sessionData.session_id;
const sessionToken = sessionData.session_token;
const exam = sessionData.exam;
const questions = exam.questions || [];

const answersState = new Map(); // question_id -> { selected_index, flagged_for_review }
let currentIndex = 0;
let examFinished = false;
let cameraStream = null;
let frameTimerId = null;
let countdownTimerId = null;
let simLoopId = null;
let ws = null;
let lastBlurTime = 0;
let suppressBlurUntil = 0;

// DOM refs
const examTitleEl = document.getElementById("exam-title");
const studentLabelEl = document.getElementById("student-label");
const integrityBadgeEl = document.getElementById("integrity-badge");
const timerDisplayEl = document.getElementById("timer-display");
const fullscreenBtn = document.getElementById("fullscreen-btn");
const submitExamBtn = document.getElementById("submit-exam-btn");
const warningBannerEl = document.getElementById("proctor-warning-banner");
const workspaceEl = document.getElementById("exam-workspace");
const resultScreenEl = document.getElementById("result-screen");

const questionCounterEl = document.getElementById("question-counter");
const questionPointsEl = document.getElementById("question-points");
const questionPromptEl = document.getElementById("question-prompt");
const optionsContainerEl = document.getElementById("options-container");
const flagBtn = document.getElementById("flag-btn");
const prevBtn = document.getElementById("prev-btn");
const nextBtn = document.getElementById("next-btn");
const saveStatusEl = document.getElementById("save-status");
const questionGridEl = document.getElementById("question-grid");

const examTopbar = document.getElementById("exam-topbar");
const examWebcamBox = document.getElementById("exam-webcam-box");
const examVideo = document.getElementById("exam-video");
const examSimCanvas = document.getElementById("exam-sim-canvas");
const examTrackingOverlay = document.getElementById("exam-tracking-overlay");
const examDistractionPill = document.getElementById("exam-distraction-pill");
const soundAlertToggle = document.getElementById("sound-alert-toggle");
const aiObjectToggle = document.getElementById("ai-object-toggle");
const recenterGazeBtn = document.getElementById("recenter-gaze-btn");
const audioMeterFill = document.getElementById("audio-meter-fill");
const audioMeterLabel = document.getElementById("audio-meter-label");
const focusScoreVal = document.getElementById("focus-score-val");
const identityScoreVal = document.getElementById("identity-score-val");
const gazeRadarDot = document.getElementById("gaze-radar-dot");
const watermarkLayer = document.getElementById("watermark-layer");
const captureCanvas = document.getElementById("capture-canvas");

if (watermarkLayer) {
  const stamp = `${sessionData.student_name.toUpperCase()} • ${sessionId.slice(0, 8)}`;
  watermarkLayer.innerHTML = Array.from({ length: 12 }, () => `<span>${escapeHtml(stamp)}</span>`).join("");
}

const eyeTracker = new EyeTrackingOverlay({
  videoEl: examVideo,
  simCanvasEl: examSimCanvas,
  overlayCanvasEl: examTrackingOverlay,
  webcamBoxEl: examWebcamBox,
  alertBannerEl: examDistractionPill,
  topbarEl: examTopbar,
  onDistraction: (info) => {
    showToast(`Eye Distraction Alert: ${info.message}`, "warn");
    logProctoringEvent("EYE_DISTRACTION", "medium", info.message, {
      gaze_status: info.status,
      duration_seconds: info.durationSeconds,
      distraction_count: info.distractionCount,
    });
  },
  onTimeoutError: (info) => {
    warningBannerEl.textContent = info.message;
    warningBannerEl.classList.remove("hidden");
    showToast(info.message, "danger");
    logProctoringEvent("EYE_DISTRACTION_TIMEOUT", "high", info.message, {
      gaze_status: info.status,
      duration_seconds: info.durationSeconds,
    });
  },
  onViolation: (v) => {
    showToast(v.message, "danger");
    logProctoringEvent(v.eventType, v.severity, v.message, v.details);
  },
  onStateChange: (res) => {
    if (examFinished) return;
    gazeBadgeEl.textContent = res.status.replaceAll("_", " ");
    gazeBadgeEl.className = res.status === "centered" ? "badge badge-low" : "badge badge-danger";
    if (res.status === "centered") {
      liveCamDot.className = "dot";
      liveCamText.textContent = "Eyes On Screen";
    } else if (res.status === "obscured" || res.status === "absent") {
      liveCamDot.className = "dot danger";
      liveCamText.textContent = res.status === "obscured" ? "Camera Obscured" : "Face Missing";
    } else if (res.status === "multiple_people" || res.status === "person_intrusion") {
      liveCamDot.className = "dot danger";
      liveCamText.textContent = "Intrusion Detected";
    } else if (res.status === "material_detected") {
      liveCamDot.className = "dot danger";
      liveCamText.textContent = "Phone/Material Alert";
    } else {
      liveCamDot.className = "dot warn";
      liveCamText.textContent = "Looking Away";
    }
  },
  onTelemetry: (t) => {
    if (examFinished) return;
    if (focusScoreVal) {
      focusScoreVal.textContent = `${t.focusPercent}%`;
      focusScoreVal.style.color = t.focusPercent < 70 ? "var(--danger)" : t.focusPercent < 88 ? "var(--warning)" : "var(--success)";
    }
    if (gazeRadarDot) {
      const px = Math.max(12, Math.min(88, 50 + t.offsetX * 140));
      const py = Math.max(12, Math.min(88, 50 + t.offsetY * 140));
      gazeRadarDot.style.left = `${px}%`;
      gazeRadarDot.style.top = `${py}%`;
      gazeRadarDot.style.backgroundColor = t.status === "centered" ? "#22c55e" : "#ef4444";
    }
  },
});

const audioMonitor = new AudioDisturbanceMonitor({
  meterFillEl: audioMeterFill,
  meterLabelEl: audioMeterLabel,
  onDisturbance: (level) => {
    if (examFinished) return;
    eyeTracker.triggerExternalAlert("AUDIO / VOICE DISTURBANCE DETECTED", true);
    showToast("Room voice/noise disturbance detected and logged!", "danger");
    logProctoringEvent("AUDIO_DISTURBANCE", "medium", "Voice or loud background noise detected", { level });
  },
});

if (soundAlertToggle) {
  soundAlertToggle.addEventListener("change", () => {
    eyeTracker.setSoundEnabled(soundAlertToggle.checked);
  });
}

if (aiObjectToggle) {
  aiObjectToggle.addEventListener("change", () => {
    if (aiObjectToggle.checked) {
      eyeTracker._tryLoadCocoSsd();
      showToast("Loading optional AI phone/book detection model...");
    }
  });
}

if (recenterGazeBtn) {
  recenterGazeBtn.addEventListener("click", () => {
    eyeTracker.recalibrate();
    showToast("Gaze baseline re-centered to current posture.");
  });
}
const liveCamDot = document.getElementById("live-cam-dot");
const liveCamText = document.getElementById("live-cam-text");
const gazeBadgeEl = document.getElementById("gaze-badge");
const visionSummaryEl = document.getElementById("vision-summary");
const studentEventLogEl = document.getElementById("student-event-log");
const fullscreenModal = document.getElementById("fullscreen-modal");
const reenterFsBtn = document.getElementById("reenter-fs-btn");

examTitleEl.textContent = exam.title;
studentLabelEl.textContent = `${sessionData.student_name} • Session ${sessionId.slice(0, 8)}`;

function authHeaders(extra = {}) {
  return {
    "X-Session-Token": sessionToken,
    ...extra,
  };
}

function appendStudentLog(text, severity = "low") {
  if (studentEventLogEl.querySelector(".muted")) {
    studentEventLogEl.innerHTML = "";
  }
  const item = document.createElement("div");
  item.className = "event-item";
  const timeStr = new Date().toLocaleTimeString();
  item.innerHTML = `<div style="display:flex;justify-content:space-between;gap:0.5rem;">
    <strong>${escapeHtml(text)}</strong>
    <span class="badge badge-${severity}">${escapeHtml(severity)}</span>
  </div><div class="small muted">${timeStr}</div>`;
  studentEventLogEl.prepend(item);
}

function updateIntegrityBadge(riskScore) {
  let level = "LOW";
  if (riskScore >= 70) level = "CRITICAL";
  else if (riskScore >= 40) level = "HIGH";
  else if (riskScore >= 15) level = "MEDIUM";
  integrityBadgeEl.className = `badge ${riskBadgeClass(level)}`;
  integrityBadgeEl.textContent = `Risk: ${riskScore} (${level})`;
}

async function logProctoringEvent(eventType, severity, message, details = {}) {
  if (examFinished) return;
  try {
    await apiFetch(`/api/proctoring/sessions/${sessionId}/event`, {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ event_type: eventType, severity, message, details }),
    });
    appendStudentLog(message, severity);
  } catch {
    // Ignore transient network failures during unload
  }
}

function renderQuestionGrid() {
  questionGridEl.innerHTML = questions
    .map((q, idx) => {
      const state = answersState.get(q.id);
      const classes = ["q-btn"];
      if (idx === currentIndex) classes.push("current");
      if (state?.flagged_for_review) classes.push("flagged");
      else if (state?.selected_index !== null && state?.selected_index !== undefined) classes.push("answered");
      return `<button type="button" class="${classes.join(" ")}" data-q-idx="${idx}">${idx + 1}</button>`;
    })
    .join("");

  questionGridEl.querySelectorAll(".q-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      currentIndex = Number(btn.dataset.qIdx);
      renderCurrentQuestion();
    });
  });
}

function renderCurrentQuestion() {
  if (questions.length === 0) return;
  const q = questions[currentIndex];
  const state = answersState.get(q.id) || { selected_index: null, flagged_for_review: false };

  questionCounterEl.textContent = `Question ${currentIndex + 1} of ${questions.length}`;
  questionPointsEl.textContent = `${q.points} pt${q.points === 1 ? "" : "s"}`;
  questionPromptEl.textContent = q.prompt;
  flagBtn.textContent = state.flagged_for_review ? "Flagged ✓" : "Flag for Review";
  flagBtn.className = state.flagged_for_review ? "btn btn-warning btn-sm" : "btn btn-secondary btn-sm";

  const letters = ["A", "B", "C", "D", "E", "F"];
  optionsContainerEl.innerHTML = q.options
    .map((opt, idx) => {
      const isSelected = state.selected_index === idx;
      return `
        <div class="option-item ${isSelected ? "selected" : ""}" data-opt-idx="${idx}">
          <span class="option-letter">${letters[idx] || idx + 1}</span>
          <span>${escapeHtml(opt)}</span>
        </div>
      `;
    })
    .join("");

  optionsContainerEl.querySelectorAll(".option-item").forEach((item) => {
    item.addEventListener("click", () => {
      const chosen = Number(item.dataset.optIdx);
      saveAnswer(q.id, chosen, state.flagged_for_review);
    });
  });

  prevBtn.disabled = currentIndex === 0;
  nextBtn.disabled = currentIndex === questions.length - 1;
  renderQuestionGrid();
}

async function saveAnswer(questionId, selectedIndex, flaggedForReview) {
  if (examFinished) return;
  answersState.set(questionId, { selected_index: selectedIndex, flagged_for_review: flaggedForReview });
  renderCurrentQuestion();
  saveStatusEl.textContent = "Saving...";

  try {
    await apiFetch(`/api/sessions/${sessionId}/answers`, {
      method: "PUT",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        question_id: questionId,
        selected_index: selectedIndex,
        flagged_for_review: flaggedForReview,
      }),
    });
    saveStatusEl.textContent = "All changes saved";
  } catch (err) {
    saveStatusEl.textContent = "Save failed";
    showToast(`Could not save answer: ${err.message}`, "danger");
  }
}

async function restoreAnswers() {
  try {
    const saved = await apiFetch(`/api/sessions/${sessionId}/answers`, {
      headers: authHeaders(),
    });
    saved.forEach((row) => {
      answersState.set(row.question_id, {
        selected_index: row.selected_index,
        flagged_for_review: row.flagged_for_review,
      });
    });
  } catch {
    // Ignore on fresh start
  }
}

function cleanupProctoring() {
  examFinished = true;
  eyeTracker.stop();
  audioMonitor.stop();
  if (frameTimerId) clearInterval(frameTimerId);
  if (countdownTimerId) clearInterval(countdownTimerId);
  if (simLoopId) cancelAnimationFrame(simLoopId);
  if (cameraStream) {
    cameraStream.getTracks().forEach((t) => t.stop());
  }
  if (ws && ws.readyState === WebSocket.OPEN) {
    ws.close();
  }
  fullscreenModal.classList.add("hidden");
  if (document.fullscreenElement) {
    document.exitFullscreen().catch(() => {});
  }
}

function showResultScreen(res, terminatedReason = null) {
  cleanupProctoring();
  workspaceEl.classList.add("hidden");
  resultScreenEl.classList.remove("hidden");

  const badge = document.getElementById("result-badge");
  const heading = document.getElementById("result-heading");
  const subtext = document.getElementById("result-subtext");

  if (terminatedReason) {
    badge.className = "badge badge-danger";
    badge.textContent = "Session Terminated";
    heading.textContent = "Exam Ended by Proctor";
    subtext.textContent = terminatedReason;
  } else {
    badge.className = res.passed ? "badge badge-success" : "badge badge-warning";
    badge.textContent = res.passed ? "Passed" : "Completed";
    heading.textContent = "Assessment Submitted";
    subtext.textContent = `Your responses and proctoring integrity report have been recorded.`;
  }

  document.getElementById("res-score").textContent = `${res ? res.score_percent : 0}%`;
  document.getElementById("res-points").textContent = res ? `${res.earned_points}/${res.total_points}` : "—";
  document.getElementById("res-risk").textContent = res ? String(res.risk_score) : "—";
  sessionStorage.removeItem("eyesight_session");
}

async function submitExam(autoTriggered = false) {
  if (examFinished) return;
  if (!autoTriggered && !confirm("Submit your exam now? You cannot change answers afterwards.")) {
    return;
  }
  submitExamBtn.disabled = true;
  submitExamBtn.textContent = "Submitting...";
  try {
    const res = await apiFetch(`/api/sessions/${sessionId}/submit`, {
      method: "POST",
      headers: authHeaders(),
    });
    showResultScreen(res);
  } catch (err) {
    showToast(`Submission error: ${err.message}`, "danger");
    submitExamBtn.disabled = false;
    submitExamBtn.textContent = "Submit Exam";
  }
}

function drawSimCanvas() {
  const ctx = examSimCanvas.getContext("2d");
  const t = Date.now() / 1000;
  ctx.fillStyle = "#1e293b";
  ctx.fillRect(0, 0, examSimCanvas.width, examSimCanvas.height);

  const cx = 160 + Math.sin(t * 0.9) * 5;
  const cy = 110 + Math.cos(t * 0.7) * 3;
  ctx.fillStyle = "#e0ac8b";
  ctx.beginPath();
  ctx.ellipse(cx, cy, 40, 52, 0, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = "#0f172a";
  ctx.beginPath();
  ctx.arc(cx - 14, cy - 8, 4, 0, Math.PI * 2);
  ctx.arc(cx + 14, cy - 8, 4, 0, Math.PI * 2);
  ctx.fill();

  ctx.fillStyle = "#cbd5e1";
  ctx.font = "12px sans-serif";
  ctx.fillText("SIMULATED PROCTOR FEED", 12, 224);

  if (!examFinished) {
    simLoopId = requestAnimationFrame(drawSimCanvas);
  }
}

async function captureAndAnalyzeFrame() {
  if (examFinished) return;
  const ctx = captureCanvas.getContext("2d");

  if (sessionData.use_sim_camera) {
    ctx.drawImage(examSimCanvas, 0, 0, captureCanvas.width, captureCanvas.height);
  } else if (examVideo.readyState >= 2) {
    ctx.drawImage(examVideo, 0, 0, captureCanvas.width, captureCanvas.height);
  } else {
    return;
  }

  captureCanvas.toBlob(
    async (blob) => {
      if (!blob || examFinished) return;
      const form = new FormData();
      form.append("file", blob, "frame.jpg");
      try {
        const res = await apiFetch(`/api/proctoring/sessions/${sessionId}/frame`, {
          method: "POST",
          headers: authHeaders(),
          body: form,
        });

        updateIntegrityBadge(res.risk_score);
        gazeBadgeEl.textContent = res.gaze_status.replaceAll("_", " ");
        gazeBadgeEl.className = res.is_flagged ? "badge badge-warning" : "badge badge-low";
        visionSummaryEl.textContent = res.summary;
        if (identityScoreVal && typeof res.identity_similarity === "number" && res.face_count === 1) {
          const pct = Math.round(res.identity_similarity * 100);
          identityScoreVal.textContent = `${pct}%`;
          identityScoreVal.style.color = pct < 78 ? "var(--danger)" : "var(--success)";
        }

        if (res.auto_terminated) {
          showResultScreen(null, "Exam auto-locked after reaching critical risk threshold (0% integrity remaining).");
          return;
        }

        if (res.is_dark_or_covered) {
          liveCamDot.className = "dot danger";
          liveCamText.textContent = "Camera Obscured";
        } else if (!res.face_detected) {
          liveCamDot.className = "dot warn";
          liveCamText.textContent = "No Face Detected";
        } else {
          liveCamDot.className = "dot";
          liveCamText.textContent = "Face Centered";
        }

        if (res.is_flagged) {
          const isUrgent =
            res.is_dark_or_covered ||
            res.material_suspected ||
            res.intrusion_detected ||
            res.face_count > 1;
          appendStudentLog(res.summary, isUrgent ? "high" : "medium");
          if (isUrgent) {
            eyeTracker.triggerExternalAlert(res.summary.toUpperCase(), true);
          }
        }
      } catch {
        // Ignore transient upload error
      }
    },
    "image/jpeg",
    0.72
  );
}

async function startCamera() {
  if (sessionData.use_sim_camera) {
    examVideo.classList.add("hidden");
    examSimCanvas.classList.remove("hidden");
    drawSimCanvas();
    eyeTracker.setSimulatedMode(true);
    eyeTracker.start();
    liveCamDot.className = "dot";
    liveCamText.textContent = "Simulated Cam Active";
    setTimeout(captureAndAnalyzeFrame, 800);
    frameTimerId = setInterval(captureAndAnalyzeFrame, 4000);
    return;
  }

  try {
    try {
      cameraStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" },
        audio: true,
      });
    } catch {
      // Fallback to video-only if microphone permission is denied or no mic exists
      cameraStream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" },
        audio: false,
      });
    }
    examVideo.srcObject = cameraStream;
    eyeTracker.setSimulatedMode(false);
    eyeTracker.start();
    audioMonitor.start(cameraStream);
    const [track] = cameraStream.getVideoTracks();
    if (track) {
      const label = (track.label || "").toLowerCase();
      if (/obs|manycam|snap camera|virtual|splitcam|camtwist/.test(label)) {
        eyeTracker.triggerExternalAlert("VIRTUAL CAMERA DETECTED", true);
        logProctoringEvent("VIRTUAL_CAMERA_DETECTED", "high", `Virtual camera device flagged: ${track.label}`);
      }
      track.addEventListener("ended", () => {
        liveCamDot.className = "dot danger";
        liveCamText.textContent = "Camera Stopped";
        logProctoringEvent("CAMERA_DISABLED", "high", "Webcam video track ended unexpectedly");
      });
    }
    setTimeout(captureAndAnalyzeFrame, 1200);
    frameTimerId = setInterval(captureAndAnalyzeFrame, 4000);
  } catch (err) {
    liveCamDot.className = "dot danger";
    liveCamText.textContent = "Camera Blocked";
    visionSummaryEl.textContent = `Camera error: ${err.message}`;
    logProctoringEvent("CAMERA_DISABLED", "high", `Camera access lost: ${err.message}`);
  }
}

function startCountdown() {
  const expiresMs = new Date(sessionData.expires_at).getTime();
  function tick() {
    const remainingSec = Math.max(0, Math.floor((expiresMs - Date.now()) / 1000));
    timerDisplayEl.textContent = formatTimeRemaining(remainingSec);
    if (remainingSec <= 60) {
      timerDisplayEl.className = "timer-pill urgent";
    }
    if (remainingSec <= 0 && !examFinished) {
      clearInterval(countdownTimerId);
      showToast("Time expired — submitting your exam automatically.", "warn");
      submitExam(true);
    }
  }
  tick();
  countdownTimerId = setInterval(tick, 1000);
}

function connectWebSocket() {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  ws = new WebSocket(`${proto}//${window.location.host}/ws/session/${sessionId}?token=${encodeURIComponent(sessionToken)}`);

  ws.addEventListener("message", (ev) => {
    const data = JSON.parse(ev.data);
    if (data.type === "proctor_warning") {
      warningBannerEl.textContent = `PROCTOR WARNING: ${data.message}`;
      warningBannerEl.classList.remove("hidden");
      showToast(`Proctor Warning: ${data.message}`, "danger");
      appendStudentLog(`Proctor warning: ${data.message}`, "high");
    } else if (data.type === "session_terminated") {
      showResultScreen(null, data.reason || "Your session was terminated by a proctor.");
    }
  });
}

function installBrowserGuards() {
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && !examFinished) {
      lastBlurTime = Date.now();
      eyeTracker.triggerExternalAlert("TAB / APP SWITCH DETECTED", true);
      showToast("Tab or app switching detected and logged.", "danger");
      logProctoringEvent("TAB_SWITCH", "medium", "Candidate switched browser tab or left exam");
    }
  });

  window.addEventListener("blur", () => {
    if (examFinished) return;
    const now = Date.now();
    if (now < suppressBlurUntil || now - lastBlurTime < 1200) return;
    lastBlurTime = now;
    eyeTracker.triggerExternalAlert("SWITCHED TO OTHER APP / WINDOW", true);
    showToast("Other app/window focus detected!", "danger");
    logProctoringEvent("APP_SWITCH", "medium", "Candidate switched focus to another application or window");
  });

  document.addEventListener("fullscreenchange", () => {
    if (!examFinished && exam.require_fullscreen && !document.fullscreenElement) {
      fullscreenModal.classList.remove("hidden");
      eyeTracker.triggerExternalAlert("FULLSCREEN EXITED", true);
      logProctoringEvent("FULLSCREEN_EXIT", "medium", "Candidate exited fullscreen mode");
    } else {
      fullscreenModal.classList.add("hidden");
    }
  });

  ["copy", "cut", "paste"].forEach((evt) => {
    document.addEventListener(evt, (e) => {
      if (examFinished) return;
      e.preventDefault();
      eyeTracker.triggerExternalAlert(`BLOCKED ${evt.toUpperCase()} ATTEMPT`, false);
      showToast(`Clipboard ${evt} is disabled during the exam.`, "warn");
      logProctoringEvent("COPY_PASTE_ATTEMPT", "medium", `Blocked clipboard '${evt}' attempt`);
    });
  });

  document.addEventListener("contextmenu", (e) => {
    if (examFinished) return;
    e.preventDefault();
    eyeTracker.triggerExternalAlert("RIGHT-CLICK BLOCKED", false);
    logProctoringEvent("CONTEXT_MENU", "low", "Right-click context menu blocked");
  });

  document.addEventListener("keydown", (e) => {
    if (examFinished) return;
    const key = e.key.toUpperCase();
    const isDevTools =
      e.key === "F12" ||
      (e.ctrlKey && e.shiftKey && ["I", "J", "C"].includes(key)) ||
      (e.ctrlKey && key === "U");
    if (isDevTools || e.key === "PrintScreen") {
      e.preventDefault();
      eyeTracker.triggerExternalAlert(`RESTRICTED KEY (${e.key})`, true);
      showToast("Restricted shortcut blocked and logged.", "danger");
      logProctoringEvent("RESTRICTED_SHORTCUT", "medium", `Blocked shortcut: ${e.key}`);
    }
  });

  // Multi-monitor & split-screen environment detection
  if (window.screen && window.screen.isExtended) {
    logProctoringEvent("SPLIT_SCREEN_OR_MULTI_MONITOR", "medium", "Extended multi-monitor display configuration detected");
  }
  let lastResizeFlag = 0;
  window.addEventListener("resize", () => {
    if (examFinished) return;
    const now = Date.now();
    if (window.screen?.width && window.innerWidth / window.screen.width < 0.72 && now - lastResizeFlag > 8000) {
      lastResizeFlag = now;
      eyeTracker.triggerExternalAlert("SPLIT-SCREEN / NARROW WINDOW DETECTED", true);
      logProctoringEvent("SPLIT_SCREEN_OR_MULTI_MONITOR", "medium", "Window resized to potential split-screen width");
    }
  });
}

async function requestFullscreenSafe() {
  suppressBlurUntil = Date.now() + 1000;
  try {
    if (!document.fullscreenElement && document.documentElement.requestFullscreen) {
      await document.documentElement.requestFullscreen();
    }
  } catch {
    // Fullscreen requires direct user gesture in some browsers
  }
}

fullscreenBtn.addEventListener("click", requestFullscreenSafe);
reenterFsBtn.addEventListener("click", requestFullscreenSafe);
submitExamBtn.addEventListener("click", () => submitExam(false));

prevBtn.addEventListener("click", () => {
  if (currentIndex > 0) {
    currentIndex -= 1;
    renderCurrentQuestion();
  }
});

nextBtn.addEventListener("click", () => {
  if (currentIndex < questions.length - 1) {
    currentIndex += 1;
    renderCurrentQuestion();
  }
});

flagBtn.addEventListener("click", () => {
  const q = questions[currentIndex];
  const state = answersState.get(q.id) || { selected_index: null, flagged_for_review: false };
  saveAnswer(q.id, state.selected_index, !state.flagged_for_review);
});

(async function init() {
  await restoreAnswers();
  renderCurrentQuestion();
  startCountdown();
  startCamera();
  connectWebSocket();
  installBrowserGuards();
})();
