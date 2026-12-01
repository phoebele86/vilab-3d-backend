"""split model kind into engine and scenario

Revision ID: 1f6e3cb76787
Revises: 18079138da26
Create Date: 2026-11-18 10:12:41.203517

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "1f6e3cb76787"
down_revision: str | Sequence[str] | None = "18079138da26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(op.f("ck_models_3d_kind"), "models_3d", type_="check")
    op.drop_constraint(op.f("ck_models_3d_glb_has_path"), "models_3d", type_="check")
    op.alter_column("models_3d", "kind", new_column_name="engine")
    op.add_column("models_3d", sa.Column("scenario", sa.String(length=64), nullable=True))

    op.execute("UPDATE models_3d SET engine = 'model' WHERE engine = 'glb'")
    op.execute(
        "UPDATE models_3d SET engine = 'structure', scenario = 'molecule' WHERE engine = 'molecule'"
    )
    op.execute(
        "UPDATE models_3d SET scenario = 'thin-lens' WHERE engine = 'simulation' AND key = 'lens'"
    )
    op.execute(
        "UPDATE models_3d SET engine = 'timeline', scenario = 'reaction' "
        "WHERE engine = 'simulation' AND key = 'reaction'"
    )

    op.create_check_constraint(
        "engine", "models_3d", "engine IN ('model', 'structure', 'simulation', 'timeline')"
    )
    op.create_check_constraint(
        "model_has_path", "models_3d", "engine <> 'model' OR path IS NOT NULL"
    )
    op.create_check_constraint(
        "scenario_required", "models_3d", "engine = 'model' OR scenario IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_models_3d_scenario_required"), "models_3d", type_="check")
    op.drop_constraint(op.f("ck_models_3d_model_has_path"), "models_3d", type_="check")
    op.drop_constraint(op.f("ck_models_3d_engine"), "models_3d", type_="check")

    op.execute("UPDATE models_3d SET engine = 'glb' WHERE engine = 'model'")
    op.execute("UPDATE models_3d SET engine = 'molecule' WHERE engine = 'structure'")
    op.execute("UPDATE models_3d SET engine = 'simulation' WHERE engine = 'timeline'")

    op.drop_column("models_3d", "scenario")
    op.alter_column("models_3d", "engine", new_column_name="kind")
    op.create_check_constraint("kind", "models_3d", "kind IN ('glb', 'molecule', 'simulation')")
    op.create_check_constraint("glb_has_path", "models_3d", "kind <> 'glb' OR path IS NOT NULL")
