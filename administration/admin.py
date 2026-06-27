from django.contrib import admin
from .models import Customer, Disbursement, Document, Installment, Loan, Payment, Survey

admin.site.register(Customer)
admin.site.register(Loan)
admin.site.register(Document)
admin.site.register(Survey)
admin.site.register(Disbursement)
admin.site.register(Installment)
admin.site.register(Payment)
