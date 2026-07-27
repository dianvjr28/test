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
from django.utils import timezone

from administration.models import (
    Customer, Document, Installment, Loan, Payment, Survey
)
from .forms import (
    CustomerForm, DocumentUploadForm, LoanApplicationForm,
    PaymentProofForm, SurveyForm,
    TENOR_CHOICES, calculate_installment_breakdown,
    get_max_tenor_for_business_type,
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
            Q(full_name__icontains=q)     | Q(customer_nik__icontains=q) |
            Q(phone__icontains=q)         | Q(email__icontains=q) |
            Q(business_name__icontains=q)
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
    preselect_nik = request.GET.get('customer', '').strip()
    form         = LoanApplicationForm(user=request.user, initial={'customer': preselect_nik} if preselect_nik else None)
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
            "phone": getattr(c, "phone", "") or "",
            "address": getattr(c, "address", "") or "",
            "business_type": c.current_job or "",
            "business_name": getattr(c, "business_name", "") or "",
            "max_tenor": get_max_tenor_for_business_type(c.current_job),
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
        'tenor_choices': TENOR_CHOICES,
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
def _next_payable_installments_qs(base_qs):
    """
    Enforce the payment cycle rule: for each loan, only the earliest
    Unpaid/Overdue installment is currently payable. Payment #2 stays
    locked until Payment #1 has been verified as Paid, and so on.
    """
    eligible_ids = []
    seen_loans = set()
    for inst in base_qs.order_by('loan_id', 'installment_number'):
        if inst.loan_id in seen_loans:
            continue
        seen_loans.add(inst.loan_id)
        eligible_ids.append(inst.id)
    return base_qs.filter(id__in=eligible_ids)


@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def payment_upload(request):
    modal_open = request.GET.get('modal') == 'upload'
    current_status = request.GET.get('status', Payment.STATUS_PENDING)

    # ── Installments eligible for a NEW payment upload ─────────────
    # Restricted to each loan's next-due installment (payment cycle rule),
    # so marketing can no longer freely pick which payment number to upload.
    payable_base_qs = (
        Installment.objects
        .filter(
            loan__status=Loan.STATUS_ACTIVE,
            status__in=[Installment.STATUS_UNPAID, Installment.STATUS_OVERDUE],
        )
        .select_related('loan__customer')
    )

    if request.user.role == ROLE_MARKETING and not request.user.is_superuser:
        payable_base_qs = payable_base_qs.filter(
            loan__customer__created_by=request.user
        )

    payable_installments_qs = _next_payable_installments_qs(payable_base_qs)

    # ── Recent payment uploads (finance-verification-style card list) ──
    recent_payments_base = (
        Payment.objects
        .select_related('installment__loan__customer')
    )

    if request.user.role == ROLE_MARKETING and not request.user.is_superuser:
        recent_payments_base = recent_payments_base.filter(
            installment__loan__customer__created_by=request.user
        )

    status_counts = {
        'Pending':  recent_payments_base.filter(status=Payment.STATUS_PENDING).count(),
        'Verified': recent_payments_base.filter(status=Payment.STATUS_VERIFIED).count(),
        'Rejected': recent_payments_base.filter(status=Payment.STATUS_REJECTED).count(),
    }

    recent_payments_qs = recent_payments_base.filter(status=current_status).order_by('-payment_date')
    paginator = Paginator(recent_payments_qs, 9)
    recent_payments = paginator.get_page(request.GET.get('page'))

    if request.method == 'POST':
        form = PaymentProofForm(
            request.POST,
            request.FILES,
            installment_queryset=payable_installments_qs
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
        form = PaymentProofForm(installment_queryset=payable_installments_qs)

    # Each entry is the ONE currently-payable installment for that loan —
    # marketing searches by customer/loan and the correct payment step
    # (Payment #N) is shown automatically, never a list to choose from.
    installment_lookup = {
        str(i.id): {
            'customer': i.loan.customer.full_name,
            'payment_number': i.installment_number,
            'total_installments': i.loan.tenor,
            'amount': str(i.installment_amount),
            'loan': i.loan.application_id,
            'nik': str(i.loan.customer.customer_nik),
            'due_date': i.due_date.strftime('%b %d, %Y'),
            'is_overdue': i.status == Installment.STATUS_OVERDUE,
        }
        for i in payable_installments_qs
    }

    return render(request, 'marketing/payment_upload.html', {
        'form': form,
        'recent_payments': recent_payments,
        'modal_open': modal_open,
        'current_status': current_status,
        'status_counts': status_counts,
        'status_choices': Payment.STATUS_CHOICES,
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
    # Show a preview using the same business rule (calc['schedule'] already
    # applies the tiered interest rule: month 1 has no interest, month 2+ do).
    if not schedule:
        start_date = (loan.approved_date.date() if loan.approved_date else loan.created_at.date())
        schedule = [
            {
                'installment_number': row['installment_number'],
                'due_date': start_date + timedelta(days=30 * row['installment_number']),
                'principal_amount': row['principal_amount'],
                'interest_amount': row['interest_amount'],
                'installment_amount': row['installment_amount'],
                'status': 'Preview',
            }
            for row in calc['schedule']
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

    # Payment cycle rule: payment #N can only be made once payment #(N-1)
    # has been fully Paid (verified by Finance). The earliest Unpaid/Overdue
    # installment is the only one currently payable; every later installment
    # is locked until it becomes the earliest unpaid one in turn.
    unpaid_numbers = [
        val(i, 'installment_number') for i in schedule
        if val(i, 'status') in (Installment.STATUS_UNPAID, Installment.STATUS_OVERDUE, 'Preview')
    ]
    next_payable_number = min(unpaid_numbers) if unpaid_numbers else None

    schedule_rows = []
    for i in schedule:
        status = val(i, 'status')
        number = val(i, 'installment_number')
        locked = (
            status in (Installment.STATUS_UNPAID, Installment.STATUS_OVERDUE)
            and next_payable_number is not None
            and number > next_payable_number
        )
        schedule_rows.append({
            'installment_number': number,
            'due_date':           val(i, 'due_date'),
            'principal_amount':   val(i, 'principal_amount'),
            'interest_amount':    val(i, 'interest_amount'),
            'installment_amount': val(i, 'installment_amount'),
            'status':             status,
            'locked':             locked,
            'is_next_payable':    (number == next_payable_number),
        })

    return render(request, 'marketing/installment_breakdown.html', {
        'loan':              loan,
        'schedule':          schedule_rows,
        'total_principal':   total_principal,
        'total_interest':    total_interest,
        'paid_principal':    paid_principal,
        'paid_interest':     total_interest,
        'disbursed_amount':  calc['disbursed_amount'],
        'total_repayment':   total_principal + total_interest,
        'remaining_balance': remaining_balance,
        'schedule_generated': schedule_generated,
        'next_payable_number': next_payable_number,
    })


# ── Upcoming & Overdue Report ───────────────────────────────────────

def _upcoming_overdue_records(request):
    """
    Shared query logic for the report page and both Excel/PDF exports.
    Returns (upcoming_records, overdue_records) as lists of plain dicts.
    """
    today = timezone.localdate()

    # Keep installment status fresh, same approach used by Finance.
    Installment.objects.filter(
        due_date__lt=today,
        status=Installment.STATUS_UNPAID,
    ).update(status=Installment.STATUS_OVERDUE)

    base_qs = (
        Installment.objects
        .filter(
            loan__status=Loan.STATUS_ACTIVE,
            status__in=[Installment.STATUS_UNPAID, Installment.STATUS_OVERDUE],
        )
        .select_related('loan__customer')
        .order_by('due_date')
    )

    if request.user.role == ROLE_MARKETING and not request.user.is_superuser:
        base_qs = base_qs.filter(loan__customer__created_by=request.user)

    q = request.GET.get('q', '').strip()
    if q:
        search_filter = (
            Q(loan__customer__full_name__icontains=q) |
            Q(loan__customer__customer_nik__icontains=q)
        )
        # Loan IDs are displayed as "APP-0004" but stored as a plain integer PK.
        q_numeric = q.upper().replace('APP-', '').lstrip('0')
        if q_numeric.isdigit():
            search_filter |= Q(loan__id=int(q_numeric))
        base_qs = base_qs.filter(search_filter)

    upcoming_records = []
    overdue_records = []

    for inst in base_qs:
        loan = inst.loan
        customer = loan.customer
        record = {
            'loan_id':            loan.application_id,
            'customer_name':      customer.full_name,
            'customer_nik':       customer.customer_nik,
            'phone':              customer.phone,
            'loan_amount':        loan.loan_amount,
            'tenor':              loan.tenor,
            'installment_number': inst.installment_number,
            'total_installments': loan.tenor,
            'due_date':           inst.due_date,
            'amount':             inst.installment_amount,
        }
        if inst.status == Installment.STATUS_OVERDUE:
            record['days_overdue'] = max((today - inst.due_date).days, 0)
            overdue_records.append(record)
        else:
            record['days_until_due'] = max((inst.due_date - today).days, 0)
            upcoming_records.append(record)

    return upcoming_records, overdue_records


@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def upcoming_overdue_report(request):
    view_filter = request.GET.get('view', 'all')
    upcoming_records, overdue_records = _upcoming_overdue_records(request)

    return render(request, 'marketing/upcoming_overdue_report.html', {
        'upcoming_records': upcoming_records,
        'overdue_records':  overdue_records,
        'q':                request.GET.get('q', '').strip(),
        'view_filter':      view_filter,
    })


@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def upcoming_overdue_export_excel(request):
    import openpyxl
    from openpyxl.styles import Font
    from django.http import HttpResponse

    upcoming_records, overdue_records = _upcoming_overdue_records(request)

    wb = openpyxl.Workbook()

    def fill_sheet(ws, title, records, extra_header, extra_key):
        ws.title = title
        headers = ['Loan ID', 'Customer', 'NIK', 'Phone', 'Payment #',
                    'Due Date', 'Amount (Rp)', extra_header]
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for r in records:
            ws.append([
                r['loan_id'], r['customer_name'], r['customer_nik'], r['phone'],
                f"{r['installment_number']}/{r['total_installments']}",
                r['due_date'].strftime('%Y-%m-%d'),
                float(r['amount']),
                r[extra_key],
            ])
        for col in ws.columns:
            width = max((len(str(c.value)) for c in col if c.value is not None), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 12), 40)

    ws1 = wb.active
    fill_sheet(ws1, 'Upcoming', upcoming_records, 'Days Until Due', 'days_until_due')

    ws2 = wb.create_sheet('Overdue')
    fill_sheet(ws2, 'Overdue', overdue_records, 'Days Overdue', 'days_overdue')

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"upcoming_overdue_report_{timezone.localdate().isoformat()}.xlsx"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    wb.save(response)
    return response


@login_required
@role_required(ROLE_MARKETING, ROLE_ADMINISTRATION)
def upcoming_overdue_export_pdf(request):
    from io import BytesIO
    from django.http import HttpResponse
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import landscape, A4
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet

    upcoming_records, overdue_records = _upcoming_overdue_records(request)

    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4),
                             topMargin=14 * mm, bottomMargin=14 * mm)
    styles = getSampleStyleSheet()
    elements = [
        Paragraph('Upcoming & Overdue Installments Report', styles['Title']),
        Paragraph(f"Generated {timezone.localdate().strftime('%B %d, %Y')}", styles['Normal']),
        Spacer(1, 10),
    ]

    def build_table(title, records, extra_header, extra_key):
        elements.append(Paragraph(title, styles['Heading2']))
        data = [['Loan ID', 'Customer', 'NIK', 'Payment #', 'Due Date', 'Amount (Rp)', extra_header]]
        for r in records:
            data.append([
                r['loan_id'], r['customer_name'], r['customer_nik'],
                f"{r['installment_number']}/{r['total_installments']}",
                r['due_date'].strftime('%Y-%m-%d'),
                f"{r['amount']:,.0f}",
                str(r[extra_key]),
            ])
        if len(data) == 1:
            data.append(['—', '—', '—', '—', '—', '—', '—'])
        table = Table(data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f1f5f9')),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        elements.append(table)
        elements.append(Spacer(1, 16))

    build_table('Upcoming Installments', upcoming_records, 'Days Until Due', 'days_until_due')
    build_table('Overdue Installments', overdue_records, 'Days Overdue', 'days_overdue')

    doc.build(elements)
    buffer.seek(0)

    response = HttpResponse(buffer.read(), content_type='application/pdf')
    filename = f"upcoming_overdue_report_{timezone.localdate().isoformat()}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
