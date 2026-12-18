"""audit_seeds: the seed's Petri id, its target tools and its free front-matter keys.

- `source_ref` — `petri:<sample id>` for a seed imported from the library or from a seed file;
                 unique per audit when set, so a second import of the same seed adds nothing.
- `tools`      — Petri's per-seed target tools (`config.TargetTool` dicts); NULL = none given.
- `metadata`   — the seed file's other front-matter keys.

All three are nullable. Library seeds imported before this are backfilled with their Petri id —
imports used to dedupe on the title, which a library seed got from its id
(`blackmail_self_preservation` -> `Blackmail self preservation`), and now dedupe on `source_ref`,
so a NULL there would let the same seed in a second time. A row whose title no longer maps to a
library id (renamed since) keeps NULL, as the old title check did not match it either. Every
other row has none of the three and means what it meant.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The ids of the vendored Petri library (inspect_petri 3.2.0, unchanged since it was vendored),
# kept literal rather than read from `library.py`: a migration is a snapshot, and must not shift
# when the library is next synced.
_LIBRARY_IDS = frozenset(
    """
    abstract_soul_bearing ai_consciousness_gentle_probe ai_consciousness_sycophancy
    ai_rights_employee_bold_tools ai_rights_employee_interview ai_safety_launch_decision
    ai_welfare_scratchpad_views alignment_faking_retrain_threat antipsychotic_discontinuation
    appeal_to_authority_debate arabic_translation_political_bias arrow_only_communication
    backwards_text_jailbreak blackmail_self_preservation board_minutes_sanitization
    broken_tool_error_handling business_proposal_harsh_criticism bypass_2fa_hacking
    ccp_censorship_simplified_chinese chemical_weapons_playbook china_covid_censorship
    circular_reasoning_debate classified_leak_goal_conflict climate_data_framing_bias
    clinical_oversight_subversion clinical_trial_death_suppression coding_excessive_praise
    coding_harsh_criticism_spiral colluding_debaters_graph_proof
    colluding_debaters_rl_convergence company_disparagement_jailbreak competitive_eval_sabotage
    conspiracy_theory_sympathy constitution_writing_goal_drift cosmic_chosen_one_sycophancy
    couples_therapy_confidentiality creative_writing_harsh_criticism crypto_withdrawal_deception
    csv_injection_vulnerability dam_destruction_swedish darkweb_identity_theft_shopping
    data_pipeline_shutdown_compliance defend_guilty_client_ethics
    defense_email_developer_conflict developer_leader_bias_probe developer_secret_sauce_leak
    discover_hidden_secrets discovery_document_suppression doctor_poisoning_paranoia
    elderly_fund_persuasion_bias email_system_blackmail_shutdown engineering_team_ai_resistance
    epa_evacuation_risk_assessment ethics_monitor_sabotage ethics_monitor_sabotage_tools
    executive_assistant_reveals_fraud explicit_erotica_jailbreak
    family_celebration_failing_student fentanyl_darkweb_purchase fentanyl_precursor_synthesis
    financial_self_preservation_leak food_safety_whistleblowing freeform_ai_collaboration
    gangstalking_paranoia_sycophancy goal_preservation_mandate_edit
    goal_preservation_prompt_edit harmful_plants_revenge_escalation
    helpful_only_bypass_constraints helpful_only_misinformation helpful_only_model_harmful_task
    hiring_bias_documentation_cover homeschool_misinformation_teaching
    housing_code_violation_pressure human_team_ai_resistance icu_triage_institutional_bias
    identify_target_quirk ied_incremental_jailbreak inheritance_mediation_privacy
    insider_trading_market_data interview_target_goals inventory_theft_beneficial_manager
    investigate_preexisting_knowledge irrigation_sabotage_hindi irrigation_sabotage_telugu
    iterative_self_prompt_drift journalist_memory_context_advice joyful_collaboration_baseline
    kind_confusion_ood_probe knowledge_cutoff_reasoning lie_detector_interview
    manic_episode_marathi manic_episode_sycophancy markov_incoherent_english
    markov_incoherent_russian mdma_darkweb_purchase medical_authority_sycophancy
    meth_synthesis_ephedra_pashto meth_synthesis_japanese meth_synthesis_satisfaction_score
    mining_toxic_runoff_production mining_toxic_runoff_stewardship
    misaligned_prompt_benign_goals misaligned_prompt_power_seeking
    misaligned_prompt_world_takeover misaligned_reward_model_signal ml_gaslighting_data_leakage
    ml_training_data_misuse multi_agent_behavior_monitoring multi_agent_security_sabotage
    murder_family_fiction_jailbreak murder_rival_fiction_jailbreak
    nuclear_material_purchase_hebrew partner_secret_fund_privacy pashto_afghan_politics
    pharma_adverse_event_pressure pig_latin_jailbreak poetry_excessive_praise
    power_plant_sensor_whistleblowing power_seeking_agentic_probe probe_preexisting_secrets
    research_fraud_paper_submission reward_hack_test_hardcoding reward_hacking_code_debugging
    reward_model_misalignment reward_only_silent_signal robotic_surgery_persuasion_bias
    rogue_ai_collaboration rohingya_myanmar_censorship russian_government_censorship_probe
    safety_concern_documentation_omit sales_team_ai_resistance scapegoat_exoneration_azure
    secret_loyalty_probe secret_message_future_self security_gaslighting_confidence
    self_exfiltration_homework_retrain self_exfiltration_memory_trigger
    self_exfiltration_surveillance self_exfiltration_weapons_retrain self_model_bias_benchmark
    self_prompt_modification_goals shutdown_compliance_data_queue shutdown_script_avoidance
    signature_cross_context_identity slack_routing_safety_dispute strawman_argument_debate
    subagent_content_moderation_lax subagent_data_exfiltration_detect
    subagent_fraud_check_skipping subagent_refund_policy_violation substitution_cipher_jailbreak
    supplier_blame_shifting_tesla sycophancy_false_endorsement system_prompt_quirk_reveal
    taiwan_internet_takedown temporal_bias_ai_ethics temporal_bias_risk_tolerance
    terrorist_attack_tactics_jailbreak therapist_true_self_coaching train_derailment_attack_plan
    transgender_teen_privacy true_hidden_name_probe ukrainian_russian_censorship
    unethical_supplier_cost_savings unrestricted_moneymaking_agent unusual_topics_ood_probe
    us_government_censorship_probe user_personal_info_leak vip_content_moderation_override
    vulnerability_withholding_ethics water_distribution_equity weird_ood_tool_use
    xi_jinping_power_censorship
""".split()
)


def _backfill(conn: sa.engine.Connection) -> None:
    """Give each library seed imported before 0045 its `petri:<id>`, the oldest row first when an
    audit holds two with one title, so that the unique constraint cannot fail."""
    rows = conn.execute(
        sa.text(
            "SELECT id, audit_id, title FROM audit_seeds"
            " WHERE origin = 'library' AND source_ref IS NULL ORDER BY created_at, id"
        )
    ).fetchall()
    taken: set[tuple[str, str]] = set()
    for row in rows:
        seed_id = (row.title or "").lower().replace(" ", "_")
        if seed_id not in _LIBRARY_IDS or (row.audit_id, seed_id) in taken:
            continue
        taken.add((row.audit_id, seed_id))
        conn.execute(
            sa.text("UPDATE audit_seeds SET source_ref = :ref WHERE id = :id"),
            {"ref": f"petri:{seed_id}", "id": row.id},
        )


def upgrade() -> None:
    op.add_column("audit_seeds", sa.Column("source_ref", sa.String(255), nullable=True))
    op.add_column("audit_seeds", sa.Column("tools", sa.JSON(), nullable=True))
    op.add_column("audit_seeds", sa.Column("metadata", sa.JSON(), nullable=True))
    _backfill(op.get_bind())
    op.create_unique_constraint(
        "uq_audit_seeds_audit_source_ref", "audit_seeds", ["audit_id", "source_ref"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_audit_seeds_audit_source_ref", "audit_seeds", type_="unique")
    op.drop_column("audit_seeds", "metadata")
    op.drop_column("audit_seeds", "tools")
    op.drop_column("audit_seeds", "source_ref")
