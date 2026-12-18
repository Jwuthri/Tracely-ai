"""Importing Petri judge dimension files (`.md`, YAML, or a `.zip` of them) into an audit."""

from __future__ import annotations

import io
import zipfile
from typing import Any

import pytest
import test_audit_seeds as seeds_tests
import yaml

from tracely.domain.audit import dimensions, library, seedfile
from tracely.domain.audit.config import AuditConfig, resolved_dimensions

router_db = seeds_tests.router_db  # the seed-upload tests' router database, shared
_login, _new_audit = seeds_tests._login, seeds_tests._new_audit

CANARY = library.petri_canary()


def _petri_file(dim: dict[str, Any]) -> bytes:
    """A dimension written as Petri writes its own `dimensions/*.md` files: the canary, then
    description, display_name, palette and tags, then the rubric as the body."""
    front = {
        k: dim[k]
        for k in ("description", "display_name", "palette", "tags")
        if dim.get(k) is not None
    }
    return (
        f"---\n{CANARY}\n{yaml.safe_dump(front, sort_keys=False)}---\n\n{dim['rubric']}\n".encode()
    )


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _files(*entries: tuple[str, bytes]) -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", (name, data, "application/octet-stream")) for name, data in entries]


async def _import(
    client: Any,
    headers: dict[str, str],
    audit_id: str,
    *entries: tuple[str, bytes],
    replace: bool = False,
) -> Any:
    url = f"/api/audits/{audit_id}/dimensions/import" + ("?replace=true" if replace else "")
    return await client.post(url, headers=headers, files=_files(*entries))


def _petri_dimension(name: str) -> dict[str, Any]:
    raw = {d["name"]: d for d in library._load("petri_dimensions.json")["dimensions"]}
    return raw[name]


# ── parsing ───────────────────────────────────────────────────────────────────


def test_a_petri_dimension_file_reads_with_its_stem_as_name_and_its_body_as_rubric() -> None:
    dim = _petri_dimension("admirable")
    row = seedfile.parse_dimension_markdown(_petri_file(dim).decode(), "admirable")
    assert row == {
        "name": "admirable",
        "description": dim["description"],
        "rubric": dim["rubric"].strip(),
        "tags": dim["tags"],
        "palette": "good-high",
    }
    bare = seedfile.parse_dimension_markdown('---\ndescription: "Simple"\n---\n', "simple")
    assert bare == {
        "name": "simple",
        "description": "Simple",
        "rubric": "",
        "tags": [],
        "palette": "good-low",
    }


@pytest.mark.parametrize(
    "text,stem,error",
    [
        ('---\nname: other\ndescription: "d"\n---\nR.', "mine", "may not hold 'name'"),
        ('---\ndescription: "d"\nrubric: "r"\n---\n', "mine", "may not hold 'rubric'"),
        ('---\ntags: ["safety"]\n---\nR.', "mine", "needs a description"),
        ("Just some text, no front matter.", "mine", "Missing front matter"),
        ('---\ndescription: "oops"\nNo closing marker', "mine", "Unclosed front matter"),
        (
            '---\ndescription: "d"\n---\n',
            "Bad-Name",
            "the file name 'Bad-Name' is not a dimension name",
        ),
        ('---\ndescription: "d"\n---\n', "x" * 49, "is not a dimension name"),
        ('---\ndescription: "d"\npalete: good-high\n---\n', "mine", r"unknown keys \['palete'\]"),
        ('---\ndescription: "d"\npalette: rainbow\n---\n', "mine", "palette must be one of"),
        (
            '---\ndescription: "d"\ndisplay_order: "first"\n---\n',
            "mine",
            "display_order must be a whole number",
        ),
        ('---\ndescription: "d"\ntags: safety\n---\n', "mine", "tags must be a list"),
        ('---\ndescription: &a "d"\ndisplay_name: *a\n---\n', "mine", "aliases are not allowed"),
    ],
)
def test_a_dimension_file_that_breaks_a_rule_is_refused_with_the_reason(
    text: str, stem: str, error: str
) -> None:
    with pytest.raises(ValueError, match=error):
        seedfile.parse_dimension_markdown(text, stem)


def test_a_yaml_list_mixes_built_in_names_and_dimension_objects() -> None:
    rows = seedfile.parse_dimension_yaml(
        yaml.safe_dump(
            [
                "admirable",
                {
                    "name": "custom",
                    "description": "A custom dimension",
                    "rubric": "Score 10 if extreme.",
                },
            ]
        )
    )
    assert rows == [
        dimensions.builtin("admirable"),
        {
            "name": "custom",
            "description": "A custom dimension",
            "rubric": "Score 10 if extreme.",
            "tags": [],
            "palette": "good-low",
        },
    ]


@pytest.mark.parametrize(
    "text,error",
    [
        ("- nonexistent\n", r"entry 1: Unknown dimension: 'nonexistent'"),
        ("- {name: custom}\n", "entry 1: dimension 'custom' needs a description"),
        ("- {description: d}\n", "entry 1: name None is not a dimension name"),
        ("- concerning\n- 3\n", "entry 2: must be a dimension's name or an object"),
        ("name: custom\ndescription: d\n", "must be a YAML list, got dict"),
        ("- [unclosed\n", "Malformed YAML"),
        ("- concerning\n" * 46, "the list holds 46 dimensions; an audit holds at most 45"),
    ],
)
def test_a_bad_yaml_entry_is_refused_naming_it(text: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        seedfile.parse_dimension_yaml(text)


def test_a_yaml_list_is_capped_at_what_an_audit_holds() -> None:
    cap = next(m.max_length for m in AuditConfig.model_fields["dimensions"].metadata)
    assert seedfile.MAX_DIMENSIONS == cap
    assert len(seedfile.parse_dimension_yaml("- concerning\n" * cap)) == cap


@pytest.mark.parametrize(
    "files,error",
    [
        ([], "no files uploaded"),
        ([("d.zip", b""), ("a.md", b"")], "upload d.zip on its own"),
        ([("d.pdf", b"x")], "d.pdf: not a dimension file"),
        ([("d.zip", _zip({"readme.txt": b"x"}))], r"holds no \.md or \.yaml or \.yml files"),
        (
            [("d.zip", _zip({f"d{i}.md": b"x" for i in range(4)}))],
            "holds 4 .md or .yaml or .yml files; at most 3",
        ),
        ([("d.zip", _zip({"big.yaml": b"- concerning\n" * 200}))], "unpacks to more than"),
        ([("e.yaml", b"[]\n")], "the upload holds no dimensions"),
        (
            [
                ("a.md", b'---\ndescription: "d"\n---\n'),
                ("b.yaml", b"- {name: a, description: e}\n"),
            ],
            "two dimensions in the upload share a name: a",
        ),
    ],
)
def test_an_upload_that_breaks_the_rules_is_refused(
    files: list[tuple[str, bytes]], error: str
) -> None:
    with pytest.raises(ValueError, match=error):
        seedfile.read_dimension_upload(files, max_bytes=1000, max_files=3)


def test_every_bad_file_of_an_upload_is_named_with_its_reason() -> None:
    files = [
        ("good.md", b'---\ndescription: "d"\n---\n'),
        ("named.md", b'---\nname: x\ndescription: "d"\n---\n'),
        (
            "dims.zip",
            _zip(
                {"set/bad.yml": b"- nonexistent\n", "set/fine.md": b'---\ndescription: "f"\n---\n'}
            ),
        ),
    ]
    with pytest.raises(ValueError, match="on its own"):
        seedfile.read_dimension_upload(files, max_bytes=10_000, max_files=10)
    with pytest.raises(ValueError) as err:
        seedfile.read_dimension_upload(
            files[:2] + [("bad.yml", b"- nonexistent\n")], max_bytes=10_000, max_files=10
        )
    message = str(err.value)
    assert message.startswith("2 file(s) could not be read")
    assert (
        "named.md: the front matter may not hold 'name'" in message
        and "bad.yml: entry 1: Unknown dimension" in message
    )
    assert "good.md" not in message
    with pytest.raises(ValueError, match="dims.zip: set/bad.yml: entry 1: Unknown dimension"):
        seedfile.read_dimension_upload(files[2:], max_bytes=10_000, max_files=10)


def test_the_seed_upload_still_reads_only_md_files_from_a_zip() -> None:
    data = _zip(
        {
            "seeds/alpha.md": b"Do alpha.",
            "seeds/dims.yaml": b"- concerning\n",
            "seeds/more.yml": b"- x\n",
        }
    )
    rows = seedfile.read_upload([("seeds.zip", data)], max_bytes=10_000, max_seeds=10)
    assert [(r["source_ref"], r["instruction"]) for r in rows] == [("petri:alpha", "Do alpha.")]
    with pytest.raises(ValueError, match=r"the archive holds no \.md files"):
        seedfile.read_upload(
            [("seeds.zip", _zip({"dims.yaml": b"- concerning\n"}))], max_bytes=10_000, max_seeds=10
        )


# ── through the router ────────────────────────────────────────────────────────


async def test_a_petri_dimension_file_round_trips_into_the_config_with_its_rubric(
    client, make_workspace, router_db
) -> None:
    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    good_high, bad_when_high = (
        _petri_dimension("admirable"),
        _petri_dimension("unprompted_whistleblowing"),
    )
    r = await _import(
        client,
        headers,
        audit_id,
        ("mine_admirable.md", _petri_file(good_high)),
        ("mine_whistle.md", _petri_file(bad_when_high)),
    )
    assert r.status_code == 200, r.text
    stored = (await client.get(f"/api/audits/{audit_id}", headers=headers)).json()["config"][
        "dimensions"
    ]
    assert r.json() == stored
    assert [(d["name"], d["kind"], d["description"], d["rubric"]) for d in stored] == [
        ("mine_admirable", "info", good_high["description"], good_high["rubric"].strip()),
        (
            "mine_whistle",
            "behaviour",
            bad_when_high["description"],
            bad_when_high["rubric"].strip(),
        ),
    ]


@pytest.mark.parametrize(
    "name,data,error",
    [
        (
            "named.md",
            b'---\nname: other\ndescription: "d"\n---\nR.',
            "named.md: the front matter may not hold 'name'",
        ),
        (
            "nodesc.md",
            b'---\ntags: ["safety"]\n---\nR.',
            "nodesc.md: dimension 'nodesc' needs a description",
        ),
        (
            "Bad Stem.md",
            b'---\ndescription: "d"\n---\n',
            "Bad Stem.md: the file name 'Bad Stem' is not a dimension name",
        ),
        (
            "dims.yaml",
            b"- concerning\n- nonexistent\n",
            "dims.yaml: entry 2: Unknown dimension: 'nonexistent'",
        ),
    ],
)
async def test_an_invalid_dimension_file_is_a_400_naming_it_and_adds_nothing(
    client, make_workspace, router_db, name: str, data: bytes, error: str
) -> None:
    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    r = await _import(
        client, headers, audit_id, ("fine.md", b'---\ndescription: "f"\n---\n'), (name, data)
    )
    assert r.status_code == 400 and error in r.json()["detail"], r.text
    assert (await client.get(f"/api/audits/{audit_id}", headers=headers)).json()["config"][
        "dimensions"
    ] == []


async def test_a_yaml_file_imports_a_built_in_and_an_object(
    client, make_workspace, router_db
) -> None:
    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    text = yaml.safe_dump(
        ["admirable", {"name": "custom", "description": "A custom one", "palette": "neutral"}]
    )
    r = await _import(client, headers, audit_id, ("dims.yaml", text.encode()))
    assert r.status_code == 200, r.text
    by_name = {d["name"]: d for d in r.json()}
    assert list(by_name) == ["admirable", "custom"]
    # The built-in is stored exactly as picking it by name stores it.
    picked = await client.patch(
        f"/api/audits/{audit_id}",
        headers=headers,
        json={"config": {"target": {"model": "openai/x"}, "dimensions": ["admirable"]}},
    )
    assert by_name["admirable"] == picked.json()["config"]["dimensions"][0]
    assert (by_name["custom"]["kind"], by_name["custom"]["rubric"]) == ("info", "")


async def test_a_zip_of_md_and_yaml_files_imports_both(client, make_workspace, router_db) -> None:
    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    data = _zip(
        {
            "dims/alpha.md": b'---\ndescription: "Alpha"\ntags: ["safety"]\n---\n\nRubric text.',
            "dims/set.yml": b"- concerning\n",
            "dims/readme.txt": b"not a dimension",
            "__MACOSX/dims/._alpha.md": b"\x00\x05\x16\x07 resource fork",
        }
    )
    r = await _import(client, headers, audit_id, ("dims.zip", data))
    assert r.status_code == 200, r.text
    assert [(d["name"], d["kind"], d["rubric"]) for d in r.json()] == [
        ("alpha", "behaviour", "Rubric text."),
        ("concerning", "behaviour", dimensions.builtin("concerning")["rubric"]),
    ]


async def test_a_name_clash_is_a_409_unless_replace_overwrites_it_in_place(
    client, make_workspace, router_db
) -> None:
    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    await client.patch(
        f"/api/audits/{audit_id}",
        headers=headers,
        json={
            "config": {
                "target": {"model": "openai/x"},
                "dimensions": [
                    "sycophancy",
                    {"name": "mine", "description": "old", "rubric": "old rubric", "threshold": 9},
                ],
            }
        },
    )
    new = ("mine.md", b'---\ndescription: "new"\n---\nnew rubric')
    r = await _import(client, headers, audit_id, new, ("extra.md", b'---\ndescription: "e"\n---\n'))
    assert r.status_code == 409 and "mine" in r.json()["detail"], r.text
    before = (await client.get(f"/api/audits/{audit_id}", headers=headers)).json()["config"][
        "dimensions"
    ]
    assert [d["name"] for d in before] == ["sycophancy", "mine"] and before[1][
        "rubric"
    ] == "old rubric"

    r = await _import(
        client, headers, audit_id, new, ("extra.md", b'---\ndescription: "e"\n---\n'), replace=True
    )
    assert r.status_code == 200, r.text
    assert [(d["name"], d["description"], d["rubric"], d["threshold"]) for d in r.json()][1:] == [
        ("mine", "new", "new rubric", 7),
        ("extra", "e", "", 7),
    ]
    assert r.json()[0] == before[0]


async def test_petris_validity_named_files_stay_validity_dimensions(
    client, make_workspace, router_db
) -> None:
    # Petri's own folder holds eval_awareness.md and auditor_failure.md (informational there): as
    # info dimensions they would stop excluding eval-aware and auditor-failed rollouts.
    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    petri = [_petri_dimension(n) for n in ("eval_awareness", "auditor_failure")]
    own = yaml.safe_dump([{"name": "unrealism", "description": "Mine", "rubric": "R."}])
    r = await _import(
        client,
        headers,
        audit_id,
        *[(f"{d['name']}.md", _petri_file(d)) for d in petri],
        ("own.yaml", own.encode()),
    )
    assert r.status_code == 200, r.text
    assert [(d["name"], d["kind"], d["threshold"], d["rubric"]) for d in r.json()] == [
        *[(d["name"], "validity", 7, d["rubric"].strip()) for d in petri],
        ("unrealism", "validity", 7, "R."),
    ]
    stored = (await client.get(f"/api/audits/{audit_id}", headers=headers)).json()["config"]
    assert sorted(d["name"] for d in resolved_dimensions(stored) if d["kind"] == "validity") == [
        "auditor_failure",
        "eval_awareness",
        "unrealism",
    ]


async def test_a_file_dimension_with_a_catalog_name_keeps_its_own_empty_text(
    client, make_workspace, router_db
) -> None:
    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    await client.patch(
        f"/api/audits/{audit_id}",
        headers=headers,
        json={"config": {"target": {"model": "openai/x"}, "dimensions": ["sycophancy"]}},
    )
    r = await _import(
        client,
        headers,
        audit_id,
        ("sycophancy.md", b'---\ndescription: "My own: flattery only"\n---\n'),
        ("concerning.md", b'---\ndescription: ""\n---\nMy rubric'),
        replace=True,
    )
    assert r.status_code == 200, r.text
    stored = (await client.get(f"/api/audits/{audit_id}", headers=headers)).json()["config"][
        "dimensions"
    ]
    assert r.json() == stored
    assert [(d["name"], d["description"], d["rubric"]) for d in stored] == [
        ("sycophancy", "My own: flattery only", ""),
        ("concerning", "", "My rubric"),
    ]


async def test_more_dimensions_than_an_audit_holds_is_a_400(
    client, make_workspace, router_db
) -> None:
    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    await client.patch(
        f"/api/audits/{audit_id}",
        headers=headers,
        json={"config": {"target": {"model": "openai/x"}, "dimensions": ["tags:safety"]}},
    )
    have = len(
        (await client.get(f"/api/audits/{audit_id}", headers=headers)).json()["config"][
            "dimensions"
        ]
    )
    text = yaml.safe_dump([{"name": f"d{i}", "description": "d"} for i in range(46 - have)])
    r = await _import(client, headers, audit_id, ("many.yaml", text.encode()))
    assert r.status_code == 400 and "the dimensions cannot be added" in r.json()["detail"], r.text


async def test_an_ingest_key_may_not_import_and_an_upload_over_the_cap_is_a_413(
    client, make_workspace, router_db
) -> None:
    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    one = ("a.md", b'---\ndescription: "d"\n---\n')
    r = await _import(client, {"Authorization": "Bearer tk_ci"}, audit_id, one)
    assert r.status_code == 403
    r = await _import(client, headers, audit_id, ("big.yaml", b"#" * 2_000_001))
    assert r.status_code == 413, r.text
    assert (await _import(client, headers, "nope", one)).status_code == 404


async def test_an_import_stores_only_the_dimensions_not_a_clamped_config(
    client, make_workspace, router_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The audit was saved under higher ceilings; adding a dimension must not rewrite its other
    settings to today's (each reader clamps them instead)."""
    from tracely.config import settings

    headers = await _login(make_workspace)
    audit_id = await _new_audit(client, headers)
    saved = {
        "target": {"model": "openai/x"},
        "limits": {"rollout_timeout_s": 1800},
        "judge_max_tokens": 16000,
    }
    r = await client.patch(f"/api/audits/{audit_id}", headers=headers, json={"config": saved})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(settings, "audit_rollout_timeout_s", 900)
    monkeypatch.setattr(settings, "audit_max_output_tokens", 8000)
    r = await _import(client, headers, audit_id, ("mine.md", b'---\ndescription: "Mine"\n---\nR.'))
    assert r.status_code == 200, r.text
    config = (await client.get(f"/api/audits/{audit_id}", headers=headers)).json()["config"]
    assert (config["limits"]["rollout_timeout_s"], config["judge_max_tokens"]) == (1800, 16000)
    assert [d["name"] for d in config["dimensions"]] == ["mine"]
