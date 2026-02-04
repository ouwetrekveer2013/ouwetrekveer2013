from django.utils import timezone
from core.models import Notification


def admin_nav_counts(request):
    today = timezone.localdate()
    open_count = Notification.objects.filter(status=Notification.Status.PENDING).count()
    overdue_count = Notification.objects.filter(
        status=Notification.Status.PENDING,
        trigger_date__lt=today,
    ).count()

    return {
        "nav_open_notifications": open_count,
        "nav_overdue_notifications": overdue_count,
        "nav_path": getattr(request, "path", "") or "",
    }
