from __future__ import annotations

import asyncio
import json
import math
import random
import string
import time
from dataclasses import dataclass, field

from fastapi import WebSocket

COURT_WIDTH = 400
COURT_HEIGHT = 600
PADDLE_WIDTH = 80
PADDLE_HEIGHT = 12
BALL_RADIUS = 6
PADDLE_SPEED = 8
BALL_SPEED_INITIAL = 5.0
BALL_SPEED_INCREMENT = 0.3
MAX_BALL_SPEED = 12.0
WINNING_SCORE = 11
TICK_RATE = 60
PADDLE_X = (COURT_WIDTH - PADDLE_WIDTH) / 2


def generate_room_code() -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=4))


@dataclass
class GameState:
    ball_x: float = COURT_WIDTH / 2
    ball_y: float = COURT_HEIGHT / 2
    ball_vx: float = 0.0
    ball_vy: float = 0.0
    paddle1_x: float = PADDLE_X
    paddle1_y: float = COURT_HEIGHT - PADDLE_HEIGHT - 20
    paddle2_x: float = PADDLE_X
    paddle2_y: float = 20.0
    score1: int = 0
    score2: int = 0
    running: bool = False
    countdown: int = 0

    def reset_ball(self, direction: int = 0) -> None:
        self.ball_x = COURT_WIDTH / 2
        self.ball_y = COURT_HEIGHT / 2
        if direction == 0:
            direction = 1 if random.random() > 0.5 else -1
        angle = random.uniform(-0.3, 0.3)
        self.ball_vx = BALL_SPEED_INITIAL * angle
        self.ball_vy = BALL_SPEED_INITIAL * direction

    def reset(self) -> None:
        self.ball_x = COURT_WIDTH / 2
        self.ball_y = COURT_HEIGHT / 2
        self.ball_vx = 0.0
        self.ball_vy = 0.0
        self.paddle1_x = PADDLE_X
        self.paddle1_y = COURT_HEIGHT - PADDLE_HEIGHT - 20
        self.paddle2_x = PADDLE_X
        self.paddle2_y = 20.0
        self.score1 = 0
        self.score2 = 0
        self.running = False
        self.countdown = 0


class GameRoom:
    def __init__(self, code: str) -> None:
        self.code = code
        self.players: dict[int, WebSocket] = {}
        self.inputs: dict[int, tuple[int, int]] = {1: (0, 0), 2: (0, 0)}
        self.state = GameState()
        self.task: asyncio.Task[None] | None = None

    @property
    def is_full(self) -> bool:
        return len(self.players) == 2

    async def add_player(self, ws: WebSocket, player_id: int) -> None:
        self.players[player_id] = ws
        await ws.send_json({"type": "room_joined", "player": player_id})

        if self.is_full:
            await self._broadcast({"type": "waiting"})
            self.task = asyncio.create_task(self._start_countdown())

    async def _start_countdown(self) -> None:
        await asyncio.sleep(1)
        for i in range(3, 0, -1):
            self.state.countdown = i
            await self._broadcast({"type": "countdown", "value": i})
            await asyncio.sleep(1)
        self.state.countdown = 0
        self.state.running = True
        self.state.reset_ball()
        await self._broadcast({"type": "game_start"})
        await self._game_loop()

    async def _game_loop(self) -> None:
        tick_interval = 1.0 / TICK_RATE
        while self.state.running:
            start = time.monotonic()

            self._update()
            await self._broadcast_state()

            elapsed = time.monotonic() - start
            await asyncio.sleep(max(0, tick_interval - elapsed))

    def _update(self) -> None:
        for pid, (dx, dy) in self.inputs.items():
            if pid == 1:
                self.state.paddle1_x = max(
                    0,
                    min(
                        COURT_WIDTH - PADDLE_WIDTH,
                        self.state.paddle1_x + dx * PADDLE_SPEED,
                    ),
                )
                self.state.paddle1_y = max(
                    0,
                    min(
                        COURT_HEIGHT - PADDLE_HEIGHT,
                        self.state.paddle1_y + dy * PADDLE_SPEED,
                    ),
                )
            else:
                self.state.paddle2_x = max(
                    0,
                    min(
                        COURT_WIDTH - PADDLE_WIDTH,
                        self.state.paddle2_x + dx * PADDLE_SPEED,
                    ),
                )
                self.state.paddle2_y = max(
                    0,
                    min(
                        COURT_HEIGHT - PADDLE_HEIGHT,
                        self.state.paddle2_y + dy * PADDLE_SPEED,
                    ),
                )

        self.state.ball_x += self.state.ball_vx
        self.state.ball_y += self.state.ball_vy

        if self.state.ball_x - BALL_RADIUS <= 0:
            self.state.ball_x = BALL_RADIUS
            self.state.ball_vx = abs(self.state.ball_vx)
        elif self.state.ball_x + BALL_RADIUS >= COURT_WIDTH:
            self.state.ball_x = COURT_WIDTH - BALL_RADIUS
            self.state.ball_vx = -abs(self.state.ball_vx)

        self._check_paddle_collision(
            self.state.paddle1_x, self.state.paddle1_y, self.state.ball_vy > 0, scoring_player=2
        )
        self._check_paddle_collision(
            self.state.paddle2_x, self.state.paddle2_y, self.state.ball_vy < 0, scoring_player=1
        )

        if self.state.ball_y > COURT_HEIGHT + BALL_RADIUS:
            self.state.score2 += 1
            self._on_score(1)
        elif self.state.ball_y < -BALL_RADIUS:
            self.state.score1 += 1
            self._on_score(2)

    def _check_paddle_collision(
        self, paddle_x: float, paddle_y: float, moving_toward: bool, scoring_player: int
    ) -> None:
        if not moving_toward:
            return

        ball_bottom = self.state.ball_y + BALL_RADIUS
        ball_top = self.state.ball_y - BALL_RADIUS

        if scoring_player == 2:
            if ball_bottom < paddle_y or ball_bottom > paddle_y + PADDLE_HEIGHT + abs(self.state.ball_vy):
                return
        else:
            if ball_top > paddle_y + PADDLE_HEIGHT or ball_top < paddle_y - abs(self.state.ball_vy):
                return

        if not (paddle_x < self.state.ball_x < paddle_x + PADDLE_WIDTH):
            return

        hit_pos = (self.state.ball_x - (paddle_x + PADDLE_WIDTH / 2)) / (PADDLE_WIDTH / 2)
        hit_pos = max(-0.9, min(0.9, hit_pos))

        speed = math.sqrt(self.state.ball_vx**2 + self.state.ball_vy**2)
        new_speed = min(speed + BALL_SPEED_INCREMENT, MAX_BALL_SPEED)

        self.state.ball_vx = hit_pos * new_speed
        vy_sq = max(0, new_speed**2 - self.state.ball_vx**2)
        self.state.ball_vy = -math.copysign(math.sqrt(vy_sq), self.state.ball_vy)

        if scoring_player == 2:
            self.state.ball_y = paddle_y - BALL_RADIUS
        else:
            self.state.ball_y = paddle_y + PADDLE_HEIGHT + BALL_RADIUS

    def _on_score(self, direction: int) -> None:
        if self.state.score1 >= WINNING_SCORE or self.state.score2 >= WINNING_SCORE:
            self.state.running = False
            winner = 1 if self.state.score1 >= WINNING_SCORE else 2
            asyncio.create_task(self._broadcast({"type": "game_over", "winner": winner}))
            if self.task:
                self.task.cancel()
            return

        self.state.reset_ball(direction)

    async def _broadcast_state(self) -> None:
        msg = {
            "type": "state",
            "ball_x": self.state.ball_x,
            "ball_y": self.state.ball_y,
            "paddle1_x": self.state.paddle1_x,
            "paddle2_x": self.state.paddle2_x,
            "paddle1_y": self.state.paddle1_y,
            "paddle2_y": self.state.paddle2_y,
            "score": [self.state.score1, self.state.score2],
        }
        await self._broadcast(msg)

    async def _broadcast(self, message: dict) -> None:
        dead: list[int] = []
        for pid, ws in self.players.items():
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(pid)
        for pid in dead:
            self.players.pop(pid, None)

    def set_input(self, player_id: int, dx: int, dy: int) -> None:
        self.inputs[player_id] = (max(-1, min(1, dx)), max(-1, min(1, dy)))

    def remove_player(self, player_id: int) -> None:
        self.players.pop(player_id, None)
        if not self.players:
            self.state.running = False
            if self.task:
                self.task.cancel()

    async def restart(self) -> None:
        self.state.reset()
        self.inputs = {1: (0, 0), 2: (0, 0)}
        await self._broadcast({"type": "restarted"})
        self.task = asyncio.create_task(self._start_countdown())


class RoomManager:
    def __init__(self) -> None:
        self.rooms: dict[str, GameRoom] = {}
        self.player_rooms: dict[int, str] = {}

    def create_room(self) -> GameRoom:
        code = generate_room_code()
        while code in self.rooms:
            code = generate_room_code()
        room = GameRoom(code)
        self.rooms[code] = room
        return room

    def get_room(self, code: str) -> GameRoom | None:
        return self.rooms.get(code)

    def remove_room(self, code: str) -> None:
        self.rooms.pop(code, None)

    def register_player(self, player_id: int, room_code: str) -> None:
        self.player_rooms[player_id] = room_code

    def unregister_player(self, player_id: int) -> str | None:
        return self.player_rooms.pop(player_id, None)
