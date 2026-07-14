from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from game import RoomManager, generate_room_code

room_manager = RoomManager()
next_player_id = 0


def get_next_player_id() -> int:
    global next_player_id
    next_player_id += 1
    return next_player_id


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield


app = FastAPI(title="Neverveil Studio", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/rooms")
def create_room():
    room = room_manager.create_room()
    return {"room_code": room.code}


@app.websocket("/ws/game/{room_code}")
async def game_websocket(websocket: WebSocket, room_code: str) -> None:
    await websocket.accept()

    room = room_manager.get_room(room_code)
    if room is None:
        await websocket.send_json({"type": "error", "message": "Room not found"})
        await websocket.close()
        return

    if room.is_full:
        await websocket.send_json({"type": "error", "message": "Room is full"})
        await websocket.close()
        return

    player_id = get_next_player_id()
    player_number = 1 if 1 not in room.players else 2
    room_manager.register_player(player_id, room_code)

    try:
        await room.add_player(websocket, player_number)

        while True:
            data = await websocket.receive_text()
            msg = json.loads(data)

            if msg["type"] == "input":
                room.set_input(player_number, int(msg.get("dx", 0)), int(msg.get("dy", 0)))
            elif msg["type"] == "restart":
                if room.state.score1 >= 11 or room.state.score2 >= 11:
                    await room.restart()

    except WebSocketDisconnect:
        pass
    finally:
        room.remove_player(player_number)
        room_manager.unregister_player(player_id)
        if not room.players:
            await asyncio.sleep(8)
            if not room.players:
                room_manager.remove_room(room_code)
