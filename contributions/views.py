from uuid import UUID

from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from chamas.models import Membership
from common.response_provider import APIResponse
from utils.decorator import require_permission
from utils.pagination import paginated_response

from .serializers import ContributionPlanSerializer, ContributionPlansQuerySerializer
from .services import ContributionPlanService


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
