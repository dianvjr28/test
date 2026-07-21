import json
from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from User.rbac import role_required, ROLE_ADMINISTRATION, ROLE_CEO

from .models import AuditLog, Bank, Customer, Disbursement, Document, Installment, Loan, Payment, Survey
from .analytics import (
    build_marketing_performance,
    build_process_analytics,
    build_recent_management_activity,
)
from .services import create_audit_log


# ── helpers ───────────────────────────────────────────────────────────────────

def role_required(*roles):
    """Redirect to dashboard if user role not in roles.
    Superusers and staff always bypass this check.
    """
    def decorator(view_func):
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect('login')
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
    from dateutil.relativedelta import relativedelta

    today = date.today()

    # Dashboard visibility follows the user's assigned business role.
    # is_staff is intentionally not used here because a Marketing or Finance
    # employee may also have Django staff access without being management.
    is_marketing = request.user.role == 'marketing'
    is_finance = request.user.role == 'finance'
    is_admin = (
        request.user.role == 'administration'
        or request.user.is_superuser
    )
    is_management = (
        request.user.role in {'administration', 'ceo'}
        or request.user.is_superuser
    )

    total_users = User.objects.count()
    total_applications = Loan.objects.count()
    active_loans = Loan.objects.filter(status=Loan.STATUS_ACTIVE).count()
    overdue_loans = (
        Installment.objects
        .filter(status=Installment.STATUS_OVERDUE)
        .values('loan')
        .distinct()
        .count()
    )
    pending_review = Loan.objects.filter(status=Loan.STATUS_PENDING).count()

    status_counts = {
        'Active': Loan.objects.filter(status=Loan.STATUS_ACTIVE).count(),
        'Pending': Loan.objects.filter(status=Loan.STATUS_PENDING).count(),
        'Overdue': overdue_loans,
        'Cleared': Loan.objects.filter(status=Loan.STATUS_COMPLETED).count(),
        'Rejected': Loan.objects.filter(status=Loan.STATUS_REJECTED).count(),
    }

    monthly_labels = []
    monthly_disbursed = []
    monthly_collected = []

    for i in range(6, -1, -1):
        month_start = today.replace(day=1) - relativedelta(months=i)
        month_end = month_start + relativedelta(months=1)

        monthly_disbursements = (
            Disbursement.objects
            .filter(
                disbursement_date__gte=month_start,
                disbursement_date__lt=month_end,
            )
            .select_related('loan')
        )

        disbursed = sum(
            (
                item.loan.loan_amount - item.loan.discount_amount
                for item in monthly_disbursements
            ),
            Decimal('0')
        )

        collected = (
            Payment.objects
            .filter(
                payment_date__date__gte=month_start,
                payment_date__date__lt=month_end,
                status=Payment.STATUS_VERIFIED,
            )
            .aggregate(total=Sum('amount_paid'))['total']
            or Decimal('0')
        )

        monthly_labels.append(month_start.strftime('%b %Y'))
        monthly_disbursed.append(float(disbursed))
        monthly_collected.append(float(collected))

    recent_loans_qs = (
        Loan.objects
        .select_related(
            'customer',
            'customer__created_by',
            'approved_by',
            'disbursement',
            'disbursement__confirmed_by',
        )
        .order_by('-created_at')
    )

    if is_marketing:
        recent_loans_qs = recent_loans_qs.filter(
            customer__created_by=request.user
        )

    recent_loans = list(recent_loans_qs[:8])

    for loan in recent_loans:
        loan.dashboard_disbursed_amount = (
            loan.loan_amount - loan.discount_amount
        )
        try:
            loan.dashboard_finance_officer = loan.disbursement.confirmed_by
        except Disbursement.DoesNotExist:
            loan.dashboard_finance_officer = None

    upcoming_installments_qs = (
        Installment.objects
        .filter(
            due_date__gte=today,
            due_date__lte=today + timedelta(days=30),
            status=Installment.STATUS_UNPAID,
        )
        .select_related(
            'loan',
            'loan__customer',
            'loan__customer__created_by',
        )
        .order_by('due_date')
    )

    if is_marketing:
        upcoming_installments_qs = upcoming_installments_qs.filter(
            loan__customer__created_by=request.user
        )

    upcoming_installments = upcoming_installments_qs[:8]

    # Business-process analytics are useful to every department because they
    # describe the shared end-to-end loan workflow.
    process_analytics = build_process_analytics()

    # Marketing performance and system activity are management information.
    # They are intentionally restricted to Administration and Executive/CEO.
    if is_management:
        marketing_performance = build_marketing_performance()
        recent_management_activity = build_recent_management_activity()
    else:
        marketing_performance = []
        recent_management_activity = []

    context = {
        'stats': {
            'total_users': total_users,
            'total_applications': total_applications,
            'active_loans': active_loans,
            'overdue_loans': overdue_loans,
            'pending_review': pending_review,
        },
        'status_counts': status_counts,
        'chart_labels': json.dumps(monthly_labels),
        'chart_disbursed': json.dumps(monthly_disbursed),
        'chart_collected': json.dumps(monthly_collected),
        'recent_loans': recent_loans,
        'upcoming_installments': upcoming_installments,
        'process_analytics': process_analytics,
        'marketing_performance': marketing_performance,
        'recent_management_activity': recent_management_activity,
        'today': today,
        'dashboard_role': request.user.role,
        'is_marketing_dashboard': is_marketing,
        'is_finance_dashboard': is_finance,
        'is_admin_dashboard': is_admin,
        'is_management_dashboard': is_management,
    }
    return render(request, 'dashboard.html', context)


# ── Loan Applications (Admin / Analyst view) ──────────────────────────────────

@login_required
@role_required(ROLE_ADMINISTRATION, ROLE_CEO)
def loan_applications(request):
    q = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()

    loans_qs = Loan.objects.select_related('customer', 'approved_by').order_by('-created_at')

    if q:
        loans_qs = loans_qs.filter(
            Q(customer__full_name__icontains=q)
            | Q(customer__customer_nik__icontains=q)
            | Q(pk__icontains=q)
        )
    if status:
        loans_qs = loans_qs.filter(status=status)

    paginator = Paginator(loans_qs, 10)
    loans = paginator.get_page(request.GET.get('page'))

    stats = {
        'pending': Loan.objects.filter(status=Loan.STATUS_PENDING).count(),
        'approved_waiting': Loan.objects.filter(status=Loan.STATUS_APPROVED).count(),
        'active': Loan.objects.filter(status=Loan.STATUS_ACTIVE).count(),
        'rejected': Loan.objects.filter(status=Loan.STATUS_REJECTED).count(),
    }

    context = {
        'loans': loans,
        'stats': stats,
        'q': q,
        'status': status,
        'status_choices': Loan.STATUS_CHOICES,
    }
    return render(request, 'loan_applications.html', context)


@login_required
@role_required(ROLE_ADMINISTRATION, ROLE_CEO)
def loan_detail(request, loan_id):
    loan = get_object_or_404(
        Loan.objects.select_related('customer', 'approved_by').prefetch_related('documents'),
        pk=loan_id
    )
    documents = loan.documents.all()
    survey = getattr(loan, 'survey', None)
    doc_types = Document.DOCTYPE_CHOICES
    uploaded_types = set(documents.values_list('document_type', flat=True))

    context = {
        'loan': loan,
        'documents': documents,
        'survey': survey,
        'doc_types': doc_types,
        'uploaded_types': uploaded_types,
    }
    return render(request, 'loan_detail.html', context)


@login_required
@role_required(ROLE_ADMINISTRATION, ROLE_CEO)
def loan_decision(request, loan_id):
    if request.method != 'POST':
        return redirect('loan_applications')

    loan = get_object_or_404(Loan, pk=loan_id, status=Loan.STATUS_PENDING)

    try:
        data = json.loads(request.body)
        approve = data.get('approve', False)
        notes = data.get('notes', '').strip()
    except (json.JSONDecodeError, AttributeError):
        approve = request.POST.get('approve') == 'true'
        notes = request.POST.get('notes', '').strip()

    loan.review_notes = notes
    loan.approved_by = request.user
    loan.approved_date = timezone.now()

    if approve:
        loan.status = Loan.STATUS_APPROVED
        msg = f'Loan #{loan.pk} approved successfully.'
    else:
        loan.status = Loan.STATUS_REJECTED
        msg = f'Loan #{loan.pk} rejected.'

    loan.save()

    create_audit_log(
        request,
        action=(AuditLog.ACTION_APPROVE if approve else AuditLog.ACTION_REJECT),
        module='Administration',
        object_type='Loan',
        object_id=loan.pk,
        description=(
            f'Approved loan {loan.application_id} for {loan.customer.full_name}.'
            if approve
            else f'Rejected loan {loan.application_id} for {loan.customer.full_name}.'
        ),
    )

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

    q = request.GET.get('q', '').strip()
    role = request.GET.get('role', '').strip()
    status = request.GET.get('status', '').strip()
    modal = request.GET.get('modal', '').strip()
    edit_id = request.GET.get('edit', '').strip()

    users_qs = User.objects.all().order_by('-date_joined')

    if q:
        users_qs = users_qs.filter(
            Q(first_name__icontains=q) | Q(last_name__icontains=q)
            | Q(email__icontains=q) | Q(username__icontains=q)
        )
    if role:
        users_qs = users_qs.filter(role=role)
    if status == 'active':
        users_qs = users_qs.filter(is_active=True)
    elif status == 'inactive':
        users_qs = users_qs.filter(is_active=False)

    paginator = Paginator(users_qs, 10)
    users = paginator.get_page(request.GET.get('page'))

    stats = {
        'total': User.objects.count(),
        'active': User.objects.filter(is_active=True).count(),
        'inactive': User.objects.filter(is_active=False).count(),
    }

    create_form = UserCreateForm()
    edit_form = None
    editing_user = None
    modal_open = False
    modal_mode = 'add'

    if modal == 'add':
        modal_open = True

    if edit_id:
        editing_user = get_object_or_404(User, id=edit_id)
        edit_form = UserEditForm(instance=editing_user)
        modal_open = True
        modal_mode = 'edit'

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'create':
            create_form = UserCreateForm(request.POST)
            modal_open = True
            if create_form.is_valid():
                created_user = create_form.save()
                create_audit_log(
                    request,
                    action=AuditLog.ACTION_CREATE,
                    module='Administration',
                    object_type='User',
                    object_id=created_user.pk,
                    description=f'Created user account {created_user.username}.',
                )
                messages.success(request, 'User created successfully.')
                return redirect('user_management')

        elif action == 'update':
            uid = request.POST.get('user_id')
            editing_user = get_object_or_404(User, id=uid)
            edit_form = UserEditForm(request.POST, instance=editing_user)
            modal_open = True
            modal_mode = 'edit'
            if edit_form.is_valid():
                updated_user = edit_form.save()
                create_audit_log(
                    request,
                    action=AuditLog.ACTION_UPDATE,
                    module='Administration',
                    object_type='User',
                    object_id=updated_user.pk,
                    description=f'Updated user account {updated_user.username}.',
                )
                messages.success(request, 'User updated successfully.')
                return redirect('user_management')

    context = {
        'users': users,
        'stats': stats,
        'q': q,
        'role': role,
        'status': status,
        'create_form': create_form,
        'edit_form': edit_form,
        'editing_user': editing_user,
        'modal_open': modal_open,
        'modal_mode': modal_mode,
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
    msg = f'{user.full_name} has been {action}.'

    create_audit_log(
        request,
        action=(AuditLog.ACTION_ACTIVATE if user.is_active else AuditLog.ACTION_DEACTIVATE),
        module='Administration',
        object_type='User',
        object_id=user.pk,
        description=f'{action.title()} user account {user.username}.',
    )

    if request.headers.get('Content-Type') == 'application/json':
        return JsonResponse({'success': True, 'message': msg})

    if user.is_active:
        messages.success(request, msg)
    else:
        messages.warning(request, msg)
    return redirect('user_management')



# ── Customer Oversight / Ownership Transfer ──────────────────────────────────

@login_required
@role_required(ROLE_ADMINISTRATION)
def admin_customer_management(request):
    """Administration-wide customer oversight without duplicating Marketing CRUD.

    Administration can review all customers, filter by ownership/loan state,
    inspect loan history, and transfer ownership to another active Marketing user.
    """
    from User.models import User

    q = request.GET.get('q', '').strip()
    officer = request.GET.get('officer', '').strip()
    loan_state = request.GET.get('loan_state', '').strip()

    open_statuses = [
        Loan.STATUS_PENDING,
        Loan.STATUS_APPROVED,
        Loan.STATUS_ACTIVE,
    ]

    customers_qs = (
        Customer.objects
        .select_related('created_by', 'bank')
        .annotate(
            total_loans=Count('loans', distinct=True),
            open_loans=Count(
                'loans',
                filter=Q(loans__status__in=open_statuses),
                distinct=True,
            ),
            active_loans=Count(
                'loans',
                filter=Q(loans__status=Loan.STATUS_ACTIVE),
                distinct=True,
            ),
            completed_loans=Count(
                'loans',
                filter=Q(loans__status=Loan.STATUS_COMPLETED),
                distinct=True,
            ),
        )
        .order_by('-created_at')
    )

    if q:
        customers_qs = customers_qs.filter(
            Q(full_name__icontains=q)
            | Q(customer_nik__icontains=q)
            | Q(phone__icontains=q)
            | Q(email__icontains=q)
            | Q(bank_account_number__icontains=q)
        )

    if officer == 'unassigned':
        customers_qs = customers_qs.filter(created_by__isnull=True)
    elif officer:
        customers_qs = customers_qs.filter(created_by_id=officer)

    if loan_state == 'active':
        customers_qs = customers_qs.filter(
            loans__status=Loan.STATUS_ACTIVE
        ).distinct()
    elif loan_state == 'open':
        customers_qs = customers_qs.filter(
            loans__status__in=open_statuses
        ).distinct()
    elif loan_state == 'completed':
        customers_qs = customers_qs.filter(
            loans__status=Loan.STATUS_COMPLETED
        ).distinct()
    elif loan_state == 'eligible':
        customers_qs = customers_qs.exclude(
            loans__status__in=open_statuses
        ).distinct()
    elif loan_state == 'none':
        customers_qs = customers_qs.filter(loans__isnull=True)

    paginator = Paginator(customers_qs, 12)
    customers = paginator.get_page(request.GET.get('page'))

    marketing_officers = (
        User.objects
        .filter(role='marketing', is_active=True)
        .annotate(customer_count=Count('customers_created'))
        .order_by('first_name', 'last_name', 'username')
    )

    stats = {
        'total': Customer.objects.count(),
        'assigned': Customer.objects.filter(created_by__isnull=False).count(),
        'unassigned': Customer.objects.filter(created_by__isnull=True).count(),
        'active_borrowers': Customer.objects.filter(
            loans__status=Loan.STATUS_ACTIVE
        ).distinct().count(),
    }

    return render(request, 'admin_customer_management.html', {
        'customers': customers,
        'marketing_officers': marketing_officers,
        'stats': stats,
        'q': q,
        'officer': officer,
        'loan_state': loan_state,
    })


@login_required
@role_required(ROLE_ADMINISTRATION)
def transfer_customer_ownership(request, customer_nik):
    """Transfer one customer to a different active Marketing Officer."""
    from .forms import CustomerOwnershipTransferForm

    if request.method != 'POST':
        return redirect('admin_customer_management')

    customer = get_object_or_404(
        Customer.objects.select_related('created_by'),
        customer_nik=customer_nik,
    )
    form = CustomerOwnershipTransferForm(request.POST)

    if not form.is_valid():
        messages.error(
            request,
            'Please select a valid active Marketing Officer.'
        )
        return redirect('admin_customer_management')

    new_officer = form.cleaned_data['marketing_officer']
    reason = form.cleaned_data['transfer_reason'].strip()
    old_officer = customer.created_by

    if old_officer_id := customer.created_by_id:
        if old_officer_id == new_officer.pk:
            messages.warning(
                request,
                f'{customer.full_name} is already assigned to '
                f'{new_officer.get_full_name() or new_officer.username}.'
            )
            return redirect('admin_customer_management')

    customer.created_by = new_officer
    customer.save(update_fields=['created_by'])

    old_name = (
        old_officer.get_full_name() or old_officer.username
        if old_officer else 'Unassigned'
    )
    new_name = new_officer.get_full_name() or new_officer.username
    description = (
        f'Transferred customer {customer.full_name} ({customer.customer_nik}) '
        f'from {old_name} to {new_name}.'
    )
    if reason:
        description += f' Reason: {reason}'

    create_audit_log(
        request,
        action=AuditLog.ACTION_UPDATE,
        module='Administration',
        object_type='Customer',
        object_id=customer.customer_nik,
        description=description,
    )

    messages.success(
        request,
        f'{customer.full_name} was assigned to {new_name}.'
    )
    return redirect('admin_customer_management')


# ── Bank Management ───────────────────────────────────────────────────────────

@login_required
@role_required(ROLE_ADMINISTRATION)
def bank_management(request):
    from .forms import BankForm

    q = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()
    modal = request.GET.get('modal', '').strip()
    edit_id = request.GET.get('edit', '').strip()

    banks_qs = Bank.objects.all().order_by('name')

    if q:
        banks_qs = banks_qs.filter(name__icontains=q)
    if status == 'active':
        banks_qs = banks_qs.filter(is_active=True)
    elif status == 'inactive':
        banks_qs = banks_qs.filter(is_active=False)

    paginator = Paginator(banks_qs, 10)
    banks = paginator.get_page(request.GET.get('page'))

    stats = {
        'total': Bank.objects.count(),
        'active': Bank.objects.filter(is_active=True).count(),
        'inactive': Bank.objects.filter(is_active=False).count(),
    }

    create_form = BankForm()
    edit_form = None
    editing_bank = None
    modal_open = False
    modal_mode = 'add'

    if modal == 'add':
        modal_open = True

    if edit_id:
        editing_bank = get_object_or_404(Bank, pk=edit_id)
        edit_form = BankForm(instance=editing_bank)
        modal_open = True
        modal_mode = 'edit'

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'create':
            create_form = BankForm(request.POST)
            modal_open = True
            if create_form.is_valid():
                bank = create_form.save(commit=False)
                bank.created_by = request.user
                bank.save()
                create_audit_log(
                    request,
                    action=AuditLog.ACTION_CREATE,
                    module='Administration',
                    object_type='Bank',
                    object_id=bank.pk,
                    description=f'Created bank {bank.name}.',
                )
                messages.success(request, f'Bank "{bank.name}" added successfully.')
                return redirect('bank_management')

        elif action == 'update':
            bid = request.POST.get('bank_id')
            editing_bank = get_object_or_404(Bank, pk=bid)
            edit_form = BankForm(request.POST, instance=editing_bank)
            modal_open = True
            modal_mode = 'edit'
            if edit_form.is_valid():
                updated_bank = edit_form.save()
                create_audit_log(
                    request,
                    action=AuditLog.ACTION_UPDATE,
                    module='Administration',
                    object_type='Bank',
                    object_id=updated_bank.pk,
                    description=f'Updated bank {updated_bank.name}.',
                )
                messages.success(request, 'Bank updated successfully.')
                return redirect('bank_management')

    context = {
        'banks': banks,
        'stats': stats,
        'q': q,
        'status': status,
        'create_form': create_form,
        'edit_form': edit_form,
        'editing_bank': editing_bank,
        'modal_open': modal_open,
        'modal_mode': modal_mode,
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
    msg = f'"{bank.name}" has been {action}.'

    create_audit_log(
        request,
        action=(AuditLog.ACTION_ACTIVATE if bank.is_active else AuditLog.ACTION_DEACTIVATE),
        module='Administration',
        object_type='Bank',
        object_id=bank.pk,
        description=f'{action.title()} bank {bank.name}.',
    )

    if not bank.is_active:
        msg += ' It will no longer appear in the Marketing bank dropdown.'

    if request.headers.get('Content-Type') == 'application/json':
        return JsonResponse({'success': True, 'message': msg})

    if bank.is_active:
        messages.success(request, msg)
    else:
        messages.warning(request, msg)
    return redirect('bank_management')


# ── Audit Log ─────────────────────────────────────────────────────────────────

@login_required
@role_required(ROLE_ADMINISTRATION)
def audit_log(request):
    q = request.GET.get('q', '').strip()
    selected_module = request.GET.get('module', '').strip()
    selected_action = request.GET.get('action', '').strip()

    logs_qs = AuditLog.objects.select_related('actor').order_by('-created_at')

    if q:
        logs_qs = logs_qs.filter(
            Q(description__icontains=q)
            | Q(object_type__icontains=q)
            | Q(object_id__icontains=q)
            | Q(actor__username__icontains=q)
            | Q(actor__first_name__icontains=q)
            | Q(actor__last_name__icontains=q)
        )

    if selected_module:
        logs_qs = logs_qs.filter(module=selected_module)

    if selected_action:
        logs_qs = logs_qs.filter(action=selected_action)

    paginator = Paginator(logs_qs, 20)
    logs = paginator.get_page(request.GET.get('page'))

    modules = (
        AuditLog.objects
        .values_list('module', flat=True)
        .distinct()
        .order_by('module')
    )

    return render(request, 'audit_log.html', {
        'logs': logs,
        'q': q,
        'selected_module': selected_module,
        'selected_action': selected_action,
        'modules': modules,
        'action_choices': AuditLog.ACTION_CHOICES,
    })


# ── Reports ───────────────────────────────────────────────────────────────────

@login_required
@role_required(ROLE_ADMINISTRATION, ROLE_CEO)
def reports(request):
    today = date.today()

    monthly_data = []
    for i in range(5, -1, -1):
        from dateutil.relativedelta import relativedelta
        month_start = today.replace(day=1) - relativedelta(months=i)
        month_end = month_start.replace(day=28) + relativedelta(days=4)
        month_end = month_end - relativedelta(days=month_end.day)
        count = Loan.objects.filter(created_at__date__range=[month_start, month_end]).count()
        monthly_data.append({'month': month_start.strftime('%b %Y'), 'count': count})

    status_summary = {
        'pending': Loan.objects.filter(status=Loan.STATUS_PENDING).count(),
        'approved': Loan.objects.filter(status=Loan.STATUS_APPROVED).count(),
        'active': Loan.objects.filter(status=Loan.STATUS_ACTIVE).count(),
        'rejected': Loan.objects.filter(status=Loan.STATUS_REJECTED).count(),
        'completed': Loan.objects.filter(status=Loan.STATUS_COMPLETED).count(),
    }

    total_disbursed = Disbursement.objects.aggregate(
        total=Sum('loan__loan_amount')
    )['total'] or 0

    context = {
        'monthly_data': monthly_data,
        'status_summary': status_summary,
        'total_disbursed': total_disbursed,
        'total_customers': Customer.objects.count(),
        'today': today,
    }
    context = _reports_extra(context)
    return render(request, 'reports.html', context)


def _reports_extra(context):
    context['statuses'] = [
        ('Pending Review', context['status_summary']['pending'], '#D97706'),
        ('Approved – Waiting', context['status_summary']['approved'], '#7C3AED'),
        ('Active Loan', context['status_summary']['active'], '#16A34A'),
        ('Rejected', context['status_summary']['rejected'], '#DC2626'),
        ('Completed', context['status_summary']['completed'], '#2563EB'),
    ]
    counts = [m['count'] for m in context['monthly_data']]
    context['monthly_max'] = max(counts) if counts else 1
    return context
