from __future__ import annotations

import asyncio
from io import BytesIO
import json
import os
import tempfile
import unittest
from urllib.parse import urlencode

from PIL import Image, ImageDraw


def _make_jpeg_bytes(mode: str) -> bytes:
    """Generate synthetic webcam test frames: 'centered_face', 'looking_left', 'dark', 'no_face', 'two_faces'."""
    if mode == "dark":
        img = Image.new("RGB", (320, 240), (4, 4, 4))
    else:
        img = Image.new("RGB", (320, 240), (45, 58, 78))
        draw = ImageDraw.Draw(img)
        skin = (224, 172, 139)
        if mode == "centered_face":
            draw.ellipse((115, 55, 205, 175), fill=skin)
        elif mode == "looking_left":
            draw.ellipse((18, 55, 98, 175), fill=skin)
        elif mode == "two_faces":
            draw.ellipse((28, 55, 108, 175), fill=skin)
            draw.ellipse((212, 55, 292, 175), fill=skin)
        elif mode == "phone_glare":
            draw.ellipse((115, 55, 205, 175), fill=skin)
            # Bright rectangular smartphone screen / white page outside face box
            draw.rectangle((18, 120, 96, 228), fill=(248, 250, 255))
        elif mode == "intrusion":
            draw.ellipse((115, 55, 205, 175), fill=skin)
            # Strong background movement block on outer left & right margins
            draw.rectangle((0, 0, 75, 240), fill=(210, 210, 210))
            draw.rectangle((245, 0, 320, 240), fill=(210, 210, 210))
        elif mode == "different_person":
            # Different candidate skin tone/lighting still within YCbCr skin gamut
            draw.ellipse((115, 55, 205, 175), fill=(138, 92, 70))
        elif mode == "no_face":
            draw.rectangle((40, 40, 280, 200), fill=(60, 120, 180))

    buf = BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _build_multipart_image(field_name: str, filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = "----EyeSightTestBoundary7MA4YWxkTrZu0gW"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: image/jpeg\r\n\r\n"
    ).encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("utf-8")
    return body, f"multipart/form-data; boundary={boundary}"


async def asgi_request(
    app,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    json_body: object | None = None,
    raw_body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    req_headers: list[tuple[bytes, bytes]] = []
    body = b""
    if json_body is not None:
        body = json.dumps(json_body).encode("utf-8")
        req_headers.append((b"content-type", b"application/json"))
    elif raw_body is not None:
        body = raw_body

    if headers:
        for k, v in headers.items():
            req_headers.append((k.lower().encode("ascii"), v.encode("ascii")))
    req_headers.append((b"content-length", str(len(body)).encode("ascii")))

    query_string = b""
    clean_path = path
    if "?" in path:
        clean_path, qs = path.split("?", 1)
        query_string = qs.encode("ascii")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": clean_path,
        "raw_path": clean_path.encode("ascii"),
        "query_string": query_string,
        "headers": req_headers,
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8000),
    }

    sent_body = False
    status_code = 500
    resp_headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def receive():
        nonlocal sent_body
        if not sent_body:
            sent_body = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal status_code, resp_headers
        if message["type"] == "http.response.start":
            status_code = message["status"]
            resp_headers = {k.decode("ascii").lower(): v.decode("ascii") for k, v in message.get("headers", [])}
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    await app(scope, receive, send)
    return status_code, resp_headers, b"".join(chunks)


class ProctoringSystemIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        os.environ["PROCTOR_DATA_DIR"] = cls._tmpdir.name
        os.environ["PROCTOR_PASSCODE"] = "test-pass-999"

        from app.database import init_db
        from app.main import app

        init_db()
        cls.app = app

    @classmethod
    def tearDownClass(cls) -> None:
        from app.database import engine

        engine.dispose()
        cls._tmpdir.cleanup()

    def request(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        json_body: object | None = None,
        raw_body: bytes | None = None,
    ) -> tuple[int, object]:
        status_code, resp_headers, body = asyncio.run(
            asgi_request(self.app, method, path, headers=headers, json_body=json_body, raw_body=raw_body)
        )
        ctype = resp_headers.get("content-type", "")
        parsed = json.loads(body.decode("utf-8")) if "application/json" in ctype else {"text": body.decode("utf-8", errors="ignore")}
        return status_code, parsed

    def _proctor_login(self) -> str:
        status_code, data = self.request("POST", "/api/proctor/login", json_body={"passcode": "test-pass-999"})
        self.assertEqual(status_code, 200)
        return data["token"]

    def test_frontend_pages_and_health(self) -> None:
        for path in ("/api/health", "/", "/exam", "/proctor", "/static/js/eye_tracker.js"):
            status_code, _ = self.request("GET", path)
            self.assertEqual(status_code, 200, f"Expected 200 on {path}")

    def test_student_exam_flow_and_scoring(self) -> None:
        ptoken = self._proctor_login()
        st_ex, created_exam = self.request(
            "POST",
            "/api/exams",
            headers={"Authorization": f"Bearer {ptoken}"},
            json_body={
                "title": "Shuffled Competitive Exam",
                "description": "Verifies per-candidate question/option shuffling",
                "duration_minutes": 15,
                "passing_score": 60,
                "shuffle_questions": True,
                "shuffle_options": True,
                "questions": [
                    {
                        "prompt": "Q1: Pick Alpha",
                        "options": ["Wrong 1", "Wrong 2", "Alpha", "Wrong 3"],
                        "correct_index": 2,
                        "points": 3,
                    },
                    {
                        "prompt": "Q2: Pick Beta",
                        "options": ["Wrong A", "Beta", "Wrong B", "Wrong C"],
                        "correct_index": 1,
                        "points": 3,
                    },
                ],
            },
        )
        self.assertEqual(st_ex, 201)
        exam_id = created_exam["id"]

        status_code, data = self.request(
            "POST",
            "/api/sessions/start",
            json_body={
                "exam_id": exam_id,
                "student_name": "Test Candidate",
                "student_email": "candidate@example.com",
                "student_identifier": "ID-101",
            },
        )
        self.assertEqual(status_code, 201)
        session_id = data["session_id"]
        token = data["session_token"]
        questions = data["exam"]["questions"]
        self.assertEqual(len(questions), 2)
        self.assertNotIn("correct_index", questions[0])

        headers = {"X-Session-Token": token}
        for idx, q in enumerate(questions):
            target_text = "Alpha" if "Pick Alpha" in q["prompt"] else "Beta"
            chosen = q["options"].index(target_text)
            st, _ = self.request(
                "PUT",
                f"/api/sessions/{session_id}/answers",
                headers=headers,
                json_body={"question_id": q["id"], "selected_index": chosen, "flagged_for_review": idx == 0},
            )
            self.assertEqual(st, 200)

        st, saved = self.request("GET", f"/api/sessions/{session_id}/answers", headers=headers)
        self.assertEqual(st, 200)
        self.assertEqual(len(saved), len(questions))

        st, sub = self.request("POST", f"/api/sessions/{session_id}/submit", headers=headers)
        self.assertEqual(st, 200)
        self.assertEqual(sub["status"], "submitted")
        self.assertEqual(sub["score_percent"], 100.0)
        self.assertTrue(sub["passed"])

    def test_vision_frame_analysis_and_browser_proctoring(self) -> None:
        _, exams = self.request("GET", "/api/exams")
        _, start_res = self.request(
            "POST",
            "/api/sessions/start",
            json_body={
                "exam_id": exams[0]["id"],
                "student_name": "Vision Check Student",
                "student_email": "vision@example.com",
            },
        )
        sid = start_res["session_id"]
        token = start_res["session_token"]

        def post_frame(mode: str) -> tuple[int, dict]:
            body, content_type = _build_multipart_image("file", "frame.jpg", _make_jpeg_bytes(mode))
            return self.request(
                "POST",
                f"/api/proctoring/sessions/{sid}/frame",
                headers={"X-Session-Token": token, "Content-Type": content_type},
                raw_body=body,
            )

        # 1. Browser tab switch and eye distraction events
        st, _ = self.request(
            "POST",
            f"/api/proctoring/sessions/{sid}/event",
            headers={"X-Session-Token": token},
            json_body={"event_type": "TAB_SWITCH", "severity": "medium", "message": "Switched tab"},
        )
        self.assertEqual(st, 200)

        st_eye, eye_ev = self.request(
            "POST",
            f"/api/proctoring/sessions/{sid}/event",
            headers={"X-Session-Token": token},
            json_body={
                "event_type": "EYE_DISTRACTION",
                "severity": "medium",
                "message": "Candidate eyes distracted away from laptop (2.5s)",
                "details": {"gaze_status": "looking_left", "duration_seconds": 2.5},
            },
        )
        self.assertEqual(st_eye, 200)
        self.assertEqual(eye_ev["event_type"], "EYE_DISTRACTION")

        # 2. Centered face -> not flagged, establishes biometric baseline
        st, j_ok = post_frame("centered_face")
        self.assertEqual(st, 200)
        self.assertTrue(j_ok["face_detected"])
        self.assertEqual(j_ok["gaze_status"], "centered")
        self.assertFalse(j_ok["is_flagged"])
        self.assertIsNotNone(j_ok["face_box"])
        self.assertIsNotNone(j_ok["left_eye"])
        self.assertIsNotNone(j_ok["right_eye"])
        self.assertEqual(j_ok["identity_similarity"], 1.0)

        # 3. Looking left -> GAZE_AWAY
        st, j_left = post_frame("looking_left")
        self.assertEqual(st, 200)
        self.assertEqual(j_left["gaze_status"], "looking_left")
        self.assertIn("GAZE_AWAY", j_left["flags"])

        # 4. No face -> NO_FACE_DETECTED
        st, j_none = post_frame("no_face")
        self.assertEqual(st, 200)
        self.assertIn("NO_FACE_DETECTED", j_none["flags"])

        # 5. Dark/covered camera -> CAMERA_COVERED
        st, j_dark = post_frame("dark")
        self.assertEqual(st, 200)
        self.assertTrue(j_dark["is_dark_or_covered"])
        self.assertIn("CAMERA_COVERED", j_dark["flags"])

        # 6. Two faces -> MULTIPLE_FACES (pushes cumulative risk to 100 -> auto-lock)
        st, j_two = post_frame("two_faces")
        self.assertEqual(st, 200)
        self.assertIn("MULTIPLE_FACES", j_two["flags"])
        self.assertTrue(j_two["auto_terminated"])

        ptoken = self._proctor_login()
        st, detail = self.request(
            "GET",
            f"/api/proctor/sessions/{sid}",
            headers={"Authorization": f"Bearer {ptoken}"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(detail["status"], "terminated")
        self.assertGreaterEqual(detail["risk_score"], 100)
        self.assertGreaterEqual(len(detail["snapshots"]), 3)
        self.assertGreaterEqual(len(detail["events"]), 7)

        st_rep, report = self.request(
            "GET",
            f"/api/proctor/sessions/{sid}/report",
            headers={"Authorization": f"Bearer {ptoken}"},
        )
        self.assertEqual(st_rep, 200)
        self.assertEqual(report["candidate"]["session_id"], sid)
        self.assertIn("violation_breakdown", report["integrity_audit"])

    def test_material_intrusion_and_biometric_mismatch(self) -> None:
        _, exams = self.request("GET", "/api/exams")
        _, start_res = self.request(
            "POST",
            "/api/sessions/start",
            json_body={
                "exam_id": exams[0]["id"],
                "student_name": "Biometric Student",
                "student_email": "bio@example.com",
            },
        )
        sid = start_res["session_id"]
        token = start_res["session_token"]

        def post_frame(mode: str) -> tuple[int, dict]:
            body, content_type = _build_multipart_image("file", "frame.jpg", _make_jpeg_bytes(mode))
            return self.request(
                "POST",
                f"/api/proctoring/sessions/{sid}/frame",
                headers={"X-Session-Token": token, "Content-Type": content_type},
                raw_body=body,
            )

        st, _ = post_frame("centered_face")
        self.assertEqual(st, 200)

        st, j_bio = post_frame("different_person")
        self.assertEqual(st, 200)
        self.assertLess(j_bio["identity_similarity"], 0.78)
        self.assertIn("FACE_MISMATCH", j_bio["flags"])

        st, j_mat = post_frame("phone_glare")
        self.assertEqual(st, 200)
        self.assertTrue(j_mat["material_suspected"])
        self.assertIn("PHONE_OR_MATERIAL_DETECTED", j_mat["flags"])

        st, j_intr = post_frame("intrusion")
        self.assertEqual(st, 200)
        self.assertTrue(j_intr["intrusion_detected"])
        self.assertIn("PERSON_INTRUSION", j_intr["flags"])

        # Separate session for app-switch & audio disturbance events
        _, s2 = self.request(
            "POST",
            "/api/sessions/start",
            json_body={
                "exam_id": exams[0]["id"],
                "student_name": "Audio App Student",
                "student_email": "audio@example.com",
            },
        )
        for ev_type, ev_sev, ev_msg in (
            ("APP_SWITCH", "medium", "Switched to another application"),
            ("AUDIO_DISTURBANCE", "medium", "Voice disturbance detected"),
            ("EYE_DISTRACTION_TIMEOUT", "high", "Looked away > 10s time limit"),
        ):
            st_ev, _ = self.request(
                "POST",
                f"/api/proctoring/sessions/{s2['session_id']}/event",
                headers={"X-Session-Token": s2["session_token"]},
                json_body={"event_type": ev_type, "severity": ev_sev, "message": ev_msg},
            )
            self.assertEqual(st_ev, 200)

    def test_proctor_websocket_warning_and_termination(self) -> None:
        ptoken = self._proctor_login()
        _, exams = self.request("GET", "/api/exams")
        _, start_res = self.request(
            "POST",
            "/api/sessions/start",
            json_body={
                "exam_id": exams[0]["id"],
                "student_name": "WS Student",
                "student_email": "ws@example.com",
            },
        )
        sid = start_res["session_id"]
        stoken = start_res["session_token"]

        async def run_ws_flow() -> tuple[dict, dict]:
            in_queue: asyncio.Queue[dict] = asyncio.Queue()
            out_queue: asyncio.Queue[dict] = asyncio.Queue()
            await in_queue.put({"type": "websocket.connect"})

            scope = {
                "type": "websocket",
                "asgi": {"version": "3.0"},
                "path": f"/ws/session/{sid}",
                "raw_path": f"/ws/session/{sid}".encode("ascii"),
                "query_string": urlencode({"token": stoken}).encode("ascii"),
                "headers": [],
                "client": ("127.0.0.1", 50001),
                "server": ("127.0.0.1", 8000),
            }

            async def receive():
                return await in_queue.get()

            async def send(message):
                await out_queue.put(message)

            ws_task = asyncio.create_task(self.app(scope, receive, send))
            accept_msg = await asyncio.wait_for(out_queue.get(), timeout=3.0)
            self.assertEqual(accept_msg["type"], "websocket.accept")

            st_warn, _, _ = await asgi_request(
                self.app,
                "POST",
                f"/api/proctor/sessions/{sid}/warn",
                headers={"Authorization": f"Bearer {ptoken}"},
                json_body={"message": "Please keep eyes on screen"},
            )
            self.assertEqual(st_warn, 200)
            warn_frame = await asyncio.wait_for(out_queue.get(), timeout=3.0)

            st_term, _, _ = await asgi_request(
                self.app,
                "POST",
                f"/api/proctor/sessions/{sid}/terminate",
                headers={"Authorization": f"Bearer {ptoken}"},
                json_body={"reason": "Repeated violations"},
            )
            self.assertEqual(st_term, 200)
            term_frame = await asyncio.wait_for(out_queue.get(), timeout=3.0)

            await in_queue.put({"type": "websocket.disconnect", "code": 1000})
            await asyncio.wait_for(ws_task, timeout=3.0)
            return json.loads(warn_frame["text"]), json.loads(term_frame["text"])

        warn_msg, term_msg = asyncio.run(run_ws_flow())
        self.assertEqual(warn_msg["type"], "proctor_warning")
        self.assertEqual(warn_msg["message"], "Please keep eyes on screen")
        self.assertEqual(term_msg["type"], "session_terminated")

        st_sub, _ = self.request(
            "POST",
            f"/api/sessions/{sid}/submit",
            headers={"X-Session-Token": stoken},
        )
        self.assertEqual(st_sub, 409)

    def test_proctor_create_exam(self) -> None:
        ptoken = self._proctor_login()
        st, created = self.request(
            "POST",
            "/api/exams",
            headers={"Authorization": f"Bearer {ptoken}"},
            json_body={
                "title": "Database Internals Quiz",
                "description": "ACID and indexing",
                "duration_minutes": 10,
                "passing_score": 50,
                "require_webcam": True,
                "require_fullscreen": False,
                "questions": [
                    {
                        "prompt": "What does the I in ACID stand for?",
                        "options": ["Isolation", "Integrity", "Indexing", "Iteration"],
                        "correct_index": 0,
                        "points": 5,
                    }
                ],
            },
        )
        self.assertEqual(st, 201)
        self.assertEqual(created["title"], "Database Internals Quiz")


if __name__ == "__main__":
    unittest.main(verbosity=2)
