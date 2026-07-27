# administration/loan_calc.py
"""
Single source of truth for how a loan's installment schedule is calculated.

Business rule (tenor-aware interest):
  - Principal is split evenly across the tenor: principal_per_month = loan_amount / tenor.
  - Installment #1 carries NO interest — the borrower repays principal only.
  - Every installment from #2 onward adds 10% interest on top of that
    installment's principal (interest_per_month = principal_per_month * 10%).
  - A 1-month loan therefore never has any interest at all, since it only
    ever has an installment #1.
  - The full loan_amount is disbursed to the borrower — there is no upfront
    interest deduction; interest is only paid gradually, from month 2 onward.

Example: borrow Rp 2,000,000 for 4 months
  principal_per_month = 2,000,000 / 4 = 500,000
  Month 1: 500,000 (no interest)
  Month 2-4: 500,000 + (500,000 * 10%) = 550,000 each
"""
from decimal import Decimal

FIXED_INTEREST_RATE = Decimal('10.00')  # percent, applied from installment #2 onward


def calculate_installment_breakdown(loan_amount, tenor):
    loan_amount = Decimal(loan_amount)
    tenor       = int(tenor)
    rate        = FIXED_INTEREST_RATE

    principal_installment = (loan_amount / tenor).quantize(Decimal('1'))
    interest_installment   = (principal_installment * rate / Decimal('100')).quantize(Decimal('1'))

    schedule = []
    interest_total = Decimal('0')
    for i in range(1, tenor + 1):
        installment_interest = Decimal('0') if i == 1 else interest_installment
        interest_total += installment_interest
        schedule.append({
            'installment_number': i,
            'principal_amount':   principal_installment,
            'interest_amount':    installment_interest,
            'installment_amount': principal_installment + installment_interest,
        })

    return {
        'interest_rate':          rate,
        'interest_total':         interest_total,
        'disbursed_amount':       loan_amount,   # full amount, no upfront deduction
        'total_loan':             loan_amount,
        'total_repayment':        loan_amount + interest_total,
        'principal_installment':  principal_installment,
        'interest_installment':   interest_installment,   # interest amount used from month 2 onward
        'monthly_installment':    principal_installment,  # kept for backward compatibility (month-1 amount)
        'schedule':                schedule,
    }
