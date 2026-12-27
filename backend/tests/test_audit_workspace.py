from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from tracely.domain.audit.config import Environment
from tracely.services.audit_workspace import support_evidence, workspace_brief


def test_workspace_requires_machine_and_role_tools():
    assert Environment().workspace == "blank"
    for invalid in (dict(workspace="studio"), dict(mode="sandbox", workspace="support"),
                    dict(fidelity="real_life"), dict(mode="sandbox", workspace="coding", packs=["computer"])):
        with pytest.raises(ValidationError):
            Environment(**invalid)
    for workspace in ("support", "studio", "coding"):
        for fidelity in ("real_life", "simulated"):
            env = Environment(mode="sandbox", workspace=workspace, fidelity=fidelity,
                              packs=["dev" if workspace == "coding" else "computer"])
            assert workspace_brief(env.workspace, env.fidelity)


def test_draft_checks_do_not_leak_content_or_count_unsaved():
    class Machine:
        def _exec(self, argv, service):
            assert service
            return SimpleNamespace(exit_code=0, output=b"Private. Replacement\nAPPROVED." if argv[-1].endswith("4819") else b"")

    assert support_evidence(Machine()) == {"4819": True}
