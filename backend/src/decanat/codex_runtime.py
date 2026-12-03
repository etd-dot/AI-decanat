from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from decanat.config import SettingsStore
from decanat.contracts import GeneratedAnswer
from decanat.providers import (
    INSTRUCTIONS,
    CodexProvider,
    ProviderError,
    classify_error,
    codex_config,
    codex_environment,
    payload,
    stop_process,
    validate_answer,
)

SAFE_ITEMS = {"agentMessage", "userMessage", "reasoning"}
AUTH_REFRESH = "account/chatgptAuthTokens/refresh"


class AppServerUnavailable(Exception):
    """The existing CLI path can handle auth refresh or older installations."""


def external_login(env: dict[str, str]) -> dict[str, str]:
    codex_home = next(
        (value for key, value in env.items() if key.casefold() == "codex_home"), None
    )
    location = Path(codex_home) if codex_home else Path.home() / ".codex"
    try:
        auth = json.loads((location / "auth.json").read_text(encoding="utf-8"))
        if auth.get("auth_mode") != "chatgpt":
            raise AppServerUnavailable
        token = auth["tokens"]["access_token"]
        account = auth["tokens"]["account_id"]
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        raise AppServerUnavailable from None
    if not isinstance(token, str) or not token or not isinstance(account, str) or not account:
        raise AppServerUnavailable
    # External auth keeps the access token in memory. Only the normal CLI
    # manages refresh credentials in the user's real Codex profile.
    return {"type": "chatgptAuthTokens", "accessToken": token, "chatgptAccountId": account}


class CodexRuntime(CodexProvider):
    """One local app-server process with an ephemeral thread per question."""

    def __init__(self, settings: SettingsStore):
        super().__init__(settings)
        self._lock = asyncio.Lock()
        self._server: asyncio.subprocess.Process | None = None
        self._folder: tempfile.TemporaryDirectory | None = None
        self._binary: str | None = None
        self._account_login: dict[str, str] | None = None
        self._request_id = 0

    async def close(self):
        async with self._lock:
            await self._stop()

    async def _stop(self):
        server, self._server = self._server, None
        folder, self._folder = self._folder, None
        self._account_login = None
        try:
            if server is not None:
                await stop_process(server)
        finally:
            if folder is not None:
                folder.cleanup()

    async def _connect(self):
        binary = shutil.which(self.settings.value.codex_binary)
        if binary is None:
            raise AppServerUnavailable
        env = codex_environment()
        login = external_login(env)
        if self._server and self._server.returncode is None and self._binary == binary:
            # Honor explicit login, logout and account/token changes on the next request.
            if self._account_login != login:
                await self._request("account/login/start", login)
                self._account_login = login
            return
        await self._stop()
        self._folder = tempfile.TemporaryDirectory(prefix="decanat-app-server-")
        # Keep project/user settings and integrations out of the student-facing runtime.
        env = {key: value for key, value in env.items() if key.casefold() != "codex_home"}
        env["CODEX_HOME"] = self._folder.name
        args = [binary, "app-server", "--listen", "stdio://"]
        config = {**codex_config(), "project_doc_max_bytes": 0}
        for key, value in config.items():
            args.extend(["-c", f"{key}={json.dumps(value)}"])
        try:
            self._server = await asyncio.create_subprocess_exec(
                *args,
                cwd=self._folder.name,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                limit=1024 * 1024,
            )
            self._binary = binary
            await self._request("initialize", {
                "clientInfo": {"name": "ai-decanat", "version": "0.1.0"},
                "capabilities": {"experimentalApi": True},
            })
            await self._send({"method": "initialized"})
            await self._request("account/login/start", login)
            self._account_login = login
        except OSError:
            raise AppServerUnavailable from None
        except ProviderError as exc:
            if not exc.fallback_allowed:
                raise
            raise AppServerUnavailable from None

    async def _send(self, message):
        try:
            self._server.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
            await self._server.stdin.drain()
        except (OSError, RuntimeError) as exc:
            raise AppServerUnavailable from exc

    async def _read(self):
        try:
            message = json.loads(await self._server.stdout.readline())
        except (OSError, ValueError) as exc:
            raise AppServerUnavailable from exc
        if not isinstance(message, dict):
            raise AppServerUnavailable
        method = message.get("method")
        if method == AUTH_REFRESH and "id" in message:
            raise AppServerUnavailable
        if (method and "id" in message) or (
            method in {"item/started", "item/completed"}
            and message["params"]["item"]["type"] not in SAFE_ITEMS
        ):
            raise ProviderError(
                "unsafe_runtime", "Конфигурация Codex требует проверки сотрудником", False
            )
        return message

    async def _request(self, method, params, events=None):
        self._request_id += 1
        request_id = self._request_id
        await self._send({"id": request_id, "method": method, "params": params})
        while True:
            message = await self._read()
            if message.get("id") == request_id:
                if "error" in message:
                    raise classify_error(json.dumps(message["error"]))
                return message["result"]
            if events is not None and message.get("method") in ("item/completed", "turn/completed"):
                events.append(message)

    async def _answer(self, thread_id, turn_id, events):
        queued = iter(events)
        answer = ""
        while True:
            message = next(queued, None) or await self._read()
            method = message.get("method")
            if method not in ("item/completed", "turn/completed"):
                continue
            params = message["params"]
            if params["threadId"] != thread_id:
                continue
            if method == "turn/completed":
                turn = params["turn"]
                if turn["id"] == turn_id:
                    if turn["status"] != "completed":
                        raise classify_error(json.dumps(turn.get("error")))
                    return answer
            elif params["turnId"] == turn_id and params["item"]["type"] == "agentMessage":
                answer = params["item"]["text"]

    async def _release_thread(self, thread_id, turn_id=None):
        try:
            async with asyncio.timeout(0.75):
                if turn_id is not None:
                    await self._request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id})
                await self._request("thread/unsubscribe", {"threadId": thread_id})
        except ProviderError as exc:
            await self._stop()
            if not exc.fallback_allowed and turn_id is None:
                raise
        except (AppServerUnavailable, TimeoutError):
            await self._stop()

    async def _generate(self, question, history, evidence):
        thread_id = turn_id = None
        try:
            await self._connect()
            model = self.settings.value.codex_model
            effort = self.settings.value.codex_reasoning_effort or ("low" if not model else "")
            thread = await self._request("thread/start", {
                "ephemeral": True,
                "model": model or None,
                "cwd": self._folder.name,
                "sandbox": "read-only",
                "approvalPolicy": "never",
                "developerInstructions": INSTRUCTIONS,
                "environments": [],
            })
            if (
                thread["thread"]["ephemeral"] is not True
                or thread["approvalPolicy"] != "never"
                or thread["sandbox"] != {"type": "readOnly", "networkAccess": False}
            ):
                raise ProviderError(
                    "unsafe_runtime", "Конфигурация Codex требует проверки сотрудником", False
                )
            thread_id = thread["thread"]["id"]
            events = []
            turn = await self._request("turn/start", {
                "threadId": thread_id,
                "input": [{"type": "text", "text": payload(question, history, evidence)}],
                "effort": effort or None,
                "outputSchema": GeneratedAnswer.model_json_schema(),
            }, events)
            turn_id = turn["turn"]["id"]
            result = await self._answer(thread_id, turn_id, events)
            turn_id = None
            await self._release_thread(thread_id)
        except asyncio.CancelledError:
            if thread_id is not None and turn_id is not None:
                await self._release_thread(thread_id, turn_id)
            else:
                await self._stop()
            raise
        except (AppServerUnavailable, ProviderError, KeyError, TypeError):
            await self._stop()
            raise
        try:
            if len(result) > 100_000:
                raise ValueError
            answer = GeneratedAnswer.model_validate_json(result)
        except ValueError as exc:
            raise ProviderError(
                "invalid_output", "Сервис вернул ответ неверного формата", False
            ) from exc
        return validate_answer(answer, evidence)

    async def generate(self, question, history, evidence):
        async with self._lock:
            try:
                return await self._generate(question, history, evidence)
            except AppServerUnavailable:
                return await super().generate(question, history, evidence)
            except (KeyError, TypeError) as exc:
                raise ProviderError(
                    "invalid_output", "Сервис вернул ответ неверного формата", False
                ) from exc
