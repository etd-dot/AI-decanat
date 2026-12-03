import asyncio
import json
from pathlib import Path

import pytest
from decanat.codex_runtime import CodexRuntime
from decanat.providers import ProviderError


class AppServer:
    def __init__(self):
        self.stdin = self
        self.stdout = asyncio.StreamReader()
        self.returncode = None
        self.requests = []
        self.threads = 0
        self.hold_answer = False
        self.turn_started = asyncio.Event()
        self.action = None

    def emit(self, message):
        self.stdout.feed_data(json.dumps(message).encode() + b"\n")

    def write(self, data):
        request = json.loads(data)
        self.requests.append(request)
        method = request["method"]
        result = {}
        if method == "thread/start":
            self.threads += 1
            result = {
                "thread": {"id": str(self.threads), "ephemeral": True},
                "approvalPolicy": "never",
                "sandbox": {"type": "readOnly", "networkAccess": False},
            }
        elif method == "turn/start":
            result = {"turn": {"id": "turn"}}
        if "id" in request:
            self.emit({"id": request["id"], "result": result})
        if method == "turn/start":
            self.turn_started.set()
            if self.action:
                self.emit({"method": self.action, "id": "server-request", "params": {}})
            elif not self.hold_answer:
                self.answer(str(self.threads))

    def answer(self, thread_id, answer_text="Уточните?"):
        self.emit({
            "method": "item/completed",
            "params": {"threadId": thread_id, "turnId": "turn", "item": {
                "type": "agentMessage",
                "text": json.dumps({
                    "status": "clarify", "answer_text": answer_text, "source_ids": [],
                }),
            }},
        })
        self.emit({
            "method": "turn/completed",
            "params": {"threadId": thread_id, "turn": {"id": "turn", "status": "completed"}},
        })

    async def drain(self):
        pass

    def terminate(self):
        self.returncode = 1
        self.stdout.feed_eof()

    async def wait(self):
        return self.returncode


@pytest.fixture
async def codex_runtime(controller, monkeypatch, tmp_path):
    server, spawns = AppServer(), []
    auth_file = tmp_path / "auth.json"
    auth_file.write_text(json.dumps({
        "auth_mode": "chatgpt",
        "tokens": {"access_token": "fixture-access", "account_id": "fixture-account",
                   "refresh_token": "fixture-refresh"},
    }), encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr("decanat.codex_runtime.shutil.which", lambda name: "/bin/codex")

    async def spawn(*args, **kwargs):
        spawns.append(kwargs)
        return server

    monkeypatch.setattr("decanat.codex_runtime.asyncio.create_subprocess_exec", spawn)
    return CodexRuntime(controller.settings), server, spawns


async def test_reuses_process_and_releases_each_ephemeral_thread(codex_runtime):
    runtime, server, spawns = codex_runtime
    try:
        for question in ("Вопрос первого студента", "Вопрос другого студента"):
            assert (await runtime.generate(question, [], [])).answer_text == "Уточните?"
        assert len(spawns) == 1
        sandbox_home = Path(spawns[0]["env"]["CODEX_HOME"])
        assert not await asyncio.to_thread((sandbox_home / "auth.json").exists)
        logins = [r["params"] for r in server.requests if r["method"] == "account/login/start"]
        assert logins == [{
            "type": "chatgptAuthTokens", "accessToken": "fixture-access",
            "chatgptAccountId": "fixture-account",
        }]
        threads = [r["params"] for r in server.requests if r["method"] == "thread/start"]
        assert len(threads) == 2 and all(r["ephemeral"] and r["environments"] == [] for r in threads)
        turns = [r["params"] for r in server.requests if r["method"] == "turn/start"]
        assert turns[0]["threadId"] != turns[1]["threadId"]
        assert json.loads(turns[1]["input"][0]["text"]) == {
            "question": "Вопрос другого студента", "history": [], "evidence": [],
        }
        assert sum(r["method"] == "thread/unsubscribe" for r in server.requests) == 2
    finally:
        await runtime.close()
    assert server.returncode is not None
    assert not await asyncio.to_thread(sandbox_home.exists)


async def test_cancellation_keeps_process_and_discards_late_answer(codex_runtime):
    runtime, server, spawns = codex_runtime
    try:
        server.hold_answer = True
        first = asyncio.create_task(runtime.generate("Отменённый вопрос", [], []))
        await server.turn_started.wait()
        await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert any(r["method"] == "turn/interrupt" for r in server.requests)
        server.answer("1", "Отменённый ответ")
        server.hold_answer = False
        assert (await runtime.generate("Новый вопрос", [], [])).answer_text == "Уточните?"
        assert len(spawns) == 1
    finally:
        await runtime.close()


async def test_server_tool_request_aborts_without_fallback(codex_runtime):
    runtime, server, spawns = codex_runtime
    server.action = "item/commandExecution/requestApproval"
    with pytest.raises(ProviderError, match="Конфигурация Codex") as exc:
        await runtime.generate("Вопрос", [], [])
    assert not exc.value.fallback_allowed
    assert len(spawns) == 1 and server.returncode is not None
