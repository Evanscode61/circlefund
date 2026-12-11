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
    code: str | tuple[str, ...],
    *,
    message: str = "You do not have permission to perform this action.",
    lock_group: bool = False,
    pass_membership: bool = False,
) -> Callable[[Callable[..., Response]], Callable[..., Response]]:
    """Require an active membership with the given role permission.

    A tuple accepts any of its permissions. Pass the authorized membership when
    requested or when holding the group lock through the call.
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
                codes = (code,) if isinstance(code, str) else code
                if not any(has_permission(membership, permission) for permission in codes):
                    return APIResponse.forbidden(message)
                if group is not None:
                    membership.group = group
                if group is not None or pass_membership:
                    return handler(view, request, acting_membership=membership, **kwargs)
                return handler(view, request, group_id=group_id, **kwargs)

        return wrapped

    return decorate
