"""Basic authentication for public preview deployments.

Local development remains unchanged. Set APP_ENV=production and both
APP_AUTH_USERNAME / APP_AUTH_PASSWORD on Render or Cloud Run to protect every
route except the minimal health probe. Missing production credentials fail closed.
"""
from __future__ import annotations

import base64
import hmac
import json
import os
from starlette.responses import JSONResponse, Response


class DeploymentBasicAuthMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        production = os.getenv("APP_ENV", "development").lower() in {
            "production", "prod"
        }
        if not production:
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path == "/api/health":
            await self.app(scope, receive, send)
            return

        username = os.getenv("APP_AUTH_USERNAME", "")
        password = os.getenv("APP_AUTH_PASSWORD", "")
        if not username or not password:
            response = JSONResponse(
                {"detail": "Deployment authentication is not configured."},
                status_code=503,
            )
            await response(scope, receive, send)
            return

        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        supplied = headers.get("authorization", "")
        valid = False
        if supplied.startswith("Basic "):
            try:
                decoded = base64.b64decode(
                    supplied[6:], validate=True
                ).decode("utf-8")
                supplied_user, supplied_password = decoded.split(":", 1)
                valid = (
                    hmac.compare_digest(supplied_user, username)
                    and hmac.compare_digest(supplied_password, password)
                )
            except (ValueError, UnicodeDecodeError):
                valid = False

        if not valid:
            response = Response(
                "Authentication required",
                status_code=401,
                headers={"WWW-Authenticate": 'Basic realm="StoryPulse AI Studio"'},
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)
