
import django.db.models.deletion
import uuid
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('chamas', '0004_group_invitations'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ContributionPlan',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('date_created', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('name', models.CharField(max_length=200)),
                ('description', models.TextField(blank=True, max_length=255, null=True)),
                ('amount_type', models.CharField(choices=[('fixed', 'Fixed'), ('minimum_floor', 'Minimum floor'), ('any', 'Any amount')], max_length=20)),
                ('default_amount', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                ('is_mandatory', models.BooleanField()),
                ('frequency', models.CharField(choices=[('once', 'Once'), ('weekly', 'Weekly'), ('biweekly', 'Biweekly'), ('monthly', 'Monthly'), ('quarterly', 'Quarterly')], max_length=12)),
                ('start_date', models.DateField()),
                ('end_date', models.DateField(blank=True, null=True)),
                ('due_date', models.DateField(blank=True, null=True)),
                ('due_day_of_month', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('due_offset_days', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('is_active', models.BooleanField(default=True)),
                ('created_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='created_contribution_plans', to=settings.AUTH_USER_MODEL)),
                ('group', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='contribution_plans', to='chamas.group')),
            ],
            options={
                'indexes': [models.Index(fields=['group', 'is_active', 'start_date'], name='contrib_plan_group_active_idx')],
                'constraints': [models.CheckConstraint(condition=models.Q(models.Q(('amount_type', 'any'), ('default_amount__isnull', True)), models.Q(('amount_type__in', ('fixed', 'minimum_floor')), ('default_amount__gt', 0), ('default_amount__isnull', False)), _connector='OR'), name='contribution_plan_amount_valid'), models.CheckConstraint(condition=models.Q(('end_date__isnull', True), ('end_date__gte', models.F('start_date')), _connector='OR'), name='contribution_plan_dates_ordered'), models.CheckConstraint(condition=models.Q(models.Q(('due_date__gte', models.F('start_date')), ('due_date__isnull', False), ('due_day_of_month__isnull', True), ('due_offset_days__isnull', True), ('frequency', 'once'), models.Q(('end_date__isnull', True), ('due_date__lte', models.F('end_date')), _connector='OR')), models.Q(('due_date__isnull', True), ('frequency__in', ('weekly', 'biweekly', 'monthly', 'quarterly'))), _connector='OR'), name='contribution_plan_one_time_due'), models.CheckConstraint(condition=models.Q(('frequency', 'once'), models.Q(('due_day_of_month__isnull', False), ('due_day_of_month__range', (1, 31)), ('due_offset_days__isnull', True), ('frequency__in', ('monthly', 'quarterly'))), models.Q(('due_day_of_month__isnull', True), ('due_offset_days__isnull', False), models.Q(models.Q(('due_offset_days__range', (0, 6)), ('frequency', 'weekly')), models.Q(('due_offset_days__range', (0, 13)), ('frequency', 'biweekly')), models.Q(('due_offset_days__range', (0, 30)), ('frequency', 'monthly')), models.Q(('due_offset_days__range', (0, 91)), ('frequency', 'quarterly')), _connector='OR')), _connector='OR'), name='contribution_plan_recurring_due')],
            },
        ),
    ]
