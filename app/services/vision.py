from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Lock
import time

import numpy as np
from PIL import Image, ImageOps

from app.config import settings

try:
    import cv2  # type: ignore
except Exception:  # pragma: no cover - optional dependency
    cv2 = None


@dataclass(frozen=True)
class VisionResult:
    face_detected: bool
    face_count: int
    face_box: list[float] | None
    left_eye: list[float] | None
    right_eye: list[float] | None
    gaze_status: str
    gaze_offset_x: float
    gaze_offset_y: float
    brightness: float
    contrast_std: float
    motion_score: float
    is_dark_or_covered: bool
    material_suspected: bool
    intrusion_detected: bool
    identity_similarity: float
    is_flagged: bool
    flags: list[str]
    summary: str


class FrameAnalyzer:
    """Analyzes periodic webcam snapshots for presence, camera occlusion, gaze offset, and motion."""

    def __init__(self) -> None:
        self._prev_frames: dict[str, np.ndarray] = {}
        self._baselines: dict[str, np.ndarray] = {}
        self._lock = Lock()
        self._cascade = self._load_cascade()

    @staticmethod
    def _load_cascade():
        if cv2 is None:
            return None
        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if cascade_path.exists():
            return cv2.CascadeClassifier(str(cascade_path))
        return None

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            self._prev_frames.pop(session_id, None)
            self._baselines.pop(session_id, None)

    def analyze(self, session_id: str, image_bytes: bytes) -> VisionResult:
        with Image.open(BytesIO(image_bytes)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            small = img.resize((160, 120), Image.Resampling.BILINEAR)
            rgb = np.asarray(small, dtype=np.float32)

        # Standard Rec.601 luminance
        gray = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
        brightness = float(np.mean(gray))
        contrast_std = float(np.std(gray))
        is_dark_or_covered = (
            brightness < settings.dark_frame_threshold
            or contrast_std < settings.covered_std_threshold
        )

        motion_score, prev_gray = self._compute_motion(session_id, gray)

        flags: list[str] = []
        if is_dark_or_covered:
            flags.append("CAMERA_COVERED")
            return VisionResult(
                face_detected=False,
                face_count=0,
                face_box=None,
                left_eye=None,
                right_eye=None,
                gaze_status="obscured",
                gaze_offset_x=0.0,
                gaze_offset_y=0.0,
                brightness=round(brightness, 2),
                contrast_std=round(contrast_std, 2),
                motion_score=round(motion_score, 2),
                is_dark_or_covered=True,
                material_suspected=False,
                intrusion_detected=False,
                identity_similarity=0.0,
                is_flagged=True,
                flags=flags,
                summary="Camera appears covered or room is too dark",
            )

        face_count, offset_x, offset_y, face_box, left_eye, right_eye = self._detect_faces(rgb, gray)
        face_detected = face_count >= 1
        identity_similarity = 1.0

        if face_count == 0:
            flags.append("NO_FACE_DETECTED")
            gaze_status = "absent"
            identity_similarity = 0.0
        elif face_count > 1:
            flags.append("MULTIPLE_FACES")
            gaze_status = "multiple_people"
        else:
            gaze_status = self._classify_gaze(offset_x, offset_y)
            if gaze_status != "centered":
                flags.append("GAZE_AWAY")
            identity_similarity = self._check_identity_similarity(session_id, rgb, face_box)
            if identity_similarity < 0.78:
                flags.append("FACE_MISMATCH")

        material_suspected = self._detect_bright_material_or_phone(gray, face_box)
        if material_suspected:
            flags.append("PHONE_OR_MATERIAL_DETECTED")

        intrusion_detected = self._detect_background_intrusion(prev_gray, gray, face_box)
        if intrusion_detected and "MULTIPLE_FACES" not in flags:
            flags.append("PERSON_INTRUSION")

        if motion_score >= settings.motion_spike_threshold:
            flags.append("SUDDEN_MOVEMENT")

        is_flagged = len(flags) > 0
        summary = self._build_summary(flags, gaze_status, face_count)

        return VisionResult(
            face_detected=face_detected,
            face_count=face_count,
            face_box=face_box,
            left_eye=left_eye,
            right_eye=right_eye,
            gaze_status=gaze_status,
            gaze_offset_x=round(offset_x, 3),
            gaze_offset_y=round(offset_y, 3),
            brightness=round(brightness, 2),
            contrast_std=round(contrast_std, 2),
            motion_score=round(motion_score, 2),
            is_dark_or_covered=False,
            material_suspected=material_suspected,
            intrusion_detected=intrusion_detected,
            identity_similarity=round(identity_similarity, 3),
            is_flagged=is_flagged,
            flags=flags,
            summary=summary,
        )

    def _check_identity_similarity(
        self,
        session_id: str,
        rgb: np.ndarray,
        face_box: list[float] | None,
    ) -> float:
        if face_box is None:
            return 1.0
        h, w, _ = rgb.shape
        fx, fy, fw, fh = face_box
        x0 = max(0, int(fx * w))
        x1 = min(w, max(x0 + 4, int((fx + fw) * w)))
        y0 = max(0, int(fy * h))
        y1 = min(h, max(y0 + 4, int((fy + fh) * h)))
        crop = rgb[y0:y1, x0:x1]
        if crop.size == 0:
            return 1.0

        # 8-bin normalized RGB channel histograms (24 dims) + aspect ratio (1 dim)
        hist_parts = []
        for ch in range(3):
            hist, _ = np.histogram(crop[:, :, ch], bins=8, range=(0, 256))
            hist_parts.append(hist.astype(np.float32))
        vec = np.concatenate(hist_parts)
        norm = float(np.linalg.norm(vec))
        if norm <= 1e-6:
            return 1.0
        vec = vec / norm

        with self._lock:
            baseline = self._baselines.get(session_id)
            if baseline is None:
                self._baselines[session_id] = vec
                return 1.0
        return float(np.clip(np.dot(baseline, vec), 0.0, 1.0))

    def _compute_motion(self, session_id: str, gray: np.ndarray) -> tuple[float, np.ndarray | None]:
        with self._lock:
            prev = self._prev_frames.get(session_id)
            self._prev_frames[session_id] = gray
        if prev is None:
            return 0.0, None
        return float(np.mean(np.abs(gray - prev))), prev

    @staticmethod
    def _detect_bright_material_or_phone(gray: np.ndarray, face_box: list[float] | None) -> bool:
        """Detect bright rectangular screen glare or white book/paper pages outside the face box."""
        h, w = gray.shape
        mask = np.ones((h, w), dtype=bool)
        # Ignore top bright ceiling lights; focus on lower/mid work area
        mask[: int(h * 0.28), :] = False
        if face_box is not None:
            fx, fy, fw, fh = face_box
            x0 = max(0, int((fx - 0.05) * w))
            x1 = min(w, int((fx + fw + 0.05) * w))
            y0 = max(0, int((fy - 0.05) * h))
            y1 = min(h, int((fy + fh + 0.05) * h))
            mask[y0:y1, x0:x1] = False

        region_pixels = int(np.sum(mask))
        if region_pixels < 200:
            return False

        # Bright screen/page glow (> 222) covering a noticeable patch outside the face
        bright_patch = (gray > 222.0) & mask
        bright_fraction = float(np.sum(bright_patch)) / region_pixels
        return bright_fraction >= 0.065

    @staticmethod
    def _detect_background_intrusion(
        prev_gray: np.ndarray | None,
        gray: np.ndarray,
        face_box: list[float] | None,
    ) -> bool:
        """Detect strong movement outside the candidate's face region (someone approaching/helping)."""
        if prev_gray is None or face_box is None:
            return False
        h, w = gray.shape
        outer_mask = np.ones((h, w), dtype=bool)
        fx, fy, fw, fh = face_box
        x0 = max(0, int((fx - 0.14) * w))
        x1 = min(w, int((fx + fw + 0.14) * w))
        y0 = max(0, int((fy - 0.12) * h))
        y1 = min(h, int((fy + fh + 0.25) * h))
        outer_mask[y0:y1, x0:x1] = False

        outer_count = int(np.sum(outer_mask))
        if outer_count < 300:
            return False

        diff = np.abs(gray - prev_gray)
        moved_fraction = float(np.sum((diff > 28.0) & outer_mask)) / outer_count
        return moved_fraction >= 0.12

    def _detect_faces(
        self, rgb: np.ndarray, gray: np.ndarray
    ) -> tuple[int, float, float, list[float] | None, list[float] | None, list[float] | None]:
        if self._cascade is not None and cv2 is not None:
            gray_u8 = np.clip(gray, 0, 255).astype(np.uint8)
            faces = self._cascade.detectMultiScale(
                gray_u8, scaleFactor=1.15, minNeighbors=4, minSize=(24, 24)
            )
            if len(faces) > 0:
                x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
                cx = (x + w / 2.0) / 160.0
                cy = (y + h / 2.0) / 120.0
                box = [round(x / 160.0, 3), round(y / 120.0, 3), round(w / 160.0, 3), round(h / 120.0, 3)]
                left_eye = [round((x + w * 0.34) / 160.0, 3), round((y + h * 0.38) / 120.0, 3)]
                right_eye = [round((x + w * 0.66) / 160.0, 3), round((y + h * 0.38) / 120.0, 3)]
                return len(faces), cx - 0.5, cy - 0.5, box, left_eye, right_eye
            return 0, 0.0, 0.0, None, None, None

        # Pure NumPy YCbCr skin-chrominance heuristic fallback
        r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
        cb = 128.0 - 0.168736 * r - 0.331264 * g + 0.5 * b
        cr = 128.0 + 0.5 * r - 0.418688 * g - 0.081312 * b
        skin_mask = (gray > 45.0) & (cb >= 77.0) & (cb <= 127.0) & (cr >= 133.0) & (cr <= 173.0)

        # Restrict to plausible upper/middle camera area
        skin_mask[:6, :] = False
        skin_mask[-6:, :] = False

        skin_fraction = float(np.mean(skin_mask))
        if skin_fraction < 0.025:
            return 0, 0.0, 0.0, None, None, None

        # Check horizontal projection for two clearly separated face-sized clusters
        col_density = np.mean(skin_mask, axis=0)
        face_count = self._count_horizontal_clusters(col_density)

        ys, xs = np.nonzero(skin_mask)
        cx = float(np.mean(xs)) / 160.0
        cy = float(np.mean(ys)) / 120.0
        min_x, max_x = int(np.min(xs)), int(np.max(xs))
        min_y, max_y = int(np.min(ys)), int(np.max(ys))
        box = [
            round(min_x / 160.0, 3),
            round(min_y / 120.0, 3),
            round(max(1, max_x - min_x) / 160.0, 3),
            round(max(1, max_y - min_y) / 120.0, 3),
        ]
        eye_y = (min_y + (max_y - min_y) * 0.36) / 120.0
        left_eye = [round((min_x + (max_x - min_x) * 0.33) / 160.0, 3), round(eye_y, 3)]
        right_eye = [round((min_x + (max_x - min_x) * 0.67) / 160.0, 3), round(eye_y, 3)]
        return face_count, cx - 0.5, cy - 0.5, box, left_eye, right_eye

    @staticmethod
    def _count_horizontal_clusters(col_density: np.ndarray) -> int:
        active = col_density > 0.14
        clusters: list[tuple[int, int]] = []
        in_cluster = False
        start = 0
        for idx, flag in enumerate(active):
            if flag and not in_cluster:
                in_cluster = True
                start = idx
            elif not flag and in_cluster:
                in_cluster = False
                if idx - start >= 12:
                    clusters.append((start, idx))
        if in_cluster and len(active) - start >= 12:
            clusters.append((start, len(active)))

        if len(clusters) >= 2:
            # Ensure a real gap between clusters so a shadowed nose doesn't split one face
            for i in range(len(clusters) - 1):
                gap = clusters[i + 1][0] - clusters[i][1]
                if gap >= 22:
                    return 2
        return 1

    @staticmethod
    def _classify_gaze(offset_x: float, offset_y: float) -> str:
        tx = settings.gaze_offset_threshold
        ty = settings.gaze_offset_threshold + 0.05
        if offset_x < -tx:
            return "looking_left"
        if offset_x > tx:
            return "looking_right"
        if offset_y < -ty:
            return "looking_up"
        if offset_y > ty:
            return "looking_down"
        return "centered"

    @staticmethod
    def _build_summary(flags: list[str], gaze_status: str, face_count: int) -> str:
        if not flags:
            return "Candidate centered and attentive"
        parts: list[str] = []
        if "NO_FACE_DETECTED" in flags:
            parts.append("No face detected in frame")
        if "MULTIPLE_FACES" in flags:
            parts.append(f"Multiple faces detected ({face_count})")
        if "GAZE_AWAY" in flags:
            parts.append(f"Candidate gaze off-center ({gaze_status.replace('_', ' ')})")
        if "PHONE_OR_MATERIAL_DETECTED" in flags:
            parts.append("Possible phone, book, or bright material detected")
        if "PERSON_INTRUSION" in flags:
            parts.append("Background movement or helper intrusion detected")
        if "FACE_MISMATCH" in flags:
            parts.append("Biometric face mismatch detected")
        if "SUDDEN_MOVEMENT" in flags:
            parts.append("Sudden movement detected")
        return "; ".join(parts)


def save_snapshot(session_id: str, image_bytes: bytes, is_flagged: bool) -> str:
    session_dir = settings.snapshot_dir / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    suffix = "flag" if is_flagged else "ok"
    filename = f"{int(time.time() * 1000)}_{suffix}.jpg"
    target = session_dir / filename

    with Image.open(BytesIO(image_bytes)) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((640, 480), Image.Resampling.BILINEAR)
        img.save(target, format="JPEG", quality=78)

    return f"/snapshots/{session_id}/{filename}"


frame_analyzer = FrameAnalyzer()
