from __future__ import annotations

from collections import defaultdict
from typing import Any

from fastapi import WebSocket


class ConnectionManager:
    """Manages real-time WebSocket channels for proctor dashboards and active student sessions."""

    def __init__(self) -> None:
        self._proctors: set[WebSocket] = set()
        self._students: dict[str, set[WebSocket]] = defaultdict(set)

    async def connect_proctor(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._proctors.add(websocket)

    def disconnect_proctor(self, websocket: WebSocket) -> None:
        self._proctors.discard(websocket)

    async def connect_student(self, session_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._students[session_id].add(websocket)

    def disconnect_student(self, session_id: str, websocket: WebSocket) -> None:
        sockets = self._students.get(session_id)
        if sockets:
            sockets.discard(websocket)
            if not sockets:
                self._students.pop(session_id, None)

    async def broadcast_to_proctors(self, payload: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        for ws in list(self._proctors):
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._proctors.discard(ws)

    async def send_to_student(self, session_id: str, payload: dict[str, Any]) -> None:
        sockets = list(self._students.get(session_id, set()))
        stale: list[WebSocket] = []
        for ws in sockets:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect_student(session_id, ws)


ws_manager = ConnectionManager()
