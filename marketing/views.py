# marketing/views.py
# CHANGED: All views now use shared administration models.
# Role check: only 'marketing' role can access these pages.

import uuid
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render

from administration.models import (
    Customer, Document, Installment, Loan, Payment, Survey
)
from .forms import (
    CustomerForm, DocumentUploadForm, LoanApplicationForm,
    PaymentProofForm, SurveyForm,
    TENOR_CHOICES, calculate_installment_breakdown,
)


from User.rbac import role_required, ROLE_MARKETING, ROLE_ADMINISTRATION
# role_required imported from User.rbac


# ── Customer Management ───────────────────────────────────────────

@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def customer_management(request):
    q = request.GET.get('q', '').strip()
    q_nik = request.GET.get('nik', '').strip()

    customers_qs = Customer.objects.select_related('created_by').order_by('-created_at')

    if request.user.role == 'marketing' and not request.user.is_superuser:
        customers_qs = customers_qs.filter(created_by=request.user)

    if q_nik:
        customers_qs = customers_qs.filter(customer_nik__icontains=q_nik)

    if q:
        customers_qs = customers_qs.filter(
            Q(full_name__icontains=q) | Q(customer_nik__icontains=q) |
            Q(phone__icontains=q)     | Q(email__icontains=q)
        )

    paginator = Paginator(customers_qs, 10)
    customers = paginator.get_page(request.GET.get('page'))
    modal_open = request.GET.get('modal') == 'add'
    edit_nik   = request.GET.get('edit', '').strip()
    editing    = None
    form       = CustomerForm()

    if edit_nik:
        editing_qs = Customer.objects.all()
        if request.user.role == 'marketing' and not request.user.is_superuser:
            editing_qs = editing_qs.filter(created_by=request.user)
        editing    = get_object_or_404(Customer, customer_nik=edit_nik)
        form       = CustomerForm(instance=editing)
        modal_open = True

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create':
            form = CustomerForm(request.POST)
            modal_open = True
            if form.is_valid():
                customer = form.save(commit=False)
                customer.created_by = request.user
                customer.save()
                messages.success(request, f'Customer {customer.full_name} added.')
                return redirect('marketing:customer_management')
        elif action == 'update':
            nik     = request.POST.get('customer_nik')
            update_qs = Customer.objects.all()
            if request.user.role == 'marketing' and not request.user.is_superuser:
                update_qs = update_qs.filter(created_by=request.user)
            editing = get_object_or_404(Customer, customer_nik=nik)
            form    = CustomerForm(request.POST, instance=editing)
            modal_open = True
            if form.is_valid():
                customer = form.save(commit=False)
                # Preserve created_by — never nullify it on edit.
                # If it was null (admin-added), claim ownership now.
                if not customer.created_by_id:
                    customer.created_by = request.user
                customer.save()
                messages.success(request, 'Customer updated.')
                return redirect('marketing:customer_management')

    return render(request, 'marketing/customer_management.html', {
        'customers':   customers,
        'form':        form,
        'editing':     editing,
        'modal_open':  modal_open,
        'q':           q,
        'q_nik':       q_nik,
    })


# ── Loan Application ──────────────────────────────────────────────

@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def loan_application(request):
    form         = LoanApplicationForm(user=request.user)
    doc_form     = DocumentUploadForm()
    survey_form  = SurveyForm()
    modal_open   = request.GET.get('modal') == 'new'

    if request.method == 'POST':
        form = LoanApplicationForm(request.POST, user=request.user
        )
        if form.is_valid():
            loan           = form.save(commit=False)
            loan.status    = Loan.STATUS_PENDING
            loan.save()

            # Handle document uploads (multiple files)
            for doc_type in [Document.DOCTYPE_KTP, Document.DOCTYPE_BUSINESS, Document.DOCTYPE_EMPLOYEE]:
                file_key = f'doc_{doc_type}'
                if file_key in request.FILES:
                    Document.objects.create(
                        loan=loan,
                        document_type=doc_type,
                        file_path=request.FILES[file_key],
                    )

            # Handle survey if included
            if request.POST.get('survey_included'):
                Survey.objects.create(
                    loan=loan,
                    business_condition=request.POST.get('business_condition', ''),
                    income_estimation=request.POST.get('income_estimation') or None,
                    address_verified=bool(request.POST.get('address_verified')),
                    notes=request.POST.get('survey_notes', ''),
                    created_by=request.user,
                )

            messages.success(request, f'Application {loan.application_id} submitted for review.')
            return redirect('marketing:loan_status')
        else:
            modal_open = True

    # Marketing only sees customers without unfinished loans.
    # Finished repayments should be allowed to apply again even if the old loan
    # was accidentally left as Active, as long as all installments are Paid.
    blocked_customers = Loan.objects.filter(
        Q(status__in=[Loan.STATUS_PENDING, Loan.STATUS_APPROVED]) |
        Q(status=Loan.STATUS_ACTIVE, installments__status__in=[
            Installment.STATUS_UNPAID,
            Installment.STATUS_OVERDUE,
        ]) |
        Q(status=Loan.STATUS_ACTIVE, installments__isnull=True)
    ).distinct().values_list('customer_id', flat=True)

    if request.user.role == 'marketing' and not request.user.is_superuser:
        pending_customers = Customer.objects.filter(
            created_by=request.user
        ).exclude(
            customer_nik__in=blocked_customers
        ).order_by('full_name')
    else:
        pending_customers = Customer.objects.exclude(
            customer_nik__in=blocked_customers
        ).order_by('full_name')

    customer_lookup = {
        str(c.customer_nik): {
            "id": str(c.customer_nik),
            "name": c.full_name,
            "nik": str(c.customer_nik),
            "phone": getattr(c, "phone_number", "") or "",
            "address": getattr(c, "address", "") or "",
        }
        for c in pending_customers
    }

    return render(request, 'marketing/loan_application.html', {
        'form':        form,
        'doc_form':    doc_form,
        'survey_form': survey_form,
        'modal_open':  modal_open,
        'customers':   pending_customers,
        'doc_types':   Document.DOCTYPE_CHOICES,
        'fixed_interest_rate': 10,
        'customer_lookup': customer_lookup,
    })
    


# ── Loan Status ───────────────────────────────────────────────────

@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def loan_status(request):
    q      = request.GET.get('q', '').strip()
    status = request.GET.get('status', '').strip()

    # Marketing sees loans for customers they registered (excluding rejected)
    # Rejected applications are only visible to Administration
    if request.user.role == 'marketing':
        loans_qs = Loan.objects.filter(
            Q(customer__created_by=request.user) |
            Q(customer__created_by__isnull=True)
        ).exclude(
            status=Loan.STATUS_REJECTED
        ).select_related('customer', 'approved_by')
    else:
        loans_qs = Loan.objects.exclude(
            status=Loan.STATUS_REJECTED
        ).select_related('customer', 'approved_by')

    if q:
        loans_qs = loans_qs.filter(
            Q(customer__full_name__icontains=q) |
            Q(customer__customer_nik__icontains=q)
        )
    if status:
        loans_qs = loans_qs.filter(status=status)

    loans_qs = loans_qs.order_by('-created_at')
    paginator = Paginator(loans_qs, 10)
    loans = paginator.get_page(request.GET.get('page'))

    # Stats must count only this user's loans (same filter as loans_qs)
    # We need the unfiltered-by-q/status base queryset for accurate counts
    if request.user.role == 'marketing':
        base_qs = Loan.objects.filter(
            Q(customer__created_by=request.user) |
            Q(customer__created_by__isnull=True)
        ).exclude(status=Loan.STATUS_REJECTED)
    else:
        base_qs = Loan.objects.exclude(status=Loan.STATUS_REJECTED)

    stats = {
        'pending':   base_qs.filter(status=Loan.STATUS_PENDING).count(),
        'approved':  base_qs.filter(status=Loan.STATUS_APPROVED).count(),
        'rejected':  base_qs.filter(status=Loan.STATUS_REJECTED).count(),
        'active':    base_qs.filter(status=Loan.STATUS_ACTIVE).count(),
        'completed': base_qs.filter(status=Loan.STATUS_COMPLETED).count(),
        'total':     base_qs.count(),
    }

    return render(request, 'marketing/loan_status.html', {
        'loans':          loans,
        'stats':          stats,
        'q':              q,
        'status':         status,
        'status_choices': Loan.STATUS_CHOICES,
    })


# ── Payment Upload ────────────────────────────────────────────────
""""
@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def payment_upload(request):
    loan_id = request.GET.get('loan')
    modal_open = request.GET.get('modal') == 'upload'

    # Filter params
    inst_status = request.GET.get('inst_status', 'all')  # all / Unpaid / Overdue / Paid
    pmt_search  = request.GET.get('pmt_search', '').strip()

    # ── Installments: ALL across ALL active/completed loans ───────────
    inst_base = (
        Installment.objects
        .filter(loan__status__in=[Loan.STATUS_ACTIVE, Loan.STATUS_COMPLETED])
        .select_related('loan__customer')
        .order_by('due_date')
    )

    if inst_status == 'Unpaid':
        inst_base = inst_base.filter(status=Installment.STATUS_UNPAID)
    elif inst_status == 'Overdue':
        inst_base = inst_base.filter(status=Installment.STATUS_OVERDUE)
    elif inst_status == 'Paid':
        inst_base = inst_base.filter(status=Installment.STATUS_PAID)
    else:
        # Default "all" — show unpaid + overdue (exclude paid to keep list useful)
        inst_base = inst_base.filter(
            status__in=[Installment.STATUS_UNPAID, Installment.STATUS_OVERDUE]
        )

    if loan_id:
        inst_base = inst_base.filter(loan_id=loan_id)

    installments_qs = inst_base

    # ── Recent payment uploads: ALL payments, newest first ────────────
    recent_payments = (
        Payment.objects
        .select_related('installment__loan__customer')
        .order_by('-payment_date')[:50]
    )

    # Client-side search is done in JS using NIK + name in data-search attributes

    form = PaymentProofForm()
    if request.method == 'POST':
        form = PaymentProofForm(request.POST, request.FILES)
        modal_open = True   # keep modal open on error
        if form.is_valid():
            try:
                payment = form.save(commit=False)
                payment.status = Payment.STATUS_PENDING
                payment.save()
                messages.success(request, 'Payment uploaded successfully. Awaiting Finance verification.')
                return redirect('marketing:payment_upload')
            except Exception as e:
                # File save failed (e.g. missing media dir) — save without proof
                import logging
                logging.getLogger(__name__).warning(f"Payment proof file save failed: {e}")
                payment = form.save(commit=False)
                payment.status        = Payment.STATUS_PENDING
                payment.payment_proof = None   # skip the file
                payment.save()
                messages.success(request, 'Payment recorded. File upload failed — Finance can verify manually.')
                return redirect('marketing:payment_upload')
        else:
            # Collect readable error messages — keep modal open
            error_msgs = []
            for field, errs in form.errors.items():
                if field == '__all__':
                    error_msgs.extend(errs)
                else:
                    field_label = form.fields.get(field)
                    label = (field_label.label if field_label and field_label.label
                             else field.replace('_', ' ').title())
                    error_msgs.append(f"{label}: {', '.join(errs)}")
            messages.error(request, 'Please fix: ' + ' | '.join(error_msgs))

    return render(request, 'marketing/payment_upload.html', {
        'form':            form,
        'installments':    installments_qs,
        'recent_payments': recent_payments,
        'modal_open':      modal_open,
        'selected_loan':   loan_id,
        'inst_status':     inst_status,
        'pmt_search':      pmt_search,
    })
"""

# ── Payment Upload ────────────────────────────────────────────────
@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def payment_upload(request):
    loan_id = request.GET.get('loan')
    modal_open = request.GET.get('modal') == 'upload'

    inst_status = request.GET.get('inst_status', 'all')
    pmt_search = request.GET.get('pmt_search', '').strip()

    installments_qs = (
        Installment.objects
        .filter(loan__status__in=[Loan.STATUS_ACTIVE, Loan.STATUS_COMPLETED])
        .select_related('loan__customer')
        .order_by('due_date')
    )

    if request.user.role == ROLE_MARKETING and not request.user.is_superuser:
        installments_qs = installments_qs.filter(
            loan__customer__created_by=request.user
        )

    if inst_status == 'Unpaid':
        installments_qs = installments_qs.filter(status=Installment.STATUS_UNPAID)
    elif inst_status == 'Overdue':
        installments_qs = installments_qs.filter(status=Installment.STATUS_OVERDUE)
    elif inst_status == 'Paid':
        installments_qs = installments_qs.filter(status=Installment.STATUS_PAID)
    else:
        installments_qs = installments_qs.filter(
            status__in=[
                Installment.STATUS_UNPAID,
                Installment.STATUS_OVERDUE,
            ]
        )

    if loan_id:
        installments_qs = installments_qs.filter(loan_id=loan_id)

    recent_payments = (
        Payment.objects
        .select_related('installment__loan__customer')
    )

    if request.user.role == ROLE_MARKETING and not request.user.is_superuser:
        recent_payments = recent_payments.filter(
            installment__loan__customer__created_by=request.user
        )

    recent_payments = recent_payments.order_by('-payment_date')[:50]

    if request.method == 'POST':
        form = PaymentProofForm(
            request.POST,
            request.FILES,
            installment_queryset=installments_qs
        )
        modal_open = True

        if form.is_valid():
            payment = form.save(commit=False)
            payment.status = Payment.STATUS_PENDING

            # AUTO ASSIGN PAYMENT AMOUNT FROM SELECTED INSTALLMENT
            payment.amount_paid = payment.installment.installment_amount

            try:
                payment.save()
                messages.success(
                    request,
                    'Payment uploaded successfully. Awaiting Finance verification.'
                )
                return redirect('marketing:payment_upload')

            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(
                    f"Payment proof file save failed: {e}"
                )

                payment.payment_proof = None
                payment.save()

                messages.success(
                    request,
                    'Payment recorded. File upload failed — Finance can verify manually.'
                )
                return redirect('marketing:payment_upload')

        else:
            error_msgs = []

            for field, errs in form.errors.items():
                if field == '__all__':
                    error_msgs.extend(errs)
                else:
                    form_field = form.fields.get(field)
                    label = (
                        form_field.label
                        if form_field and form_field.label
                        else field.replace('_', ' ').title()
                    )
                    error_msgs.append(f"{label}: {', '.join(errs)}")

            messages.error(request, 'Please fix: ' + ' | '.join(error_msgs))

    else:
        form = PaymentProofForm(installment_queryset=installments_qs)

    installment_lookup = {
    str(i.id): {
        'customer': i.loan.customer.full_name,
        'payment_number': i.installment_number,
        'amount': str(i.installment_amount),
        'loan': f'APP-{i.loan.id:04d}',
        'nik': str(i.loan.customer.customer_nik),
    }
    for i in installments_qs
    }

    return render(request, 'marketing/payment_upload.html', {
        'form': form,
        'installments': installments_qs,
        'recent_payments': recent_payments,
        'modal_open': modal_open,
        'selected_loan': loan_id,
        'inst_status': inst_status,
        'pmt_search': pmt_search,
        'installment_lookup': installment_lookup,
    })


# ── Installment Breakdown ─────────────────────────────────────────

@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def installment_breakdown(request, loan_id):
    """
    Shows the upfront-interest loan breakdown and installment schedule.
    Marketing users may only view loans visible on their own Loan Status page.
    """
    loans_qs = Loan.objects.select_related('customer')
    if request.user.role == 'marketing' and not request.user.is_superuser:
        loans_qs = loans_qs.filter(
            Q(customer__created_by=request.user) |
            Q(customer__created_by__isnull=True)
        )

    loan = get_object_or_404(loans_qs, pk=loan_id)
    schedule = list(loan.installments.order_by('installment_number'))
    schedule_generated = bool(schedule)

    calc = calculate_installment_breakdown(loan.loan_amount, loan.tenor)

    # If Finance has not disbursed yet, no Installment rows exist.
    # Show a preview using the same business rule.
    if not schedule:
        start_date = (loan.approved_date.date() if loan.approved_date else loan.created_at.date())
        schedule = [
            {
                'installment_number': i,
                'due_date': start_date + timedelta(days=30 * i),
                'principal_amount': calc['principal_installment'],
                'interest_amount': Decimal('0'),
                'installment_amount': calc['monthly_installment'],
                'status': 'Preview',
            }
            for i in range(1, int(loan.tenor) + 1)
        ]

    def val(row, name):
        return getattr(row, name) if hasattr(row, name) else row[name]

    paid_principal = sum(
        (val(i, 'principal_amount') for i in schedule if val(i, 'status') == Installment.STATUS_PAID),
        Decimal('0')
    )

    total_principal = calc['total_loan']
    total_interest = calc['interest_total']
    remaining_balance = max(total_principal - paid_principal, Decimal('0'))

    return render(request, 'marketing/installment_breakdown.html', {
        'loan':              loan,
        'schedule':          schedule,
        'total_principal':   total_principal,
        'total_interest':    total_interest,
        'paid_principal':    paid_principal,
        'paid_interest':     total_interest,
        'disbursed_amount':  calc['disbursed_amount'],
        'remaining_balance': remaining_balance,
        'schedule_generated': schedule_generated,
    })
