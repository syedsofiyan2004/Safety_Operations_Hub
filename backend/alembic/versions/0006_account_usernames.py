"""Permit administrator-controlled username changes while retaining account IDs."""
import os
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    role = os.environ.get("SOH_APP_DB_ROLE", "soh_app")
    op.execute(f"GRANT UPDATE (username) ON users TO {role}")


def downgrade():
    role = os.environ.get("SOH_APP_DB_ROLE", "soh_app")
    op.execute(f"REVOKE UPDATE (username) ON users FROM {role}")
