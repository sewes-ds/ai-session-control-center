from __future__ import annotations

import asyncio
import json
import socket
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest

from ai_account_manager.integrations.telegram_peer_bridge import (
    BridgeConfig,
    BridgeError,
    BridgeStore,
    LiveRoute,
    ParsedRequest,
    TelegramPeerBridge,
    TmuxSessionRoute,
    parse_addressed_request,
)


def _config_file(tmp_path: Path, **overrides: object) -> Path:
    cwd = tmp_path / "agent"
    profiles = tmp_path / "profiles"
    cwd.mkdir()
    profiles.mkdir()
    tmux_socket = tmp_path / "tmux.sock"
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(tmux_socket))
    value: dict[str, object] = {
        "schema_version": 1,
        "chat_id": -5590363863,
        "message_thread_id": None,
        "architect": {
            "username": "AcademusArchitectBot",
            "user_id": 9203243843,
        },
        "peer": {"username": "AcademusMarkOpsBot", "user_id": 9130709860},
        "transport_pilot": {
            "task": "TEST-TG",
            "action": "ping",
            "deadline_seconds": 300,
            "new_requests_per_minute": 4,
        },
        "runtime_target": {
            "chat_id": -1003920697599,
            "thread_id": 81328,
            "cwd": str(cwd),
        },
        "profiles_root": str(profiles),
        "tmux_socket": str(tmux_socket),
        "task_scopes": {"MUNERMAN": ["status"]},
    }
    value.update(overrides)
    path = tmp_path / "bridge.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def _load_config(tmp_path: Path, **overrides: object) -> BridgeConfig:
    return BridgeConfig.load(
        _config_file(tmp_path, **overrides),
        state_path=tmp_path / "state" / "bridge.sqlite3",
        lock_path=tmp_path / "state" / "bridge.lock",
    )


def test_config_derives_exact_session_and_synthetic_transport_probe(tmp_path: Path) -> None:
    config = _load_config(tmp_path, owner_user_ids=[12345])

    assert config.session_name == "cc-n1003920697599-81328"
    assert config.allowed_sender_ids == frozenset({9130709860, 12345})
    assert config.synthetic_task == "TEST-TG"
    assert config.synthetic_body == "ping"


@pytest.mark.parametrize(
    "overrides",
    [
        {"message_thread_id": 1},
        {"chat_id": 5590363863},
        {"owner_user_ids": [9203243843]},
    ],
)
def test_config_fails_closed(tmp_path: Path, overrides: dict[str, object]) -> None:
    with pytest.raises(BridgeError):
        _load_config(tmp_path, **overrides)


def test_wire_parser_accepts_only_exact_addressed_request() -> None:
    assert parse_addressed_request(
        "/ask@AcademusArchitectBot task=TEST-TG request=req-1 ping",
        bot_username="AcademusArchitectBot",
    ) == ParsedRequest(
        task="TEST-TG",
        request_id="req-1",
        body="ping",
    )
    assert (
        parse_addressed_request("ordinary group text", bot_username="AcademusArchitectBot")
        is None
    )
    assert (
        parse_addressed_request(
            "/ask@AnotherBot task=TEST-TG request=req-1 ping",
            bot_username="AcademusArchitectBot",
        )
        is None
    )
    assert parse_addressed_request(
        "/ask@AcademusArchitectBot task=TEST-TG request=req-1 RESULT done",
        bot_username="AcademusArchitectBot",
    ) == ParsedRequest(task="TEST-TG", request_id="req-1", body="RESULT done")


@pytest.mark.parametrize(
    "body",
    [
        "status",
        "status: точный код ошибки",
        "status точный метод клиента",
        "произвольный вопрос без специального action",
    ],
)
def test_wire_parser_preserves_the_complete_peer_message(body: str) -> None:
    parsed = parse_addressed_request(
        f"/ask@AcademusArchitectBot task=MUNERMAN request=req-status {body}",
        bot_username="AcademusArchitectBot",
    )

    assert parsed == ParsedRequest(
        task="MUNERMAN",
        request_id="req-status",
        body=body,
    )


def test_incident_status_details_is_queued_without_expanding_scope(tmp_path: Path) -> None:
    config = _load_config(tmp_path)
    store = BridgeStore(config.state_path)
    telegram = _FakeTelegram()
    bridge = TelegramPeerBridge(
        config=config,
        store=store,
        telegram=telegram,  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    now = int(time.time())
    detail = (
        "status: сообщи точный метод клиента Grain, код ошибки записи и путь. "
        "По возможности дай timestamp и command name, без токенов. "
        "Только диагностика, никаких изменений."
    )
    message: dict[str, Any] = {
        "message_id": 154,
        "date": now,
        "chat": {"id": config.chat_id},
        "from": {"id": 9130709860, "is_bot": True},
        "text": (
            "/ask@AcademusArchitectBot task=MUNERMAN "
            f"request=MARK-MUNERMAN-WRITE-20261204-01 {detail}"
        ),
    }

    try:
        assert asyncio.run(bridge._handle_message(message, update_id=151456600)) == "QUEUED"
        row = store.next_request()
        assert row is not None
        assert row["message_id"] == 154
        assert row["body"] == detail
        assert telegram.sent == []
    finally:
        store.close()


def test_allowed_peer_message_is_not_filtered_by_action_or_configured_task(
    tmp_path: Path,
) -> None:
    config = _load_config(tmp_path)
    store = BridgeStore(config.state_path)
    telegram = _FakeTelegram()
    bridge = TelegramPeerBridge(
        config=config,
        store=store,
        telegram=telegram,  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    now = int(time.time())
    base: dict[str, Any] = {
        "message_id": 160,
        "date": now,
        "chat": {"id": config.chat_id},
        "from": {"id": 9130709860, "is_bot": True},
        "text": (
            "/ask@AcademusArchitectBot task=UNLISTED-TASK "
            "request=req-unfiltered произвольный вопрос для Architect"
        ),
    }

    try:
        assert asyncio.run(bridge._handle_message(base, update_id=700)) == "QUEUED"
        assert telegram.sent == []
        row = store.next_request()
        assert row is not None
        assert row["message_id"] == 160
        assert row["task"] == "UNLISTED-TASK"
        assert row["body"] == "произвольный вопрос для Architect"
    finally:
        store.close()


def test_allowed_peer_gets_feedback_for_malformed_and_expired_requests(
    tmp_path: Path,
) -> None:
    config = _load_config(tmp_path)
    store = BridgeStore(config.state_path)
    telegram = _FakeTelegram()
    bridge = TelegramPeerBridge(
        config=config,
        store=store,
        telegram=telegram,  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    now = int(time.time())
    malformed: dict[str, Any] = {
        "message_id": 170,
        "date": now,
        "chat": {"id": config.chat_id},
        "from": {"id": 9130709860},
        "text": "/ask@AcademusArchitectBot task=MUNERMAN request=req-empty",
    }
    expired = {
        **malformed,
        "message_id": 171,
        "date": now - config.request_ttl_seconds - 1,
        "text": (
            "/ask@AcademusArchitectBot task=MUNERMAN "
            "request=req-expired status: details"
        ),
    }

    async def exercise() -> None:
        assert await bridge._handle_message(malformed, update_id=710) == (
            "REJECTED_MALFORMED_REQUEST"
        )
        duplicate = dict(malformed, message_id=172)
        assert await bridge._handle_message(duplicate, update_id=712) == (
            "DUPLICATE_OR_CLOSED_CHAIN"
        )
        assert await bridge._handle_message(expired, update_id=711) == (
            "REJECTED_REQUEST_EXPIRED"
        )

    try:
        asyncio.run(exercise())
        assert len(telegram.sent) == 2
        assert telegram.sent[0]["text"] == (
            "BLOCKED task=MUNERMAN request=req-empty code=MALFORMED_REQUEST"
        )
        assert "code=REQUEST_EXPIRED" in str(telegram.sent[1]["text"])
    finally:
        store.close()


def test_ready_rejection_is_delivered_once_after_restart(tmp_path: Path) -> None:
    config = _load_config(tmp_path)
    store = BridgeStore(config.state_path)
    now = int(time.time())
    row = store.record_rejection(
        update_id=720,
        sender_id=9130709860,
        chat_id=config.chat_id,
        message_id=180,
        task="MUNERMAN",
        request_id="req-restart-rejection",
        outcome="MALFORMED_REQUEST",
        created_at=now,
        feedback_limit=4,
    )
    assert row is not None
    store.close()

    async def run_worker(bridge: TelegramPeerBridge, sent: list[dict[str, object]]) -> None:
        worker = asyncio.create_task(bridge._work_queue())
        for _ in range(50):
            if sent:
                break
            await asyncio.sleep(0.01)
        bridge.stop_event.set()
        await worker

    reopened = BridgeStore(config.state_path)
    first_telegram = _FakeTelegram()
    first_bridge = TelegramPeerBridge(
        config=config,
        store=reopened,
        telegram=first_telegram,  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    try:
        asyncio.run(run_worker(first_bridge, first_telegram.sent))
        assert len(first_telegram.sent) == 1
    finally:
        reopened.close()

    final_store = BridgeStore(config.state_path)
    second_telegram = _FakeTelegram()
    second_bridge = TelegramPeerBridge(
        config=config,
        store=final_store,
        telegram=second_telegram,  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    try:
        asyncio.run(run_worker(second_bridge, second_telegram.sent))
        assert second_telegram.sent == []
    finally:
        final_store.close()


def test_store_deduplicates_update_request_and_delivery(tmp_path: Path) -> None:
    store = BridgeStore(tmp_path / "state" / "bridge.sqlite3")
    request = ParsedRequest(task="TEST-TG", request_id="req-1", body="ping")
    try:
        assert store.record_update(10, "QUEUED") is True
        assert store.record_update(10, "DUPLICATE") is False
        assert store.next_offset() == 11
        assert store.queue_request(
            sender_id=9130709860,
            request=request,
            chat_id=-5590363863,
            message_id=100,
            created_at=1000,
            expires_at=1300,
            queue_limit=16,
        )
        assert not store.queue_request(
            sender_id=9130709860,
            request=request,
            chat_id=-5590363863,
            message_id=101,
            created_at=1001,
            expires_at=1301,
            queue_limit=16,
        )
        row = store.next_request()
        assert row is not None
        assert store.reserve_delivery(row, "ACK") is True
        assert store.reserve_delivery(row, "ACK") is False
    finally:
        store.close()


class _FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[dict[str, object]] = []

    async def send_reply(self, *, chat_id: int, message_id: int, text: str) -> int:
        self.sent.append({"chat_id": chat_id, "message_id": message_id, "text": text})
        return 500 + len(self.sent)


class _RouteMustNotRun:
    def resolve(self) -> None:
        raise AssertionError("synthetic TEST-TG must not resolve or dispatch a model route")


def test_synthetic_ping_has_one_ack_and_one_result_without_model(tmp_path: Path) -> None:
    config = _load_config(tmp_path)
    store = BridgeStore(config.state_path)
    telegram = _FakeTelegram()
    bridge = TelegramPeerBridge(
        config=config,
        store=store,
        telegram=telegram,  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    now = int(time.time())
    message: dict[str, Any] = {
        "message_id": 77,
        "date": now,
        "chat": {"id": config.chat_id},
        "from": {"id": 9130709860, "is_bot": True},
        "text": (
            "/ask@AcademusArchitectBot task=TEST-TG "
            "request=synthetic-1 ping"
        ),
    }
    async def exercise() -> None:
        assert await bridge._handle_message(message) == "QUEUED"
        worker = asyncio.create_task(bridge._work_queue())
        for _ in range(50):
            if len(telegram.sent) == 2:
                break
            await asyncio.sleep(0.01)
        bridge.stop_event.set()
        await worker

    try:
        asyncio.run(exercise())
        assert [str(item["text"]).split()[0] for item in telegram.sent] == [
            "ACK",
            "RESULT",
        ]
        db = sqlite3.connect(config.state_path)
        try:
            status = db.execute("SELECT status FROM requests").fetchone()[0]
        finally:
            db.close()
        assert status == "RESULT"
    finally:
        store.close()


def test_ingress_rejects_unrelated_unauthorized_and_sender_chat(tmp_path: Path) -> None:
    config = _load_config(tmp_path)
    store = BridgeStore(config.state_path)
    bridge = TelegramPeerBridge(
        config=config,
        store=store,
        telegram=_FakeTelegram(),  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    base: dict[str, Any] = {
        "message_id": 77,
        "date": int(time.time()),
        "chat": {"id": config.chat_id},
        "from": {"id": 9130709860},
        "text": "/ask@AcademusArchitectBot task=TEST-TG request=req-1 ping",
    }
    async def exercise() -> None:
        plain = dict(base, text="hello")
        unauthorized = dict(base, **{"from": {"id": 999}})
        anonymous = dict(base, sender_chat={"id": -1})
        terminal = dict(
            base,
            text="BLOCKED task=TEST-TG request=req-2 loop",
        )
        assert await bridge._handle_message(plain) == "NOT_ADDRESSED"
        assert await bridge._handle_message(unauthorized) == "UNAUTHORIZED"
        assert await bridge._handle_message(anonymous) == "ANONYMOUS_OR_THREADED"
        assert await bridge._handle_message(terminal, update_id=13) == "NOT_ADDRESSED"
        assert bridge.telegram.sent == []  # type: ignore[attr-defined]
        assert store.next_request() is None

    try:
        asyncio.run(exercise())
    finally:
        store.close()


def test_restart_blocks_inflight_without_reinjecting(tmp_path: Path) -> None:
    config = _load_config(tmp_path)
    store = BridgeStore(config.state_path)
    telegram = _FakeTelegram()
    bridge = TelegramPeerBridge(
        config=config,
        store=store,
        telegram=telegram,  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    request = ParsedRequest(task="MUNERMAN", request_id="req-running", body="status")
    now = int(time.time())
    assert store.queue_request(
        sender_id=9130709860,
        request=request,
        chat_id=config.chat_id,
        message_id=88,
        created_at=now,
        expires_at=now + 300,
        queue_limit=16,
    )
    row = store.next_request()
    assert row is not None
    store.set_running(row, "[marker]")

    async def exercise() -> None:
        worker = asyncio.create_task(bridge._work_queue())
        for _ in range(50):
            if telegram.sent:
                break
            await asyncio.sleep(0.01)
        bridge.stop_event.set()
        await worker

    try:
        asyncio.run(exercise())
        assert len(telegram.sent) == 1
        assert str(telegram.sent[0]["text"]).startswith("BLOCKED")
        db = sqlite3.connect(config.state_path)
        try:
            status, code = db.execute(
                "SELECT status,failure_code FROM requests"
            ).fetchone()
        finally:
            db.close()
        assert status == "BLOCKED"
        assert code == "BRIDGE_RESTARTED_DURING_DISPATCH"
    finally:
        store.close()


def test_rollout_egress_is_limited_to_correlated_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _load_config(tmp_path)
    rollout = tmp_path / "rollout-session.jsonl"
    rollout.write_text(
        json.dumps(
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "private old transcript"}],
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    start_offset = rollout.stat().st_size
    route = LiveRoute(
        pane_id="%1",
        pane_pid=1,
        codex_pid=2,
        session_id="01a23f7e-ba0c-7451-93cc-18c39f302b35",
        rollout_path=rollout,
    )
    adapter = TmuxSessionRoute(config)
    monkeypatch.setattr(adapter, "resolve", lambda: route)
    marker = "[CUS_PEER_REQUEST:abc123]"

    records = [
        {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "owner"}},
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": "owner request"}],
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "private owner answer"}],
            },
        },
        {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": "owner"}},
        {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "peer"}},
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": f"{marker}\nstatus"}],
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "intermediate"}],
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "peer final answer"}],
            },
        },
        {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": "peer"}},
    ]

    async def exercise() -> tuple[str, str]:
        with rollout.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record) + "\n")
        return await adapter.wait_for_result(
            route=route,
            marker=marker,
            start_offset=start_offset,
            timeout_seconds=2,
        )

    turn_id, answer = asyncio.run(exercise())
    assert turn_id == "peer"
    assert answer == "peer final answer"


def test_continuation_requires_open_chain_and_exact_reply_route(tmp_path: Path) -> None:
    config = _load_config(tmp_path)
    store = BridgeStore(config.state_path)
    bridge = TelegramPeerBridge(
        config=config,
        store=store,
        telegram=_FakeTelegram(),  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    now = int(time.time())
    original: dict[str, Any] = {
        "message_id": 100,
        "date": now,
        "chat": {"id": config.chat_id},
        "from": {"id": 9130709860, "is_bot": True},
        "text": "/ask@AcademusArchitectBot task=MUNERMAN request=req-chain status",
    }

    async def exercise() -> None:
        assert await bridge._handle_message(original) == "QUEUED"
        row = store.next_request()
        assert row is not None
        assert store.reserve_delivery(row, "ACK")
        store.finish_delivery(row, "ACK", state="SENT", message_id=501)

        no_reply = dict(original, message_id=101)
        assert await bridge._handle_message(no_reply) == "DUPLICATE_OR_CLOSED_CHAIN"

        wrong_reply = dict(
            original,
            message_id=102,
            reply_to_message={"message_id": 999},
        )
        assert await bridge._handle_message(wrong_reply) == "DUPLICATE_OR_CLOSED_CHAIN"

        continuation = dict(
            original,
            message_id=103,
            reply_to_message={"message_id": 501},
        )
        assert await bridge._handle_message(continuation) == "CONTINUATION_QUEUED"
        assert store.next_continuation(row) is not None

        store.set_terminal(row, status="RESULT", result_text="done")
        closed = dict(
            original,
            message_id=104,
            reply_to_message={"message_id": 501},
        )
        assert await bridge._handle_message(closed) == "DUPLICATE_OR_CLOSED_CHAIN"

    try:
        asyncio.run(exercise())
    finally:
        store.close()


def test_terminal_delivery_initial_attempt_is_recovered_but_never_resent(tmp_path: Path) -> None:
    config = _load_config(tmp_path)
    store = BridgeStore(config.state_path)
    request = ParsedRequest(task="MUNERMAN", request_id="req-terminal", body="status")
    now = int(time.time())
    assert store.queue_request(
        sender_id=9130709860,
        request=request,
        chat_id=config.chat_id,
        message_id=120,
        created_at=now,
        expires_at=now + 300,
        queue_limit=16,
    )
    row = store.next_request()
    assert row is not None
    store.set_terminal(row, status="RESULT", result_text="ready")

    async def run_worker(bridge: TelegramPeerBridge, sent: list[dict[str, object]]) -> None:
        worker = asyncio.create_task(bridge._work_queue())
        for _ in range(50):
            if sent:
                break
            await asyncio.sleep(0.01)
        bridge.stop_event.set()
        await worker

    first_telegram = _FakeTelegram()
    first_bridge = TelegramPeerBridge(
        config=config,
        store=store,
        telegram=first_telegram,  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    try:
        asyncio.run(run_worker(first_bridge, first_telegram.sent))
        assert len(first_telegram.sent) == 1
        assert str(first_telegram.sent[0]["text"]).startswith("RESULT")
    finally:
        store.close()

    reopened = BridgeStore(config.state_path)
    second_telegram = _FakeTelegram()
    second_bridge = TelegramPeerBridge(
        config=config,
        store=reopened,
        telegram=second_telegram,  # type: ignore[arg-type]
        route=_RouteMustNotRun(),  # type: ignore[arg-type]
    )
    try:
        asyncio.run(run_worker(second_bridge, second_telegram.sent))
        assert second_telegram.sent == []
    finally:
        reopened.close()
