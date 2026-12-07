from typing import Any
from uuid import UUID

from django.db.models import QuerySet
from rest_framework.exceptions import NotFound

from chamas.models import Membership

from .models import ContributionPlan


class ContributionPlanService:
    @staticmethod
    def create_contribution_plan(
        *, acting_membership: Membership, **fields: Any
    ) -> ContributionPlan:
        """Create the plan under the group lock held by the permission decorator."""
        return ContributionPlan.objects.create(
            group=acting_membership.group,
            created_by_id=acting_membership.user_id,
            **fields,
        )

    @staticmethod
    def update_contribution_plan(
        plan: ContributionPlan, **fields: Any
    ) -> ContributionPlan:
        """Update only the plan row under the permission decorator's group lock."""
        changed = []
        for field, value in fields.items():
            if getattr(plan, field) != value:
                setattr(plan, field, value)
                changed.append(field)
        if changed:
            plan.save(update_fields=(*changed, "updated_at"))
        return plan

    @staticmethod
    def get_contribution_plans(
        group_id: UUID,
        *,
        search: str = "",
        ordering: str = "-date_created",
        **filters: Any,
    ) -> QuerySet[ContributionPlan]:
        plans = ContributionPlan.objects.select_related("group").filter(
            group_id=group_id, **filters
        )
        if search:
            plans = plans.filter(name__icontains=search)
        return plans.order_by(ordering, "pk")

    @staticmethod
    def get_contribution_plan_details(group_id: UUID, plan_id: UUID) -> ContributionPlan:
        try:
            return ContributionPlan.objects.select_related("group").get(
                group_id=group_id, pk=plan_id
            )
        except ContributionPlan.DoesNotExist:
            raise NotFound("Contribution plan not found.") from None
