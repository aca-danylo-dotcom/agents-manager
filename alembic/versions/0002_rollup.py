"""агрегация: колонка external_user_id в events, суммы и часы в daily_stats

Revision ID: 0002_rollup
Revises: 0001_init
Create Date: 2026-07-27
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0002_rollup"
down_revision: Union[str, None] = "0001_init"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- events: внешний пользователь отдельной колонкой ----
    # Раньше он жил только в payload. Уникальных клиентов за неделю и месяц нельзя
    # сложить из суточных агрегатов, их всегда считает distinct по событиям, а такой
    # запрос по JSON-полю база выполнить не может — нужна колонка с индексом.
    with op.batch_alter_table("events", schema=None) as batch_op:
        batch_op.add_column(sa.Column("external_user_id", sa.String(length=200), nullable=True))
        batch_op.create_index(
            "ix_events_agent_user", ["agent_id", "external_user_id", "occurred_at"], unique=False
        )

    # уже накопленные события: вытащить идентификатор из payload
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        extract = "json_extract(payload, '$.external_user_id')"
    else:
        extract = "payload ->> 'external_user_id'"
    op.execute(
        f"""
        UPDATE events
           SET external_user_id = {extract}
         WHERE type = 'operation_completed'
        """
    )

    # ---- daily_stats: суммы вместо средних, плюс почасовая гистограмма ----
    # Среднее время ответа за неделю — не среднее из семи дневных средних: день с
    # тремя обращениями весил бы столько же, сколько день с тремя сотнями. Сумма
    # складывается по любому периоду и делится на его ops.
    with op.batch_alter_table("daily_stats", schema=None) as batch_op:
        batch_op.drop_column("avg_reply_ms")
        batch_op.drop_column("avg_wait_ms")
        batch_op.add_column(sa.Column("reply_sum_ms", sa.BigInteger(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("wait_sum_ms", sa.BigInteger(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("hours", sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("daily_stats", schema=None) as batch_op:
        batch_op.drop_column("hours")
        batch_op.drop_column("wait_sum_ms")
        batch_op.drop_column("reply_sum_ms")
        batch_op.add_column(sa.Column("avg_wait_ms", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("avg_reply_ms", sa.Integer(), nullable=False, server_default="0"))

    with op.batch_alter_table("events", schema=None) as batch_op:
        batch_op.drop_index("ix_events_agent_user")
        batch_op.drop_column("external_user_id")
