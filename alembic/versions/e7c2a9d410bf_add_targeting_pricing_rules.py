"""Add tenant targeting pricing rules."""

import sqlalchemy as sa

from alembic import op
from src.core.database.json_type import JSONType

revision = "e7c2a9d410bf"
down_revision = "d3a9c6e8f210"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tenants", sa.Column("targeting_pricing_rules", JSONType(), nullable=True))


def downgrade() -> None:
    op.drop_column("tenants", "targeting_pricing_rules")
