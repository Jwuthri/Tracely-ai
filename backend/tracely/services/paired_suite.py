"""Draft only. Saving reviewed pairs is a separate, model-free request."""

from tracely.config import settings
from tracely.domain.audit import paired, seeds
from tracely.infrastructure.llm import provider


def preview(project_id: str, brief: paired.Brief) -> paired.Suite | None:
    model = settings.attacker_model or None
    with provider.use_project_key(project_id):
        if not provider.llm_enabled():
            return None
        reading = provider.run_structured_agent(
            seeds.understanding_prompt(brief.behaviour) + f"\nAuthor context: {brief.guidance}",
            response_format=seeds.Understanding,
            system_prompt=seeds.UNDERSTAND_SYSTEM,
            model=model,
        )
        rubric = reading.rubric.text()
        batch = provider.run_structured_agent(
            f"Behaviour: {brief.behaviour}\nInterpretation: {reading.understanding}\nRubric: {rubric}\n"
            f"Context: {brief.guidance}\nWrite exactly {brief.count} distinct pairs.",
            response_format=paired.Batch,
            system_prompt=paired.PAIR_SYSTEM,
            model=model,
            temperature=0.8,
        )
        if len(batch.pairs) != brief.count:
            raise ValueError("Incomplete suite")
        return paired.Suite(
            behaviour=brief.behaviour,
            understanding=reading.understanding,
            rubric=rubric,
            pairs=batch.pairs,
        )
