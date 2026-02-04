from __future__ import annotations

from datetime import date, timedelta
import hashlib

from django import forms
from django.contrib import admin, messages
from django.contrib.admin import SimpleListFilter
from django.db import IntegrityError
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path
from django.utils import timezone
from django.utils.html import format_html

from .models import Opdrachtgever, Client, Traject, NotificationRule, Notification


# =====================================================
# Forms
# =====================================================

class ClientAdminForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk is None:
            today = timezone.localdate()
            if "datum_ziek" in self.fields and not self.fields["datum_ziek"].initial:
                self.fields["datum_ziek"].initial = today


class TrajectAdminForm(forms.ModelForm):
    class Meta:
        model = Traject
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk is None:
            today = timezone.localdate()
            if "start_traject" in self.fields and not self.fields["start_traject"].initial:
                self.fields["start_traject"].initial = today


# =====================================================
# Filters
# =====================================================

class NotificationUrgencyFilter(SimpleListFilter):
    title = "Urgentie"
    parameter_name = "urgency"   # <- matcht je navbar querystring ?urgency=overdue

    def lookups(self, request, model_admin):
        return (
            ("overdue", "Overdue"),
            ("today", "Vandaag"),
        )

    def queryset(self, request, queryset):
        today = timezone.localdate()
        val = self.value()
        if val == "overdue":
            return queryset.filter(status=Notification.Status.PENDING, trigger_date__lt=today)
        if val == "today":
            return queryset.filter(status=Notification.Status.PENDING, trigger_date=today)
        return queryset


class TrajectQuickFilter(SimpleListFilter):
    title = "Snel"
    parameter_name = "quick"

    def lookups(self, request, model_admin):
        return (
            ("running", "Lopend"),
            ("ending_30", "Eindigt binnen 30 dagen"),
        )

    def queryset(self, request, queryset):
        today = timezone.localdate()
        horizon = today + timedelta(days=30)

        val = self.value()
        if val == "running":
            return queryset.filter(status_traject=Traject.TrajectStatus.LOPEND)
        if val == "ending_30":
            return queryset.filter(einddatum_traject__range=(today, horizon))
        return queryset


# =====================================================
# Inline trajecten onder client
# =====================================================

class TrajectInline(admin.TabularInline):
    model = Traject
    form = TrajectAdminForm
    extra = 0
    ordering = ("sequence",)

    fields = (
        "sequence",
        "opdrachtgever",
        "start_traject",
        "lengte_traject_maanden",
        "einddatum_traject",
        "status_traject",

        "facturatie_schema",
        "factuurbedrag_totaal",

        ("factuur_1_bedrag", "factuur_1_betaald"),
        ("factuur_2_bedrag", "factuur_2_betaald"),

        "opdrachtbevestiging_datum",
        "opdrachtbevestiging_pdf",
    )
 
    readonly_fields = ("sequence", "einddatum_traject", "status_traject")


# =====================================================
# Helpers
# =====================================================

def _color_for_opdrachtgever(name: str) -> str:
    h = hashlib.md5((name or "").encode("utf-8")).hexdigest()
    r = 120 + (int(h[0:2], 16) % 100)
    g = 120 + (int(h[2:4], 16) % 100)
    b = 120 + (int(h[4:6], 16) % 100)
    return f"#{r:02x}{g:02x}{b:02x}"


def _create_notification_safe(**kwargs):
    """Create notification, ignore duplicates via unique constraints."""
    try:
        Notification.objects.create(**kwargs)
    except IntegrityError:
        pass


def _create_extension_3m(client: Client) -> Traject:
    """
    Nieuw traject:
    - sequence automatisch als leeg, maar we zetten hem hier expliciet op max+1 voor duidelijkheid
    - start = dag na einddatum laatste traject
    """
    last = client.trajecten.order_by("-sequence").first()
    next_seq = (last.sequence + 1) if last else 1

    if last and last.einddatum_traject:
        start = last.einddatum_traject + timedelta(days=1)  # ✅ dag erna
        opdrachtgever = last.opdrachtgever
    else:
        start = timezone.localdate()
        opdrachtgever = last.opdrachtgever if last else client.opdrachtgever

    return Traject.objects.create(
        client=client,
        sequence=next_seq,
        opdrachtgever=opdrachtgever,
        start_traject=start,
        lengte_traject_maanden=3,
    )


# =====================================================
# ModelAdmins
# =====================================================

@admin.register(Opdrachtgever)
class OpdrachtgeverAdmin(admin.ModelAdmin):
    list_display = ("naam", "contactpersoon", "email", "telefoon", "created_at")
    search_fields = ("naam", "contactpersoon", "email", "telefoon")
    ordering = ("naam",)


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    form = ClientAdminForm
    inlines = [TrajectInline]

    list_display = ("naam", "opdrachtgever", "datum_ziek", "wia_aanvraag_datum", "actief_traject")
    search_fields = ("naam", "email", "telefoon", "opdrachtgever__naam")
    list_filter = ("opdrachtgever",)
    ordering = ("naam",)
    readonly_fields = ("wia_aanvraag_datum", "created_at", "updated_at")

    actions = ["extend_3m"]

    @admin.display(description="Actief traject")
    def actief_traject(self, obj: Client):
        t = obj.trajecten.order_by("-sequence").first()
        if not t:
            return "-"
        return f"T{t.sequence} ({t.start_traject} → {t.einddatum_traject})"

    @admin.action(description="Nieuw traject (verlenging 3 maanden)")
    def extend_3m(self, request, queryset):
        for c in queryset:
            t = _create_extension_3m(c)
            messages.success(request, f"{c.naam}: nieuw traject T{t.sequence} (start {t.start_traject})")

    # --- knop op de client change page
    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                "<int:client_id>/extend/",
                self.admin_site.admin_view(self.extend_view),
                name="core_client_extend",
            ),
        ]
        return custom + urls

    def extend_view(self, request, client_id: int):
        client = get_object_or_404(Client, pk=client_id)
        t = _create_extension_3m(client)
        messages.success(request, f"Nieuw traject aangemaakt: T{t.sequence} (start {t.start_traject})")
        return redirect(f"/admin/core/client/{client_id}/change/")


@admin.register(Traject)
class TrajectAdmin(admin.ModelAdmin):
    form = TrajectAdminForm

    list_display = (
        "client",
        "sequence",
        "opdrachtgever",
        "status_traject",
        "start_traject",
        "einddatum_traject",
        "factuurbedrag_totaal",
        "opdrachtbevestiging_datum",
        "opdrachtbevestiging_link",
        "facturatie_schema",
        "factuur_1_betaald",
        "factuur_2_betaald",
    )

    fieldsets = (
    ("Basis", {
        "fields": (
            "client",
            "sequence",
            "opdrachtgever",
            "status_traject",
            "start_traject",
            "lengte_traject_maanden",
            "einddatum_traject",
        )
    }),
    ("Facturatie", {
        "fields": (
            "facturatie_schema",
            "factuurbedrag_totaal",
            ("factuur_1_bedrag", "factuur_1_betaald"),
            ("factuur_2_bedrag", "factuur_2_betaald"),
        )
        
    }),
    ("Opdrachtbevestiging", {
        "fields": (
            "opdrachtbevestiging_datum",
            "opdrachtbevestiging_pdf",
        )
    }),
)

    list_filter = (TrajectQuickFilter, "status_traject", "opdrachtgever")
    search_fields = ("client__naam", "opdrachtgever__naam")
    ordering = ("client__naam", "sequence")
    readonly_fields = ("sequence", "einddatum_traject", "created_at", "updated_at")

    @admin.display(description="Opdrachtbevestiging")
    def opdrachtbevestiging_link(self, obj: Traject):
        f = getattr(obj, "opdrachtbevestiging_pdf", None)
        if f:
            return format_html('<a href="{}" target="_blank">PDF</a>', f.url)
        return "—"


@admin.register(NotificationRule)
class NotificationRuleAdmin(admin.ModelAdmin):
    list_display = ("type", "offset_days", "enabled")
    list_filter = ("enabled",)
    ordering = ("type",)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("urgentie", "trigger_date", "type", "doel", "status", "created_at", "done_at")
    list_filter = (NotificationUrgencyFilter, "status", "type", "trigger_date")
    search_fields = ("client__naam", "traject__client__naam", "traject__opdrachtgever__naam")
    ordering = ("trigger_date",)
    actions = ["mark_done"]

    @admin.display(description="Urgentie")
    def urgentie(self, obj: Notification):
        today = timezone.localdate()
        if obj.status == Notification.Status.PENDING and obj.trigger_date < today:
            return format_html('<b style="color:#b00020;">OVERDUE</b>')
        if obj.status == Notification.Status.PENDING and obj.trigger_date == today:
            return format_html('<b style="color:#b36b00;">VANDAAG</b>')
        return ""

    @admin.display(description="Doel")
    def doel(self, obj: Notification):
        if obj.client_id:
            return format_html("👤 {} (WIA)", obj.client.naam)
        if obj.traject_id:
            t = obj.traject
            return format_html("📦 {} (T{}) – {}", t.client.naam, t.sequence, t.opdrachtgever.naam)
        return "-"

    @admin.action(description="Markeer als afgehandeld")
    def mark_done(self, request, queryset):
        queryset.update(status=Notification.Status.DONE, done_at=timezone.now())


# =====================================================
# Dashboard (self-updating)
# =====================================================

def admin_dashboard_view(request):
    today = timezone.localdate()
    horizon = today + timedelta(days=30)

    start = today - timedelta(days=365)
    end = today + timedelta(days=60)

    rules = {r.type: r for r in NotificationRule.objects.filter(enabled=True)}

    # --- WIA (client-breed)
    r = rules.get(NotificationRule.RuleType.WIA_AANVRAAG)
    if r:
        for c in Client.objects.filter(archived_at__isnull=True):
            if c.wia_aanvraag_datum:
                trigger = c.wia_aanvraag_datum - timedelta(days=r.offset_days)
                if start <= trigger <= end:
                    _create_notification_safe(
                        client=c,
                        traject=None,
                        type=r.type,
                        trigger_date=trigger,
                        status=Notification.Status.PENDING,
                    )

    # --- Traject-notificaties
    traj_qs = (
        Traject.objects
        .filter(client__archived_at__isnull=True)
        .select_related("client", "opdrachtgever")
    )
    for t in traj_qs:
        # 2w voor einde traject
        r = rules.get(NotificationRule.RuleType.TRAJECT_EINDE)
        if r and t.einddatum_traject:
            trigger = t.einddatum_traject - timedelta(days=r.offset_days)
            if start <= trigger <= end:
                _create_notification_safe(
                    client=None,
                    traject=t,
                    type=r.type,
                    trigger_date=trigger,
                    status=Notification.Status.PENDING,
                )

        # 3d voor factuur 2
        r = rules.get(NotificationRule.RuleType.FACTUUR_2_MAKEN)
        if r and t.factuur_2_datum:
            # Alleen als factuur 2 echt van toepassing is
            if (t.factuur_2_bedrag is None) or (t.factuur_2_bedrag > 0):
                trigger = t.factuur_2_datum - timedelta(days=r.offset_days)
                if start <= trigger <= end:
                    _create_notification_safe(
                        client=None,
                        traject=t,
                        type=r.type,
                        trigger_date=trigger,
                        status=Notification.Status.PENDING,
                    )

    pending_notifications = (
        Notification.objects
        .select_related("client", "traject", "traject__client", "traject__opdrachtgever")
        .filter(status=Notification.Status.PENDING, trigger_date__lte=horizon)
        .order_by("trigger_date")
    )

    ending_soon = (
        Traject.objects
        .select_related("client", "opdrachtgever")
        .filter(
            client__archived_at__isnull=True,
            einddatum_traject__range=(today, horizon),
        )
        .order_by("einddatum_traject")
    )

    context = dict(
        admin.site.each_context(request),
        title="Dashboard",
        today=today,
        horizon=horizon,
        pending_notifications=pending_notifications,
        ending_soon=ending_soon,
    )
    return TemplateResponse(request, "admin/dashboard.html", context)


# =====================================================
# Timeline / Gantt (per traject)
# =====================================================

def admin_timeline_view(request):
    today = timezone.localdate()
    start = today
    end = today + timedelta(days=365)
    total_days = max((end - start).days, 1)

    qs = (
        Traject.objects
        .select_related("client", "opdrachtgever")
        .filter(
            client__archived_at__isnull=True,
            start_traject__isnull=False,
            einddatum_traject__isnull=False,
        )
        .order_by("start_traject", "client__naam", "sequence")
    )

    rows = []
    for t in qs:
        s = max(t.start_traject, start)
        e = min(t.einddatum_traject, end)

        if e < start or s > end:
            continue

        left_pct = ((s - start).days / total_days) * 100
        width_pct = (max((e - s).days, 1) / total_days) * 100

        rows.append({
            "traject_id": t.id,
            "label": f"{t.client.naam} (T{t.sequence})",
            "opdrachtgever": t.opdrachtgever.naam,
            "start": t.start_traject,
            "eind": t.einddatum_traject,
            "left_pct": f"{left_pct:.4f}",   # ✅ punt i.p.v. komma
            "width_pct": f"{width_pct:.4f}",
            "color": _color_for_opdrachtgever(t.opdrachtgever.naam),
        })

    month_labels = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        month_labels.append(cursor)
        cursor = date(cursor.year + 1, 1, 1) if cursor.month == 12 else date(cursor.year, cursor.month + 1, 1)

    context = dict(
        admin.site.each_context(request),
        title="Planning (Gantt)",
        start=start,
        end=end,
        rows=rows,
        month_labels=month_labels,
    )
    return TemplateResponse(request, "admin/timeline.html", context)


# =====================================================
# Admin URL injection (dashboard + timeline)
# =====================================================

def _patch_admin_urls(urls_getter):
    def get_urls():
        urls = urls_getter()
        custom = [
            path("dashboard/", admin.site.admin_view(admin_dashboard_view)),
            path("timeline/", admin.site.admin_view(admin_timeline_view)),
        ]
        return custom + urls
    return get_urls


admin.site.get_urls = _patch_admin_urls(admin.site.get_urls)
