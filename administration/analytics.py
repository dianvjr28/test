from collections import defaultdict
from statistics import mean

from django.db.models import Prefetch

from User.models import User

from .models import AuditLog, Disbursement, Document, Loan


def _rounded(value, digits=1):
    return round(float(value or 0), digits)


def _loan_stage_days(loan):
    """Return review, disbursement, and total processing days for one loan.

    The existing schema stores submission, approval, and disbursement timestamps.
    Therefore the measurable stages are:
      1. Submission -> approval/rejection review
      2. Approval -> disbursement
    """
    review_days = None
    disbursement_days = None
    total_days = None

    if loan.approved_date:
        review_seconds = (loan.approved_date - loan.created_at).total_seconds()
        review_days = max(review_seconds / 86400, 0)

    try:
        disbursement_date = loan.disbursement.disbursement_date
    except Disbursement.DoesNotExist:
        disbursement_date = None

    if loan.approved_date and disbursement_date:
        disbursement_days = max(
            (disbursement_date - loan.approved_date.date()).days,
            0,
        )
        total_days = max(
            (disbursement_date - loan.created_at.date()).days,
            0,
        )

    return review_days, disbursement_days, total_days


def build_process_analytics():
    loans = list(
        Loan.objects
        .select_related('disbursement')
        .filter(approved_date__isnull=False)
        .order_by('created_at')
    )

    review_values = []
    disbursement_values = []
    total_values = []

    for loan in loans:
        review_days, disbursement_days, total_days = _loan_stage_days(loan)
        if review_days is not None:
            review_values.append(review_days)
        if disbursement_days is not None:
            disbursement_values.append(disbursement_days)
        if total_days is not None:
            total_values.append(total_days)

    avg_review = mean(review_values) if review_values else 0
    avg_disbursement = mean(disbursement_values) if disbursement_values else 0
    avg_total = mean(total_values) if total_values else 0

    stage_total = avg_review + avg_disbursement
    if stage_total > 0:
        review_pct = (avg_review / stage_total) * 100
        disbursement_pct = (avg_disbursement / stage_total) * 100
    else:
        review_pct = 0
        disbursement_pct = 0

    if review_pct == 0 and disbursement_pct == 0:
        bottleneck_name = 'Insufficient data'
        bottleneck_percentage = 0
    elif review_pct >= disbursement_pct:
        bottleneck_name = 'Review & Approval'
        bottleneck_percentage = review_pct
    else:
        bottleneck_name = 'Finance Disbursement'
        bottleneck_percentage = disbursement_pct

    return {
        'average_total_days': _rounded(avg_total),
        'average_review_days': _rounded(avg_review),
        'average_disbursement_days': _rounded(avg_disbursement),
        'review_percentage': _rounded(review_pct, 0),
        'disbursement_percentage': _rounded(disbursement_pct, 0),
        'bottleneck_name': bottleneck_name,
        'bottleneck_percentage': _rounded(bottleneck_percentage, 0),
        'review_sample_size': len(review_values),
        'disbursement_sample_size': len(disbursement_values),
    }


def build_marketing_performance():
    required_document_types = {
        Document.DOCTYPE_KTP,
        Document.DOCTYPE_BUSINESS,
        Document.DOCTYPE_EMPLOYEE,
    }

    officers = list(
        User.objects
        .filter(role='marketing', is_active=True)
        .prefetch_related(
            Prefetch(
                'customers_created__loans',
                queryset=(
                    Loan.objects
                    .select_related('disbursement')
                    .prefetch_related('documents')
                    .order_by('-created_at')
                ),
            )
        )
        .order_by('first_name', 'last_name', 'username')
    )

    rows = []
    for officer in officers:
        customers = list(officer.customers_created.all())
        loans = [loan for customer in customers for loan in customer.loans.all()]

        approved_progressed = sum(
            1 for loan in loans
            if loan.status in {
                Loan.STATUS_APPROVED,
                Loan.STATUS_ACTIVE,
                Loan.STATUS_COMPLETED,
            }
        )
        rejected = sum(1 for loan in loans if loan.status == Loan.STATUS_REJECTED)
        decision_count = approved_progressed + rejected
        approval_rate = (
            approved_progressed / decision_count * 100
            if decision_count else 0
        )

        active_count = sum(1 for loan in loans if loan.status == Loan.STATUS_ACTIVE)
        completed_count = sum(1 for loan in loans if loan.status == Loan.STATUS_COMPLETED)

        processing_days = []
        complete_documents = 0
        for loan in loans:
            _, _, total_days = _loan_stage_days(loan)
            if total_days is not None:
                processing_days.append(total_days)

            uploaded_types = {doc.document_type for doc in loan.documents.all()}
            if required_document_types.issubset(uploaded_types):
                complete_documents += 1

        avg_processing = mean(processing_days) if processing_days else 0
        document_rate = (
            complete_documents / len(loans) * 100
            if loans else 0
        )

        if approval_rate >= 85 and document_rate >= 85:
            performance_label = 'Strong'
            performance_class = 'badge-active'
        elif approval_rate >= 70 and document_rate >= 70:
            performance_label = 'Moderate'
            performance_class = 'badge-pending'
        else:
            performance_label = 'Needs Review'
            performance_class = 'badge-rejected'

        rows.append({
            'officer': officer,
            'customer_count': len(customers),
            'application_count': len(loans),
            'approval_rate': _rounded(approval_rate, 0),
            'active_count': active_count,
            'completed_count': completed_count,
            'average_processing_days': _rounded(avg_processing),
            'document_completeness_rate': _rounded(document_rate, 0),
            'performance_label': performance_label,
            'performance_class': performance_class,
        })

    rows.sort(
        key=lambda row: (
            row['approval_rate'],
            row['document_completeness_rate'],
            row['completed_count'],
        ),
        reverse=True,
    )
    return rows


def build_recent_management_activity(limit=8):
    return (
        AuditLog.objects
        .select_related('actor')
        .order_by('-created_at')[:limit]
    )
