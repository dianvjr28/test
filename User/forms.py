from django import forms
from django.contrib.auth.forms import UserCreationForm
from .models import User

INPUT  = {'class': 'form-input'}
SELECT = {'class': 'form-select'}

STATUS_CHOICES = [('', '— Select status —'), ('true', 'Active'), ('false', 'Inactive')]


class UserCreateForm(UserCreationForm):
    # Override is_active as an explicit ChoiceField so it renders as a select
    is_active = forms.ChoiceField(
        choices=STATUS_CHOICES,
        widget=forms.Select(attrs=SELECT),
        initial='true',
    )

    class Meta:
        model  = User
        fields = ['first_name', 'last_name', 'username', 'email', 'phone', 'address', 'role', 'is_active']
        widgets = {
            'first_name': forms.TextInput(attrs={**INPUT, 'placeholder': 'First name'}),
            'last_name':  forms.TextInput(attrs={**INPUT, 'placeholder': 'Last name'}),
            'username':   forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. andi.p'}),
            'email':      forms.EmailInput(attrs={**INPUT, 'placeholder': 'e.g. andi@company.com'}),
            'phone':      forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. 0812-3456-7890'}),
            'address':    forms.Textarea(attrs={**INPUT, 'rows': 2, 'placeholder': 'Office or home address'}),
            'role':       forms.Select(attrs=SELECT),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in ('password1', 'password2'):
            self.fields[f].widget.attrs.update(INPUT)
        self.fields['password1'].help_text = 'Min. 8 characters.'
        self.fields['password2'].help_text = 'Repeat the same password.'
        self.fields['first_name'].required = True

    def clean_is_active(self):
        # Convert string 'true'/'false' back to boolean
        return self.cleaned_data['is_active'] == 'true'


class UserEditForm(forms.ModelForm):
    is_active = forms.ChoiceField(
        choices=STATUS_CHOICES,
        widget=forms.Select(attrs=SELECT),
    )

    class Meta:
        model  = User
        fields = ['first_name', 'last_name', 'username', 'email', 'phone', 'address', 'role', 'is_active']
        widgets = {
            'first_name': forms.TextInput(attrs={**INPUT, 'placeholder': 'First name'}),
            'last_name':  forms.TextInput(attrs={**INPUT, 'placeholder': 'Last name'}),
            'username':   forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. andi.p'}),
            'email':      forms.EmailInput(attrs={**INPUT, 'placeholder': 'e.g. andi@company.com'}),
            'phone':      forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. 0812-3456-7890'}),
            'address':    forms.Textarea(attrs={**INPUT, 'rows': 2, 'placeholder': 'Office or home address'}),
            'role':       forms.Select(attrs=SELECT),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['first_name'].required = True
        # Pre-select current is_active value
        if self.instance and self.instance.pk:
            self.fields['is_active'].initial = 'true' if self.instance.is_active else 'false'

    def clean_is_active(self):
        return self.cleaned_data['is_active'] == 'true'


class ProfileForm(forms.ModelForm):
    """Every user can edit their own profile — no role or password fields."""
    class Meta:
        model  = User
        fields = ['first_name', 'last_name', 'email', 'phone', 'address']
        widgets = {
            'first_name': forms.TextInput(attrs={**INPUT, 'placeholder': 'First name'}),
            'last_name':  forms.TextInput(attrs={**INPUT, 'placeholder': 'Last name'}),
            'email':      forms.EmailInput(attrs={**INPUT, 'placeholder': 'email@company.com'}),
            'phone':      forms.TextInput(attrs={**INPUT, 'placeholder': 'e.g. 0812-3456-7890'}),
            'address':    forms.Textarea(attrs={**INPUT, 'rows': 2, 'placeholder': 'Your address'}),
        }
