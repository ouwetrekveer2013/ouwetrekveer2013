from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from dateutil.relativedelta import relativedelta
from django.db import models
from django.db.models import Q
from django.utils import timezone


def add_months(d: date, months: int) -> date:
    return d + relativedelta(months=months)


class Opdrachtgever(models.Model):
    naam = models.CharField(max_length=200, unique=True)
    contactpersoon = models.CharField(max_length=200, blank=True, default="")
    email = models.EmailField(blank=True, default="")
    telefoon = models.CharField(max_length=50, blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["naam"]

    def __str__(self) -> str:
        return self.naam


class Client(models.Model):
    class TrajectStatus(models.TextChoices):
        NIEUW = "NIEUW", "Nieuw"
        LOPEND = "LOPEND", "Lopend"
        AFGEROND = "AFGEROND", "Afgerond"
        ON_HOLD = "ON_HOLD", "On hold"

    naam = models.CharField(max_length=200)
    telefoon = models.CharField(max_length=50, blank=True, default="")
    email = models.EmailField(blank=True, default="")

    # Default opdrachtgever (handig als “meestal dezelfde”)
    opdrachtgever = models.ForeignKey(Opdrachtgever, on_delete=models.PROTECT, related_name="clients")

    # Ziekmelding (client-breed, 1 ziektecase)
    datum_ziek = models.DateField(null=True, blank=True)

    # WIA datum (berekend)
    wia_aanvraag_datum = models.DateField(null=True, blank=True, editable=False)

    archived_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["naam"]

    def __str__(self) -> str:
        return self.naam

    def _recompute(self) -> None:
        if self.datum_ziek:
            self.wia_aanvraag_datum = add_months(self.datum_ziek, 21)
        else:
            self.wia_aanvraag_datum = None

    def save(self, *args, **kwargs):
        self._recompute()
        super().save(*args, **kwargs)


class Traject(models.Model):
    class TrajectStatus(models.TextChoices):
        NIEUW = "NIEUW", "Nieuw"
        LOPEND = "LOPEND", "Lopend"
        AFGEROND = "AFGEROND", "Afgerond"
        ON_HOLD = "ON_HOLD", "On hold"

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="trajecten")
    sequence = models.PositiveIntegerField(null=True, blank=True)  # auto if empty

    opdrachtgever = models.ForeignKey(Opdrachtgever, on_delete=models.PROTECT, related_name="trajecten")

    opdrachtbevestiging_datum = models.DateField(null=True, blank=True)
    opdrachtbevestiging_pdf = models.FileField(
        upload_to="opdrachtbevestigingen/%Y/%m/",
        null=True,
        blank=True
)

    start_traject = models.DateField()
    lengte_traject_maanden = models.PositiveIntegerField(default=3)

    einddatum_traject = models.DateField(null=True, blank=True, editable=False)
    status_traject = models.CharField(
        max_length=20, choices=TrajectStatus.choices, default=TrajectStatus.NIEUW
    )

    class FacturatieSchema(models.TextChoices):
        START_100 = "START_100", "100% bij start"
        SPLIT_50_50 = "SPLIT_50_50", "50% start / 50% einde"
        END_100 = "END_100", "100% bij einde"

    facturatie_schema = models.CharField(
        max_length=20,
        choices=FacturatieSchema.choices,
        default=FacturatieSchema.SPLIT_50_50,
    )

    # Facturatie per traject
    factuurbedrag_totaal = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    factuur_1_datum = models.DateField(null=True, blank=True)
    factuur_2_datum = models.DateField(null=True, blank=True)
    factuur_1_bedrag = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    factuur_2_bedrag = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    factuur_1_betaald = models.BooleanField(default=False)
    factuur_2_betaald = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["client", "sequence"], name="uniq_client_sequence"),
        ]
        ordering = ["client__naam", "sequence"]
        indexes = [
            models.Index(fields=["start_traject"]),
            models.Index(fields=["einddatum_traject"]),
            models.Index(fields=["status_traject"]),
        ]

    def __str__(self) -> str:
        return f"{self.client.naam} (T{self.sequence})"

    def _recompute(self) -> None:
        # einddatum
        if self.start_traject and self.lengte_traject_maanden:
            self.einddatum_traject = add_months(self.start_traject, int(self.lengte_traject_maanden))
        else:
            self.einddatum_traject = None

        # default factuurdata
        if self.factuur_1_datum is None and self.start_traject:
            self.factuur_1_datum = self.start_traject
        if self.factuur_2_datum is None and self.einddatum_traject:
            self.factuur_2_datum = self.einddatum_traject

        # bedragen op basis van facturatie schema
        if self.factuurbedrag_totaal is not None:
            totaal = Decimal(self.factuurbedrag_totaal).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

            schema = getattr(self, "facturatie_schema", None) or "SPLIT_50_50"

            if schema == self.FacturatieSchema.START_100:
                # alles op factuur 1
                self.factuur_1_bedrag = totaal
                self.factuur_2_bedrag = Decimal("0.00")

                # als factuur_2_datum niet relevant is kun je die laten staan of leeg maken:
                # self.factuur_2_datum = None

            elif schema == self.FacturatieSchema.END_100:
                # alles op factuur 2
                self.factuur_1_bedrag = Decimal("0.00")
                self.factuur_2_bedrag = totaal

                # self.factuur_1_datum = None  # (optioneel)

            else:
                # 50/50
                helft = (totaal / Decimal("2")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                self.factuur_1_bedrag = helft
                self.factuur_2_bedrag = (totaal - helft).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        # auto status (tenzij ON_HOLD)
        if self.status_traject != self.TrajectStatus.ON_HOLD:
            today = timezone.localdate()
            if not self.start_traject or not self.einddatum_traject:
                self.status_traject = self.TrajectStatus.NIEUW
            elif today < self.start_traject:
                self.status_traject = self.TrajectStatus.NIEUW
            elif self.start_traject <= today <= self.einddatum_traject:
                self.status_traject = self.TrajectStatus.LOPEND
            else:
                self.status_traject = self.TrajectStatus.AFGEROND

    def save(self, *args, **kwargs):
        # Auto sequence (robust bij later multi-user)
        if not self.sequence:
            from django.db import transaction
            from django.db.models import Max

            with transaction.atomic():
                # Lock alle trajecten van deze client voor consistente max+1
                Traject.objects.select_for_update().filter(client_id=self.client_id)

                max_seq = Traject.objects.filter(client_id=self.client_id).aggregate(m=Max("sequence"))["m"] or 0
                self.sequence = max_seq + 1

                self._recompute()
                super().save(*args, **kwargs)
            return

        self._recompute()
        super().save(*args, **kwargs)



class NotificationRule(models.Model):
    class RuleType(models.TextChoices):
        TRAJECT_EINDE = "TRAJECT_EINDE", "2 weken voor einde traject"
        WIA_AANVRAAG = "WIA_AANVRAAG", "2 weken voor WIA aanvraag"
        FACTUUR_2_MAKEN = "FACTUUR_2_MAKEN", "3 dagen voor maken 2e factuur"

    type = models.CharField(max_length=30, choices=RuleType.choices, unique=True)
    offset_days = models.PositiveIntegerField(default=14)
    enabled = models.BooleanField(default=True)

    def __str__(self) -> str:
        return f"{self.type} (-{self.offset_days}d)"


class Notification(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Open"
        DONE = "DONE", "Afgehandeld"
        DISMISSED = "DISMISSED", "Genegeerd"

    # Exactly one of these is set:
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="notifications", null=True, blank=True)
    traject = models.ForeignKey(Traject, on_delete=models.CASCADE, related_name="notifications", null=True, blank=True)

    type = models.CharField(max_length=30, choices=NotificationRule.RuleType.choices)
    trigger_date = models.DateField()

    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    done_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["trigger_date"]
        constraints = [
            models.CheckConstraint(
                check=(
                    (Q(client__isnull=False) & Q(traject__isnull=True)) |
                    (Q(client__isnull=True) & Q(traject__isnull=False))
                ),
                name="notif_exactly_one_target",
            ),
            models.UniqueConstraint(
                fields=["client", "type", "trigger_date"],
                condition=Q(client__isnull=False),
                name="uniq_notif_client_type_date",
            ),
            models.UniqueConstraint(
                fields=["traject", "type", "trigger_date"],
                condition=Q(traject__isnull=False),
                name="uniq_notif_traject_type_date",
            ),
        ]
        indexes = [
            models.Index(fields=["trigger_date", "status"]),
            models.Index(fields=["type", "status"]),
        ]

    def __str__(self) -> str:
        target = self.client.naam if self.client_id else str(self.traject)
        return f"{target} - {self.type} @ {self.trigger_date}"
