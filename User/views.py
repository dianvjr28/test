from django.contrib import messages
from django.contrib.auth import login, logout, authenticate, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.shortcuts import redirect, render

from .rbac import role_home_redirect


def login_view(request):
    if request.user.is_authenticated:
        return redirect(role_home_redirect(request.user))
    error = None
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        user = authenticate(request, username=username, password=password)
        if user:
            login(request, user)
            # RBAC: redirect each role to their home
            return redirect(request.GET.get('next') or role_home_redirect(user))
        error = 'Invalid username or password.'
    return render(request, 'login.html', {'error': error})


def logout_view(request):
    logout(request)
    return redirect('login')


@login_required
def profile(request):
    """
    Every user can view and edit their own profile (name, phone, address, email).
    Password change is handled separately.
    """
    from User.forms import ProfileForm
    form = ProfileForm(instance=request.user)

    if request.method == 'POST' and request.POST.get('action') == 'update_profile':
        form = ProfileForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, 'Profile updated successfully.')
            return redirect('profile')

    pw_form = PasswordChangeForm(request.user)
    if request.method == 'POST' and request.POST.get('action') == 'change_password':
        pw_form = PasswordChangeForm(request.user, request.POST)
        if pw_form.is_valid():
            user = pw_form.save()
            update_session_auth_hash(request, user)   # keeps user logged in
            messages.success(request, 'Password changed successfully.')
            return redirect('profile')

    return render(request, 'profile.html', {
        'form':    form,
        'pw_form': pw_form,
    })
