import json
from datetime import date

from django.contrib import messages
from User.rbac import role_required, ROLE_ADMINISTRATION, ROLE_CEO
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from .models import Bank, Customer, Disbursement, Document, Installment, Loan, Payment, Survey


# ── helpers ───────────────────────────────────────────────────────────────────

def role_required(*roles):
    """Redirect to dashboard if user role not in roles.
    Superusers and staff always bypass this check.
    """
    def decorator(view_func):
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect('login')
            # Superusers and staff bypass role restrictions
            if request.user.is_superuser or request.user.is_staff:
                return view_func(request, *args, **kwargs)
            if request.user.role not in roles:
                messages.error(
                    request,
                    f'Access denied. This page requires the {", ".join(roles)} role. '
                    f'Your current role is: "{request.user.role or "not set"}".'
                )
                return redirect('dashboard')
            return view_func(request, *args, **kwargs)
        wrapper.__name__ = view_func.__name__
        return wrapper
    return decorator


# ── Dashboard ─────────────────────────────────────────────────────────────────

@login_required
def dashboard(request):
    from User.models import User
    import json
    today = date.today()

    # ── Stat cards ────────────────────────────────────────────
    total_users        = User.objects.count()
    total_applications = Loan.objects.count()
    active_loans       = Loan.objects.filter(status=Loan.STATUS_ACTIVE).count()
    overdue_loans      = Installment.objects.filter(status=Installment.STATUS_OVERDUE).values('loan').distinct().count()
    pending_review     = Loan.objects.filter(status=Loan.STATUS_PENDING).count()

    # ── Loan status breakdown (donut chart) ───────────────────
    status_counts = {
        'Active':    Loan.objects.filter(status=Loan.STATUS_ACTIVE).count(),
        'Pending':   Loan.objects.filter(status=Loan.STATUS_PENDING).count(),
        'Overdue':   overdue_loans,
        'Cleared':   Loan.objects.filter(status=Loan.STATUS_COMPLETED).count(),
        'Rejected':  Loan.objects.filter(status=Loan.STATUS_REJECTED).count(),
    }

    # ── Monthly disbursement vs collections (last 7 months) ───
    from dateutil.relativedelta import relativedelta
    monthly_labels = []
    monthly_disbursed = []
    monthly_collected = []

    for i in range(6, -1, -1):
        month_start = today.replace(day=1) - relativedelta(months=i)
        month_end   = month_start + relativedelta(months=1)

        disbursed = Loan.objects.filter(
            created_at__date__gte=month_start,
            created_at__date__lt=month_end,
        ).aggregate(total=Sum('loan_amount'))['total'] or 0

        collected = Payment.objects.filter(
            payment_date__date__gte=month_start,
            payment_date__date__lt=month_end,
            status=Payment.STATUS_VERIFIED,
        ).aggregate(total=Sum('amount_paid'))['total'] or 0

        monthly_labels.append(month_start.strftime('%b'))
        monthly_disbursed.append(float(disbursed))
        monthly_collected.append(float(collected))

    # ── Recent loan applications (with marketing officer) ─────
    recent_loans = (
        Loan.objects
        .select_related('customer', 'customer__created_by', 'approved_by')
        .order_by('-created_at')[:8]
    )

    # ── Upcoming due dates (next 30 days, unpaid installments) ─
    from datetime import timedelta
    upcoming_installments = (
        Installment.objects
        .filter(
            due_date__gte=today,
            due_date__lte=today + timedelta(days=30),
            status=Installment.STATUS_UNPAID,
        )
        .select_related('loan__customer')
        .order_by('due_date')[:8]
    )

    # ── Marketing officers list ───────────────────────────────
    marketing_officers = (
        User.objects
        .filter(role='marketing', is_active=True)
        .annotate(customer_count=Count('customers_created'))
        .order_by('-customer_count')
    )

    context = {
        'stats': {
            'total_users':        total_users,
            'total_applications': total_applications,
            'active_loans':       active_loans,
            'overdue_loans':      overdue_loans,
            'pending_review':     pending_review,
        },
        'status_counts':          status_counts,
        'chart_labels':           json.dumps(monthly_labels),
        'chart_disbursed':        json.dumps(monthly_disbursed),
        'chart_collected':        json.dumps(monthly_collected),
        'recent_loans':           recent_loans,
        'upcoming_installments':  upcoming_installments,
        'marketing_officers':     marketing_officers,
        'today':                  today,
    }
    return render(request, 'dashboard.html', context)


# ── Loan Applications (Admin / Analyst view) ──────────────────────────────────

@login_required
@role_required(ROLE_ADMINISTRATION)
def loan_applications(request):
    q      = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()

    loans_qs = Loan.objects.select_related('customer', 'approved_by').order_by('-created_at')

    if q:
        loans_qs = loans_qs.filter(
            Q(customer__full_name__icontains=q) |
            Q(customer__customer_nik__icontains=q) |
            Q(pk__icontains=q)
        )
    if status:
        loans_qs = loans_qs.filter(status=status)

    paginator = Paginator(loans_qs, 10)
    loans     = paginator.get_page(request.GET.get('page'))

    stats = {
        'pending':          Loan.objects.filter(status=Loan.STATUS_PENDING).count(),
        'approved_waiting': Loan.objects.filter(status=Loan.STATUS_APPROVED).count(),
        'active':           Loan.objects.filter(status=Loan.STATUS_ACTIVE).count(),
        'rejected':         Loan.objects.filter(status=Loan.STATUS_REJECTED).count(),
    }

    context = {
        'loans':  loans,
        'stats':  stats,
        'q':      q,
        'status': status,
        'status_choices': Loan.STATUS_CHOICES,
    }
    return render(request, 'loan_applications.html', context)


@login_required
@role_required(ROLE_ADMINISTRATION)
def loan_detail(request, loan_id):
    loan = get_object_or_404(
        Loan.objects.select_related('customer', 'approved_by')
                    .prefetch_related('documents'),
        pk=loan_id
    )
    documents = loan.documents.all()
    survey    = getattr(loan, 'survey', None)

    # For document checklist
    doc_types     = Document.DOCTYPE_CHOICES
    uploaded_types = set(documents.values_list('document_type', flat=True))

    context = {
        'loan':           loan,
        'documents':      documents,
        'survey':         survey,
        'doc_types':      doc_types,
        'uploaded_types': uploaded_types,
    }
    return render(request, 'loan_detail.html', context)


@login_required
@role_required(ROLE_ADMINISTRATION)
def loan_decision(request, loan_id):
    """POST-only: Approve or Reject a pending loan application."""
    if request.method != 'POST':
        return redirect('loan_applications')

    loan = get_object_or_404(Loan, pk=loan_id, status=Loan.STATUS_PENDING)

    try:
        data    = json.loads(request.body)
        approve = data.get('approve', False)
        notes   = data.get('notes', '').strip()
    except (json.JSONDecodeError, AttributeError):
        approve = request.POST.get('approve') == 'true'
        notes   = request.POST.get('notes', '').strip()

    loan.review_notes  = notes
    loan.approved_by   = request.user
    loan.approved_date = timezone.now()

    if approve:
        loan.status = Loan.STATUS_APPROVED
        msg = f'Loan #{loan.pk} approved successfully.'
    else:
        loan.status = Loan.STATUS_REJECTED
        msg = f'Loan #{loan.pk} rejected.'

    loan.save()

    if request.headers.get('Content-Type') == 'application/json':
        return JsonResponse({'success': True, 'message': msg, 'new_status': loan.status})

    messages.success(request, msg)
    return redirect('loan_applications')


# ── User Management ───────────────────────────────────────────────────────────

@login_required
@role_required(ROLE_ADMINISTRATION)
def user_management(request):
    from User.forms import UserCreateForm, UserEditForm
    from User.models import User

    q       = request.GET.get('q', '').strip()
    role    = request.GET.get('role', '').strip()
    status  = request.GET.get('status', '').strip()
    modal   = request.GET.get('modal', '').strip()
    edit_id = request.GET.get('edit', '').strip()

    users_qs = User.objects.all().order_by('-date_joined')

    if q:
        users_qs = users_qs.filter(
            Q(first_name__icontains=q) | Q(last_name__icontains=q) |
            Q(email__icontains=q)      | Q(username__icontains=q)
        )
    if role:
        users_qs = users_qs.filter(role=role)
    if status == 'active':
        users_qs = users_qs.filter(is_active=True)
    elif status == 'inactive':
        users_qs = users_qs.filter(is_active=False)

    paginator = Paginator(users_qs, 10)
    users     = paginator.get_page(request.GET.get('page'))

    stats = {
        'total':    User.objects.count(),
        'active':   User.objects.filter(is_active=True).count(),
        'inactive': User.objects.filter(is_active=False).count(),
    }

    create_form  = UserCreateForm()
    edit_form    = None
    editing_user = None
    modal_open   = False
    modal_mode   = 'add'

    if modal == 'add':
        modal_open = True

    if edit_id:
        editing_user = get_object_or_404(User, id=edit_id)
        edit_form    = UserEditForm(instance=editing_user)
        modal_open   = True
        modal_mode   = 'edit'

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'create':
            create_form = UserCreateForm(request.POST)
            modal_open  = True
            if create_form.is_valid():
                create_form.save()
                messages.success(request, 'User created successfully.')
                return redirect('user_management')

        elif action == 'update':
            uid          = request.POST.get('user_id')
            editing_user = get_object_or_404(User, id=uid)
            edit_form    = UserEditForm(request.POST, instance=editing_user)
            modal_open   = True
            modal_mode   = 'edit'
            if edit_form.is_valid():
                edit_form.save()
                messages.success(request, 'User updated successfully.')
                return redirect('user_management')

    context = {
        'users': users, 'stats': stats,
        'q': q, 'role': role, 'status': status,
        'create_form': create_form, 'edit_form': edit_form,
        'editing_user': editing_user,
        'modal_open': modal_open, 'modal_mode': modal_mode,
    }
    return render(request, 'user_management.html', context)


@login_required
@role_required(ROLE_ADMINISTRATION)
def user_toggle(request, user_id):
    from User.models import User
    user = get_object_or_404(User, id=user_id)
    if request.method != 'POST':
        return redirect('user_management')

    user.is_active = not user.is_active
    user.save()
    action = 'activated' if user.is_active else 'deactivated'
    msg    = f'{user.full_name} has been {action}.'

    if request.headers.get('Content-Type') == 'application/json':
        return JsonResponse({'success': True, 'message': msg})

    if user.is_active:
        messages.success(request, msg)
    else:
        messages.warning(request, msg)
    return redirect('user_management')


# ── Bank Management ─────────────────────────────────────────────────────────────

@login_required
@role_required(ROLE_ADMINISTRATION)
def bank_management(request):
    """
    Admin-only CRUD for the master Bank list.
    Marketing reads only active banks when registering a customer's bank account.
    Finance reads the customer's bank when processing disbursement.
    """
    from .forms import BankForm

    q       = request.GET.get('q', '').strip()
    status  = request.GET.get('status', '').strip()
    modal   = request.GET.get('modal', '').strip()
    edit_id = request.GET.get('edit', '').strip()

    banks_qs = Bank.objects.all().order_by('name')

    if q:
        banks_qs = banks_qs.filter(name__icontains=q)
    if status == 'active':
        banks_qs = banks_qs.filter(is_active=True)
    elif status == 'inactive':
        banks_qs = banks_qs.filter(is_active=False)

    paginator = Paginator(banks_qs, 10)
    banks     = paginator.get_page(request.GET.get('page'))

    stats = {
        'total':    Bank.objects.count(),
        'active':   Bank.objects.filter(is_active=True).count(),
        'inactive': Bank.objects.filter(is_active=False).count(),
    }

    create_form  = BankForm()
    edit_form    = None
    editing_bank = None
    modal_open   = False
    modal_mode   = 'add'

    if modal == 'add':
        modal_open = True

    if edit_id:
        editing_bank = get_object_or_404(Bank, pk=edit_id)
        edit_form    = BankForm(instance=editing_bank)
        modal_open   = True
        modal_mode   = 'edit'

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'create':
            create_form = BankForm(request.POST)
            modal_open  = True
            if create_form.is_valid():
                bank = create_form.save(commit=False)
                bank.created_by = request.user
                bank.save()
                messages.success(request, f'Bank "{bank.name}" added successfully.')
                return redirect('bank_management')

        elif action == 'update':
            bid          = request.POST.get('bank_id')
            editing_bank = get_object_or_404(Bank, pk=bid)
            edit_form    = BankForm(request.POST, instance=editing_bank)
            modal_open   = True
            modal_mode   = 'edit'
            if edit_form.is_valid():
                edit_form.save()
                messages.success(request, 'Bank updated successfully.')
                return redirect('bank_management')

    context = {
        'banks': banks, 'stats': stats,
        'q': q, 'status': status,
        'create_form': create_form, 'edit_form': edit_form,
        'editing_bank': editing_bank,
        'modal_open': modal_open, 'modal_mode': modal_mode,
    }
    return render(request, 'bank_management.html', context)


@login_required
@role_required(ROLE_ADMINISTRATION)
def bank_toggle(request, bank_id):
    bank = get_object_or_404(Bank, pk=bank_id)
    if request.method != 'POST':
        return redirect('bank_management')

    bank.is_active = not bank.is_active
    bank.save()
    action = 'activated' if bank.is_active else 'deactivated'
    msg    = f'"{bank.name}" has been {action}.'
    if not bank.is_active:
        msg += ' It will no longer appear in the Marketing bank dropdown.'

    if request.headers.get('Content-Type') == 'application/json':
        return JsonResponse({'success': True, 'message': msg})

    if bank.is_active:
        messages.success(request, msg)
    else:
        messages.warning(request, msg)
    return redirect('bank_management')


# ── Reports ───────────────────────────────────────────────────────────────────

@login_required
@role_required(ROLE_ADMINISTRATION, ROLE_CEO)
def reports(request):
    today = date.today()

    # Monthly loan counts (last 6 months) — simple approach
    monthly_data = []
    for i in range(5, -1, -1):
        from dateutil.relativedelta import relativedelta
        month_start = (today.replace(day=1) - relativedelta(months=i))
        month_end   = month_start.replace(day=28) + relativedelta(days=4)
        month_end   = month_end - relativedelta(days=month_end.day)
        count = Loan.objects.filter(created_at__date__range=[month_start, month_end]).count()
        monthly_data.append({'month': month_start.strftime('%b %Y'), 'count': count})

    status_summary = {
        'pending':   Loan.objects.filter(status=Loan.STATUS_PENDING).count(),
        'approved':  Loan.objects.filter(status=Loan.STATUS_APPROVED).count(),
        'active':    Loan.objects.filter(status=Loan.STATUS_ACTIVE).count(),
        'rejected':  Loan.objects.filter(status=Loan.STATUS_REJECTED).count(),
        'completed': Loan.objects.filter(status=Loan.STATUS_COMPLETED).count(),
    }

    total_disbursed = Disbursement.objects.aggregate(
        total=Sum('loan__loan_amount')
    )['total'] or 0

    context = {
        'monthly_data':   monthly_data,
        'status_summary': status_summary,
        'total_disbursed': total_disbursed,
        'total_customers': Customer.objects.count(),
        'today': today,
    }
    context = _reports_extra(context)
    return render(request, 'reports.html', context)


def _reports_extra(context):
    """Add extra context needed by reports.html template tags."""
    context['statuses'] = [
        ('Pending Review',             context['status_summary']['pending'],   '#D97706'),
        ('Approved – Waiting',         context['status_summary']['approved'],  '#7C3AED'),
        ('Active Loan',                context['status_summary']['active'],    '#16A34A'),
        ('Rejected',                   context['status_summary']['rejected'],  '#DC2626'),
        ('Completed',                  context['status_summary']['completed'], '#2563EB'),
    ]
    counts = [m['count'] for m in context['monthly_data']]
    context['monthly_max'] = max(counts) if counts else 1
    return context