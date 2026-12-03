import logging
from typing import Any

from websocket_client import WebSocketClient, WebSocketError

logger = logging.getLogger(__name__)


class TrueNASAPI:
    def __init__(self, client: WebSocketClient) -> None:
        if client is None:
            raise ValueError("WebSocketClient is required")
        self.client = client

    async def list_apps(self) -> list[dict]:
        response = await self.client.send_rpc("app.query")
        result = response.get("result", [])

        if result is None:
            return []
        if not isinstance(result, list):
            raise ValueError("app.query result must be a list")

        return [self._normalize_app(app) for app in result if isinstance(app, dict)]

    async def get_app_details(self, app_id: str) -> dict:
        if not isinstance(app_id, str) or not app_id.strip():
            raise ValueError("Application ID must be a non-empty string")

        response = await self.client.send_rpc("app.get_instance", [app_id.strip()])
        result = response.get("result", {})

        if not isinstance(result, dict):
            raise ValueError("app.get_instance result must be an object")

        return self._normalize_app(result)

    async def get_system_info(self) -> dict:
        response = await self.client.send_rpc("system.info")
        result = response.get("result", {})

        if not isinstance(result, dict):
            raise ValueError("system.info result must be an object")

        return result

    async def ping(self) -> bool:
        try:
            await self.client.send_rpc("core.ping")
            return True
        except WebSocketError as exc:
            logger.warning("TrueNAS ping failed: %s", exc)
            return False

    @staticmethod
    def _safe_url(url: Any) -> str | None:
        if not isinstance(url, str):
            return None

        url = url.strip()
        if url.lower().startswith(("http://", "https://")):
            return url

        return None

    @classmethod
    def _normalize_portals(cls, portals: Any) -> list[dict]:
        normalized: list[dict] = []

        if portals is None:
            return normalized

        if isinstance(portals, list):
            for item in portals:
                if isinstance(item, dict):
                    url = cls._safe_url(item.get("url") or item.get("href"))
                    name = item.get("name") or url or "Portal"
                    if url:
                        normalized.append({"name": str(name), "url": url})
                elif isinstance(item, str):
                    url = cls._safe_url(item)
                    if url:
                        normalized.append({"name": url, "url": url})

        elif isinstance(portals, dict):
            for key, value in portals.items():
                if isinstance(value, dict):
                    url = cls._safe_url(value.get("url") or value.get("href"))
                    name = value.get("name") or key or url or "Portal"
                else:
                    url = cls._safe_url(value)
                    name = key or url or "Portal"

                if url:
                    normalized.append({"name": str(name), "url": url})

        return normalized

    @classmethod
    def _normalize_app(cls, app: dict) -> dict:
        name = app.get("name") or app.get("id") or "Unknown"
        app_id = app.get("id") or ""
        state = app.get("state") or app.get("status") or "UNKNOWN"
        portals = cls._normalize_portals(app.get("portals"))

        return {
            "name": str(name),
            "id": str(app_id),
            "state": str(state).upper(),
            "portals": portals,
        }
