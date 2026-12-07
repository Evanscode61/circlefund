from calendar import monthrange
from datetime import date, timedelta

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from base.models import GenericBaseModel


class AmountType(models.TextChoices):
    FIXED = "fixed", "Fixed"
    MINIMUM_FLOOR = "minimum_floor", "Minimum floor"
    ANY = "any", "Any amount"


class Frequency(models.TextChoices):
    ONCE = "once", "Once"
    WEEKLY = "weekly", "Weekly"
    BIWEEKLY = "biweekly", "Biweekly"
    MONTHLY = "monthly", "Monthly"
    QUARTERLY = "quarterly", "Quarterly"


OFFSET_LIMITS = {
    Frequency.WEEKLY: 6,
    Frequency.BIWEEKLY: 13,
    Frequency.MONTHLY: 30,
    Frequency.QUARTERLY: 91,
}
CALENDAR_FREQUENCIES = (Frequency.MONTHLY, Frequency.QUARTERLY)


class ContributionPlan(GenericBaseModel):
    group = models.ForeignKey(
        "chamas.Group", on_delete=models.PROTECT, related_name="contribution_plans"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_contribution_plans",
    )
    amount_type = models.CharField(max_length=20, choices=AmountType.choices)
    default_amount = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True
    )
    is_mandatory = models.BooleanField()
    frequency = models.CharField(max_length=12, choices=Frequency.choices)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    due_day_of_month = models.PositiveSmallIntegerField(null=True, blank=True)
    due_offset_days = models.PositiveSmallIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(amount_type=AmountType.ANY, default_amount__isnull=True)
                    | Q(
                        amount_type__in=(AmountType.FIXED, AmountType.MINIMUM_FLOOR),
                        default_amount__isnull=False,
                        default_amount__gt=0,
                    )
                ),
                name="contribution_plan_amount_valid",
            ),
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="contribution_plan_dates_ordered",
            ),
            models.CheckConstraint(
                condition=(
                    Q(
                        frequency=Frequency.ONCE,
                        due_date__isnull=False,
                        due_date__gte=F("start_date"),
                        due_day_of_month__isnull=True,
                        due_offset_days__isnull=True,
                    )
                    & (Q(end_date__isnull=True) | Q(due_date__lte=F("end_date")))
                ) | Q(frequency__in=tuple(OFFSET_LIMITS), due_date__isnull=True),
                name="contribution_plan_one_time_due",
            ),
            models.CheckConstraint(
                condition=(
                    Q(frequency=Frequency.ONCE)
                    | Q(
                        frequency__in=CALENDAR_FREQUENCIES,
                        due_day_of_month__isnull=False,
                        due_day_of_month__range=(1, 31),
                        due_offset_days__isnull=True,
                    )
                    | (
                        Q(due_day_of_month__isnull=True, due_offset_days__isnull=False)
                        & (
                            Q(
                                frequency=Frequency.WEEKLY,
                                due_offset_days__range=(0, OFFSET_LIMITS[Frequency.WEEKLY]),
                            )
                            | Q(
                                frequency=Frequency.BIWEEKLY,
                                due_offset_days__range=(0, OFFSET_LIMITS[Frequency.BIWEEKLY]),
                            )
                            | Q(
                                frequency=Frequency.MONTHLY,
                                due_offset_days__range=(0, OFFSET_LIMITS[Frequency.MONTHLY]),
                            )
                            | Q(
                                frequency=Frequency.QUARTERLY,
                                due_offset_days__range=(0, OFFSET_LIMITS[Frequency.QUARTERLY]),
                            )
                        )
                    )
                ),
                name="contribution_plan_recurring_due",
            ),
        ]
        indexes = [
            models.Index(
                fields=("group", "is_active", "start_date"),
                name="contrib_plan_group_active_idx",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def recurring_due_date(self, cycle_start: date, next_cycle_start: date) -> date:
        """Calculate the due date for a recurring cycle without writing records."""
        if self.frequency == Frequency.ONCE or next_cycle_start <= cycle_start:
            raise ValueError("Provide the start and next start of a recurring cycle.")
        cycle_end = next_cycle_start - timedelta(days=1)
        calendar_day = self.due_day_of_month
        if calendar_day is None:
            return cycle_start + timedelta(
                days=min(self.due_offset_days or 0, (cycle_end - cycle_start).days)
            )
        due_date = self._calendar_due_in_month(cycle_start, calendar_day)
        if due_date < cycle_start:
            if (cycle_start.year, cycle_start.month) == (cycle_end.year, cycle_end.month):
                return cycle_end
            following_month = cycle_start.replace(day=1) + timedelta(
                days=monthrange(cycle_start.year, cycle_start.month)[1]
            )
            due_date = self._calendar_due_in_month(following_month, calendar_day)
        return min(due_date, cycle_end)

    @staticmethod
    def _calendar_due_in_month(month: date, calendar_day: int) -> date:
        last_day = monthrange(month.year, month.month)[1]
        return month.replace(day=min(calendar_day, last_day))
