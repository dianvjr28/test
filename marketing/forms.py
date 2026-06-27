# marketing/forms.py
from decimal import Decimal

from django import forms
from django.db.models import Q
from administration.models import Bank, Customer, Document, Installment, Loan, Payment, Survey

INPUT  = {'class': 'form-input'}
SELECT = {'class': 'form-select'}
FILE   = {'class': 'form-input'}


TENOR_CHOICES = [
    (3,  '3 Months'),
    (6,  '6 Months'),
    (12, '12 Months'),
    (18, '18 Months'),
    (24, '24 Months'),
    (36, '36 Months'),
]

# Fixed loan rule: interest is deducted upfront during disbursement.
# Borrowers repay only the approved principal through installments.
FIXED_INTEREST_RATE = Decimal('10.00')


def get_interest_rate_for_tenor(tenor):
    """Return the fixed upfront interest rate (%) for any tenor."""
    return FIXED_INTEREST_RATE


def calculate_installment_breakdown(loan_amount, tenor):
    """
    Business rule:
    - Interest rate is fixed at 10% total for the loan.
    - Total upfront interest = loan_amount * 10%.
    - Finance deducts this interest during disbursement.
    - Borrower receives loan_amount - upfront_interest.
    - Borrower repays only the original loan_amount, split by tenor.
    - Installment interest_amount is 0 because interest was already deducted upfront.
    """
    loan_amount = Decimal(loan_amount)
    tenor       = int(tenor)
    rate        = FIXED_INTEREST_RATE

    interest_total = (loan_amount * rate / Decimal('100')).quantize(Decimal('1'))
    disbursed_amount     = (loan_amount - interest_total).quantize(Decimal('1'))
    principal_installment = (loan_amount / tenor).quantize(Decimal('1'))

    return {
        'interest_rate':         rate,
        'interest_total':        interest_total,
        'disbursed_amount':      disbursed_amount,
        'total_loan':            loan_amount,
        'principal_installment': principal_installment,
        'interest_installment':  Decimal('0'),
        'monthly_installment':   principal_installment,
    }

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

    class Meta:
        model  = Customer
        fields = ['customer_nik', 'full_name', 'phone', 'email',
                  'address', 'current_job', 'bank', 'bank_account_number']
        widgets = {
            'customer_nik':        forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. 3201234567890001'}),
            'full_name':           forms.TextInput(attrs={**INPUT, 'placeholder': 'Full name'}),
            'phone':               forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. 0812-3456-7890'}),
            'email':               forms.EmailInput(attrs={**INPUT, 'placeholder': 'customer@email.com'}),
            'address':             forms.Textarea(attrs={**INPUT, 'rows': 2}),
            'current_job':         forms.TextInput(attrs={**INPUT, 'placeholder': 'Occupation / business type'}),
            'bank':                forms.Select(attrs=SELECT),
            'bank_account_number': forms.TextInput(attrs={**INPUT, 'placeholder': 'Account number (digits only)'}),
        }
        labels = {
            'bank': 'Bank Name',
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
