from tortoise import fields

from .base import BaseScoreboardModel


class BaseFrontierState(BaseScoreboardModel):
    class Meta:
        abstract = True

    valid_from = fields.DatetimeField()
    # The current cost rule sums up to three DECIMAL(12,6) amounts.
    cost = fields.DecimalField(max_digits=13, decimal_places=6, null=True)
    had_models = fields.BooleanField()


class FrontierState(BaseFrontierState):
    """Frontier inputs before a replay."""

    class Meta:
        table = "frontier_states"

    score = fields.ForeignKeyField(
        "models.Score", related_name=False, on_delete=fields.CASCADE, db_index=True
    )
