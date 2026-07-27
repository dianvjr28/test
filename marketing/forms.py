# marketing/forms.py
from decimal import Decimal

from django import forms
from django.db.models import Q
from administration.models import Bank, Customer, Document, Installment, Loan, Payment, Survey
from administration.loan_calc import FIXED_INTEREST_RATE, calculate_installment_breakdown

INPUT  = {'class': 'form-input'}
SELECT = {'class': 'form-select'}
FILE   = {'class': 'form-input'}


# ── Business type (occupation) ──────────────────────────────────────────────
# Marketing now selects a business type instead of typing free text.
# This determines the maximum tenor a customer is allowed on a loan application.
BUSINESS_TYPE_OFFICE_WORKER = 'Office Worker'
BUSINESS_TYPE_UMKM          = 'UMKM'

BUSINESS_TYPE_CHOICES = [
    ('', '— Select occupation / business type —'),
    (BUSINESS_TYPE_OFFICE_WORKER, 'Office Worker'),
    (BUSINESS_TYPE_UMKM,          'UMKM'),
]

# Business rule: max tenor allowed per business type.
BUSINESS_TYPE_MAX_TENOR = {
    BUSINESS_TYPE_OFFICE_WORKER: 4,
    BUSINESS_TYPE_UMKM:          2,
}

# Default max tenor for legacy customers whose occupation doesn't match
# either recognized business type (e.g. old free-text data).
DEFAULT_MAX_TENOR = 4


def get_max_tenor_for_business_type(business_type):
    """Return the maximum tenor (months) allowed for a given business type."""
    return BUSINESS_TYPE_MAX_TENOR.get(business_type, DEFAULT_MAX_TENOR)


# Tenor is now capped at 4 months, following the new business-type tenor rule:
#   - UMKM customers          -> max tenor 2 months
#   - Office Worker customers -> max tenor 4 months
TENOR_CHOICES = [
    (1, '1 Month'),
    (2, '2 Months'),
    (3, '3 Months'),
    (4, '4 Months'),
]


def get_interest_rate_for_tenor(tenor):
    """Return the fixed interest rate (%) applied from installment #2 onward."""
    return FIXED_INTEREST_RATE


def clean_customer(self):
    customer = self.cleaned_data.get('customer')

    if customer:
        existing_loan = Loan.objects.filter(
            customer=customer,
            status__in=[
                Loan.STATUS_PENDING,
                Loan.STATUS_APPROVED,
                Loan.STATUS_ACTIVE,
            ]
        ).first()

        if existing_loan:
            raise forms.ValidationError(
                f"{customer.full_name} already has an unfinished loan "
                f"({existing_loan.status}). They can apply again only after repayment is completed."
            )

    return customer


class CustomerForm(forms.ModelForm):
    """
    Bank is now a real foreign key to the Bank Management master list,
    maintained by Administration. Only ACTIVE banks are selectable here.
    A deactivated bank disappears from this dropdown immediately, even if
    existing customers still reference it.
    """

    current_job = forms.ChoiceField(
        choices=BUSINESS_TYPE_CHOICES,
        widget=forms.Select(attrs=SELECT),
        label='Occupation / Business Type',
        required=False,
    )

    class Meta:
        model  = Customer
        fields = ['customer_nik', 'full_name', 'phone', 'email',
                  'address', 'current_job', 'business_name', 'bank', 'bank_account_number']
        widgets = {
            'customer_nik':        forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. 3201234567890001'}),
            'full_name':           forms.TextInput(attrs={**INPUT, 'placeholder': 'Full name'}),
            'phone':               forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. 081234567890'}),
            'email':               forms.EmailInput(attrs={**INPUT, 'placeholder': 'customer@email.com'}),
            'address':             forms.Textarea(attrs={**INPUT, 'rows': 2}),
            'business_name':       forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. Toko Sumber Rejeki / PT Sejahtera Abadi'}),
            'bank':                forms.Select(attrs=SELECT),
            'bank_account_number': forms.TextInput(attrs={**INPUT, 'placeholder': 'Account number (digits only)'}),
        }
        labels = {
            'bank':          'Bank Name',
            'business_name': 'UMKM / Office Name',
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only active banks are selectable — deactivated banks vanish from this list
        active_qs = Bank.objects.filter(is_active=True).order_by('name')

        # If editing a customer whose bank was since deactivated, still show it
        # (read-only context) so the form doesn't silently blank out their data.
        if self.instance and self.instance.pk and self.instance.bank_id:
            if not active_qs.filter(pk=self.instance.bank_id).exists():
                active_qs = active_qs | Bank.objects.filter(pk=self.instance.bank_id)

        self.fields['bank'].queryset     = active_qs
        self.fields['bank'].empty_label  = '— Select bank —'
        self.fields['bank'].required     = False

        # If editing a customer whose stored current_job doesn't match either
        # recognized business type (legacy free-text data), still surface it
        # as a selectable option so the form doesn't silently blank it out.
        if self.instance and self.instance.pk and self.instance.current_job:
            known_values = {v for v, _ in BUSINESS_TYPE_CHOICES}
            if self.instance.current_job not in known_values:
                self.fields['current_job'].choices = BUSINESS_TYPE_CHOICES + [
                    (self.instance.current_job, self.instance.current_job)
                ]

    def clean_phone(self):
        # Guard against dashes slipping through (e.g. pasted numbers) even
        # though the input already strips "-" live on the client side.
        phone = self.cleaned_data.get('phone', '')
        return phone.replace('-', '') if phone else phone


class LoanApplicationForm(forms.ModelForm):

    tenor = forms.TypedChoiceField(
        choices=TENOR_CHOICES,
        coerce=int,
        widget=forms.Select(attrs=SELECT),
        label='Tenor',
    )

    class Meta:
        model  = Loan
        fields = ['customer', 'loan_type', 'loan_amount', 'tenor']
        widgets = {
            'customer':       forms.Select(attrs=SELECT),
            'loan_type':      forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. Personal, UMKM'}),
            'loan_amount':    forms.NumberInput(attrs={**INPUT, 'placeholder': 'Loan amount in Rp'}),
        }

    def clean_customer(self):
        customer = self.cleaned_data.get('customer')

        if customer:
            # Block only unfinished loans. An old Active loan with all
            # installments already Paid should not prevent a new application.
            existing_loan = Loan.objects.filter(
                Q(status__in=[Loan.STATUS_PENDING, Loan.STATUS_APPROVED]) |
                Q(status=Loan.STATUS_ACTIVE, installments__status__in=[
                    Installment.STATUS_UNPAID,
                    Installment.STATUS_OVERDUE,
                ]) |
                Q(status=Loan.STATUS_ACTIVE, installments__isnull=True),
                customer=customer,
            ).distinct().first()

            if existing_loan:
                raise forms.ValidationError(
                    f"{customer.full_name} already has an unfinished loan "
                    f"({existing_loan.status}). They can apply again only after repayment is completed."
                )

        return customer

    def clean(self):
        cleaned_data = super().clean()
        customer = cleaned_data.get('customer')
        tenor    = cleaned_data.get('tenor')

        # Business rule: max tenor depends on the customer's business type,
        # set on their profile in Customer Management.
        #   - UMKM customers          -> max tenor 2 months
        #   - Office Worker customers -> max tenor 4 months
        if customer and tenor:
            max_tenor = get_max_tenor_for_business_type(customer.current_job)
            if tenor > max_tenor:
                self.add_error(
                    'tenor',
                    f"Maximum tenor for {customer.full_name} "
                    f"({customer.current_job or 'no business type set'}) is {max_tenor} month(s)."
                )

        return cleaned_data

    def save(self, commit=True):
        loan = super().save(commit=False)
        calc = calculate_installment_breakdown(loan.loan_amount, self.cleaned_data['tenor'])
        loan.interest_rate     = calc['interest_rate']
        loan.discount_amount   = calc['interest_total']
        loan.total_loan        = calc['total_loan']
        loan.remaining_balance = calc['total_loan']
        if commit:
            loan.save()
        return loan

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)

        blocked_customers = Loan.objects.filter(
            Q(status__in=[Loan.STATUS_PENDING, Loan.STATUS_APPROVED]) |
            Q(status=Loan.STATUS_ACTIVE, installments__status__in=[
                Installment.STATUS_UNPAID,
                Installment.STATUS_OVERDUE,
            ]) |
            Q(status=Loan.STATUS_ACTIVE, installments__isnull=True)
        ).distinct().values_list('customer_id', flat=True)

        if user is not None:
            self.fields['customer'].queryset = Customer.objects.filter(
                created_by=user
            ).exclude(
                customer_nik__in=blocked_customers
            ).order_by('full_name')
        else:
            self.fields['customer'].queryset = Customer.objects.exclude(
                customer_nik__in=blocked_customers
            ).order_by('full_name')

        self.fields['customer'].label_from_instance = lambda obj: (
            f"{obj.full_name} (NIK: {obj.customer_nik})"
        )


class DocumentUploadForm(forms.ModelForm):
    class Meta:
        model  = Document
        fields = ['loan', 'document_type', 'file_path']
        widgets = {
            'loan':          forms.Select(attrs=SELECT),
            'document_type': forms.Select(attrs=SELECT),
            'file_path':     forms.FileInput(attrs=FILE),
        }


class SurveyForm(forms.ModelForm):
    """Record field survey results for a loan application."""
    class Meta:
        model  = Survey
        fields = ['loan', 'business_condition', 'income_estimation',
                  'address_verified', 'notes']
        widgets = {
            'loan':               forms.Select(attrs=SELECT),
            'business_condition': forms.Textarea(attrs={**INPUT, 'rows': 3,
                                  'placeholder': 'Describe business condition observed during field visit'}),
            'income_estimation':  forms.NumberInput(attrs={**INPUT, 'placeholder': 'Estimated monthly income in Rp'}),
            'address_verified':   forms.CheckboxInput(),
            'notes':              forms.Textarea(attrs={**INPUT, 'rows': 2,
                                  'placeholder': 'Additional notes from field officer'}),
        }


class PaymentProofForm(forms.ModelForm):
    """
    Upload payment proof for an installment.
    `installment` choices are restricted by the view to installments
    belonging to customers the requesting marketing user is allowed to see.
    """
    class Meta:
        model  = Payment
        fields = ['installment', 'amount_paid', 'payment_proof']
        widgets = {
            'installment':  forms.Select(attrs=SELECT),
            'amount_paid':  forms.NumberInput(attrs={**INPUT, 'placeholder': 'Auto-filled from selected installment', 'readonly': 'readonly'}),
            'payment_proof':forms.FileInput(attrs=FILE),
        }

    def __init__(self, *args, installment_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        if installment_queryset is not None:
            self.fields['installment'].queryset = installment_queryset
        self.fields['amount_paid'].required = False
        # Each <option> carries data-customer / data-number so the template
        # can auto-display "Customer Name" and "Payment #N" on selection.
        self.fields['installment'].label_from_instance = (
            lambda inst: f'{inst.loan.customer.full_name} — Payment #{inst.installment_number} '
                         f'(Rp {inst.installment_amount:,.0f})'
        )
