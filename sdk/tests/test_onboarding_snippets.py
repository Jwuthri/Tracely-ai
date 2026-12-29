"""Check user-facing SDK installation commands against the package metadata."""

import re
import tomllib
from html import unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROJECT = tomllib.loads((ROOT / "sdk/pyproject.toml").read_text())["project"]
SNIPPETS = (
    "sdk/examples/*.py",
    "sdk/examples/README.md",
    "sdk/README.md",
    "README.md",
    "docs/pages/**/*.mdx",
    "docs/pages/**/*.md",
    "guides/*.md",
    "design/part2-tracely/12-prd-automatic-tracing.md",
    "frontend/app/(app)/setup/*.tsx",
    "frontend/app/(marketing)/Landing.tsx",
    "scripts/*.py",
)
INSTALL = re.compile(
    r"""\b(?:pip install|uv add)\s+(?:(?:-U|--upgrade)\s+)?["']?"""
    r"(tracely[\w.-]*)(?:\[([\w,-]+)\])?", re.IGNORECASE
)


def test_install_commands_use_published_distribution_and_extras():
    matched = set()
    for pattern in SNIPPETS:
        for path in ROOT.glob(pattern):
            for package, extras in INSTALL.findall(unescape(path.read_text())):
                matched.add(path.relative_to(ROOT).as_posix())
                assert package == PROJECT["name"], f"{path} installs {package}"
                if extras:
                    unknown = set(extras.split(",")) - PROJECT["optional-dependencies"].keys()
                    assert not unknown, f"{path} uses unknown SDK extras {unknown}"
    assert "sdk/examples/auto_openai.py" in matched
    assert any(path.startswith("frontend/app/(app)/setup/") for path in matched)
