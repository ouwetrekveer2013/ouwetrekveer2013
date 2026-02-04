from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import IntegrityError
from django.utils import timezone

from core.models import Client, Notification, NotificationRule


class Command(BaseCommand):
    help = "Generate notifications based on enabled NotificationRules."

    def add_arguments(self, parser):
        parser.add_argument(
            "--days-ahead",
            type=int,
            default=30,
            help="How many days ahead to generate notifications for (default: 30).",
        )
        parser.add_argument(
            "--lookback-days",
            type=int,
            default=365,
            help="Also generate notifications for trigger dates up to N days in the past (default: 365).",
        )

    def handle(self, *args, **options):
        days_ahead = options["days_ahead"]
        lookback_days = options["lookback_days"]

        today = timezone.localdate()
        horizon = today + timedelta(days=days_ahead)
        start = today - timedelta(days=lookback_days)

        rules = {r.type: r for r in NotificationRule.objects.filter(enabled=True)}
        if not rules:
            self.stdout.write(self.style.WARNING("No enabled NotificationRules found. Create them in Admin first."))
            return

        created = 0
        skipped = 0

        clients = Client.objects.filter(archived_at__isnull=True)

        for c in clients:
            # 2 weken voor einde traject
            r = rules.get(NotificationRule.RuleType.TRAJECT_EINDE)
            if r and c.einddatum_traject:
                trigger = c.einddatum_traject - timedelta(days=r.offset_days)
                created, skipped = self._maybe_create(c, r.type, trigger, start, horizon, created, skipped)

            # 2 weken voor WIA aanvraag
            r = rules.get(NotificationRule.RuleType.WIA_AANVRAAG)
            if r and c.wia_aanvraag_datum:
                trigger = c.wia_aanvraag_datum - timedelta(days=r.offset_days)
                created, skipped = self._maybe_create(c, r.type, trigger, start, horizon, created, skipped)

            # 3 dagen voor 2e factuur
            r = rules.get(NotificationRule.RuleType.FACTUUR_2_MAKEN)
            if r and c.factuur_2_datum:
                trigger = c.factuur_2_datum - timedelta(days=r.offset_days)
                created, skipped = self._maybe_create(c, r.type, trigger, start, horizon, created, skipped)

        self.stdout.write(self.style.SUCCESS(
            f"Done. Created: {created}, skipped(existing/outside window): {skipped}"
        ))

    def _maybe_create(self, client, notif_type, trigger_date, start, horizon, created, skipped):
        # Maak ook aan als trigger_date al voorbij is (binnen lookback window)
        if trigger_date < start or trigger_date > horizon:
            return created, skipped

        try:
            Notification.objects.create(
                client=client,
                type=notif_type,
                trigger_date=trigger_date,
                status=Notification.Status.PENDING,
            )
            return created + 1, skipped
        except IntegrityError:
            # bestaat al (unique constraint)
            return created, skipped + 1
