from django.urls import path

from .views import ContributionPlanDetailView, ContributionPlanListCreateView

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
]
