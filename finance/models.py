# finance/models.py
# CHANGED: Finance does NOT define its own Loan/Disbursement models.
# It uses the shared administration models directly.
#
# Shared models used by finance:
#   administration.Loan         — loan records (approve/disburse)
#   administration.Disbursement — disbursement records
#   administration.Installment  — payment schedules
#   administration.Payment      — payment verification
#
# Only finance-specific model kept: nothing extra needed.
# PaymentVerification functionality merged into administration.Payment.status
