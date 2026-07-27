from collections import Counter
from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from administration.models import Disbursement, Installment, Loan, Payment
from administration.loan_calc import calculate_installment_breakdown
from User.rbac import ROLE_ADMINISTRATION, ROLE_FINANCE, role_required
from .forms import DisbursementForm, PaymentVerifyForm
from .services import (
    _money, _status_class,
    approved_collection_records,
    finance_records,
    financial_report_values,
    installment_schedule_rows,
    check_loan_eligibility,
    get_customer_outstanding_balance,
    calculate_loyalty_discount,
    apply_loyalty_discount_to_loan,
    calculate_early_repayment_values,
)


# ── Loan Applications ─────────────────────────────────────────────

@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
def loan_applications(request):
    all_records = finance_records()

    # Only show APPROVED loans — Pending and Rejected belong to Administration
    records = [r for r in all_records if r["approval_status"] == "Approved"]

    stats = {
        "total":            len(records),
        "approved_waiting": sum(1 for r in records if r["disbursement_status"] == "In Queue"),
        "disbursed":        sum(1 for r in records if r["disbursement_status"] == "Completed"),
    }
    return render(request, "finance/loan_applications.html", {
        "records": records,
        "stats":   stats,
    })


@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
@require_http_methods(["POST"])
def approve_loan_application(request, loan_id):
    loan = get_object_or_404(Loan, pk=loan_id, status=Loan.STATUS_PENDING)
    customer = loan.customer
    
    # Check loan eligibility - must not have outstanding balances
    eligibility = check_loan_eligibility(customer, is_new_application=True)
    
    if not eligibility['is_eligible']:
        # Eligibility check failed - show warning with outstanding balance details
        outstanding_info = eligibility['outstanding_info']
        messages.warning(
            request, 
            f"Cannot approve: {customer.full_name} has outstanding balance. "
            f"Active loans: {outstanding_info['active_loans_count']}, "
            f"Total outstanding: Rp {outstanding_info['total_outstanding']:,.0f}"
        )
        return redirect("finance:loan_applications")
    
    # Eligibility passed - approve the loan
    loan.status        = Loan.STATUS_APPROVED
    loan.approved_by   = request.user
    loan.approved_date = timezone.now()
    
    # Apply loyalty discount if customer is eligible
    apply_loyalty_discount_to_loan(loan, customer)
    
    loan.save()
    messages.success(
        request, 
        f"{loan.customer.full_name} approved for disbursement. "
        f"(Loan ID: {loan.application_id})"
    )
    return redirect("finance:loan_applications")


@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
@require_http_methods(["POST"])
def reject_loan_application(request, loan_id):
    loan = get_object_or_404(Loan, pk=loan_id, status=Loan.STATUS_PENDING)
    loan.status = Loan.STATUS_REJECTED
    loan.save()
    messages.warning(request, f"{loan.customer.full_name} application rejected.")
    return redirect("finance:loan_applications")


# ── Loan Disbursement ─────────────────────────────────────────────

@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
def loan_disbursement(request):
    all_records = finance_records()

    # Only show Approved loans (ready to disburse) and already disbursed (Active/Completed)
    # Pending and Rejected are excluded from this page entirely
    records = [
        r for r in all_records
        if r["approval_status"] == "Approved"      # covers Approved, Active, Completed
    ]

    for r in records:
        is_disbursed = r["disbursement_status"] == "Completed"
        r["ui_can_disburse"]        = (
            bool(r["db_id"])
            and r["approval_status"] == "Approved"
            and not is_disbursed
        )
        r["ui_disbursement_status"] = "Completed" if is_disbursed else r["disbursement_status"]
        r["ui_status_class"]        = _status_class(r["ui_disbursement_status"])
        r["ui_approval_class"]      = _status_class(r["approval_status"])

    # Pending-disbursement first, then completed, then by approval date newest
    records.sort(key=lambda r: (
        r["ui_disbursement_status"] == "Completed",
        -(r["approval_date"] or r["submission_date"]).toordinal(),
    ))

    disbursed_total = sum(
        (r["disbursement_amount"] for r in records if r["ui_disbursement_status"] == "Completed"),
        Decimal("0"),
    )

    return render(request, "finance/loan_disbursement.html", {
        "records":                  records,
        "summary_disbursed_amount": disbursed_total,
        "summary_ready":   sum(1 for r in records if r["ui_can_disburse"]),
        "summary_waiting": sum(1 for r in all_records if r["disbursement_status"] == "Waiting Approval"),
        "summary_blocked": sum(1 for r in all_records if r["disbursement_status"] == "Blocked"),
    })


@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
@require_http_methods(["POST"])
def disburse_loan(request, loan_id):
    loan = get_object_or_404(Loan, pk=loan_id, status=Loan.STATUS_APPROVED)
    form = DisbursementForm(request.POST)
    if form.is_valid():
        d              = form.save(commit=False)
        d.loan         = loan
        d.confirmed_by = request.user
        d.save()

        # Set remaining_balance = full loan amount BEFORE saving status
        loan.remaining_balance = _money(loan.loan_amount)
        loan.status = Loan.STATUS_ACTIVE
        loan.save()  # single save with both fields

        _generate_installments(loan, d.disbursement_date)

        messages.success(
            request,
            f"{loan.customer.full_name} - Loan {loan.application_id} disbursed successfully."
        )
    else:
        for field, errs in form.errors.items():
            messages.error(request, f"{field}: {', '.join(errs)}")

    return redirect("finance:loan_disbursement")


def _generate_installments(loan, start_date):
    """
    Generates the real Installment rows at disbursement time.
    Uses the same shared calculation as Marketing's pre-disbursement preview
    (administration.loan_calc.calculate_installment_breakdown), so the
    schedule never drifts between what Marketing previewed and what Finance
    actually disburses:
      - Installment #1 has no interest.
      - Installment #2 onward each add 10% interest on that installment's principal.
      - A 1-month loan therefore has no interest at all.
    """
    Installment.objects.filter(loan=loan).delete()

    if not loan.interest_rate:
        # Interest explicitly disabled for this loan — principal-only schedule.
        n   = loan.tenor
        pri = _money(Decimal(loan.loan_amount) / n)
        for i in range(1, n + 1):
            Installment.objects.create(
                loan=loan,
                installment_number=i,
                due_date=start_date + timedelta(days=30 * i),
                principal_amount=pri,
                interest_amount=Decimal("0"),
                installment_amount=pri,
                status=Installment.STATUS_UNPAID,
            )
        return

    calc = calculate_installment_breakdown(loan.loan_amount, loan.tenor)
    for row in calc['schedule']:
        Installment.objects.create(
            loan=loan,
            installment_number=row['installment_number'],
            due_date=start_date + timedelta(days=30 * row['installment_number']),
            principal_amount=row['principal_amount'],
            interest_amount=row['interest_amount'],
            installment_amount=row['installment_amount'],
            status=Installment.STATUS_UNPAID,
        )


# ── Installment Schedule ──────────────────────────────────────────

@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
def installment_schedule(request):
    records  = approved_collection_records(finance_records())
    selected = records[0] if records else None
    req_id   = request.GET.get("loan_id")
    if req_id:
        selected = next((r for r in records if r["loan_id"] == req_id), selected)

    schedule_rows = installment_schedule_rows(selected) if selected else []
    next_payment  = next((row for row in schedule_rows if row["status"] != "Paid"), None)

    return render(request, "finance/installment_schedule.html", {
        "records":       records,
        "selected":      selected,
        "schedule_rows": schedule_rows,
        "next_payment":  next_payment,
    })


# ── Repayment Monitoring ──────────────────────────────────────────

@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
def repayment_monitoring(request):
    today = date.today()
    # Auto-mark overdue installments
    Installment.objects.filter(
        due_date__lt=today,
        status=Installment.STATUS_UNPAID,
    ).update(status=Installment.STATUS_OVERDUE)

    records       = approved_collection_records(finance_records())
    status_filter = request.GET.get("status", "all")
    filtered      = (
        [r for r in records if r["payment_status_class"] == status_filter]
        if status_filter != "all" else records
    )

    return render(request, "finance/repayment_monitoring.html", {
        "records":                   filtered,
        "current_status":            status_filter,
        "summary_total_outstanding": sum((r["remaining_balance"] for r in records), Decimal("0")),
        "summary_total_penalty":     sum((r["accumulated_penalty"] for r in records), Decimal("0")),
        "summary_paid":   sum(1 for r in records if r["payment_status"] == "Paid"),
        "summary_unpaid": sum(1 for r in records if r["payment_status"] in ("Upcoming", "Due Today")),
        "summary_overdue":sum(1 for r in records if r["payment_status"] == "Overdue"),
    })


# ── Payment Verification ──────────────────────────────────────────

@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
def payment_verification(request):
    status_filter = request.GET.get("status", Payment.STATUS_PENDING)
    payments_qs   = (
        Payment.objects
        .filter(status=status_filter)
        .select_related("installment__loan__customer", "verified_by")
        .prefetch_related("installment__loan__installments")
        .order_by("-payment_date")
    )
    paginator = Paginator(payments_qs, 9)
    payments  = paginator.get_page(request.GET.get("page"))

    for payment in payments:
        loan = payment.installment.loan
        payment.early_repayment = calculate_early_repayment_values(loan)
        payment.early_repayment_available = (
            loan.status == Loan.STATUS_ACTIVE
            and payment.early_repayment["early_repayment_interest_waived"] > 0
        )

    status_counts = {
        "Pending":  Payment.objects.filter(status=Payment.STATUS_PENDING).count(),
        "Verified": Payment.objects.filter(status=Payment.STATUS_VERIFIED).count(),
        "Rejected": Payment.objects.filter(status=Payment.STATUS_REJECTED).count(),
    }
    return render(request, "finance/payment_verification.html", {
        "payments":       payments,
        "current_status": status_filter,
        "status_counts":  status_counts,
        "status_choices": Payment.STATUS_CHOICES,
    })


@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
@require_http_methods(["POST"])
def approve_payment(request, payment_id):
    payment             = get_object_or_404(Payment, pk=payment_id)
    payment.status      = Payment.STATUS_VERIFIED
    payment.verified_by = request.user
    payment.verified_at = timezone.now()
    payment.save()

    # FIX 2: Mark installment Paid in DB
    installment        = payment.installment
    installment.status = Installment.STATUS_PAID
    installment.save()

    # Recalculate remaining_balance from unpaid installments (source of truth)
    loan = installment.loan
    unpaid = loan.installments.exclude(status=Installment.STATUS_PAID)
    all_paid = not unpaid.exists()

    if all_paid:
        loan.status            = Loan.STATUS_COMPLETED
        loan.remaining_balance = Decimal("0")
    else:
        # Sum of principal amounts of unpaid installments
        from django.db.models import Sum as DbSum
        unpaid_sum = unpaid.aggregate(s=DbSum("principal_amount"))["s"] or Decimal("0")
        loan.remaining_balance = _money(unpaid_sum)
    loan.save()

    messages.success(
        request,
        f"Payment verified — {loan.customer.full_name} Installment #{installment.installment_number}."
    )
    # FIX 4: Correct redirect (the 'or' pattern was broken)
    referer = request.META.get("HTTP_REFERER", "")
    return redirect(referer) if referer else redirect("finance:payment_verification")


@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
@require_http_methods(["POST"])
def reject_payment(request, payment_id):
    payment        = get_object_or_404(Payment, pk=payment_id)
    payment.status = Payment.STATUS_REJECTED
    payment.save()

    installment        = payment.installment
    installment.status = (
        Installment.STATUS_OVERDUE
        if installment.due_date < date.today()
        else Installment.STATUS_UNPAID
    )
    installment.save()

    messages.warning(
        request,
        f"Payment rejected — {installment.loan.customer.full_name}."
    )
    referer = request.META.get("HTTP_REFERER", "")
    return redirect(referer) if referer else redirect("finance:payment_verification")


# ── Overdue & Collection ──────────────────────────────────────────

@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
def overdue_collection(request):
    records = sorted(
        approved_collection_records(finance_records()),
        key=lambda r: (r["payment_status"] != "Overdue", -r["days_overdue"], r["due_date"]),
    )
    aging_buckets = [
        {"label": "1–7 days",  "count": sum(1 for r in records if 1  <= r["days_overdue"] <= 7)},
        {"label": "8–30 days", "count": sum(1 for r in records if 8  <= r["days_overdue"] <= 30)},
        {"label": "31+ days",  "count": sum(1 for r in records if r["days_overdue"] >= 31)},
    ]
    return render(request, "finance/overdue_collection.html", {
        "records":         records,
        "aging_buckets":   aging_buckets,
        "overdue_total":   sum((r["outstanding_balance"] for r in records if r["payment_status"] == "Overdue"), Decimal("0")),
        "penalty_total":   sum((r["accumulated_penalty"] for r in records), Decimal("0")),
        "total_payable":   sum((r["total_payable"] for r in records), Decimal("0")),
        "high_risk_count": sum(1 for r in records if r["risk_level"] == "High"),
        "due_today_count": sum(1 for r in records if r["payment_status"] == "Due Today"),
    })


# ── Borrower Management ───────────────────────────────────────────

@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
def borrower_management(request):
    records = finance_records()

    borrowers = []
    for r in records:
        customer = r["loan_obj"].customer

        borrower_category_value = getattr(customer, "borrower_category", None)
        if borrower_category_value and hasattr(customer, "get_borrower_category_display"):
            borrower_category = customer.get_borrower_category_display()
        else:
            borrower_category = "—"

        borrowers.append({
            **r,
            "active_loans":   0 if r["payment_status"] in ("Paid", "Rejected") else 1,
            "loan_history":   f"{r['paid_installments']} of {r['term_count']} installments paid",
            "payment_history":f"{r['completion_ratio']}% repayment progress",
            "overdue_history":(
                f"{r['days_overdue']} days late / penalty Rp {int(r['accumulated_penalty']):,}"
                if r["days_overdue"] > 0 else "No overdue history"
            ),

            # Safe borrower profile fields. These show the same UI layout
            # as the reference version, but do not crash if the model does
            # not yet have the optional borrower-profile columns.
            "customer_nik":         customer.customer_nik,
            "borrower_category":    borrower_category,
            "salary_slip":          getattr(customer, "salary_slip", None),
            "length_of_employment": getattr(customer, "length_of_employment", None) or "—",
            "employee_id":          getattr(customer, "employee_id", "") or "—",
            "is_on_time_payer":     bool(getattr(customer, "is_on_time_payer", False)),
        })

    return render(request, "finance/borrower_management.html", {
        "borrowers":               borrowers,
        "total_borrowers":         len(borrowers),
        "active_loans_total":      sum(b["active_loans"] for b in borrowers),
        "high_risk_count":         sum(1 for b in borrowers if b["risk_level"] == "High"),
        "total_overdue_amount":    sum((b["outstanding_balance"] for b in borrowers if b["payment_status"] == "Overdue"), Decimal("0")),
        "remaining_balance_total": sum((b["remaining_balance"] for b in borrowers), Decimal("0")),
    })


# ── Finance Reports ───────────────────────────────────────────────

def _parse_date(value, fallback):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return fallback


def _reporting_period(request):
    today  = timezone.localdate()
    period = request.GET.get("period", "monthly")
    if period not in ("weekly", "monthly", "yearly", "custom"):
        period = "monthly"
    if period == "weekly":
        return period, today - timedelta(days=6), today
    if period == "yearly":
        return period, date(today.year, 1, 1), today
    if period == "custom":
        s = _parse_date(request.GET.get("start_date"), today.replace(day=1))
        e = _parse_date(request.GET.get("end_date"), today)
        if s > e:
            s, e = e, s
        return period, s, e
    return period, today.replace(day=1), today


def _filter_by_period(records, start, end):
    # FIX 5: use submission_date as the primary date (always set),
    # approval_date may be None for pending loans
    out = []
    for r in records:
        d = r["submission_date"]   # always available
        if start <= d <= end:
            out.append(r)
    return out


@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
def finance_reports(request):
    all_records        = finance_records()
    period, start, end = _reporting_period(request)
    records            = _filter_by_period(all_records, start, end)
    financials         = financial_report_values(records)

    total_overdue = sum(
        (r["outstanding_balance"] for r in records if r["payment_status"] == "Overdue"),
        Decimal("0"),
    )

    report_rows = [
        {
            "name":     "Loan Disbursement Report",
            "period":   period.title(),
            "total":    financials["loan_disbursements"],
            "count":    sum(1 for r in records if r["disbursement_status"] == "Completed"),
            "status":   "Ready",
            "pdf_type": "disbursement",
        },
        {
            "name":     "Repayment Report",
            "period":   period.title(),
            "total":    financials["repayments_received"],
            "count":    sum(r["paid_installments"] for r in records),
            "status":   "Ready",
            "pdf_type": "repayment",
        },
        {
            "name":     "Overdue Report",
            "period":   period.title(),
            "total":    total_overdue,
            "count":    sum(1 for r in records if r["payment_status"] == "Overdue"),
            "status":   "Needs Review",
            "pdf_type": "overdue",
        },
        {
            "name":     "Penalty Income Report",
            "period":   period.title(),
            "total":    financials["penalty_income"],
            "count":    sum(1 for r in records if r["accumulated_penalty"] > 0),
            "status":   "Ready",
            "pdf_type": "cash-flow",
        },
    ]

    return render(request, "finance/finance_reports.html", {
        "period":             period,
        "period_label":       period.title(),
        "start_date":         start,
        "end_date":           end,
        "report_rows":        report_rows,
        "statement_rows":     records,
        "total_disbursement": financials["loan_disbursements"],
        "total_collection":   financials["repayments_received"],
        "total_overdue":      total_overdue,
        "penalty_income":     financials["penalty_income"],
        "financials":         financials,
    })

@login_required
@role_required(ROLE_FINANCE, ROLE_ADMINISTRATION)
def generate_report_pdf(request, report_type):
    all_records        = finance_records()
    period, start, end = _reporting_period(request)
    records            = _filter_by_period(all_records, start, end)
    financials         = financial_report_values(records)
    lines              = _report_lines(report_type, records, financials, period, start, end)
    filename           = f"{report_type}-{period}-{start.isoformat()}.pdf"
    return _build_pdf_response(filename, lines)


# ── PDF helpers ───────────────────────────────────────────────────

def _format_rp(value):
    return f"Rp {int(Decimal(str(value))):,}".replace(",", ".")

def _pdf_escape(text):
    return str(text).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

def _wrap(text, width=92):
    text = str(text)
    if len(text) <= width:
        return [text]
    lines, cur = [], ""
    for word in text.split():
        nxt = f"{cur} {word}".strip()
        if len(nxt) > width and cur:
            lines.append(cur)
            cur = word
        else:
            cur = nxt
    if cur:
        lines.append(cur)
    return lines

def _build_pdf_response(filename, lines):
    max_lines, wrapped = 44, []
    for line in lines:
        wrapped.extend(_wrap(line))
    pages   = [wrapped[i:i+max_lines] for i in range(0, len(wrapped), max_lines)] or [[]]
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    page_ids = []
    for pi, plines in enumerate(pages, 1):
        pid, cid = len(objects) + 1, len(objects) + 2
        page_ids.append(pid)
        body = "\n".join(
            ["BT", "/F1 10 Tf", "50 790 Td", "14 TL"]
            + [f"({_pdf_escape(ln)}) Tj\nT*" for ln in plines]
            + [f"(Page {pi} of {len(pages)}) Tj", "ET"]
        )
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {cid} 0 R >>"
        )
        objects.append(f"<< /Length {len(body.encode())} >>\nstream\n{body}\nendstream")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] /Count {len(page_ids)} >>"
    pdf, offsets = bytearray(b"%PDF-1.4\n"), []
    for oid, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{oid} 0 obj\n{body}\nendobj\n".encode())
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects)+1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        pdf.extend(f"{off:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    resp = HttpResponse(bytes(pdf), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp

def _report_lines(report_type, records, financials, period, start, end):
    titles = {
        "income-statement": "Income Statement",
        "balance-sheet":    "Balance Sheet",
        "cash-flow":        "Cash Flow Statement",
        "disbursement":     "Loan Disbursement Report",
        "repayment":        "Repayment Report",
        "overdue":          "Overdue & Collection Report",
    }
    lines = [
        "PT Anugrah Pabut Teknik — Loan Management System",
        "Finance Operations Department",
        f"Report    : {titles.get(report_type, 'Finance Report')}",
        f"Generated : {timezone.localdate().strftime('%d %b %Y')}",
        f"Period    : {period.title()} ({start.strftime('%d %b %Y')} – {end.strftime('%d %b %Y')})",
        f"Records   : {len(records)}",
        "",
    ]
    if report_type == "income-statement":
        lines += [
            "INCOME STATEMENT",
            f"  Interest Income      : {_format_rp(financials['interest_income'])}",
            f"  Penalty Income       : {_format_rp(financials['penalty_income'])}",
            f"  Processing Fees      : {_format_rp(financials['processing_fees'])}",
            f"  Total Revenue        : {_format_rp(financials['total_revenue'])}",
            f"  Operational Expenses : {_format_rp(financials['operational_expenses'])}",
            f"  Net Profit           : {_format_rp(financials['net_profit'])}",
        ]
    elif report_type == "balance-sheet":
        lines += [
            "BALANCE SHEET",
            "ASSETS",
            f"  Outstanding Loans    : {_format_rp(financials['outstanding_loans'])}",
            f"  Receivables          : {_format_rp(financials['receivables'])}",
            f"  Cash Received        : {_format_rp(financials['cash_received'])}",
            "LIABILITIES",
            f"  Pending Disbursements: {_format_rp(financials['pending_disbursements'])}",
            "EQUITY",
            f"  Retained Earnings    : {_format_rp(financials['retained_earnings'])}",
        ]
    else:
        lines += [
            "CASH FLOW STATEMENT",
            "INFLOWS",
            f"  Repayments Received  : {_format_rp(financials['repayments_received'])}",
            f"  Interest Received    : {_format_rp(financials['interest_received'])}",
            f"  Penalty Collected    : {_format_rp(financials['penalty_payments'])}",
            f"  Total Inflows        : {_format_rp(financials['cash_inflows'])}",
            "OUTFLOWS",
            f"  Loan Disbursements   : {_format_rp(financials['loan_disbursements'])}",
            f"  Operational Expenses : {_format_rp(financials['operational_expenses'])}",
            f"  Total Outflows       : {_format_rp(financials['cash_outflows'])}",
            f"  Ending Cash Balance  : {_format_rp(financials['ending_cash'])}",
        ]

    lines += ["", "─" * 92, "DETAIL", "─" * 92]
    lines += [f"{'Borrower':<28} {'Loan ID':<14} {'Due Date':<14} {'Remaining':>16} {'Status':<16}"]
    lines += ["─" * 92]
    for r in records[:30]:
        lines.append(
            f"{r['applicant_name']:<28} {r['loan_id']:<14} "
            f"{r['due_date'].strftime('%d %b %Y'):<14} "
            f"{_format_rp(r['remaining_balance']):>16} {r['payment_status']:<16}"
        )
    lines += ["", "Prepared by  : Finance Staff   ___________________",
              "Reviewed by  : Finance Manager ___________________",
              "Approved by  : Director        ___________________"]
    return lines
