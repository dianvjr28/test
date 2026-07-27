from django.urls import path
from . import views

app_name = 'marketing'

urlpatterns = [
    path('customers/', views.customer_management, name='customer_management'),
    path('loan-application/', views.loan_application, name='loan_application'),
    path('loan-status/', views.loan_status, name='loan_status'),
    path('payment-upload/', views.payment_upload, name='payment_upload'),
    path('upcoming-overdue/', views.upcoming_overdue_report, name='upcoming_overdue_report'),
    path('upcoming-overdue/export/excel/', views.upcoming_overdue_export_excel, name='upcoming_overdue_export_excel'),
    path('upcoming-overdue/export/pdf/', views.upcoming_overdue_export_pdf, name='upcoming_overdue_export_pdf'),

    path(
        'loan/<int:loan_id>/installments/',
        views.installment_breakdown,
        name='installment_breakdown'
    ),
]