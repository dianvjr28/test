from django import forms

from User.models import User

from .models import Bank

INPUT = {'class': 'form-input'}


class BankForm(forms.ModelForm):
    """
    Add / edit a bank in the master Bank list.
    Enforces case-insensitive uniqueness — cannot register the same bank twice,
    even if capitalization differs (e.g. "BCA" vs "bca").
    """

    class Meta:
        model  = Bank
        fields = ['name', 'is_active']
        widgets = {
            'name':      forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. Bank Central Asia (BCA)'}),
            'is_active': forms.CheckboxInput(),
        }

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        if not name:
            raise forms.ValidationError('Bank name is required.')

        # Case-insensitive duplicate check, excluding the current instance on edit
        qs = Bank.objects.filter(name__iexact=name)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(f'"{name}" is already registered. Bank names must be unique.')

        return name


class CustomerOwnershipTransferForm(forms.Form):
    """Administration-only form for reassigning a customer to Marketing."""

    marketing_officer = forms.ModelChoiceField(
        queryset=User.objects.none(),
        empty_label='Select Marketing Officer',
        widget=forms.Select(attrs={'class': 'form-select'}),
        label='New Marketing Officer',
    )
    transfer_reason = forms.CharField(
        required=False,
        max_length=300,
        widget=forms.Textarea(attrs={
            'class': 'form-textarea',
            'rows': 3,
            'placeholder': 'Optional reason for the reassignment...',
        }),
        label='Transfer Reason',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['marketing_officer'].queryset = (
            User.objects
            .filter(role='marketing', is_active=True)
            .order_by('first_name', 'last_name', 'username')
        )
