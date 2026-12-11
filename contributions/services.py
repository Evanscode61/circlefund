from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import QuerySet
from django.utils import timezone
from rest_framework.exceptions import NotFound

from accounts.access import has_permission
from chamas.models import Membership
from common.exceptions import SubscriptionConflict

from .models import (
    AmountType,
    ContributionPlan,
    Frequency,
    MemberSubscription,
    SubscriptionRevision,
    SubscriptionRevisionKind,
    SubscriptionStatus,
)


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


class MemberSubscriptionService:
    """Scope subscription reads and manage writes under the view's group lock."""

    @staticmethod
    def get_member_subscriptions(
        acting_membership: Membership,
    ) -> QuerySet[MemberSubscription]:
        subscriptions = MemberSubscription.objects.filter(
            group_id=acting_membership.group_id
        ).select_related("plan", "group")
        if not has_permission(acting_membership, "contributions.manage"):
            subscriptions = subscriptions.filter(membership=acting_membership)
        return subscriptions.order_by("-date_created", "pk")

    @classmethod
    def get_member_subscription(
        cls, acting_membership: Membership, subscription_id: UUID, *, lock: bool = False
    ) -> MemberSubscription:
        subscriptions = cls.get_member_subscriptions(acting_membership)
        if lock:
            subscriptions = subscriptions.select_for_update(of=("self",))
        try:
            return subscriptions.get(pk=subscription_id)
        except MemberSubscription.DoesNotExist:
            raise NotFound("Member subscription not found.") from None

    @classmethod
    def subscribe_member_to_plan(
        cls,
        *,
        acting_membership: Membership,
        plan_id: UUID,
        membership_id: UUID | None = None,
        custom_expected_amount: Decimal | None = None,
    ) -> MemberSubscription:
        plan = ContributionPlanService.get_contribution_plan_details(
            acting_membership.group_id, plan_id
        )
        manager = has_permission(acting_membership, "contributions.manage")
        if plan.is_mandatory and not manager:
            raise PermissionDenied("A contribution manager must enroll this member.")
        target = acting_membership
        if membership_id not in (None, acting_membership.pk):
            if not plan.is_mandatory:
                raise PermissionDenied("Members must opt into voluntary plans themselves.")
            target = Membership.objects.filter(
                pk=membership_id, group_id=plan.group_id
            ).first()
            if target is None:
                raise NotFound("Group membership not found.")
        today = timezone.localdate()
        cls._check_eligibility(plan, target, today)
        if plan.subscriptions.filter(
            membership=target, status__in=(SubscriptionStatus.ACTIVE, SubscriptionStatus.PAUSED)
        ).exists():
            raise SubscriptionConflict("This member already has an open subscription.")
        effective = cls._next_effective_date(plan, today)
        amount = cls._validate_amount(plan, custom_expected_amount, manager=manager)
        subscription = MemberSubscription.objects.create(
            group=acting_membership.group,
            plan=plan,
            membership=target,
            custom_expected_amount=amount,
            start_date=effective,
            status_effective_date=effective,
            amount_effective_date=effective,
        )
        cls._record_status(subscription, acting_membership)
        cls._record_amount(subscription, acting_membership)
        return subscription

    @classmethod
    def update_member_subscription(
        cls,
        *,
        acting_membership: Membership,
        subscription_id: UUID,
        custom_expected_amount: Decimal | None,
    ) -> MemberSubscription:
        subscription, manager = cls._get_for_change(acting_membership, subscription_id)
        today = timezone.localdate()
        cls._check_eligibility(subscription.plan, subscription.membership, today)
        amount = cls._validate_amount(
            subscription.plan,
            custom_expected_amount,
            manager=manager,
            previous=subscription.custom_expected_amount,
        )
        if amount != subscription.custom_expected_amount:
            subscription.custom_expected_amount = amount
            subscription.amount_effective_date = cls._next_effective_date(
                subscription.plan, today, not_before=subscription.start_date
            )
            subscription.save(
                update_fields=(
                    "custom_expected_amount", "amount_effective_date", "updated_at"
                )
            )
            cls._record_amount(subscription, acting_membership)
        return subscription

    @classmethod
    def cancel_member_subscription(
        cls, *, acting_membership: Membership, subscription_id: UUID
    ) -> MemberSubscription:
        subscription, manager = cls._get_for_change(acting_membership, subscription_id)
        if not manager and not subscription.plan.allow_member_cancellation:
            raise PermissionDenied(
                "Only a contribution manager can cancel this plan's subscriptions."
            )
        effective = max(timezone.localdate(), subscription.start_date)
        return cls._set_status(
            subscription, acting_membership, SubscriptionStatus.CANCELLED, effective
        )

    @classmethod
    def pause_member_subscription(
        cls, *, acting_membership: Membership, subscription_id: UUID
    ) -> MemberSubscription:
        subscription, _ = cls._get_for_change(acting_membership, subscription_id)
        if subscription.status != SubscriptionStatus.ACTIVE:
            raise SubscriptionConflict("Only an active subscription can be paused.")
        effective = max(timezone.localdate(), subscription.start_date)
        return cls._set_status(
            subscription, acting_membership, SubscriptionStatus.PAUSED, effective
        )

    @classmethod
    def resume_member_subscription(
        cls, *, acting_membership: Membership, subscription_id: UUID
    ) -> MemberSubscription:
        subscription, manager = cls._get_for_change(acting_membership, subscription_id)
        if subscription.status != SubscriptionStatus.PAUSED:
            raise SubscriptionConflict("Only a paused subscription can be resumed.")
        today = timezone.localdate()
        cls._check_eligibility(subscription.plan, subscription.membership, today)
        cls._validate_amount(
            subscription.plan,
            subscription.custom_expected_amount,
            manager=manager,
            previous=subscription.custom_expected_amount,
        )
        effective = cls._next_effective_date(
            subscription.plan, today, not_before=subscription.start_date
        )
        return cls._set_status(
            subscription, acting_membership, SubscriptionStatus.ACTIVE, effective
        )

    @staticmethod
    def _check_eligibility(plan: ContributionPlan, membership: Membership, today: date) -> None:
        if (
            membership.group_id != plan.group_id
            or membership.status != Membership.Status.ACTIVE
        ):
            raise SubscriptionConflict("An active membership in this group is required.")
        if not plan.is_active or plan.start_date > today:
            raise SubscriptionConflict("This contribution plan is not open for participation.")
        end = plan.end_date
        if plan.frequency == Frequency.ONCE and end is None:
            end = plan.due_date
        if end is not None and today > end:
            raise SubscriptionConflict("This contribution plan has expired.")

    @staticmethod
    def _next_effective_date(
        plan: ContributionPlan, today: date, *, not_before: date | None = None
    ) -> date:
        try:
            if plan.frequency == Frequency.ONCE:
                effective = max(today, not_before or today)
            else:
                boundary = today
                if not_before is not None and not_before > today:
                    boundary = not_before - timedelta(days=1)
                effective = plan.next_subscription_start(boundary)
        except (OverflowError, ValueError):
            raise SubscriptionConflict("This plan has no remaining contribution cycle.") from None
        if plan.end_date is not None and effective > plan.end_date:
            raise SubscriptionConflict("This plan has no remaining contribution cycle.")
        return effective

    @staticmethod
    def _validate_amount(
        plan: ContributionPlan,
        amount: Decimal | None,
        *,
        manager: bool,
        previous: Decimal | None = None,
    ) -> Decimal | None:
        if amount is not None and (not amount.is_finite() or amount <= 0):
            raise ValidationError({"custom_expected_amount": "Enter a positive amount."})
        if plan.amount_type == AmountType.FIXED:
            if amount == plan.default_amount:
                amount = None
            if amount is not None and not plan.allow_fixed_amount_overrides:
                raise ValidationError(
                    {"custom_expected_amount": "This plan uses its fixed default amount."}
                )
            if amount != previous and not manager:
                raise PermissionDenied(
                    "A contribution manager must approve fixed amount overrides."
                )
        elif plan.amount_type == AmountType.MINIMUM_FLOOR:
            if amount is not None and amount < plan.default_amount:
                raise ValidationError(
                    {"custom_expected_amount": "The amount is below this plan's minimum."}
                )
        elif amount is None:
            raise ValidationError(
                {"custom_expected_amount": "Choose a positive contribution amount."}
            )
        return amount

    @classmethod
    def _get_for_change(
        cls, acting_membership: Membership, subscription_id: UUID
    ) -> tuple[MemberSubscription, bool]:
        subscription = cls.get_member_subscription(
            acting_membership, subscription_id, lock=True
        )
        manager = has_permission(acting_membership, "contributions.manage")
        if subscription.plan.is_mandatory and not manager:
            raise PermissionDenied("A contribution manager must change mandatory participation.")
        if subscription.status == SubscriptionStatus.CANCELLED:
            raise SubscriptionConflict("This subscription has already been cancelled.")
        return subscription, manager

    @classmethod
    def _set_status(
        cls,
        subscription: MemberSubscription,
        acting_membership: Membership,
        status: SubscriptionStatus,
        effective: date,
    ) -> MemberSubscription:
        subscription.status = status
        subscription.status_effective_date = effective
        if status == SubscriptionStatus.CANCELLED:
            subscription.end_date = effective
        subscription.save(
            update_fields=("status", "status_effective_date", "end_date", "updated_at")
        )
        cls._record_status(subscription, acting_membership)
        return subscription

    @staticmethod
    def _record_status(subscription: MemberSubscription, acting_membership: Membership) -> None:
        SubscriptionRevision.objects.create(
            subscription=subscription,
            changed_by_id=acting_membership.user_id,
            kind=SubscriptionRevisionKind.STATUS,
            status=subscription.status,
            effective_date=subscription.status_effective_date,
        )

    @staticmethod
    def _record_amount(subscription: MemberSubscription, acting_membership: Membership) -> None:
        SubscriptionRevision.objects.create(
            subscription=subscription,
            changed_by_id=acting_membership.user_id,
            kind=SubscriptionRevisionKind.AMOUNT,
            custom_expected_amount=subscription.custom_expected_amount,
            expected_amount=subscription.expected_amount,
            effective_date=subscription.amount_effective_date,
        )
