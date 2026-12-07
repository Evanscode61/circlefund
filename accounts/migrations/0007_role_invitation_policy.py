from django.db import migrations, models
from django.utils.text import slugify


def backfill_role_codes(apps, schema_editor) -> None:
    role_model = apps.get_model("accounts", "Role")
    database = schema_editor.connection.alias
    roles = role_model.objects.using(database)
    default_names = ("Owner", "Chairperson", "Treasurer", "Secretary", "Member")
    default_first = models.Case(models.When(name__in=default_names, then=0), default=1)
    for role in roles.order_by("group_id", default_first, "name", "pk").iterator():
        stem = slugify(role.name, allow_unicode=True)[:200] or str(role.pk)
        code, suffix = stem, 2
        group_roles = roles.filter(group_id=role.group_id)
        while group_roles.filter(code=code).exists():
            code = f"{stem[:180]}-{suffix}"
            suffix += 1
        roles.filter(pk=role.pk).update(code=code, is_assignable=role.name == "Member")


class Migration(migrations.Migration):
    dependencies = (("accounts", "0006_self_deactivation"),)

    operations = (
        migrations.AddField(
            "role",
            "code",
            models.SlugField(
                max_length=200, allow_unicode=True, editable=False, default=""
            ),
            preserve_default=False,
        ),
        migrations.AddField("role", "is_active", models.BooleanField(default=True)),
        migrations.AddField(
            "role", "is_assignable", models.BooleanField(default=False)
        ),
        migrations.RunPython(backfill_role_codes, migrations.RunPython.noop),
        migrations.AddConstraint(
            "role",
            models.UniqueConstraint(
                fields=("group", "code"), name="unique_role_code_per_group"
            ),
        ),
        migrations.AddConstraint(
            "role",
            models.CheckConstraint(
                condition=~models.Q(code=""), name="role_code_is_not_empty"
            ),
        ),
    )
