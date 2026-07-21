from django.contrib import admin
from .models import Customer, Disbursement, Document, Installment, Loan, Payment, Survey

admin.site.register(Customer)
admin.site.register(Loan)
admin.site.register(Document)
admin.site.register(Survey)
admin.site.register(Disbursement)
admin.site.register(Installment)
admin.site.register(Payment)

from .models import AuditLog

@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'actor', 'module', 'action', 'object_type', 'object_id')
    list_filter = ('module', 'action', 'created_at')
    search_fields = ('description', 'object_type', 'object_id', 'actor__username')
    readonly_fields = ('actor', 'action', 'module', 'object_type', 'object_id', 'description', 'ip_address', 'created_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
