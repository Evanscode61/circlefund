from django.db import migrations


def grant_members_assign_role(apps, schema_editor) -> None:
    permission_model = apps.get_model("accounts", "Permission")
    role_model = apps.get_model("accounts", "Role")
    database = schema_editor.connection.alias

    permissions = permission_model.objects.using(database)
    permissions.filter(code="members.manage").update(
        description="Manage memberships and invitations"
    )
    permission, _ = permissions.get_or_create(
        code="members.assign_role",
        defaults={"description": "Assign roles to group members"},
    )
    owners = (
        role_model.objects.using(database)
        .filter(code="owner")
        .values_list("pk", flat=True)
    )
    grants = role_model.permissions.through
    grants.objects.using(database).bulk_create(
        (grants(role_id=role_id, permission_id=permission.pk) for role_id in owners),
        ignore_conflicts=True,
    )


class Migration(migrations.Migration):
    dependencies = (("accounts", "0007_role_invitation_policy"),)

    operations = (
        migrations.RunPython(grant_members_assign_role, migrations.RunPython.noop),
    )
