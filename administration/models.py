from decimal import Decimal

from django.conf import settings
from django.db import models


# ── Bank ──────────────────────────────────────────────────────────────────────
class Bank(models.Model):
    """
    Master list of banks available system-wide.
    Managed exclusively by Administration (Bank Management).
    Marketing selects from this list when registering a customer's bank account.
    Finance reads this when processing loan disbursement.
    """
    name       = models.CharField(max_length=100, unique=True)
    is_active  = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='banks_created',
        db_column='created_by',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'Bank'
        ordering = ['name']

    def __str__(self):
        return self.name


# ── Customer ──────────────────────────────────────────────────────────────────
class Customer(models.Model):
    """
    Exact schema from capstone Data Dictionary (Table: Customer):
      customer_nik        VARCHAR(20) PK
      full_name           VARCHAR(100)
      address             TEXT
      phone               VARCHAR(20)
      email               VARCHAR(100)
      current_job         VARCHAR(100)
      bank_account_number VARCHAR(30)
      created_by          INT FK → User.user_id
      created_at          DATETIME
    """
    customer_nik        = models.CharField(max_length=20, primary_key=True)
    full_name           = models.CharField(max_length=100)
    address             = models.TextField(blank=True)
    phone               = models.CharField(max_length=20, blank=True)
    email               = models.CharField(max_length=100, blank=True)
    current_job         = models.CharField(max_length=100, blank=True)
    bank                = models.ForeignKey(
        'administration.Bank',
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='customers',
        db_column='bank_id',
    )
    bank_account_number = models.CharField(max_length=30, blank=True)
    created_by          = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='customers_created',
        db_column='created_by',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Customer'

    def __str__(self):
        return f'{self.full_name} ({self.customer_nik})'

    @property
    def initials(self):
        parts = self.full_name.split()
        if len(parts) >= 2:
            return (parts[0][0] + parts[-1][0]).upper()
        return self.full_name[:2].upper()

    @property
    def avatar_color(self):
        colors = ['av-blue', 'av-green', 'av-amber', 'av-purple', 'av-rose', 'av-teal']
        return colors[hash(self.customer_nik) % len(colors)]


# ── Loan ──────────────────────────────────────────────────────────────────────
class Loan(models.Model):
    """
    Exact schema from capstone Data Dictionary (Table: Loan):
      loan_id           INT PK
      customer_nik      VARCHAR(20) FK → Customer
      loan_type         VARCHAR(50)
      loan_amount       DECIMAL(15,2)
      tenor             INT
      interest_rate     DECIMAL(5,2)
      discount_amount   DECIMAL(15,2)
      total_loan        DECIMAL(15,2)
      remaining_balance DECIMAL(15,2)
      status            ENUM(Pending, Approved, Rejected, Active, Completed)
      approved_by       INT FK → User
      approved_date     DATETIME
      created_at        DATETIME
    """
    STATUS_PENDING   = 'Pending'
    STATUS_APPROVED  = 'Approved'
    STATUS_REJECTED  = 'Rejected'
    STATUS_ACTIVE    = 'Active'
    STATUS_COMPLETED = 'Completed'

    STATUS_CHOICES = [
        (STATUS_PENDING,   'Pending Review'),
        (STATUS_APPROVED,  'Approved – Waiting Disbursement'),
        (STATUS_REJECTED,  'Rejected'),
        (STATUS_ACTIVE,    'Active Loan'),
        (STATUS_COMPLETED, 'Completed'),
    ]

    customer      = models.ForeignKey(
        Customer, on_delete=models.PROTECT,
        db_column='customer_nik', related_name='loans',
    )
    loan_type         = models.CharField(max_length=50, blank=True)
    loan_amount       = models.DecimalField(max_digits=15, decimal_places=2)
    tenor             = models.IntegerField(help_text='Loan duration in months')
    interest_rate     = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    discount_amount   = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    total_loan        = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    remaining_balance = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    status            = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    approved_by       = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='loans_approved',
        db_column='approved_by',
    )
    approved_date = models.DateTimeField(null=True, blank=True)
    review_notes  = models.TextField(blank=True)   # extra: notes from analyst
    created_at    = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Loan'
        ordering = ['-created_at']

    def __str__(self):
        return f'Loan #{self.pk} – {self.customer.full_name}'

    @property
    def application_id(self):
        return f'APP-{self.pk:04d}'

    def save(self, *args, **kwargs):
        # Business rule:
        # - Interest is fixed at 10% per month.
        # - Borrower repays principal only, so total_loan and remaining_balance use loan_amount.
        # - discount_amount stores the upfront interest deduction amount.
        if self.loan_amount and self.tenor:
            self.interest_rate = Decimal('10.00')
            self.discount_amount = (
                self.loan_amount * self.interest_rate / Decimal('100')
            )
            self.total_loan = self.loan_amount
            if not self.pk or not self.remaining_balance:
                self.remaining_balance = self.loan_amount
        super().save(*args, **kwargs)


# ── Document ──────────────────────────────────────────────────────────────────
class Document(models.Model):
    """
    Exact schema from capstone Data Dictionary (Table: Document):
      document_id   INT PK
      loan_id       INT FK → Loan
      document_type ENUM(KTP, business_photo, employee_id)
      file_path     VARCHAR(255)
      uploaded_at   DATETIME
    """
    DOCTYPE_KTP      = 'KTP'
    DOCTYPE_BUSINESS = 'business_photo'
    DOCTYPE_EMPLOYEE = 'employee_id'

    DOCTYPE_CHOICES = [
        (DOCTYPE_KTP,      'KTP / ID Card'),
        (DOCTYPE_BUSINESS, 'Business Photo'),
        (DOCTYPE_EMPLOYEE, 'Employee ID'),
    ]

    loan          = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='documents')
    document_type = models.CharField(max_length=20, choices=DOCTYPE_CHOICES)
    file_path     = models.FileField(upload_to='documents/', max_length=255)
    uploaded_at   = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Document'

    def __str__(self):
        return f'{self.get_document_type_display()} for Loan #{self.loan_id}'


# ── Survey ────────────────────────────────────────────────────────────────────
class Survey(models.Model):
    """
    Exact schema from capstone Data Dictionary (Table: Survey):
      survey_id          INT PK
      loan_id            INT FK → Loan (UNIQUE — 1:1 with Loan)
      business_condition TEXT
      income_estimation  DECIMAL(15,2)
      address_verified   BOOLEAN
      notes              TEXT
      created_by         INT FK → User
      created_at         DATETIME
    """
    loan               = models.OneToOneField(Loan, on_delete=models.CASCADE, related_name='survey')
    business_condition = models.TextField(blank=True)
    income_estimation  = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    address_verified   = models.BooleanField(default=False)
    notes              = models.TextField(blank=True)
    created_by         = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='surveys_created',
        db_column='created_by',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Survey'

    def __str__(self):
        return f'Survey for Loan #{self.loan_id}'


# ── Disbursement ──────────────────────────────────────────────────────────────
class Disbursement(models.Model):
    """
    Exact schema from capstone Data Dictionary (Table: Disbursement):
      disbursement_id   INT PK
      loan_id           INT FK → Loan (UNIQUE — 1:1 with Loan)
      disbursement_date DATE
      transfer_reference VARCHAR(100)
      confirmed_by      INT FK → User
    """
    loan               = models.OneToOneField(Loan, on_delete=models.CASCADE, related_name='disbursement')
    disbursement_date  = models.DateField(null=True, blank=True)
    transfer_reference = models.CharField(max_length=100, blank=True)
    confirmed_by       = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='disbursements_confirmed',
        db_column='confirmed_by',
    )

    class Meta:
        db_table = 'Disbursement'

    def __str__(self):
        return f'Disbursement for Loan #{self.loan_id}'


# ── Installment ───────────────────────────────────────────────────────────────
class Installment(models.Model):
    """
    Exact schema from capstone Data Dictionary (Table: Installment):
      installment_id     INT PK
      loan_id            INT FK → Loan
      installment_number INT
      due_date           DATE
      principal_amount   DECIMAL(15,2)
      interest_amount    DECIMAL(15,2)
      installment_amount DECIMAL(15,2)
      status             ENUM(Unpaid, Paid, Overdue)
    """
    STATUS_UNPAID  = 'Unpaid'
    STATUS_PAID    = 'Paid'
    STATUS_OVERDUE = 'Overdue'

    STATUS_CHOICES = [
        (STATUS_UNPAID,  'Unpaid'),
        (STATUS_PAID,    'Paid'),
        (STATUS_OVERDUE, 'Overdue'),
    ]

    loan               = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='installments')
    installment_number = models.IntegerField()
    due_date           = models.DateField()
    principal_amount   = models.DecimalField(max_digits=15, decimal_places=2)
    interest_amount    = models.DecimalField(max_digits=15, decimal_places=2)
    installment_amount = models.DecimalField(max_digits=15, decimal_places=2)
    status             = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_UNPAID)

    class Meta:
        db_table = 'Installment'
        ordering = ['installment_number']

    def __str__(self):
        return f'Installment #{self.installment_number} for Loan #{self.loan_id}'


# ── Payment ───────────────────────────────────────────────────────────────────
class Payment(models.Model):
    """
    Exact schema from capstone Data Dictionary (Table: Payment):
      payment_id     INT PK
      installment_id INT FK → Installment
      payment_date   DATETIME
      amount_paid    DECIMAL(15,2)
      payment_proof  VARCHAR(255)
      status         ENUM(Pending, Verified, Rejected)
      verified_by    INT FK → User
      verified_at    DATETIME
    """
    STATUS_PENDING  = 'Pending'
    STATUS_VERIFIED = 'Verified'
    STATUS_REJECTED = 'Rejected'

    STATUS_CHOICES = [
        (STATUS_PENDING,  'Pending'),
        (STATUS_VERIFIED, 'Verified'),
        (STATUS_REJECTED, 'Rejected'),
    ]

    installment   = models.ForeignKey(Installment, on_delete=models.CASCADE, related_name='payments')
    payment_date  = models.DateTimeField(auto_now_add=True)
    amount_paid   = models.DecimalField(max_digits=15, decimal_places=2)
    payment_proof = models.FileField(upload_to='payment_proofs/', max_length=255, blank=True, null=True)
    status        = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING)
    verified_by   = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='payments_verified',
        db_column='verified_by',
    )
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'Payment'

    def __str__(self):
        return f'Payment #{self.pk} for Installment #{self.installment_id}'


# ── Audit Log ─────────────────────────────────────────────────────────────────
class AuditLog(models.Model):
    """Central record of significant actions performed across LMS modules."""

    ACTION_CREATE = 'CREATE'
    ACTION_UPDATE = 'UPDATE'
    ACTION_APPROVE = 'APPROVE'
    ACTION_REJECT = 'REJECT'
    ACTION_ACTIVATE = 'ACTIVATE'
    ACTION_DEACTIVATE = 'DEACTIVATE'
    ACTION_DISBURSE = 'DISBURSE'
    ACTION_VERIFY = 'VERIFY'
    ACTION_COMPLETE = 'COMPLETE'
    ACTION_UPLOAD = 'UPLOAD'

    ACTION_CHOICES = [
        (ACTION_CREATE, 'Created'),
        (ACTION_UPDATE, 'Updated'),
        (ACTION_APPROVE, 'Approved'),
        (ACTION_REJECT, 'Rejected'),
        (ACTION_ACTIVATE, 'Activated'),
        (ACTION_DEACTIVATE, 'Deactivated'),
        (ACTION_DISBURSE, 'Disbursed'),
        (ACTION_VERIFY, 'Verified'),
        (ACTION_COMPLETE, 'Completed'),
        (ACTION_UPLOAD, 'Uploaded'),
    ]

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
    )
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    module = models.CharField(max_length=50)
    object_type = models.CharField(max_length=50, blank=True)
    object_id = models.CharField(max_length=100, blank=True)
    description = models.TextField()
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'AuditLog'
        ordering = ['-created_at']

    def __str__(self):
        actor_name = self.actor.username if self.actor else 'System'
        return f'{actor_name} — {self.action} — {self.module}'
