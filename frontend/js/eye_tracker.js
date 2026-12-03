/**
 * Real-time client-side Eye/Face Line Tracker, Intrusion/Material Detector,
 * Audio Disturbance Monitor & Blinking Alert Engine.
 */

export class EyeTrackingOverlay {
  constructor({
    videoEl,
    simCanvasEl = null,
    overlayCanvasEl,
    webcamBoxEl,
    alertBannerEl = null,
    topbarEl = null,
    onDistraction = null,
    onTimeoutError = null,
    onViolation = null,
    onStateChange = null,
    onTelemetry = null,
    maxAwaySeconds = 10,
  }) {
    this.videoEl = videoEl;
    this.simCanvasEl = simCanvasEl;
    this.overlayCanvasEl = overlayCanvasEl;
    this.webcamBoxEl = webcamBoxEl;
    this.alertBannerEl = alertBannerEl;
    this.topbarEl = topbarEl;
    this.onDistraction = onDistraction;
    this.onTimeoutError = onTimeoutError;
    this.onViolation = onViolation;
    this.onStateChange = onStateChange;
    this.onTelemetry = onTelemetry;
    this.maxAwaySeconds = maxAwaySeconds;
    this.totalTicks = 0;
    this.focusedTicks = 0;

    this.workCanvas = document.createElement("canvas");
    this.workCanvas.width = 120;
    this.workCanvas.height = 90;
    this.workCtx = this.workCanvas.getContext("2d", { willReadFrequently: true });
    this.overlayCtx = this.overlayCanvasEl.getContext("2d");

    this.running = false;
    this.timerId = null;
    this.useSim = false;
    this.soundEnabled = true;

    this.lastStatus = "centered";
    this.awayStartMs = null;
    this.lastAlertLoggedMs = 0;
    this.lastTimeoutLoggedMs = 0;
    this.lastViolationByType = new Map();
    this.lastBeepMs = 0;
    this.distractionCount = 0;
    this.audioCtx = null;

    this.baseline = null;
    this.calibSamples = [];
    this.smoothOffsetX = 0;
    this.smoothOffsetY = 0;
    this.prevLumGrid = null;
    this.smoothBox = null;
    this.smoothLeftEye = null;
    this.smoothRightEye = null;
    this.externalAlertUntil = 0;
    this.externalAlertText = "";

    // Optional AI object detection (COCO-SSD) when online
    this.cocoModel = null;
    this.cocoDetections = [];
    this.lastCocoRunMs = 0;
    this.cocoBusy = false;
  }

  recalibrate() {
    this.baseline = null;
    this.calibSamples = [];
    this.awayStartMs = null;
    this.smoothOffsetX = 0;
    this.smoothOffsetY = 0;
    this._clearAlertVisuals();
  }

  setSimulatedMode(enabled) {
    this.useSim = Boolean(enabled);
  }

  setSoundEnabled(enabled) {
    this.soundEnabled = Boolean(enabled);
  }

  start(enableAiObjectModel = false) {
    if (this.running) return;
    this.running = true;
    this.timerId = setInterval(() => this._tick(), 110);
    if (enableAiObjectModel) {
      this._tryLoadCocoSsd();
    }
  }

  stop() {
    this.running = false;
    if (this.timerId) {
      clearInterval(this.timerId);
      this.timerId = null;
    }
    this._clearAlertVisuals();
  }

  triggerExternalAlert(label, urgent = true) {
    this.externalAlertText = label;
    this.externalAlertUntil = Date.now() + 3200;
    this._showAlertVisuals(label, urgent);
    this._playBeep(urgent);
  }

  _tryLoadCocoSsd() {
    if (this.cocoModel || this.useSim) return;
    const loadScript = (src) =>
      new Promise((resolve, reject) => {
        if (document.querySelector(`script[src="${src}"]`)) {
          resolve();
          return;
        }
        const s = document.createElement("script");
        s.src = src;
        s.async = true;
        s.onload = resolve;
        s.onerror = reject;
        document.head.appendChild(s);
      });

    // Silently attempt optional TFJS + COCO-SSD load; offline heuristics always work without it
    loadScript("https://cdn.jsdelivr.net/npm/@tensorflow/tfjs@4.22.0/dist/tf.min.js")
      .then(() => loadScript("https://cdn.jsdelivr.net/npm/@tensorflow-models/coco-ssd@2.2.3/dist/coco-ssd.min.js"))
      .then(() => (window.cocoSsd ? window.cocoSsd.load() : null))
      .then((model) => {
        if (model) this.cocoModel = model;
      })
      .catch(() => {
        // Offline or CDN blocked — built-in pixel heuristics continue uninterrupted
      });
  }

  _playBeep(urgent = false) {
    if (!this.soundEnabled) return;
    const now = Date.now();
    if (now - this.lastBeepMs < 1800) return;
    this.lastBeepMs = now;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      if (!this.audioCtx) this.audioCtx = new AudioCtx();
      if (this.audioCtx.state === "suspended") {
        this.audioCtx.resume().catch(() => {});
      }

      const playTone = (freq, startOffset, dur) => {
        const osc = this.audioCtx.createOscillator();
        const gain = this.audioCtx.createGain();
        osc.type = urgent ? "triangle" : "sine";
        osc.frequency.setValueAtTime(freq, this.audioCtx.currentTime + startOffset);
        gain.gain.setValueAtTime(0.08, this.audioCtx.currentTime + startOffset);
        gain.gain.exponentialRampToValueAtTime(0.001, this.audioCtx.currentTime + startOffset + dur);
        osc.connect(gain);
        gain.connect(this.audioCtx.destination);
        osc.start(this.audioCtx.currentTime + startOffset);
        osc.stop(this.audioCtx.currentTime + startOffset + dur);
      };

      playTone(urgent ? 880 : 740, 0, 0.16);
      if (urgent) {
        playTone(660, 0.18, 0.18);
      }
    } catch {
      // Ignore autoplay audio restrictions
    }
  }

  _lerp(prev, next, alpha = 0.45) {
    if (!prev) return next;
    return prev.map((v, i) => v * (1 - alpha) + next[i] * alpha);
  }

  _emitViolation(eventType, severity, message, details = {}, cooldownMs = 6000) {
    const now = Date.now();
    const last = this.lastViolationByType.get(eventType) || 0;
    if (now - last < cooldownMs) return;
    this.lastViolationByType.set(eventType, now);
    if (this.onViolation) {
      this.onViolation({ eventType, severity, message, details });
    }
  }

  _countHorizontalSkinClusters(skinCols, w) {
    const active = skinCols.map((cnt) => cnt > 12);
    const clusters = [];
    let inCluster = false;
    let start = 0;
    for (let x = 0; x < w; x++) {
      if (active[x] && !inCluster) {
        inCluster = true;
        start = x;
      } else if (!active[x] && inCluster) {
        inCluster = false;
        if (x - start >= 9) clusters.push([start, x]);
      }
    }
    if (inCluster && w - start >= 9) clusters.push([start, w]);
    for (let i = 0; i < clusters.length - 1; i++) {
      if (clusters[i + 1][0] - clusters[i][1] >= 16) {
        return 2;
      }
    }
    return clusters.length > 0 ? 1 : 0;
  }

  _analyzeFrame() {
    const w = this.workCanvas.width;
    const h = this.workCanvas.height;

    if (this.useSim && this.simCanvasEl) {
      this.workCtx.drawImage(this.simCanvasEl, 0, 0, w, h);
    } else if (this.videoEl && this.videoEl.readyState >= 2) {
      this.workCtx.drawImage(this.videoEl, 0, 0, w, h);
    } else {
      return null;
    }

    const { data } = this.workCtx.getImageData(0, 0, w, h);
    let sumLum = 0;
    let sumSq = 0;
    const skinPoints = [];
    const skinCols = new Int32Array(w);
    const lumGrid = new Float32Array(w * h);

    for (let y = 0; y < h; y++) {
      for (let x = 0; x < w; x++) {
        const idx = (y * w + x) * 4;
        const r = data[idx];
        const g = data[idx + 1];
        const b = data[idx + 2];
        const lum = 0.299 * r + 0.587 * g + 0.114 * b;
        lumGrid[y * w + x] = lum;
        sumLum += lum;
        sumSq += lum * lum;

        if (y >= 4 && y <= h - 4 && lum > 45) {
          const cb = 128 - 0.168736 * r - 0.331264 * g + 0.5 * b;
          const cr = 128 + 0.5 * r - 0.418688 * g - 0.081312 * b;
          if (cb >= 77 && cb <= 127 && cr >= 133 && cr <= 173) {
            skinPoints.push([x, y]);
            skinCols[x] += 1;
          }
        }
      }
    }

    const total = w * h;
    const meanLum = sumLum / total;
    const stdLum = Math.sqrt(Math.max(0, sumSq / total - meanLum * meanLum));

    if (meanLum < 20 || stdLum < 8) {
      this.prevLumGrid = lumGrid;
      return { status: "obscured", alertText: "CAMERA COVERED / TOO DARK", box: null, urgent: true };
    }

    if (skinPoints.length / total < 0.024) {
      this.prevLumGrid = lumGrid;
      return { status: "absent", alertText: "FACE NOT VISIBLE — RETURN TO SCREEN", box: null, urgent: true };
    }

    let minX = w, maxX = 0, minY = h, maxY = 0, sumX = 0, sumY = 0;
    for (const [x, y] of skinPoints) {
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
      sumX += x;
      sumY += y;
    }

    const box = [
      minX / w,
      minY / h,
      Math.max(0.12, (maxX - minX) / w),
      Math.max(0.16, (maxY - minY) / h),
    ];

    const skinClusters = this._countHorizontalSkinClusters(skinCols, w);

    // Check bright screen / book material outside face region (lower/mid zones)
    let brightCount = 0;
    let brightAreaTotal = 0;
    let brightMinX = w, brightMaxX = 0, brightMinY = h, brightMaxY = 0;
    for (let y = Math.floor(h * 0.28); y < h; y++) {
      for (let x = 0; x < w; x++) {
        const insideFace = x >= minX - 6 && x <= maxX + 6 && y >= minY - 6 && y <= maxY + 6;
        if (insideFace) continue;
        brightAreaTotal += 1;
        if (lumGrid[y * w + x] > 224) {
          brightCount += 1;
          if (x < brightMinX) brightMinX = x;
          if (x > brightMaxX) brightMaxX = x;
          if (y < brightMinY) brightMinY = y;
          if (y > brightMaxY) brightMaxY = y;
        }
      }
    }
    const materialGlow = brightAreaTotal > 150 && brightCount / brightAreaTotal >= 0.075;
    const materialBox = materialGlow
      ? [brightMinX / w, brightMinY / h, Math.max(0.08, (brightMaxX - brightMinX) / w), Math.max(0.08, (brightMaxY - brightMinY) / h)]
      : null;

    // Background intrusion motion outside expanded face box
    let intrusionDetected = false;
    if (this.prevLumGrid) {
      let moved = 0;
      let outer = 0;
      for (let y = 0; y < h; y++) {
        for (let x = 0; x < w; x++) {
          const inSafeBody = x >= minX - 16 && x <= maxX + 16 && y >= minY - 12 && y <= maxY + 26;
          if (inSafeBody) continue;
          outer += 1;
          if (Math.abs(lumGrid[y * w + x] - this.prevLumGrid[y * w + x]) > 28) {
            moved += 1;
          }
        }
      }
      if (outer > 200 && moved / outer >= 0.13) {
        intrusionDetected = true;
      }
    }
    this.prevLumGrid = lumGrid;

    // Eye landmark detection inside upper face band
    const eyeYStart = Math.max(0, Math.floor(minY + (maxY - minY) * 0.24));
    const eyeYEnd = Math.min(h - 1, Math.floor(minY + (maxY - minY) * 0.48));
    const midX = Math.floor((minX + maxX) / 2);

    const findEyeDarkest = (xStart, xEnd, fallbackX) => {
      let bestX = fallbackX;
      let bestY = (eyeYStart + eyeYEnd) / 2;
      let minVal = 999;
      for (let y = eyeYStart; y <= eyeYEnd; y++) {
        for (let x = Math.max(0, xStart); x <= Math.min(w - 1, xEnd); x++) {
          const val = lumGrid[y * w + x];
          if (val < minVal) {
            minVal = val;
            bestX = x;
            bestY = y;
          }
        }
      }
      return [bestX / w, bestY / h];
    };

    const leftEye = findEyeDarkest(
      Math.floor(minX + (maxX - minX) * 0.18),
      Math.max(minX + 2, midX - 2),
      minX + (maxX - minX) * 0.33
    );
    const rightEye = findEyeDarkest(
      Math.min(maxX - 2, midX + 2),
      Math.floor(minX + (maxX - minX) * 0.82),
      minX + (maxX - minX) * 0.67
    );

    const cx = sumX / skinPoints.length / w;
    const cy = sumY / skinPoints.length / h;
    const offsetX = cx - 0.5;
    const offsetY = cy - 0.5;

    let status = "centered";
    let alertText = "";
    let urgent = false;

    // Check optional COCO-SSD AI detections (cell phone / book / multiple persons)
    this._scheduleCocoDetection();
    const cocoPersons = this.cocoDetections.filter((d) => d.class === "person").length;
    const cocoObjects = this.cocoDetections.filter((d) => ["cell phone", "book", "laptop"].includes(d.class));

    if (skinClusters >= 2 || cocoPersons >= 2) {
      status = "multiple_people";
      alertText = "MULTIPLE PEOPLE DETECTED — HELPER ALERT";
      urgent = true;
      this._emitViolation("MULTIPLE_FACES", "high", "Multiple people detected in camera view");
    } else if (cocoObjects.length > 0) {
      const itemNames = [...new Set(cocoObjects.map((o) => o.class))].join(", ");
      status = "material_detected";
      alertText = `PROHIBITED ITEM DETECTED (${itemNames.toUpperCase()})`;
      urgent = true;
      this._emitViolation("PHONE_OR_MATERIAL_DETECTED", "high", `Detected unauthorized material: ${itemNames}`);
    } else if (intrusionDetected) {
      status = "person_intrusion";
      alertText = "MOVEMENT / INTRUSION BEHIND CANDIDATE";
      urgent = true;
      this._emitViolation("PERSON_INTRUSION", "high", "Background intrusion or helper movement detected");
    } else if (materialGlow) {
      status = "material_detected";
      alertText = "PHONE SCREEN OR STUDY MATERIAL GLARE DETECTED";
      urgent = true;
      this._emitViolation("PHONE_OR_MATERIAL_DETECTED", "high", "Bright phone screen or book material detected in frame");
    } else if (offsetX < -0.18) {
      status = "looking_left";
      alertText = "LOOKING LEFT — FACE LAPTOP SCREEN";
    } else if (offsetX > 0.18) {
      status = "looking_right";
      alertText = "LOOKING RIGHT — FACE LAPTOP SCREEN";
    } else if (offsetY < -0.22) {
      status = "looking_up";
      alertText = "LOOKING UP — FOCUS ON EXAM";
    } else if (offsetY > 0.22) {
      status = "looking_down";
      alertText = "LOOKING DOWN — POSSIBLE PHONE / BOOK";
    }

    return {
      status,
      alertText,
      urgent,
      box,
      materialBox,
      leftEye,
      rightEye,
      offsetX,
      offsetY,
    };
  }

  _scheduleCocoDetection() {
    if (!this.cocoModel || this.cocoBusy || this.useSim) return;
    if (!this.videoEl || this.videoEl.readyState < 2) return;
    const now = Date.now();
    if (now - this.lastCocoRunMs < 1800) return;

    this.lastCocoRunMs = now;
    this.cocoBusy = true;
    this.cocoModel
      .detect(this.videoEl, 6, 0.45)
      .then((preds) => {
        this.cocoDetections = preds || [];
      })
      .catch(() => {})
      .finally(() => {
        this.cocoBusy = false;
      });
  }

  _drawLines(result) {
    const canvas = this.overlayCanvasEl;
    const ctx = this.overlayCtx;
    const cw = canvas.width;
    const ch = canvas.height;
    ctx.clearRect(0, 0, cw, ch);

    const isAlert = result && result.status !== "centered";
    const strokeColor = isAlert ? "#ef4444" : "#22c55e";
    const guideColor = isAlert ? "rgba(239, 68, 68, 0.55)" : "rgba(34, 197, 94, 0.45)";

    // Safe Laptop Target Box & Crosshair Lines
    ctx.save();
    ctx.strokeStyle = guideColor;
    ctx.lineWidth = 1.2;
    ctx.setLineDash([5, 4]);
    ctx.strokeRect(cw * 0.26, ch * 0.14, cw * 0.48, ch * 0.72);
    ctx.beginPath();
    ctx.moveTo(cw * 0.5, ch * 0.14);
    ctx.lineTo(cw * 0.5, ch * 0.86);
    ctx.moveTo(cw * 0.26, ch * 0.5);
    ctx.lineTo(cw * 0.74, ch * 0.5);
    ctx.stroke();
    ctx.restore();

    // Draw suspected bright phone/book box if detected
    if (result?.materialBox) {
      const [mx, my, mw, mh] = result.materialBox;
      ctx.save();
      ctx.strokeStyle = "#f97316";
      ctx.lineWidth = 2;
      ctx.setLineDash([4, 3]);
      ctx.strokeRect(mx * cw, my * ch, mw * cw, mh * ch);
      ctx.fillStyle = "#f97316";
      ctx.font = "bold 10px sans-serif";
      ctx.fillText("MATERIAL/PHONE?", mx * cw + 3, Math.max(12, my * ch - 3));
      ctx.restore();
    }

    // Draw AI COCO-SSD detections if loaded
    if (this.cocoDetections.length > 0 && this.videoEl?.videoWidth) {
      const sx = cw / this.videoEl.videoWidth;
      const sy = ch / this.videoEl.videoHeight;
      ctx.save();
      this.cocoDetections.forEach((det) => {
        if (!["cell phone", "book", "laptop", "person"].includes(det.class)) return;
        const [dx, dy, dw, dh] = det.bbox;
        ctx.strokeStyle = det.class === "person" ? "#38bdf8" : "#ef4444";
        ctx.lineWidth = 2;
        ctx.strokeRect(dx * sx, dy * sy, dw * sx, dh * sy);
        ctx.fillStyle = det.class === "person" ? "#0284c7" : "#dc2626";
        ctx.font = "bold 10px sans-serif";
        ctx.fillText(`${det.class.toUpperCase()} ${Math.round(det.score * 100)}%`, dx * sx + 3, Math.max(12, dy * sy - 4));
      });
      ctx.restore();
    }

    if (!result || !result.box) {
      this.smoothBox = null;
      this.smoothLeftEye = null;
      this.smoothRightEye = null;
      return;
    }

    this.smoothBox = this._lerp(this.smoothBox, result.box);
    this.smoothLeftEye = this._lerp(this.smoothLeftEye, result.leftEye);
    this.smoothRightEye = this._lerp(this.smoothRightEye, result.rightEye);

    const [bx, by, bw, bh] = this.smoothBox;
    const x = bx * cw;
    const y = by * ch;
    const w = bw * cw;
    const h = bh * ch;

    // Face Bounding Corner Lines
    ctx.save();
    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = 2.2;
    const corner = Math.min(18, w * 0.22, h * 0.22);
    ctx.beginPath();
    ctx.moveTo(x, y + corner); ctx.lineTo(x, y); ctx.lineTo(x + corner, y);
    ctx.moveTo(x + w - corner, y); ctx.lineTo(x + w, y); ctx.lineTo(x + w, y + corner);
    ctx.moveTo(x, y + h - corner); ctx.lineTo(x, y + h); ctx.lineTo(x + corner, y + h);
    ctx.moveTo(x + w - corner, y + h); ctx.lineTo(x + w, y + h); ctx.lineTo(x + w, y + h - corner);
    ctx.stroke();

    // Eye circles, inter-ocular line, and gaze lines
    const lx = this.smoothLeftEye[0] * cw;
    const ly = this.smoothLeftEye[1] * ch;
    const rx = this.smoothRightEye[0] * cw;
    const ry = this.smoothRightEye[1] * ch;

    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(lx, ly);
    ctx.lineTo(rx, ry);
    ctx.stroke();

    [
      [lx, ly],
      [rx, ry],
    ].forEach(([ex, ey]) => {
      ctx.beginPath();
      ctx.arc(ex, ey, 6, 0, Math.PI * 2);
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = 1.8;
      ctx.stroke();

      const vecX = result.offsetX * 140;
      const vecY = result.offsetY * 110;
      ctx.beginPath();
      ctx.moveTo(ex, ey);
      ctx.lineTo(ex + vecX, ey + vecY);
      ctx.strokeStyle = isAlert ? "#facc15" : "#22c55e";
      ctx.lineWidth = 2;
      ctx.stroke();
    });

    const midEyeX = (lx + rx) / 2;
    const midEyeY = (ly + ry) / 2;
    ctx.beginPath();
    ctx.moveTo(midEyeX, midEyeY);
    ctx.lineTo(midEyeX, y + h * 0.72);
    ctx.strokeStyle = "rgba(56, 189, 248, 0.75)";
    ctx.lineWidth = 1.4;
    ctx.stroke();

    ctx.restore();
  }

  _showAlertVisuals(text, urgent = false) {
    if (this.webcamBoxEl) {
      this.webcamBoxEl.classList.add("alert-blink");
    }
    if (this.topbarEl && urgent) {
      this.topbarEl.classList.add("topbar-blink-alert");
    }
    if (this.alertBannerEl) {
      this.alertBannerEl.textContent = `⚠ ${text}`;
      this.alertBannerEl.classList.remove("hidden");
    }
  }

  _clearAlertVisuals() {
    if (this.webcamBoxEl) {
      this.webcamBoxEl.classList.remove("alert-blink");
    }
    if (this.topbarEl) {
      this.topbarEl.classList.remove("topbar-blink-alert");
    }
    if (this.alertBannerEl) {
      this.alertBannerEl.classList.add("hidden");
      this.alertBannerEl.textContent = "";
    }
  }

  _tick() {
    if (!this.running) return;
    const result = this._analyzeFrame();
    if (!result) return;

    this._drawLines(result);

    const now = Date.now();
    const isExternalActive = now < this.externalAlertUntil;
    const isDistracted = result.status !== "centered";

    if (isDistracted) {
      if (!this.awayStartMs) this.awayStartMs = now;
      const awaySeconds = (now - this.awayStartMs) / 1000;
      const isGazeDir = ["looking_left", "looking_right", "looking_up", "looking_down", "absent"].includes(result.status);
      const exceededLimit = isGazeDir && awaySeconds >= this.maxAwaySeconds;

      const bannerMsg = exceededLimit
        ? `ERROR: ${result.alertText} (${awaySeconds.toFixed(1)}s > ${this.maxAwaySeconds}s LIMIT!)`
        : isGazeDir
          ? `${result.alertText} (${awaySeconds.toFixed(1)}s / ${this.maxAwaySeconds}s)`
          : result.alertText;

      this._showAlertVisuals(bannerMsg, result.urgent || exceededLimit);
      if (result.urgent || exceededLimit || awaySeconds >= 0.9) {
        this._playBeep(result.urgent || exceededLimit);
      }

      if (exceededLimit && now - this.lastTimeoutLoggedMs >= 10000) {
        this.lastTimeoutLoggedMs = now;
        if (this.onTimeoutError) {
          this.onTimeoutError({
            status: result.status,
            durationSeconds: Number(awaySeconds.toFixed(1)),
            message: `ERROR: Candidate looked away (${result.status.replaceAll("_", " ")}) beyond ${this.maxAwaySeconds}s limit (${awaySeconds.toFixed(1)}s)`,
          });
        }
      } else if (isGazeDir && awaySeconds >= 2.0 && now - this.lastAlertLoggedMs >= 5500) {
        this.lastAlertLoggedMs = now;
        this.distractionCount += 1;
        if (this.onDistraction) {
          this.onDistraction({
            status: result.status,
            durationSeconds: Number(awaySeconds.toFixed(1)),
            message: `${result.alertText} (${awaySeconds.toFixed(1)}s)`,
            distractionCount: this.distractionCount,
          });
        }
      }
    } else if (isExternalActive) {
      this._showAlertVisuals(this.externalAlertText, true);
    } else {
      this.awayStartMs = null;
      this._clearAlertVisuals();
    }

    if (this.onStateChange && result.status !== this.lastStatus) {
      this.lastStatus = result.status;
      this.onStateChange(result);
    }

    this.totalTicks += 1;
    if (!isDistracted) this.focusedTicks += 1;
    if (this.onTelemetry) {
      this.onTelemetry({
        status: result.status,
        offsetX: result.offsetX || 0,
        offsetY: result.offsetY || 0,
        focusPercent: Math.round((this.focusedTicks / this.totalTicks) * 100),
      });
    }
  }
}

export class AudioDisturbanceMonitor {
  constructor({ meterFillEl = null, meterLabelEl = null, onDisturbance = null }) {
    this.meterFillEl = meterFillEl;
    this.meterLabelEl = meterLabelEl;
    this.onDisturbance = onDisturbance;
    this.audioCtx = null;
    this.analyser = null;
    this.dataArray = null;
    this.timerId = null;
    this.loudStartMs = null;
    this.lastTriggeredMs = 0;
  }

  start(stream) {
    const audioTracks = stream ? stream.getAudioTracks() : [];
    if (audioTracks.length === 0) {
      if (this.meterLabelEl) this.meterLabelEl.textContent = "Mic N/A";
      return false;
    }

    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return false;
      this.audioCtx = new AudioCtx();
      const source = this.audioCtx.createMediaStreamSource(stream);
      this.analyser = this.audioCtx.createAnalyser();
      this.analyser.fftSize = 512;
      source.connect(this.analyser);
      this.dataArray = new Uint8Array(this.analyser.frequencyBinCount);
      if (this.meterLabelEl) this.meterLabelEl.textContent = "Quiet";
      this.timerId = setInterval(() => this._sample(), 140);
      return true;
    } catch {
      if (this.meterLabelEl) this.meterLabelEl.textContent = "Mic Blocked";
      return false;
    }
  }

  stop() {
    if (this.timerId) {
      clearInterval(this.timerId);
      this.timerId = null;
    }
    if (this.audioCtx) {
      this.audioCtx.close().catch(() => {});
      this.audioCtx = null;
    }
  }

  _sample() {
    if (!this.analyser || !this.dataArray) return;
    this.analyser.getByteTimeDomainData(this.dataArray);
    let sumSq = 0;
    for (let i = 0; i < this.dataArray.length; i++) {
      const norm = (this.dataArray[i] - 128) / 128;
      sumSq += norm * norm;
    }
    const rms = Math.sqrt(sumSq / this.dataArray.length);
    const pct = Math.min(100, Math.round(rms * 320));

    if (this.meterFillEl) {
      this.meterFillEl.style.width = `${pct}%`;
      this.meterFillEl.style.backgroundColor = pct > 38 ? "#ef4444" : pct > 22 ? "#f59e0b" : "#22c55e";
    }

    const now = Date.now();
    if (pct > 38) {
      if (!this.loudStartMs) this.loudStartMs = now;
      if (this.meterLabelEl) this.meterLabelEl.textContent = "Noise!";
      if (now - this.loudStartMs >= 550 && now - this.lastTriggeredMs >= 6500) {
        this.lastTriggeredMs = now;
        if (this.onDisturbance) {
          this.onDisturbance(pct);
        }
      }
    } else {
      this.loudStartMs = null;
      if (this.meterLabelEl) this.meterLabelEl.textContent = pct > 20 ? "Low sound" : "Quiet";
    }
  }
}
