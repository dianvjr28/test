# marketing/models.py
# Marketing does NOT define its own models.
# It reads/writes directly to the shared models in the 'administration' app.
#
# Shared models used by marketing:
#   administration.Customer  — customer master data
#   administration.Loan      — loan applications
#   administration.Document  — uploaded supporting documents
#   administration.Survey    — field survey results
#   administration.Payment   — payment proof uploads
