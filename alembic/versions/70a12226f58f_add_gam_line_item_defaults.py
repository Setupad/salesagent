"""add GAM line item defaults

Revision ID: 70a12226f58f
Revises: e7c2a9d410bf
Create Date: 2026-12-08 11:12:53.361724

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from src.core.database.json_type import JSONType

# revision identifiers, used by Alembic.
revision: str = "70a12226f58f"
down_revision: str | Sequence[str] | None = "e7c2a9d410bf"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("adapter_config", sa.Column("gam_line_item_defaults", JSONType, nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("adapter_config", "gam_line_item_defaults")
