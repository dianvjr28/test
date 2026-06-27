"""
finance/services.py
====================
Adapted from the original finance_project's _build_record() / _finance_records() pattern.
Uses shared administration models instead of the standalone finance Loan model.
All calculation logic preserved exactly from the original.
"""
from collections import Counter, defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.utils import timezone

from administration.models import Disbursement, Installment, Loan, Payment

INTEREST_RATE        = Decimal("0.10")
MARKETING_FEE_RATE   = Decimal("0.02")
PENALTY_RATE         = Decimal("0.10")
PENALTY_ACCRUAL_DAYS = Decimal("30")


def _money(value):
    return Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)

def calculate_early_repayment_values(loan):
    unpaid_installments = loan.installments.exclude(status=Installment.STATUS_PAID)

    unpaid_principal = _money(
        sum((i.principal_amount for i in unpaid_installments), Decimal("0"))
    )

    unpaid_interest = _money(
        sum((i.interest_amount for i in unpaid_installments), Decimal("0"))
    )

    return {
        "early_repayment_principal": unpaid_principal,
        "early_repayment_interest_waived": unpaid_interest,
        "early_repayment_settlement_amount": unpaid_principal,
    }

def _status_class(value):
    return (value or "").lower().replace(" ", "-").replace("&", "and")

def _initials(name):
    parts = str(name).split()
    return "".join(p[0] for p in parts[:2]).upper() if parts else "??"

def _avatar_colors():
    return ["av-blue", "av-green", "av-amber", "av-purple", "av-rose", "av-teal"]


def _build_record_from_loan(loan, index=1):
    """
    Build a rich record dict from a shared administration.Loan object.
    Mirrors the original _build_record() exactly.
    """
    today = timezone.localdate()

    # Determine payment method & term from actual installments
    installments = list(loan.installments.order_by("installment_number"))
    term_count = len(installments) or max(loan.tenor, 1)
    payment_method = "Monthly"
    if len(installments) >= 2:
        gap = (installments[1].due_date - installments[0].due_date).days
        payment_method = "Weekly" if gap <= 10 else "Monthly"

    interval_days = 7 if payment_method == "Weekly" else 30
    paid_installments = sum(1 for i in installments if i.status == Installment.STATUS_PAID)

    approval_date   = loan.approved_date.date() if loan.approved_date else None
    submission_date = loan.created_at.date() if loan.created_at else today
    start_date      = approval_date or submission_date

    amount               = _money(loan.loan_amount)
    interest_total       = _money(amount * INTEREST_RATE)
    disbursement_amount  = _money(amount - interest_total)
    principal_installment= _money(amount / term_count)
    interest_installment = _money(interest_total / term_count)
    total_installment    = _money(principal_installment + interest_installment)
    remaining_balance    = _money(max(amount - (principal_installment * paid_installments), Decimal("0")))
    completion_ratio     = int(round((paid_installments / term_count) * 100))
    next_installment_num = min(paid_installments + 1, term_count)
    due_date             = start_date + timedelta(days=interval_days * next_installment_num)
    early_repayment_values = calculate_early_repayment_values(loan)

    # Map our status to original status strings
    status_map = {
        Loan.STATUS_PENDING:   "Pending",
        Loan.STATUS_APPROVED:  "Approved",
        Loan.STATUS_REJECTED:  "Rejected",
        Loan.STATUS_ACTIVE:    "Approved",  # Active = disbursed+approved
        Loan.STATUS_COMPLETED: "Complete",
    }
    orig_status = status_map.get(loan.status, "Pending")

    if orig_status == "Complete":
        paid_installments = term_count
        remaining_balance = Decimal("0")
        completion_ratio  = 100

    # Payment status
    if paid_installments >= term_count:
        payment_status = "Paid"
        days_overdue   = 0
    elif orig_status == "Pending":
        payment_status = "Pending Approval"
        days_overdue   = 0
    elif orig_status == "Rejected":
        payment_status = "Rejected"
        days_overdue   = 0
    else:
        days_overdue = max((today - due_date).days, 0)
        if days_overdue > 0:
            payment_status = "Overdue"
        elif due_date == today:
            payment_status = "Due Today"
        else:
            payment_status = "Upcoming"

    penalty_total       = _money(amount * PENALTY_RATE)
    daily_penalty       = _money(penalty_total / PENALTY_ACCRUAL_DAYS)
    accumulated_penalty = _money(daily_penalty * days_overdue) if days_overdue > 0 else Decimal("0")
    current_total_due   = _money(total_installment + accumulated_penalty)
    outstanding_balance = _money(remaining_balance + accumulated_penalty)
    early_repayment_values = calculate_early_repayment_values(loan)

    # Approval / disbursement status
    disbursement = getattr(loan, "disbursement", None)
    if orig_status == "Complete" or disbursement:
        approval_status     = "Approved"
        disbursement_status = "Completed"
    elif orig_status == "Approved":
        approval_status     = "Approved"
        disbursement_status = "In Queue"
    elif orig_status == "Rejected":
        approval_status     = "Rejected"
        disbursement_status = "Blocked"
    else:
        approval_status     = "Pending"
        disbursement_status = "Waiting Approval"

    # Risk
    if payment_status == "Paid":
        risk_level = "Low"
    elif days_overdue >= 30 or (days_overdue > 0 and remaining_balance >= Decimal("2000000")):
        risk_level = "High"
    elif days_overdue > 0 or completion_ratio < 30:
        risk_level = "Medium"
    else:
        risk_level = "Low"

    risk_score   = min(96, max(18, 25 + (days_overdue * 2) + (0 if risk_level == "Low" else 20)))
    avatar_color = _avatar_colors()[loan.pk % len(_avatar_colors())]

    occupations  = ["UMKM", "Karyawan", "Klinik", "Frozen Food", "Security", "GT"]
    channels     = ["BCA", "BNI"]

    return {
        "db_id":                loan.pk,
        "is_reference":         False,
        "loan_id":              loan.application_id,
        "applicant_name":       loan.customer.full_name,
        "initials":             _initials(loan.customer.full_name),
        "avatar_color":         avatar_color,
        "loan_amount":          amount,
        "disbursement_amount":  disbursement_amount,
        "loan_period":          f"{term_count} {'weeks' if payment_method == 'Weekly' else 'months'}",
        "term_count":           term_count,
        "payment_method":       payment_method,
        "submission_date":      submission_date,
        "approval_date":        approval_date,
        "approval_status":      approval_status,
        "approval_status_class":_status_class(approval_status),
        "workflow_status":      orig_status,
        "workflow_status_class":_status_class(orig_status),
        "disbursement_status":  disbursement_status,
        "disbursement_status_class":_status_class(disbursement_status),
        "disbursement_date":    getattr(disbursement, "disbursement_date", None),
        "transfer_reference":   getattr(disbursement, "transfer_reference", channels[index % 2]),
        "interest_rate":        INTEREST_RATE,
        "interest_percent":     int(INTEREST_RATE * 100),
        "interest_total":       interest_total,
        "principal_installment":principal_installment,
        "interest_installment": interest_installment,
        "total_installment":    total_installment,
        "remaining_balance":    remaining_balance,
        "penalty_rate":         PENALTY_RATE,
        "penalty_percent":      int(PENALTY_RATE * 100),
        "penalty_total":        penalty_total,
        "daily_penalty":        daily_penalty,
        "accumulated_penalty":  accumulated_penalty,
        "penalty_amount":       accumulated_penalty,
        "total_due":            current_total_due,
        "total_payable":        outstanding_balance,
        "outstanding_balance":  outstanding_balance,
        "paid_installments":    paid_installments,
        "early_repayment_principal":           early_repayment_values["early_repayment_principal"],
        "early_repayment_interest_waived":      early_repayment_values["early_repayment_interest_waived"],
        "early_repayment_settlement_amount":    early_repayment_values["early_repayment_settlement_amount"],
        "next_installment":     next_installment_num,
        "due_date":             due_date,
        "days_overdue":         days_overdue,
        "payment_status":       payment_status,
        "payment_status_class": _status_class(payment_status),
        "completion_ratio":     completion_ratio,
        "occupation":           occupations[index % len(occupations)],
        "address":              loan.customer.address or "Finance customer file",
        "phone":                loan.customer.phone or f"0812-770{loan.pk:04d}",
        "pic":                  (loan.customer.created_by.get_full_name()
                                 if loan.customer.created_by else "Finance Ops"),
        "channel":              channels[index % 2],
        "marketing_fee":        _money(amount * MARKETING_FEE_RATE),
        "risk_level":           risk_level,
        "risk_level_class":     _status_class(risk_level),
        "risk_score":           risk_score,
        "installments_list":    installments,
        "loan_obj":             loan,
    }


def finance_records():
    """Build rich record dicts from ALL loans in shared DB."""
    loans = (
        Loan.objects
        .select_related("customer", "customer__created_by", "approved_by")
        .prefetch_related("installments", "disbursement")
        .order_by("-created_at")[:60]
    )
    return [_build_record_from_loan(loan, index=i) for i, loan in enumerate(loans, start=1)]


def approved_collection_records(records):
    return [r for r in records if r["workflow_status"] in ("Approved", "Complete")]


def installment_schedule_rows(record):
    """Mirrors original _installment_schedule() exactly."""
    today = timezone.localdate()
    rows  = []
    interval_days = 7 if record["payment_method"] == "Weekly" else 30
    start_date    = record["approval_date"] or record["submission_date"]

    for number in range(1, record["term_count"] + 1):
        due_date  = start_date + timedelta(days=interval_days * number)
        days_late = max((today - due_date).days, 0)
        if number <= record["paid_installments"]:
            status    = "Paid"
            days_late = 0
        elif due_date < today:
            status = "Overdue"
        elif due_date == today:
            status = "Due Today"
        else:
            status = "Upcoming"

        penalty = (
            _money(record["daily_penalty"] * days_late)
            if status == "Overdue" else Decimal("0")
        )
        rows.append({
            "installment": number,
            "due_date":    due_date,
            "principal":   record["principal_installment"],
            "interest":    record["interest_installment"],
            "penalty":     penalty,
            "total":       _money(record["total_installment"] + penalty),
            "days_late":   days_late,
            "status":      status,
            "status_class":_status_class(status),
        })
    return rows


def financial_report_values(records):
    repayments_received = sum(
        (r["total_installment"] * r["paid_installments"] for r in records), Decimal("0")
    )
    interest_income     = sum(
        (r["interest_installment"] * r["paid_installments"] for r in records), Decimal("0")
    )
    penalty_income      = sum((r["accumulated_penalty"] for r in records), Decimal("0"))
    processing_fees     = sum((r["marketing_fee"] for r in records), Decimal("0"))
    total_revenue       = _money(interest_income + penalty_income + processing_fees)
    operational_expenses= _money(total_revenue * Decimal("0.28"))
    net_profit          = _money(total_revenue - operational_expenses)
    disbursements       = sum(
        (r["disbursement_amount"] for r in records if r["disbursement_status"] == "Completed"),
        Decimal("0"),
    )
    pending_disbursements = sum(
        (r["disbursement_amount"] for r in records if r["disbursement_status"] != "Completed"),
        Decimal("0"),
    )
    outstanding_loans   = sum((r["remaining_balance"] for r in records), Decimal("0"))
    receivables         = sum((r["outstanding_balance"] for r in records), Decimal("0"))
    cash_received       = _money(repayments_received + penalty_income)
    cash_inflows        = _money(repayments_received + interest_income + penalty_income)
    cash_outflows       = _money(disbursements + operational_expenses)
    ending_cash         = _money(cash_inflows - cash_outflows)

    return {
        "interest_income":        _money(interest_income),
        "penalty_income":         _money(penalty_income),
        "processing_fees":        _money(processing_fees),
        "total_revenue":          total_revenue,
        "operational_expenses":   operational_expenses,
        "net_profit":             net_profit,
        "outstanding_loans":      _money(outstanding_loans),
        "receivables":            _money(receivables),
        "cash_received":          cash_received,
        "pending_disbursements":  _money(pending_disbursements),
        "unpaid_balances":        _money(outstanding_loans),
        "retained_earnings":      net_profit,
        "capital_summary":        _money(disbursements + net_profit),
        "repayments_received":    _money(repayments_received),
        "interest_received":      _money(interest_income),
        "penalty_payments":       _money(penalty_income),
        "loan_disbursements":     _money(disbursements),
        "cash_inflows":           cash_inflows,
        "cash_outflows":          cash_outflows,
        "ending_cash":            ending_cash,
    }


# ── Loan Eligibility Validation Functions ─────────────────────────────────────

def get_customer_outstanding_balance(customer):
    """
    Get total outstanding balance for a customer across all active loans.
    
    Args:
        customer: Customer instance
        
    Returns:
        Dict with balance info and list of outstanding loans
    """
    active_loans = customer.loans.filter(
        status__in=[Loan.STATUS_ACTIVE, Loan.STATUS_APPROVED]
    ).exclude(remaining_balance=0)
    
    total_outstanding = sum(
        (loan.remaining_balance for loan in active_loans),
        Decimal('0')
    )
    
    return {
        'total_outstanding': _money(total_outstanding),
        'active_loans_count': active_loans.count(),
        'active_loans': list(active_loans.values_list('pk', 'application_id', 'remaining_balance')),
        'has_outstanding': total_outstanding > 0,
    }


def check_loan_eligibility(customer, is_new_application=True):
    """
    Check if customer is eligible to apply for a new loan.
    
    Eligibility Rules:
    1. Customer must NOT have any active/approved loans with outstanding balance
    2. If applying for new loan, must fully settle all previous loans first
    
    Args:
        customer: Customer instance
        is_new_application: Boolean, whether this is for a new application
        
    Returns:
        Dict with eligibility status and validation messages
    """
    outstanding_info = get_customer_outstanding_balance(customer)
    
    is_eligible = not outstanding_info['has_outstanding']
    
    messages = []
    if outstanding_info['has_outstanding']:
        messages.append(
            f"Customer has {outstanding_info['active_loans_count']} outstanding loan(s) "
            f"with total balance: Rp {outstanding_info['total_outstanding']:,.0f}. "
            f"Must settle existing loans before applying for new loan."
        )
    else:
        messages.append("Customer eligible for new loan.")
    
    return {
        'is_eligible': is_eligible,
        'outstanding_info': outstanding_info,
        'messages': messages,
    }


def get_customer_loan_history(customer):
    """
    Get customer's complete loan history for loyalty program tracking.
    
    Args:
        customer: Customer instance
        
    Returns:
        Dict with loan statistics and payment performance
    """
    all_loans = customer.loans.all()
    completed_loans = all_loans.filter(status=Loan.STATUS_COMPLETED)
    
    total_on_time_payments = 0
    total_payments = 0
    
    for loan in all_loans:
        installments = loan.installments.all()
        for installment in installments:
            total_payments += 1
            if installment.status == Installment.STATUS_PAID:
                # Check if payment was on time (due_date)
                payments = installment.payments.filter(status=Payment.STATUS_VERIFIED)
                if payments.exists():
                    payment = payments.first()
                    # Payment date <= due date means on-time
                    if payment.verified_at.date() <= installment.due_date:
                        total_on_time_payments += 1
    
    on_time_rate = (total_on_time_payments / total_payments * 100) if total_payments > 0 else 0
    
    return {
        'total_loans': all_loans.count(),
        'completed_loans': completed_loans.count(),
        'active_loans': all_loans.filter(status=Loan.STATUS_ACTIVE).count(),
        'total_payments': total_payments,
        'on_time_payments': total_on_time_payments,
        'on_time_rate': round(on_time_rate, 2),
    }


def calculate_loyalty_discount(customer):
    """
    Calculate loyalty discount safely.

    If the optional LoyalCustomer model is not installed in this project
    version, the function falls back to a standard 0% discount.
    """
    try:
        from administration.models import LoyalCustomer
        profile = getattr(customer, "loyal_customer_profile", None)
        if profile:
            return {
                "tier": getattr(profile, "tier", "standard"),
                "discount_percent": Decimal(str(getattr(profile, "discount_percent", 0) or 0)),
                "is_eligible": bool(getattr(profile, "is_eligible", False)),
            }
    except Exception:
        pass

    return {
        "tier": "standard",
        "discount_percent": Decimal("0"),
        "is_eligible": False,
    }



def apply_loyalty_discount_to_loan(loan, customer):
    """
    Apply loyalty discount when the optional LoyalCustomer fields exist.

    This project version may not have the LoyalCustomer model or the
    loyalty fields on Loan yet, so this function is intentionally safe:
    it returns the loan unchanged when those optional objects/fields are
    unavailable.
    """
    try:
        discount_info = calculate_loyalty_discount(customer)
    except Exception:
        return loan

    discount_percent = Decimal(str(discount_info.get("discount_percent", 0) or 0))

    if discount_percent <= 0:
        return loan

    # Only write fields that actually exist in this database/model version.
    if hasattr(loan, "loyalty_discount_percent"):
        loan.loyalty_discount_percent = discount_percent

    if hasattr(loan, "interest_deduction_amount"):
        base_interest = Decimal(str(getattr(loan, "interest_deduction_amount", 0) or 0))
        loyalty_discount_amount = (base_interest * discount_percent / Decimal("100")).quantize(Decimal("0.01"))
        loan.interest_deduction_amount = base_interest - loyalty_discount_amount

    return loan

