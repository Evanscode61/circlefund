from uuid import UUID

from rest_framework.exceptions import ValidationError
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from chamas.models import Membership
from common.response_provider import APIResponse
from utils.decorator import require_permission
from utils.pagination import paginated_response

from .serializers import (
    ContributionPeriodCreateSerializer,
    ContributionPeriodSerializer,
    ContributionPlanSerializer,
    ContributionPlansQuerySerializer,
    MemberSubscriptionCreateSerializer,
    MemberSubscriptionSerializer,
    MemberSubscriptionUpdateSerializer,
)
from .services import ContributionPeriodService, ContributionPlanService, MemberSubscriptionService

SUBSCRIPTION_WRITE_PERMISSIONS = ("contributions.view", "contributions.manage")


class ContributionPlanListCreateView(APIView):
    @require_permission("contributions.view")
    def get(self, request: Request, group_id: UUID) -> Response:
        query = ContributionPlansQuerySerializer(data=request.query_params.dict())
        query.is_valid(raise_exception=True)
        plans = ContributionPlanService.get_contribution_plans(
            group_id, **query.validated_data
        )
        return paginated_response(
            request,
            plans,
            "results",
            ContributionPlanSerializer().to_representation,
            message="Contribution plans retrieved",
            include_count=True,
        )

    @require_permission("contributions.manage", lock_group=True)
    def post(self, request: Request, *, acting_membership: Membership) -> Response:
        serializer = ContributionPlanSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plan = ContributionPlanService.create_contribution_plan(
            acting_membership=acting_membership, **serializer.validated_data
        )
        return APIResponse.created(
            "Contribution plan created", ContributionPlanSerializer(plan).data
        )


class ContributionPlanDetailView(APIView):
    @require_permission("contributions.view")
    def get(self, request: Request, group_id: UUID, plan_id: UUID) -> Response:
        plan = ContributionPlanService.get_contribution_plan_details(group_id, plan_id)
        return APIResponse.success(
            "Contribution plan retrieved", ContributionPlanSerializer(plan).data
        )

    @require_permission("contributions.manage", lock_group=True)
    def patch(
        self, request: Request, plan_id: UUID, *, acting_membership: Membership
    ) -> Response:
        plan = ContributionPlanService.get_contribution_plan_details(
            acting_membership.group_id, plan_id
        )
        serializer = ContributionPlanSerializer(plan, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        plan = ContributionPlanService.update_contribution_plan(
            plan, **serializer.validated_data
        )
        return APIResponse.success(
            "Contribution plan updated", ContributionPlanSerializer(plan).data
        )


class ContributionPeriodCreateView(APIView):
    @require_permission("contributions.manage", lock_group=True)
    def post(
        self, request: Request, plan_id: UUID, *, acting_membership: Membership
    ) -> Response:
        if request.data:
            raise ValidationError({"body": "Period creation does not accept a request body."})
        key = request.headers.get("Idempotency-Key")
        serializer = ContributionPeriodCreateSerializer(
            data={} if key is None else {"idempotency_key": key}
        )
        serializer.is_valid(raise_exception=True)
        period, created = ContributionPeriodService.create_contribution_period(
            group_id=acting_membership.group_id, plan_id=plan_id, **serializer.validated_data
        )
        data = ContributionPeriodSerializer(period).data
        if created:
            return APIResponse.created("Contribution period created successfully", data)
        return APIResponse.success("Contribution period already exists", data)


class MemberSubscriptionCreateView(APIView):
    @require_permission(SUBSCRIPTION_WRITE_PERMISSIONS, lock_group=True)
    def post(
        self, request: Request, plan_id: UUID, *, acting_membership: Membership
    ) -> Response:
        serializer = MemberSubscriptionCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        subscription = MemberSubscriptionService.subscribe_member_to_plan(
            acting_membership=acting_membership, plan_id=plan_id, **serializer.validated_data
        )
        return APIResponse.created(
            "Member subscription created", MemberSubscriptionSerializer(subscription).data
        )


class MemberSubscriptionListView(APIView):
    @require_permission("contributions.view", pass_membership=True)
    def get(self, request: Request, *, acting_membership: Membership) -> Response:
        return paginated_response(
            request,
            MemberSubscriptionService.get_member_subscriptions(acting_membership),
            "results",
            MemberSubscriptionSerializer().to_representation,
            message="Member subscriptions retrieved",
            include_count=True,
        )


class MemberSubscriptionDetailView(APIView):
    @require_permission("contributions.view", pass_membership=True)
    def get(
        self, request: Request, subscription_id: UUID, *, acting_membership: Membership
    ) -> Response:
        subscription = MemberSubscriptionService.get_member_subscription(
            acting_membership, subscription_id
        )
        return APIResponse.success(
            "Member subscription retrieved", MemberSubscriptionSerializer(subscription).data
        )

    @require_permission(SUBSCRIPTION_WRITE_PERMISSIONS, lock_group=True)
    def patch(
        self, request: Request, subscription_id: UUID, *, acting_membership: Membership
    ) -> Response:
        serializer = MemberSubscriptionUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        subscription = MemberSubscriptionService.update_member_subscription(
            acting_membership=acting_membership,
            subscription_id=subscription_id,
            **serializer.validated_data,
        )
        return APIResponse.success(
            "Member subscription updated", MemberSubscriptionSerializer(subscription).data
        )


class MemberSubscriptionActionView(APIView):
    action = ""
    actions = {
        "cancel": MemberSubscriptionService.cancel_member_subscription,
        "pause": MemberSubscriptionService.pause_member_subscription,
        "resume": MemberSubscriptionService.resume_member_subscription,
    }

    @require_permission(SUBSCRIPTION_WRITE_PERMISSIONS, lock_group=True)
    def post(
        self, request: Request, subscription_id: UUID, *, acting_membership: Membership
    ) -> Response:
        subscription = self.actions[self.action](
            acting_membership=acting_membership, subscription_id=subscription_id
        )
        return APIResponse.success(
            "Member subscription updated", MemberSubscriptionSerializer(subscription).data
        )
