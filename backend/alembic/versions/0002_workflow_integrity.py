"""Workflow integrity: decision payloads, quarantine signatures, export clock coverage, evidence protection.

Revision ID: 0002_workflow_integrity
Revises: 0001_initial_schema
Create Date: 2026-12-16
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("signatures", sa.Column("decision_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column("exports", sa.Column("covered_clocks", postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                                       server_default=sa.text("'[]'::jsonb")))
    op.alter_column("intake_quarantine", "status", existing_type=sa.String(length=16), type_=sa.String(length=32),
                    existing_nullable=False)
    op.add_column("intake_quarantine", sa.Column("resolution_kind", sa.String(length=32), nullable=True))
    op.add_column("intake_quarantine", sa.Column("signature_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_quarantine_signature", "intake_quarantine", "signatures", ["signature_id"], ["id"])
    op.add_column("followup_decisions", sa.Column("assessment_snapshot", postgresql.JSONB(astext_type=sa.Text()),
                                                   nullable=True))
    op.add_column("followup_decisions", sa.Column("receipt_snapshot", postgresql.JSONB(astext_type=sa.Text()),
                                                   nullable=True))
    op.add_column("followup_decisions", sa.Column("rule_version", sa.String(length=64), nullable=True))
    op.add_column("followup_decisions", sa.Column("config_revision_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_followup_config", "followup_decisions", "config_revisions",
                          ["config_revision_id"], ["id"])

    op.execute("""
        CREATE FUNCTION soh_protect_intake_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.raw_record IS DISTINCT FROM NEW.raw_record
             OR OLD.narrative IS DISTINCT FROM NEW.narrative
             OR OLD.checksum IS DISTINCT FROM NEW.checksum
             OR OLD.source_id IS DISTINCT FROM NEW.source_id
             OR OLD.channel IS DISTINCT FROM NEW.channel
             OR OLD.original_company_received_raw IS DISTINCT FROM NEW.original_company_received_raw THEN
            RAISE EXCEPTION 'intake_items source evidence columns are immutable'
              USING ERRCODE = 'integrity_constraint_violation';
          END IF;
          RETURN NEW;
        END $$;
    """)
    op.execute("""
        CREATE TRIGGER intake_items_protect_evidence
        BEFORE UPDATE ON intake_items
        FOR EACH ROW EXECUTE FUNCTION soh_protect_intake_evidence();
    """)
    op.execute("""
        CREATE FUNCTION soh_protect_quarantine_raw() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.raw_record IS DISTINCT FROM NEW.raw_record
             OR OLD.error_code IS DISTINCT FROM NEW.error_code
             OR OLD.error_detail IS DISTINCT FROM NEW.error_detail
             OR OLD.row_number IS DISTINCT FROM NEW.row_number
             OR OLD.batch_id IS DISTINCT FROM NEW.batch_id THEN
            RAISE EXCEPTION 'intake_quarantine source evidence columns are immutable'
              USING ERRCODE = 'integrity_constraint_violation';
          END IF;
          RETURN NEW;
        END $$;
    """)
    op.execute("""
        CREATE TRIGGER intake_quarantine_protect_raw
        BEFORE UPDATE ON intake_quarantine
        FOR EACH ROW EXECUTE FUNCTION soh_protect_quarantine_raw();
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS intake_quarantine_protect_raw ON intake_quarantine")
    op.execute("DROP FUNCTION IF EXISTS soh_protect_quarantine_raw()")
    op.execute("DROP TRIGGER IF EXISTS intake_items_protect_evidence ON intake_items")
    op.execute("DROP FUNCTION IF EXISTS soh_protect_intake_evidence()")
    op.drop_constraint("fk_followup_config", "followup_decisions", type_="foreignkey")
    op.drop_column("followup_decisions", "config_revision_id")
    op.drop_column("followup_decisions", "rule_version")
    op.drop_column("followup_decisions", "receipt_snapshot")
    op.drop_column("followup_decisions", "assessment_snapshot")
    op.drop_constraint("fk_quarantine_signature", "intake_quarantine", type_="foreignkey")
    op.drop_column("intake_quarantine", "signature_id")
    op.drop_column("intake_quarantine", "resolution_kind")
    op.alter_column("intake_quarantine", "status", existing_type=sa.String(length=32), type_=sa.String(length=16),
                    existing_nullable=False)
    op.drop_column("exports", "covered_clocks")
    op.drop_column("signatures", "decision_payload")
