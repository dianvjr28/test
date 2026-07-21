from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from User import views as auth_views
from administration import views as admin_views

urlpatterns = [
    path('admin/',     admin.site.urls),

    # ── Auth ──────────────────────────────────────────────────
    path('login/',     auth_views.login_view,  name='login'),
    path('logout/',    auth_views.logout_view, name='logout'),
    path('profile/',   auth_views.profile,     name='profile'),

    # ── Dashboard (all roles) ─────────────────────────────────
    path('',           admin_views.dashboard,  name='home'),
    path('dashboard/', admin_views.dashboard,  name='dashboard'),

    # ── Administration / Analyst ──────────────────────────────
    path('users/',                           admin_views.user_management,  name='user_management'),
    path('users/<int:user_id>/toggle/',      admin_views.user_toggle,      name='user_toggle'),
    path('customers/',                       admin_views.admin_customer_management, name='admin_customer_management'),
    path('customers/<str:customer_nik>/transfer/', admin_views.transfer_customer_ownership, name='transfer_customer_ownership'),
    path('banks/',                           admin_views.bank_management,  name='bank_management'),
    path('banks/<int:bank_id>/toggle/',      admin_views.bank_toggle,      name='bank_toggle'),
    path('loans/',                           admin_views.loan_applications, name='loan_applications'),
    path('loans/<int:loan_id>/',             admin_views.loan_detail,       name='loan_detail'),
    path('loans/<int:loan_id>/decision/',    admin_views.loan_decision,     name='loan_decision'),
    path('audit-logs/',                      admin_views.audit_log,         name='audit_log'),
    path('reports/',                         admin_views.reports,           name='reports'),

    # ── Marketing module ──────────────────────────────────────
    path('marketing/', include('marketing.urls', namespace='marketing')),

    # ── Finance module ────────────────────────────────────────
    path('finance/',   include('finance.urls',   namespace='finance')),

    # Repayments redirect to finance monitoring
    path('repayments/', admin_views.dashboard, name='repayments'),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)