# finance/forms.py
# CHANGED: Uses shared administration models.

from django import forms
from administration.models import Disbursement, Loan, Payment

INPUT  = {'class': 'form-input'}
SELECT = {'class': 'form-select'}


class DisbursementForm(forms.ModelForm):
    """Finance confirms loan disbursement."""
    class Meta:
        model  = Disbursement
        fields = ['disbursement_date', 'transfer_reference']
        widgets = {
            'disbursement_date':  forms.DateInput(attrs={**INPUT, 'type': 'date'}),
            'transfer_reference': forms.TextInput(attrs={**INPUT, 'placeholder': 'Bank transfer reference number'}),
        }


class PaymentVerifyForm(forms.Form):
    """Finance approves or rejects a payment proof."""
    DECISION_CHOICES = [
        ('verify', 'Verify (Mark as Paid)'),
        ('reject', 'Reject (Return to Due/Overdue)'),
    ]
    decision = forms.ChoiceField(choices=DECISION_CHOICES, widget=forms.RadioSelect)
    notes    = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={**INPUT, 'rows': 2, 'placeholder': 'Optional notes for the decision'}),
    )
