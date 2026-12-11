from django.urls import path

from .views import (
    ContributionPeriodCreateView,
    ContributionPlanDetailView,
    ContributionPlanListCreateView,
    MemberSubscriptionActionView,
    MemberSubscriptionCreateView,
    MemberSubscriptionDetailView,
    MemberSubscriptionListView,
)

urlpatterns = [
    path(
        "groups/<uuid:group_id>/contribution-plans/",
        ContributionPlanListCreateView.as_view(),
        name="group-contribution-plan-create",
    ),
    path(
        "groups/<uuid:group_id>/contribution-plans/<uuid:plan_id>/",
        ContributionPlanDetailView.as_view(),
        name="group-contribution-plan-detail",
    ),
    path(
        "groups/<uuid:group_id>/contribution-plans/<uuid:plan_id>/periods/",
        ContributionPeriodCreateView.as_view(),
        name="group-contribution-period-create",
    ),
    path(
        "groups/<uuid:group_id>/contribution-plans/<uuid:plan_id>/subscriptions/",
        MemberSubscriptionCreateView.as_view(),
        name="group-subscription-create",
    ),
    path(
        "groups/<uuid:group_id>/subscriptions/",
        MemberSubscriptionListView.as_view(),
        name="group-subscription-list",
    ),
    path(
        "groups/<uuid:group_id>/subscriptions/<uuid:subscription_id>/",
        MemberSubscriptionDetailView.as_view(),
        name="group-subscription-detail",
    ),
    *(
        path(
            f"groups/<uuid:group_id>/subscriptions/<uuid:subscription_id>/{action}/",
            MemberSubscriptionActionView.as_view(action=action),
            name=f"group-subscription-{action}",
        )
        for action in ("cancel", "pause", "resume")
    ),
]
