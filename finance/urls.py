from django.urls import path
from . import views

app_name = "finance"

urlpatterns = [
    # Loan Management
    path("loan-applications/",                       views.loan_applications,         name="loan_applications"),
    path("applications/<int:loan_id>/approve/",      views.approve_loan_application,  name="approve_loan_application"),
    path("applications/<int:loan_id>/reject/",       views.reject_loan_application,   name="reject_loan_application"),
    path("disbursement/",                            views.loan_disbursement,         name="loan_disbursement"),
    path("disbursement/<int:loan_id>/confirm/",      views.disburse_loan,             name="disburse_loan"),
    path("installment-schedule/",                    views.installment_schedule,      name="installment_schedule"),
    # Monitoring
    path("repayment-monitoring/",                    views.repayment_monitoring,      name="repayment_monitoring"),
    path("payment-verification/",                    views.payment_verification,      name="payment_verification"),
    path("payment/<int:payment_id>/approve/",        views.approve_payment,           name="approve_payment"),
    path("payment/<int:payment_id>/reject/",         views.reject_payment,            name="reject_payment"),
    path("overdue-collection/",                      views.overdue_collection,        name="overdue_collection"),
    path("borrower-management/",                     views.borrower_management,       name="borrower_management"),
    # Reports
    path("reports/",                                 views.finance_reports,           name="finance_reports"),
    path("reports/<str:report_type>/pdf/",           views.generate_report_pdf,       name="generate_report_pdf"),
]
