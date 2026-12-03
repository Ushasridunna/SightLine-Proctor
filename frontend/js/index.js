import { apiFetch, escapeHtml, showToast } from "/static/js/api.js";
import { EyeTrackingOverlay } from "/static/js/eye_tracker.js";

const examListEl = document.getElementById("exam-list");
const examCountBadge = document.getElementById("exam-count-badge");
const testCamBtn = document.getElementById("test-cam-btn");
const previewRecenterBtn = document.getElementById("preview-recenter-btn");
const previewWebcamBox = document.getElementById("preview-webcam-box");
const previewVideo = document.getElementById("preview-video");
const simCanvas = document.getElementById("sim-canvas");
const previewOverlay = document.getElementById("preview-overlay");
const previewDistractionPill = document.getElementById("preview-distraction-pill");
const camDot = document.getElementById("cam-dot");
const camStatusText = document.getElementById("cam-status-text");
const camErrorBox = document.getElementById("cam-error-box");
const camErrorMsg = document.getElementById("cam-error-msg");
const simCamCheckbox = document.getElementById("sim-cam-checkbox");
const startExamBtn = document.getElementById("start-exam-btn");
const checkinForm = document.getElementById("checkin-form");

let exams = [];
let selectedExamId = null;
let previewStream = null;
let cameraReady = false;
let simLoopId = null;

const previewTracker = new EyeTrackingOverlay({
  videoEl: previewVideo,
  simCanvasEl: simCanvas,
  overlayCanvasEl: previewOverlay,
  webcamBoxEl: previewWebcamBox,
  alertBannerEl: previewDistractionPill,
  onStateChange: (res) => {
    if (!cameraReady && !simCamCheckbox.checked) return;
    if (res.status === "centered") {
      camDot.className = "dot";
      camStatusText.textContent = "Eyes Centered on Screen";
    } else {
      camDot.className = "dot danger";
      camStatusText.textContent = res.status.replaceAll("_", " ");
    }
  },
});
previewTracker.setSoundEnabled(false);

function updateStartButton() {
  const selectedExam = exams.find((e) => e.id === selectedExamId);
  const needsCam = selectedExam ? selectedExam.require_webcam : true;
  const ready = Boolean(selectedExam) && (!needsCam || cameraReady || simCamCheckbox.checked);
  startExamBtn.disabled = !ready;
}

function renderExams() {
  examCountBadge.textContent = `${exams.length} Exam${exams.length === 1 ? "" : "s"}`;
  if (exams.length === 0) {
    examListEl.innerHTML = `<div class="muted">No active exams available. Create one in the Proctor Console.</div>`;
    return;
  }

  examListEl.innerHTML = exams
    .map((exam) => {
      const isSelected = exam.id === selectedExamId;
      return `
        <div class="exam-card ${isSelected ? "selected" : ""}" data-exam-id="${exam.id}">
          <div style="display: flex; justify-content: space-between; align-items: start; gap: 0.75rem;">
            <h3 style="margin: 0; font-size: 1.02rem;">${escapeHtml(exam.title)}</h3>
            <span class="badge ${isSelected ? "badge-info" : "badge-neutral"}">${exam.duration_minutes} min</span>
          </div>
          <p class="small muted" style="margin: 0.45rem 0 0.7rem;">${escapeHtml(exam.description || "Proctored online assessment")}</p>
          <div style="display: flex; gap: 0.45rem; flex-wrap: wrap;">
            <span class="badge badge-neutral">${exam.question_count} Questions</span>
            <span class="badge badge-neutral">${exam.total_points} Points</span>
            <span class="badge badge-neutral">Pass: ${exam.passing_score}%</span>
            ${exam.require_webcam ? '<span class="badge badge-info">Webcam + Biometric ID</span>' : ""}
            ${exam.require_fullscreen ? '<span class="badge badge-info">Fullscreen Guard</span>' : ""}
            ${exam.shuffle_questions ? '<span class="badge badge-neutral">Anti-Copy Shuffled</span>' : ""}
          </div>
        </div>
      `;
    })
    .join("");

  examListEl.querySelectorAll(".exam-card").forEach((card) => {
    card.addEventListener("click", () => {
      selectedExamId = Number(card.dataset.examId);
      renderExams();
      updateStartButton();
    });
  });
}

async function loadExams() {
  try {
    exams = await apiFetch("/api/exams");
    if (exams.length > 0 && selectedExamId === null) {
      selectedExamId = exams[0].id;
    }
    renderExams();
    updateStartButton();
  } catch (err) {
    examListEl.innerHTML = `<div class="alert-banner alert-danger">Failed to load exams: ${escapeHtml(err.message)}</div>`;
  }
}

function drawSimFrame() {
  const ctx = simCanvas.getContext("2d");
  const t = Date.now() / 1000;
  ctx.fillStyle = "#1e293b";
  ctx.fillRect(0, 0, simCanvas.width, simCanvas.height);

  // Subtle background grid
  ctx.strokeStyle = "#334155";
  ctx.lineWidth = 1;
  for (let x = 0; x < simCanvas.width; x += 32) {
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, simCanvas.height);
    ctx.stroke();
  }

  // Simulated centered face silhouette with natural skin tone
  const cx = 160 + Math.sin(t * 1.2) * 4;
  const cy = 110 + Math.cos(t * 0.9) * 3;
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
  ctx.fillText("SIMULATED CAMERA FEED", 12, 224);

  if (simCamCheckbox.checked) {
    simLoopId = requestAnimationFrame(drawSimFrame);
  }
}

async function enableCamera() {
  camErrorBox.classList.add("hidden");
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    camErrorMsg.textContent = "Browser mediaDevices API is unavailable (requires HTTPS or localhost).";
    camErrorBox.classList.remove("hidden");
    updateStartButton();
    return;
  }

  try {
    previewStream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" },
      audio: false,
    });
    previewVideo.srcObject = previewStream;
    previewVideo.classList.remove("hidden");
    simCanvas.classList.add("hidden");
    simCamCheckbox.checked = false;
    cameraReady = true;
    camDot.className = "dot";
    camStatusText.textContent = "Webcam Ready";
    testCamBtn.textContent = "Camera Active";
    testCamBtn.disabled = true;
    previewRecenterBtn.classList.remove("hidden");
    previewTracker.setSimulatedMode(false);
    previewTracker.start();
    updateStartButton();
  } catch (err) {
    cameraReady = false;
    camDot.className = "dot danger";
    camStatusText.textContent = "Camera Unavailable";
    camErrorMsg.textContent = `Could not access webcam (${err.name || "Error"}): ${err.message}`;
    camErrorBox.classList.remove("hidden");
    updateStartButton();
  }
}

testCamBtn.addEventListener("click", enableCamera);
previewRecenterBtn.addEventListener("click", () => {
  previewTracker.recalibrate();
  showToast("Gaze baseline re-centered.");
});

simCamCheckbox.addEventListener("change", () => {
  if (simCamCheckbox.checked) {
    previewVideo.classList.add("hidden");
    simCanvas.classList.remove("hidden");
    camDot.className = "dot";
    camStatusText.textContent = "Simulated Camera Ready";
    drawSimFrame();
    previewTracker.setSimulatedMode(true);
    previewTracker.start();
  } else {
    if (simLoopId) cancelAnimationFrame(simLoopId);
    simCanvas.classList.add("hidden");
    previewVideo.classList.remove("hidden");
    camDot.className = cameraReady ? "dot" : "dot warn";
    camStatusText.textContent = cameraReady ? "Webcam Ready" : "Camera not started";
    previewTracker.setSimulatedMode(false);
    if (!cameraReady) previewTracker.stop();
  }
  updateStartButton();
});

checkinForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!selectedExamId) {
    showToast("Please select an exam first.", "warn");
    return;
  }

  const studentName = document.getElementById("student-name").value.trim();
  const studentEmail = document.getElementById("student-email").value.trim();
  const studentIdentifier = document.getElementById("student-id").value.trim();

  startExamBtn.disabled = true;
  startExamBtn.textContent = "Starting Session...";

  try {
    const data = await apiFetch("/api/sessions/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        exam_id: selectedExamId,
        student_name: studentName,
        student_email: studentEmail,
        student_identifier: studentIdentifier,
      }),
    });

    previewTracker.stop();
    if (previewStream) {
      previewStream.getTracks().forEach((t) => t.stop());
    }
    if (simLoopId) cancelAnimationFrame(simLoopId);

    sessionStorage.setItem(
      "eyesight_session",
      JSON.stringify({
        ...data,
        student_name: studentName,
        use_sim_camera: simCamCheckbox.checked,
      })
    );
    window.location.href = "/exam";
  } catch (err) {
    showToast(`Failed to start exam: ${err.message}`, "danger");
    startExamBtn.disabled = false;
    startExamBtn.textContent = "Start Proctored Exam";
  }
});

loadExams();
