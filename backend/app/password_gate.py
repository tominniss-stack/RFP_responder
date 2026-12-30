"""Keeps a rush of sign-ins from taking the threads that every other request needs."""

import asyncio
import threading
import time

from starlette.responses import JSONResponse

# Each of these checks or sets a password, which takes a sixth of a second of work.
PASSWORD_ROUTES = frozenset(
    {"/api/auth/login", "/api/auth/bootstrap", "/api/auth/password", "/api/auth/password-reset", "/api/auth/users"}
)
PLACES = 8  # as many as app.services.auth checks at once, so a request let in never waits there as well
WAIT_SECONDS = 2.0
BUSY = "Sign-in is busy right now. Please wait a moment and try again."


class PasswordGate:
    """Requests waiting here hold no thread, so people who are signed in can carry on during a flood.

    Without it, every waiting sign-in held one of the server's 40 threads, and pages, saves and the
    health check queued behind them for 20 seconds or more."""

    def __init__(self, app):
        self.app = app
        self._busy = 0
        self._lock = threading.Lock()  # tests run several event loops at once

    def _take_place(self) -> bool:
        with self._lock:
            if self._busy >= PLACES:
                return False
            self._busy += 1
            return True

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] not in PASSWORD_ROUTES:
            await self.app(scope, receive, send)
            return
        deadline = time.monotonic() + WAIT_SECONDS
        while not self._take_place():
            if time.monotonic() >= deadline:
                refusal = JSONResponse(status_code=503, content={"detail": BUSY}, headers={"Retry-After": "5"})
                await refusal(scope, receive, send)
                return
            await asyncio.sleep(0.05)
        try:
            await self.app(scope, receive, send)
        finally:
            with self._lock:
                self._busy -= 1
