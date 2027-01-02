"""Seed the default project + a dev ingest key + the recommended online evaluators.

The dev ingest key is seeded ONLY with `AUTH_MODE=dev` — `tracely_dev_key` is published in the docs
and is refused once login is on. The default project still gets created; the first person to
register is given it and creates its keys in Settings → API keys."""

from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select

from tracely.auth import ingest_keys
from tracely.auth.principal import PUBLISHED_KEY as DEFAULT_KEY
from tracely.config import settings
from tracely.domain.evaluation.evaluators import TEMPLATES
from tracely.infrastructure.db.engine import SyncSessionLocal
from tracely.infrastructure.db.models import Evaluator, IngestKey, Project

DEFAULT_PROJECT_SLUG = "default"


def _seed_evaluators(s, project_id: str) -> int:
    """Install the recommended evaluator catalog as editable records so online evaluation runs out
    of the box. Existing rows are left untouched (preserves user edits).

    ONLY safe to call on a project this process just created — see `main`. "Idempotent by
    score_name" is not the same as idempotent: a column the user deleted is, by definition, a
    score_name that is no longer present, so re-running this re-creates it."""
    existing = set(
        s.execute(select(Evaluator.score_name).where(Evaluator.project_id == project_id)).scalars()
    )
    added = 0
    for t in TEMPLATES:
        if not t.get("recommended") or t["score_name"] in existing:
            continue
        s.add(Evaluator(
            id=str(uuid4()), project_id=project_id, name=t["name"], description=t.get("description", ""),
            kind=t["kind"], score_name=t["score_name"], level=t["level"], config=t.get("config") or {},
        ))
        added += 1
    if added:
        s.commit()
    return added


def main() -> None:
    with SyncSessionLocal() as s:
        project = s.execute(
            select(Project).where(Project.slug == DEFAULT_PROJECT_SLUG)
        ).scalar_one_or_none()
        created = project is None
        if created:
            project = Project(id=str(uuid4()), slug=DEFAULT_PROJECT_SLUG, name="Default")
            s.add(project)
            s.commit()

        seeded_key: str
        if settings.auth_mode != "dev":
            seeded_key = f"(none: AUTH_MODE={settings.auth_mode}, see Settings → API keys after signing in)"
        else:
            key = s.execute(select(IngestKey).where(ingest_keys.matches(DEFAULT_KEY))).scalar_one_or_none()
            if not key:
                s.add(ingest_keys.build(project.id, "Development", raw=DEFAULT_KEY)[0])
                s.commit()
            seeded_key = DEFAULT_KEY

        # Evaluators are seeded ONCE, when this process creates the project — never on an existing
        # one. This runs as the pre-deploy step on every deploy, and the evaluators a workspace has
        # are user state: deleting a column is a decision, so re-seeding an existing project
        # resurrects every recommended column its owner deliberately removed.
        evaluators = _seed_evaluators(s, project.id) if created else "skipped (project exists)"
        print(f"project_id={project.id}  slug={project.slug}  ingest_key={seeded_key}  evaluators+={evaluators}")


if __name__ == "__main__":
    main()
