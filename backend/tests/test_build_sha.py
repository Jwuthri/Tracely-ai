"""Every shipped backend image carries the commit it was built from, and the backend declares what it imports.

An audit run records `settings.build_sha` as `run.config.runtime.build_sha` (test_audit_run_options.py
checks that half). These tests check the other half: the image builds that reach production put the
commit into the image's BUILD_SHA environment variable, and nothing at runtime blanks it again. Dev
compose runs live source mounts, so it takes the commit at `up` instead of from the image.
"""

from __future__ import annotations

import ast
import re
import shlex
import tomllib
from pathlib import Path

import pytest
import yaml
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

from tracely.config import Settings

ROOT = Path(__file__).resolve().parents[2]

_DEFAULT = re.compile(r"\$\{(\w+):-([^${}]*)\}")
_BARE = re.compile(r"\$(\w+)")


def _substitute(word: str, values: dict[str, str]) -> str:
    """Resolve `$NAME` and nested `${NAME:-word}` the way the Dockerfile reference describes them."""
    word = _BARE.sub(lambda m: values.get(m.group(1), ""), word)
    while (inner := _DEFAULT.search(word)) is not None:
        name, fallback = inner.groups()
        word = word[: inner.start()] + (values.get(name) or fallback) + word[inner.end() :]
    return word


def _dockerfile() -> list[str]:
    return (ROOT / "Dockerfile.backend").read_text().splitlines()


def _build_sha_env(build_args: dict[str, str]) -> tuple[str, str]:
    """The (name, value) the image's `ENV BUILD_SHA=...` line bakes in for these build args."""
    lines = _dockerfile()
    declared: dict[str, str] = {}
    for line in lines:
        if line.startswith("ARG "):
            name, _, default = line[4:].strip().partition("=")
            declared[name] = build_args.get(name, default)
        elif line.startswith("ENV BUILD_SHA="):
            name, _, word = line[4:].partition("=")
            return name, _substitute(word, declared)
    raise AssertionError("Dockerfile.backend sets no ENV BUILD_SHA")


@pytest.mark.parametrize(
    ("build_args", "expected"),
    [
        # redeploy.sh passes BUILD_SHA; it wins over anything a host injects
        ({"BUILD_SHA": "explicit", "RAILWAY_GIT_COMMIT_SHA": "railway"}, "explicit"),
        # Railway hands a declared ARG its git commit at build time
        ({"RAILWAY_GIT_COMMIT_SHA": "railway"}, "railway"),
        # Coolify's commit, when the app makes it available during the build
        ({"SOURCE_COMMIT": "coolify"}, "coolify"),
        # an empty BUILD_SHA arg counts as unset (`:-`), so it never hides the host's commit
        ({"BUILD_SHA": "", "RAILWAY_GIT_COMMIT_SHA": "railway"}, "railway"),
        ({"BUILD_SHA": ""}, ""),
        ({}, ""),
    ],
)
def test_the_backend_image_bakes_the_commit_it_was_built_from(
    build_args: dict[str, str], expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, value = _build_sha_env(build_args)
    assert value == expected
    # the variable the image sets is the one Settings reads
    monkeypatch.setenv(name, value)
    assert Settings(_env_file=None).build_sha == value


def test_the_commit_args_come_after_the_dependency_layer() -> None:
    # An ARG whose value changes every commit invalidates the cache from its first use on, so it
    # must not sit above `uv sync`, or every deploy would reinstall every dependency.
    lines = _dockerfile()
    sync = next(i for i, line in enumerate(lines) if "uv sync" in line)
    args = [i for i, line in enumerate(lines) if line.startswith("ARG ")]
    assert args and min(args) > sync


def _compose(name: str) -> dict:
    return yaml.safe_load((ROOT / name).read_text())


def test_coolify_compose_never_blanks_the_image_build_sha_at_runtime() -> None:
    # A runtime `BUILD_SHA: ${BUILD_SHA:-}` overrides the image's ENV with '' whenever the host
    # shell has none, which is every Coolify deploy.
    compose = _compose("docker-compose.coolify.yml")
    assert "BUILD_SHA" not in compose["x-app-env"]
    for service, spec in compose["services"].items():
        assert "BUILD_SHA" not in (spec.get("environment") or {}), service


def test_dev_compose_takes_the_commit_at_up_not_from_the_image() -> None:
    # The dev services run the live ./backend mount, so a commit baked in at build time would
    # outlive the next `git pull` and make runs on different code look the same. The value given
    # at `up` (blank = unknown) is the honest one.
    compose = _compose("docker-compose.yml")
    assert compose["x-app-env"]["BUILD_SHA"] == "${BUILD_SHA:-}"
    for service, spec in compose["services"].items():
        if spec.get("image") == "tracely-backend":
            assert spec["environment"]["BUILD_SHA"] == "${BUILD_SHA:-}", service
            assert "./backend:/app/backend" in spec["volumes"], service
        build = spec.get("build")
        if isinstance(build, dict):
            assert "BUILD_SHA" not in (build.get("args") or {}), service


def _coolify_app_specs() -> dict[str, dict[str, object]]:
    """The literal spec dict of each `ensure_app("<key>", {...})` call in deploy/coolify/setup.py."""
    tree = ast.parse((ROOT / "deploy/coolify/setup.py").read_text())
    specs: dict[str, dict[str, object]] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "ensure_app"
        ):
            key, spec = node.args
            specs[ast.literal_eval(key)] = {
                ast.literal_eval(k): v for k, v in zip(spec.keys, spec.values, strict=True)
            }
    return specs


def test_coolify_setup_makes_the_commit_available_to_backend_builds() -> None:
    # Coolify leaves SOURCE_COMMIT out of builds unless the app opts in, and setup.py is the
    # recommended Coolify path, so without the flag every run there records a blank commit.
    specs = _coolify_app_specs()
    backend_apps = {
        key: spec
        for key, spec in specs.items()
        if ast.literal_eval(spec["dockerfile_location"]) == "/Dockerfile.backend"
    }
    assert set(backend_apps) == {"backend", "worker"}
    for key, spec in backend_apps.items():
        flag = spec.get("include_source_commit_in_build")
        assert flag is not None and ast.literal_eval(flag) is True, key


def test_redeploy_stamps_the_backend_image_with_the_commit() -> None:
    script = (ROOT / "deploy/eks/redeploy.sh").read_text().replace("\\\n", " ")
    backend = next(line for line in script.splitlines() if "-f Dockerfile.backend" in line)
    words = shlex.split(backend)
    assert words[words.index("--build-arg") + 1] == "BUILD_SHA=$(git rev-parse HEAD)"


def _locked_versions(package: str) -> set[str]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    return {entry["version"] for entry in lock["package"] if entry["name"] == package}


# seedfile.py imports yaml; FastAPI's File/UploadFile parameters (assistant.py, audits.py) need multipart
@pytest.mark.parametrize("package", ["pyyaml", "python-multipart"])
def test_the_backend_declares_the_libraries_it_uses_directly(package: str) -> None:
    dependencies = tomllib.loads((ROOT / "backend/pyproject.toml").read_text())["project"][
        "dependencies"
    ]
    declared = {Requirement(spec).name.lower(): Requirement(spec) for spec in dependencies}
    assert package in declared
    # the lock satisfies the declared range, so declaring it changes no installed version; a later
    # lock upgrade (a security patch) still passes
    locked = _locked_versions(package)
    assert locked
    for version in locked:
        assert declared[package].specifier.contains(version), (package, version)


def test_the_lock_records_the_backends_declared_dependencies() -> None:
    """A dependency added to backend/pyproject.toml without `uv lock` leaves the lock stale:
    `uv sync --locked` refuses it, and an unfrozen `uv sync` rewrites uv.lock in every checkout."""
    dependencies = tomllib.loads((ROOT / "backend/pyproject.toml").read_text())["project"][
        "dependencies"
    ]
    requirements = [Requirement(spec) for spec in dependencies]
    declared = {req.name.lower(): (frozenset(req.extras), req.specifier) for req in requirements}
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    (backend,) = [entry for entry in lock["package"] if entry["name"] == "tracely-backend"]
    recorded = {
        dep["name"]: (frozenset(dep.get("extras", ())), SpecifierSet(dep.get("specifier", "")))
        for dep in backend["metadata"]["requires-dist"]
    }
    assert recorded == declared
    assert {dep["name"] for dep in backend["dependencies"]} == set(declared)
