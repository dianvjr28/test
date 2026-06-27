from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """
    Exact schema from capstone Data Dictionary (Table: User):
      user_id    INT PK
      username   VARCHAR(50)
      password   VARCHAR(255)
      full_name  VARCHAR(100)
      email      VARCHAR(100)
      phone      VARCHAR(20)
      address    TEXT
      role       ENUM(Administration, Marketing, Finance, CEO)

    We extend AbstractUser so Django auth (login/sessions/request.user) works.
    AbstractUser already provides: id, username, password, first_name, last_name, email, is_active.
    We add: phone, address, role (and use get_full_name() for full_name).
    """

    ROLE_CHOICES = [
        ('administration', 'Administration'),
        ('marketing',      'Marketing'),
        ('finance',        'Finance'),
        ('ceo',            'CEO'),
    ]

    # email unique so no two accounts share an address
    email   = models.EmailField(unique=True)
    phone   = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)
    role    = models.CharField(max_length=20, choices=ROLE_CHOICES, default='marketing')

    def __str__(self):
        return self.get_full_name() or self.username

    @property
    def full_name(self):
        return self.get_full_name() or self.username

    @property
    def initials(self):
        parts = self.get_full_name().split()
        if len(parts) >= 2:
            return (parts[0][0] + parts[-1][0]).upper()
        return self.username[:2].upper()

    @property
    def avatar_color(self):
        colors = ['av-blue', 'av-green', 'av-amber', 'av-purple', 'av-rose', 'av-teal']
        return colors[(self.pk or 0) % len(colors)]

    def is_admin_analyst(self):
        return self.role == 'administration'
