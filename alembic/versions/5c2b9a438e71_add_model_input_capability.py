"""Store provider model input capabilities."""

from alembic import op
import sqlalchemy as sa

revision = "5c2b9a438e71"
down_revision = "eb25c8d3104a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ai_provider_models", sa.Column("input_capability", sa.String(10), nullable=True))


def downgrade():
    op.drop_column("ai_provider_models", "input_capability")
