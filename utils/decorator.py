from collections.abc import Callable
from contextlib import nullcontext
from functools import wraps
from uuid import UUID

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import NotAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from accounts.access import has_permission
from chamas.models import Membership
from chamas.services import GroupService
from common.response_provider import APIResponse


def require_permission(
    code: str,
    *,
    message: str = "You do not have permission to perform this action.",
    lock_group: bool = False,
) -> Callable[[Callable[..., Response]], Callable[..., Response]]:
    """Require an active membership with the given role permission.

    When locking the group, pass the authorized membership to the view and keep
    the lock until the handler finishes.
    """

    def decorate(handler: Callable[..., Response]) -> Callable[..., Response]:
        @wraps(handler)
        def wrapped(view, request: Request, group_id: UUID, **kwargs) -> Response:
            if not request.user.is_authenticated:
                raise NotAuthenticated
            with transaction.atomic() if lock_group else nullcontext():
                group = GroupService.lock_group(group_id) if lock_group else None
                membership = get_object_or_404(
                    Membership.objects.select_related("role"),
                    group_id=group_id,
                    user=request.user,
                    status=Membership.Status.ACTIVE,
                )
                if not has_permission(membership, code):
                    return APIResponse.forbidden(message)
                if group is not None:
                    membership.group = group
                    return handler(view, request, acting_membership=membership, **kwargs)
                return handler(view, request, group_id=group_id, **kwargs)

        return wrapped

    return decorate
