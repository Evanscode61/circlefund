from django.db import migrations
from django.db.models import Q


def grant_members_view(apps, schema_editor) -> None:
    permission_model = apps.get_model("accounts", "Permission")
    role_model = apps.get_model("accounts", "Role")
    database = schema_editor.connection.alias

    permission, _ = permission_model.objects.using(database).get_or_create(
        code="members.view",
        defaults={"description": "View group members"},
    )
    eligible_roles = (
        role_model.objects.using(database)
        .filter(
            Q(name__in=("Owner", "Chairperson"), permissions__code="members.manage")
            | Q(name="Secretary", permissions__code="members.invite"),
        )
        .values_list("pk", flat=True)
    )
    grants = role_model.permissions.through
    grants.objects.using(database).bulk_create(
        (
            grants(role_id=role_id, permission_id=permission.pk)
            for role_id in eligible_roles
        ),
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):
    dependencies = (
        ("accounts", "0003_role_group_role_permissions_and_more"),
        ("chamas", "0001_initial"),
    )

    operations = (migrations.RunPython(grant_members_view, migrations.RunPython.noop),)
