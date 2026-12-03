import asyncio
import json
import logging
from typing import Any

import websockets
from websockets.exceptions import ConnectionClosed

logger = logging.getLogger(__name__)


class WebSocketError(Exception):
    pass


class WebSocketClient:
    def __init__(self, url: str, api_key: str) -> None:
        if not isinstance(url, str) or not url.strip():
            raise ValueError("WebSocket URL must be a non-empty string")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("API key must be a non-empty string")

        self.url = url.strip()
        if not self.url.lower().startswith("wss://"):
            raise ValueError("WebSocket URL must use wss://")

        self.api_key = api_key.strip()
        self.websocket: Any | None = None
        self._request_id = 0
        self.timeout = 30

    async def connect(self) -> None:
        if self.websocket is not None:
            return

        try:
            self.websocket = await websockets.connect(self.url)
        except ConnectionClosed as exc:
            logger.error("WebSocket connection closed during connect: %s", exc)
            raise WebSocketError("WebSocket connection closed during connect") from exc
        except TimeoutError as exc:
            logger.error("WebSocket connection timed out: %s", exc)
            raise WebSocketError("WebSocket connection timed out") from exc
        except Exception as exc:
            logger.error("WebSocket connection failed: %s", exc)
            raise WebSocketError("WebSocket connection failed") from exc

        self._request_id += 1
        auth_payload = {
            "jsonrpc": "2.0",
            "method": "auth.login_with_api_key",
            "params": [self.api_key],
            "id": self._request_id,
        }

        try:
            await self.websocket.send(json.dumps(auth_payload))
            raw = await asyncio.wait_for(self.websocket.recv(), timeout=self.timeout)
            response = json.loads(raw)

            if not isinstance(response, dict):
                raise WebSocketError("Authentication response must be an object")

            if response.get("error"):
                error = response["error"]
                if isinstance(error, dict):
                    message = error.get("message", "Unknown authentication error")
                else:
                    message = str(error)
                raise WebSocketError(f"Authentication failed: {message}")

            if response.get("result") is False:
                raise WebSocketError("Authentication failed: API key rejected")

            logger.info("WebSocket authenticated successfully")
        except ConnectionClosed as exc:
            logger.error("WebSocket connection closed during authentication: %s", exc)
            await self.close()
            raise WebSocketError("Connection closed during authentication") from exc
        except TimeoutError as exc:
            logger.error("WebSocket authentication timed out: %s", exc)
            await self.close()
            raise WebSocketError("Authentication timed out") from exc
        except json.JSONDecodeError as exc:
            logger.error("WebSocket authentication returned invalid JSON: %s", exc)
            await self.close()
            raise WebSocketError("Invalid JSON during authentication") from exc
        except WebSocketError:
            await self.close()
            raise
        except Exception as exc:
            logger.error("WebSocket authentication failed: %s", exc)
            await self.close()
            raise WebSocketError("WebSocket authentication failed") from exc

    async def send_rpc(self, method: str, params: list | None = None) -> dict:
        if not isinstance(method, str) or not method.strip():
            raise ValueError("JSON-RPC method must be a non-empty string")
        if params is None:
            params = []
        if not isinstance(params, list):
            raise ValueError("JSON-RPC params must be a list")
        if self.websocket is None:
            raise WebSocketError("WebSocket client is not connected")

        self._request_id += 1
        request_id = self._request_id

        payload = {
            "jsonrpc": "2.0",
            "method": method.strip(),
            "params": params,
            "id": request_id,
        }

        try:
            await self.websocket.send(json.dumps(payload))
            raw = await asyncio.wait_for(self.websocket.recv(), timeout=self.timeout)
            response = json.loads(raw)
        except ConnectionClosed as exc:
            logger.error("WebSocket connection closed while sending RPC: %s", exc)
            raise WebSocketError("WebSocket connection closed while sending RPC") from exc
        except TimeoutError as exc:
            logger.error("WebSocket RPC timed out: %s", exc)
            raise WebSocketError("WebSocket RPC timed out") from exc
        except json.JSONDecodeError as exc:
            logger.error("WebSocket RPC returned invalid JSON: %s", exc)
            raise WebSocketError("WebSocket RPC returned invalid JSON") from exc

        if not isinstance(response, dict):
            raise WebSocketError("JSON-RPC response must be an object")

        if response.get("error"):
            error = response["error"]
            if isinstance(error, dict):
                message = error.get("message", "Unknown JSON-RPC error")
            else:
                message = str(error)
            raise WebSocketError(f"JSON-RPC error: {message}")

        return response

    async def close(self) -> None:
        if self.websocket is not None:
            try:
                await self.websocket.close()
            except Exception as exc:
                logger.warning("Error while closing WebSocket connection: %s", exc)
            finally:
                self.websocket = None
