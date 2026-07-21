from .models import AuditLog


def get_client_ip(request):
    """Return the originating client IP, respecting a standard proxy header."""
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if forwarded_for:
        return forwarded_for.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def create_audit_log(
    request,
    *,
    action,
    module,
    description,
    object_type='',
    object_id='',
):
    """Create one audit record after a business action succeeds."""
    actor = request.user if request.user.is_authenticated else None
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        module=module,
        object_type=object_type,
        object_id=str(object_id) if object_id is not None else '',
        description=description,
        ip_address=get_client_ip(request),
    )
