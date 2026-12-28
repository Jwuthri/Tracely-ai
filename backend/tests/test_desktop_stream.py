import base64
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Response
from tracely.api.routers.desktop import DesktopRequest, desktop
from tracely.services import desktop_service as service


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"session": "a" * 32, "rollout": "other"},
        {"rollout": "other", "input": {"action": "screenshot"}},
    ],
)
def test_read_only_stream(monkeypatch, fields):
    monkeypatch.setattr(service.settings, "sandbox_backend", "docker")
    with pytest.raises(HTTPException) as exc:
        desktop(DesktopRequest(op="stream", **fields), Response(), None)
    assert exc.value.status_code == 422


def test_stream_checks_owner_session_without_starting_desktop(monkeypatch):
    backend = MagicMock()
    cache = MagicMock()
    cache.__enter__.return_value.get.return_value = '{"id":"different"}'
    monkeypatch.setattr(service, "get_backend", lambda: backend)
    monkeypatch.setattr(service.Redis, "from_url", lambda *a, **kw: cache)
    assert service.desktop_request("p", "u", {"op": "stream", "session": "a" * 32})["expired"]
    backend.create.assert_not_called()
    backend.exec.assert_not_called()


def test_fragment_restarts_on_new_machine_and_bounds_sandbox_output():
    machine = MagicMock(record={"stream": "new"})
    init = b"0000ftyp"
    segment = b"0000moof"
    result = SimpleNamespace(exit_code=0, output=b"7 8\n" + init + segment)
    machine._exec.return_value = result
    chunk = service.live_fragment(machine, {"after": 22, "generation": "old"})
    assert machine._exec.call_args.args[0][-1] == "-1"
    assert chunk["sequence"] == 7
    assert base64.b64decode(chunk["segment"]) == segment
    for data in [b"bad", b"1 8\n" + init + segment, result.output + bytes(1048576)]:
        result.output = data
        assert service.live_fragment(machine, {"after": 2, "generation": "new"}) == {
            "fallback": True
        }
    result.output = b""
    assert service.live_fragment(machine, {}) == {"generation": "new"}
