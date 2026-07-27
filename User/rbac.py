"""
rbac.py — Role-Based Access Control helpers
============================================
Single source of truth for all permission logic in the LMS.

Roles
-----
  administration  — full access: users, all loans, all modules, reports
  marketing       — own customers, loan submission, payment upload
  finance         — loan disbursement, payment verification, repayment monitoring
  ceo             — read-only dashboard + reports (same as administration minus write)

Usage
-----
  from User.rbac import role_required, ROLE_ADMINISTRATION, is_admin

  @login_required
  @role_required(ROLE_ADMINISTRATION)
  def my_view(request): ...
"""

from functools import wraps
from django.contrib import messages
from django.shortcuts import redirect

ROLE_ADMINISTRATION = 'administration'
ROLE_MARKETING      = 'marketing'
ROLE_FINANCE        = 'finance'
ROLE_CEO            = 'ceo'

# What each role can access
ROLE_PERMISSIONS = {
    ROLE_ADMINISTRATION: {
        'user_management',      # CRUD on all users
        'loan_applications',    # view + approve/reject
        'loan_detail',
        'loan_decision',
        'reports',
        'dashboard',
        'marketing_module',     # can also browse marketing pages
        'finance_module',       # can also browse finance pages
    },
    ROLE_CEO: {
        'dashboard',
        'reports',              # read-only
        'loan_applications',    # read-only (no decision buttons in template)
    },
    ROLE_MARKETING: {
        'dashboard',
        'marketing_module',
    },
    ROLE_FINANCE: {
        'dashboard',
        'finance_module',
    },
}


def role_required(*roles):
    """
    Decorator: only users with one of the specified roles may access the view.
    Superusers bypass all role checks.
    A clear error message is shown when access is denied.
    """
    def decorator(view_func):
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect('login')
            # Django superuser always passes
            if request.user.is_superuser or request.user.is_staff:
                return view_func(request, *args, **kwargs)
            if request.user.role not in roles:
                role_display = request.user.get_role_display() or 'Unknown'
                required     = ', '.join(r.title() for r in roles)
                messages.error(
                    request,
                    f'Access denied. This page requires: {required}. '
                    f'Your role is: {role_display}.'
                )
                return redirect(_role_home(request.user.role))
            return view_func(request, *args, **kwargs)
        return wrapper
    return decorator


def _role_home(role):
    """Return the default home URL name for each role."""
    return {
        ROLE_MARKETING: 'marketing:customer_management',
        ROLE_FINANCE:   'finance:loan_disbursement',
        ROLE_CEO:       'dashboard',
    }.get(role, 'dashboard')


def is_admin(user):
    return user.is_superuser or user.role == ROLE_ADMINISTRATION

def is_marketing(user):
    return user.role == ROLE_MARKETING

def is_finance(user):
    return user.role == ROLE_FINANCE

def is_ceo(user):
    return user.role == ROLE_CEO


def role_home_redirect(user):
    """After login, redirect each role to their home page."""
    if is_admin(user) or is_ceo(user):
        return 'dashboard'
    if is_marketing(user):
        return 'marketing:customer_management'
    if is_finance(user):
        return 'finance:loan_disbursement'
    return 'dashboard'
