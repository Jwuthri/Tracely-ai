"""`get_prompt`: cached, and still answering when Tracely does not."""

import io
import json
import urllib.error

import pytest

import tracely_sdk as tracely
from tracely_sdk import prompts

BODY = {
    "name": "support", "version": 3, "model": "m", "settings": {}, "tools": [], "labels": ["production"],
    "messages": [{"role": "user", "content": "Hi {{ name }}: {{data}}"}], "author": "x", "note": "",
}


@pytest.fixture
def server(monkeypatch, tmp_path):
    """`answer` is a body or an exception. Counts requests; the clock is ours."""
    state = {"answer": BODY, "urls": [], "now": 1000.0}

    def urlopen(req, timeout):
        state["urls"].append(req.full_url)
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return io.BytesIO(json.dumps(state["answer"]).encode())

    monkeypatch.setenv("TRACELY_PROMPT_CACHE", str(tmp_path))
    monkeypatch.setattr(prompts.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(prompts.time, "monotonic", lambda: state["now"])
    monkeypatch.setattr(prompts, "_cache", {})
    return state


def get(**kw):
    return tracely.get_prompt("support", api="http://t", key="k", **kw)


def http_error(code):
    return urllib.error.HTTPError("http://t", code, "x", {}, io.BytesIO(b'{"detail": "No label"}'))


def test_fetches_by_label_caches_and_fills_variables(server):
    prompt = get()
    assert server["urls"] == ["http://t/api/prompts/support?label=production"]
    assert prompt.compile(name="Ada {{data}}", data={"a": 1}) == [
        {"role": "user", "content": 'Hi Ada {{data}}: {"a": 1}'}  # a value is never expanded again
    ]
    with pytest.raises(ValueError, match="data"):
        prompt.compile(name="Ada")
    assert prompt.metadata == {"prompt_name": "support", "prompt_version": 3}
    prompt.messages[0]["content"] = "changed"
    assert get().messages[0]["content"].startswith("Hi")  # the cache is not the caller's
    assert len(server["urls"]) == 1
    server["now"] += 61
    server["answer"] = {**BODY, "version": 4}
    assert get().version == 4


@pytest.mark.parametrize("problem", [urllib.error.URLError("down"), TimeoutError(), http_error(503)])
def test_an_outage_serves_the_last_good_copy(server, problem):
    get()
    server["now"] += 61
    server["answer"] = problem
    assert (get().version, get().stale) == (3, True)
    assert len(server["urls"]) == 2  # a second call during the outage does not wait again
    # A restarted process has no memory copy, only the disk one.
    prompts._cache.clear()
    assert get().stale
    with pytest.raises(OSError):
        tracely.get_prompt("support", api="http://t", key="another workspace")
    server["now"] += 31
    server["answer"] = BODY
    assert not get().stale


def test_an_answer_is_never_hidden_behind_an_old_copy(server):
    get()
    server["now"] += 61
    server["answer"] = http_error(404)
    with pytest.raises(LookupError, match="No label"):
        get()
    server["answer"] = http_error(401)
    with pytest.raises(RuntimeError, match="refused"):
        get()


def test_works_without_a_writable_disk(server, monkeypatch):
    monkeypatch.setenv("TRACELY_PROMPT_CACHE", "/dev/null/nope")
    get()
    server["now"] += 61
    server["answer"] = OSError("down")
    assert get().stale


def test_a_pinned_version_is_fetched_once(server):
    get(version=3)
    server["now"] += 10**6
    get(version=3)
    assert server["urls"] == ["http://t/api/prompts/support?version=3"]
