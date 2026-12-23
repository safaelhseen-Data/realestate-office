import base64
import calendar
import io
from datetime import date, timezone as dt_timezone
from decimal import Decimal, ROUND_HALF_UP

import secrets

import qrcode
from django.conf import settings
from django.db import models, transaction
from django.utils import timezone

CENT = Decimal("0.01")


def q(value):
    """Round to 2 decimals (halves up) as Decimal."""
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def add_months(d, months):
    month_index = d.month - 1 + months
    year = d.year + month_index // 12
    month = month_index % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def vat_rate():
    return Decimal(str(settings.VAT_RATE))


# ---------------------------------------------------------------- people
class Owner(models.Model):
    name = models.CharField("الاسم", max_length=150)
    phone = models.CharField("الجوال", max_length=30, blank=True)
    national_id = models.CharField("رقم الهوية / السجل", max_length=30, blank=True)
    email = models.EmailField("البريد", blank=True)
    notes = models.TextField("ملاحظات", blank=True)

    class Meta:
        verbose_name = "مالك"
        verbose_name_plural = "الملاك"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Client(models.Model):
    KIND = [("tenant", "مستأجر"), ("buyer", "مشتري"), ("prospect", "مهتم")]
    name = models.CharField("الاسم", max_length=150)
    kind = models.CharField("النوع", max_length=10, choices=KIND, default="prospect")
    phone = models.CharField("الجوال", max_length=30, blank=True)
    national_id = models.CharField("رقم الهوية / الإقامة", max_length=30, blank=True)
    vat_number = models.CharField("الرقم الضريبي", max_length=20, blank=True)
    email = models.EmailField("البريد", blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "عميل"
        verbose_name_plural = "العملاء"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Agent(models.Model):
    name = models.CharField("الاسم", max_length=150)
    phone = models.CharField("الجوال", max_length=30, blank=True)
    default_share = models.DecimalField(
        "نسبة الوسيط من عمولة المكتب %", max_digits=5, decimal_places=2, default=Decimal("40")
    )
    active = models.BooleanField("نشط", default=True)

    class Meta:
        verbose_name = "وسيط"
        verbose_name_plural = "الوسطاء"
        ordering = ["name"]

    def __str__(self):
        return self.name


# ------------------------------------------------------------ properties
class Property(models.Model):
    TYPES = [
        ("building", "عمارة"), ("villa", "فيلا"), ("apartment", "شقة"),
        ("shop", "محل"), ("office", "مكتب"), ("land", "أرض"), ("warehouse", "مستودع"),
    ]
    title = models.CharField("اسم العقار", max_length=150)
    owner = models.ForeignKey(Owner, verbose_name="المالك", on_delete=models.PROTECT, related_name="properties")
    kind = models.CharField("النوع", max_length=12, choices=TYPES, default="building")
    city = models.CharField("المدينة", max_length=60, default="الرياض")
    district = models.CharField("الحي", max_length=80, blank=True)
    address = models.CharField("العنوان", max_length=200, blank=True)
    deed_number = models.CharField("رقم الصك", max_length=40, blank=True)
    notes = models.TextField("ملاحظات", blank=True)

    class Meta:
        verbose_name = "عقار"
        verbose_name_plural = "العقارات"
        ordering = ["title"]

    def __str__(self):
        return self.title


class Unit(models.Model):
    PURPOSE = [("rent", "للإيجار"), ("sale", "للبيع")]
    STATUS = [("available", "متاحة"), ("rented", "مؤجرة"), ("sold", "مباعة")]
    property = models.ForeignKey(Property, verbose_name="العقار", on_delete=models.CASCADE, related_name="units")
    number = models.CharField("رقم الوحدة", max_length=30)
    purpose = models.CharField("الغرض", max_length=5, choices=PURPOSE, default="rent")
    area = models.DecimalField("المساحة م²", max_digits=9, decimal_places=2, null=True, blank=True)
    bedrooms = models.PositiveSmallIntegerField("غرف النوم", default=0)
    bathrooms = models.PositiveSmallIntegerField("دورات المياه", default=0)
    annual_rent = models.DecimalField("الإيجار السنوي", max_digits=12, decimal_places=2, default=0)
    sale_price = models.DecimalField("سعر البيع", max_digits=14, decimal_places=2, default=0)
    status = models.CharField("الحالة", max_length=10, choices=STATUS, default="available")
    description = models.TextField("وصف", blank=True)
    photo = models.ImageField("صورة الوحدة (للإعلانات)", upload_to="units/", blank=True)

    class Meta:
        verbose_name = "وحدة"
        verbose_name_plural = "الوحدات"
        ordering = ["property__title", "number"]
        constraints = [models.UniqueConstraint(fields=["property", "number"], name="unique_unit_per_property")]

    def __str__(self):
        return f"{self.property.title} - {self.number}"


# ---------------------------------------------------------------- leases
class Lease(models.Model):
    FREQ = [(1, "شهري"), (3, "ربع سنوي"), (6, "نصف سنوي"), (12, "سنوي")]
    STATUS = [("active", "ساري"), ("ended", "منتهي"), ("cancelled", "ملغي")]

    unit = models.ForeignKey(Unit, verbose_name="الوحدة", on_delete=models.PROTECT, related_name="leases")
    tenant = models.ForeignKey(Client, verbose_name="المستأجر", on_delete=models.PROTECT, related_name="leases")
    agent = models.ForeignKey(Agent, verbose_name="الوسيط", on_delete=models.SET_NULL, null=True, blank=True)
    start_date = models.DateField("بداية العقد")
    months = models.PositiveSmallIntegerField("المدة بالأشهر", default=12)
    annual_rent = models.DecimalField("الإيجار السنوي", max_digits=12, decimal_places=2)
    frequency = models.PositiveSmallIntegerField("دورية السداد", choices=FREQ, default=3)
    vat_applicable = models.BooleanField("يخضع لضريبة القيمة المضافة (تجاري)", default=False)
    office_rate = models.DecimalField("عمولة المكتب % من الإيجار السنوي", max_digits=5, decimal_places=2, default=Decimal("2.5"))
    status = models.CharField("الحالة", max_length=10, choices=STATUS, default="active")
    contract_ref = models.CharField("رقم العقد (إيجار)", max_length=40, blank=True)
    notes = models.TextField("ملاحظات", blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "عقد إيجار"
        verbose_name_plural = "عقود الإيجار"
        ordering = ["-start_date"]

    def __str__(self):
        return f"عقد #{self.pk} - {self.unit}"

    @property
    def end_date(self):
        return add_months(self.start_date, self.months)

    @property
    def total_rent(self):
        return q(self.annual_rent * Decimal(self.months) / Decimal(12))

    @property
    def total_paid(self):
        return sum((i.paid for i in self.installments.all()), Decimal("0"))

    @property
    def total_due(self):
        return sum((i.total_due for i in self.installments.all()), Decimal("0"))

    @property
    def balance(self):
        return self.total_due - self.total_paid

    @transaction.atomic
    def generate_installments(self):
        """(Re)build the schedule. Refuses if any payment was already recorded."""
        if Payment.objects.filter(installment__lease=self).exists():
            raise ValueError("لا يمكن إعادة جدولة عقد عليه دفعات مسجلة")
        self.installments.all().delete()
        step = self.frequency
        count = max(1, -(-self.months // step))  # ceil
        total = self.total_rent
        base = q(total / count)
        remaining = total
        for n in range(count):
            amount = base if n < count - 1 else q(remaining)
            remaining -= amount
            vat = q(amount * vat_rate()) if self.vat_applicable else Decimal("0.00")
            Installment.objects.create(
                lease=self, number=n + 1,
                due_date=add_months(self.start_date, n * step),
                amount=amount, vat_amount=vat,
            )

    @transaction.atomic
    def create_commission(self):
        if hasattr(self, "commission"):
            return self.commission
        agent = self.agent
        return Commission.objects.create(
            kind="lease", lease=self, agent=agent,
            base_amount=self.annual_rent, office_rate=self.office_rate,
            agent_share=agent.default_share if agent else Decimal("0"),
            description=f"عمولة تأجير {self.unit}",
            customer_name=self.unit.property.owner.name,
        )


class Installment(models.Model):
    lease = models.ForeignKey(Lease, on_delete=models.CASCADE, related_name="installments")
    number = models.PositiveSmallIntegerField("رقم الدفعة")
    due_date = models.DateField("تاريخ الاستحقاق")
    amount = models.DecimalField("المبلغ", max_digits=12, decimal_places=2)
    vat_amount = models.DecimalField("الضريبة", max_digits=12, decimal_places=2, default=0)

    class Meta:
        verbose_name = "دفعة"
        verbose_name_plural = "الدفعات"
        ordering = ["lease_id", "number"]

    def __str__(self):
        return f"{self.lease} / دفعة {self.number}"

    @property
    def total_due(self):
        return self.amount + self.vat_amount

    @property
    def paid(self):
        return sum((p.amount for p in self.payments.all()), Decimal("0"))

    @property
    def remaining(self):
        return self.total_due - self.paid

    @property
    def status(self):
        if self.remaining <= 0:
            return "paid"
        if self.due_date < timezone.localdate():
            return "overdue"
        return "partial" if self.paid > 0 else "pending"

    @property
    def status_label(self):
        return {"paid": "مسددة", "overdue": "متأخرة", "partial": "جزئية", "pending": "قادمة"}[self.status]


class Payment(models.Model):
    METHODS = [("cash", "نقداً"), ("transfer", "تحويل بنكي"), ("cheque", "شيك"), ("mada", "مدى / بطاقة")]
    installment = models.ForeignKey(Installment, verbose_name="الدفعة", on_delete=models.CASCADE, related_name="payments")
    amount = models.DecimalField("المبلغ", max_digits=12, decimal_places=2)
    date = models.DateField("التاريخ", default=timezone.localdate)
    method = models.CharField("طريقة الدفع", max_length=10, choices=METHODS, default="transfer")
    reference = models.CharField("مرجع / رقم شيك", max_length=60, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "دفعة مستلمة"
        verbose_name_plural = "الدفعات المستلمة"
        ordering = ["-date", "-id"]

    @property
    def receipt_no(self):
        return f"RC-{self.pk:06d}"

    def __str__(self):
        return self.receipt_no


# ----------------------------------------------------------------- sales
class Sale(models.Model):
    unit = models.OneToOneField(Unit, verbose_name="الوحدة", on_delete=models.PROTECT, related_name="sale")
    buyer = models.ForeignKey(Client, verbose_name="المشتري", on_delete=models.PROTECT, related_name="purchases")
    agent = models.ForeignKey(Agent, verbose_name="الوسيط", on_delete=models.SET_NULL, null=True, blank=True)
    price = models.DecimalField("سعر البيع", max_digits=14, decimal_places=2)
    date = models.DateField("تاريخ البيع", default=timezone.localdate)
    office_rate = models.DecimalField("عمولة المكتب % من السعر", max_digits=5, decimal_places=2, default=Decimal("2.5"))
    notes = models.TextField("ملاحظات", blank=True)

    class Meta:
        verbose_name = "عملية بيع"
        verbose_name_plural = "المبيعات"
        ordering = ["-date"]

    def __str__(self):
        return f"بيع {self.unit}"

    @transaction.atomic
    def create_commission(self):
        if hasattr(self, "commission"):
            return self.commission
        return Commission.objects.create(
            kind="sale", sale=self, agent=self.agent,
            base_amount=self.price, office_rate=self.office_rate,
            agent_share=self.agent.default_share if self.agent else Decimal("0"),
            description=f"عمولة بيع {self.unit}",
            customer_name=self.unit.property.owner.name,
        )


# ----------------------------------------------------------- commissions
class Commission(models.Model):
    KIND = [("lease", "تأجير"), ("sale", "بيع")]
    kind = models.CharField("النوع", max_length=5, choices=KIND)
    lease = models.OneToOneField(Lease, null=True, blank=True, on_delete=models.CASCADE, related_name="commission")
    sale = models.OneToOneField(Sale, null=True, blank=True, on_delete=models.CASCADE, related_name="commission")
    agent = models.ForeignKey(Agent, verbose_name="الوسيط", null=True, blank=True, on_delete=models.SET_NULL)
    description = models.CharField("البيان", max_length=200)
    customer_name = models.CharField("العميل (يُصدر له الفاتورة)", max_length=150)
    base_amount = models.DecimalField("المبلغ الأساسي", max_digits=14, decimal_places=2)
    office_rate = models.DecimalField("نسبة المكتب %", max_digits=5, decimal_places=2)
    office_amount = models.DecimalField("عمولة المكتب (قبل الضريبة)", max_digits=12, decimal_places=2, editable=False, default=0)
    agent_share = models.DecimalField("نسبة الوسيط من العمولة %", max_digits=5, decimal_places=2, default=0)
    agent_amount = models.DecimalField("مستحق الوسيط", max_digits=12, decimal_places=2, editable=False, default=0)
    agent_paid = models.BooleanField("تم صرف الوسيط", default=False)
    agent_paid_date = models.DateField("تاريخ الصرف", null=True, blank=True)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "عمولة"
        verbose_name_plural = "العمولات"
        ordering = ["-created"]

    def save(self, *args, **kwargs):
        self.office_amount = q(self.base_amount * self.office_rate / Decimal(100))
        self.agent_amount = q(self.office_amount * self.agent_share / Decimal(100)) if self.agent_id else Decimal("0.00")
        super().save(*args, **kwargs)

    @property
    def net_to_office(self):
        return self.office_amount - self.agent_amount

    def __str__(self):
        return self.description


# -------------------------------------------------------------- invoices
def tlv(tag, value):
    raw = value.encode("utf-8")
    return bytes([tag, len(raw)]) + raw


class Invoice(models.Model):
    """Simplified tax invoice for the office's commission, with ZATCA phase-1 QR."""
    commission = models.OneToOneField(Commission, on_delete=models.PROTECT, related_name="invoice")
    issued_at = models.DateTimeField("تاريخ الإصدار", default=timezone.now)
    customer_name = models.CharField("العميل", max_length=150)
    customer_vat = models.CharField("الرقم الضريبي للعميل", max_length=20, blank=True)
    description = models.CharField("البيان", max_length=200)
    subtotal = models.DecimalField("الإجمالي قبل الضريبة", max_digits=12, decimal_places=2)
    vat_amount = models.DecimalField("الضريبة", max_digits=12, decimal_places=2)
    total = models.DecimalField("الإجمالي شامل الضريبة", max_digits=12, decimal_places=2)

    class Meta:
        verbose_name = "فاتورة"
        verbose_name_plural = "الفواتير"
        ordering = ["-issued_at"]

    @classmethod
    def issue_for(cls, commission, customer_vat=""):
        sub = commission.office_amount
        vat = q(sub * vat_rate())
        return cls.objects.create(
            commission=commission, customer_name=commission.customer_name,
            customer_vat=customer_vat, description=commission.description,
            subtotal=sub, vat_amount=vat, total=sub + vat,
        )

    @property
    def number(self):
        return f"INV-{self.pk:06d}"

    def qr_payload(self):
        """Base64 TLV: seller, VAT no., ISO timestamp, total, VAT (ZATCA)."""
        ts = self.issued_at.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        data = (
            tlv(1, settings.OFFICE_NAME)
            + tlv(2, settings.OFFICE_VAT_NUMBER)
            + tlv(3, ts)
            + tlv(4, f"{self.total:.2f}")
            + tlv(5, f"{self.vat_amount:.2f}")
        )
        return base64.b64encode(data).decode()

    def qr_data_uri(self):
        img = qrcode.make(self.qr_payload(), box_size=4, border=1)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()

    def __str__(self):
        return self.number


# ------------------------------------------------- n8n / campaigns / leads
class Integration(models.Model):
    """Single-row settings for the n8n connection."""
    webhook_url = models.URLField("رابط Webhook في n8n", blank=True, max_length=500)
    public_base_url = models.URLField(
        "عنوان هذا البرنامج كما يراه n8n", max_length=200, default="http://127.0.0.1:8000",
        help_text="لو n8n على نفس الجهاز اتركيه كما هو. لو n8n على سيرفر آخر فلازم عنوان يوصل له.")
    secret = models.CharField(max_length=64, editable=False)

    class Meta:
        verbose_name = "إعداد الربط"
        verbose_name_plural = "إعدادات الربط"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1, defaults={"secret": secrets.token_urlsafe(32)})
        return obj

    def regenerate_secret(self):
        self.secret = secrets.token_urlsafe(32)
        self.save(update_fields=["secret"])

    @property
    def configured(self):
        return bool(self.webhook_url)


class Lead(models.Model):
    SOURCES = [("whatsapp", "واتساب"), ("meta", "ميتا (إنستغرام/فيسبوك)"), ("snap", "سناب شات"),
               ("tiktok", "تيك توك"), ("manual", "إدخال يدوي")]
    STATUS = [("new", "جديد"), ("contacted", "تم التواصل"), ("visiting", "موعد معاينة"),
              ("won", "تم التعاقد"), ("lost", "غير مهتم")]
    name = models.CharField("الاسم", max_length=150)
    phone = models.CharField("الجوال", max_length=30, blank=True)
    source = models.CharField("المصدر", max_length=10, choices=SOURCES, default="manual")
    unit = models.ForeignKey(Unit, verbose_name="الوحدة المهتم بها", null=True, blank=True,
                             on_delete=models.SET_NULL, related_name="leads")
    campaign = models.ForeignKey("Campaign", verbose_name="الحملة", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="leads")
    status = models.CharField("الحالة", max_length=10, choices=STATUS, default="new")
    message = models.TextField("رسالة العميل", blank=True)
    notes = models.TextField("ملاحظات المكتب", blank=True)
    client = models.ForeignKey(Client, verbose_name="سجل العميل", null=True, blank=True,
                               on_delete=models.SET_NULL, related_name="leads")
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "عميل مهتم"
        verbose_name_plural = "العملاء المهتمون"
        ordering = ["-created"]

    def __str__(self):
        return self.name

    def convert_to_client(self):
        if self.client_id:
            return self.client
        c = Client.objects.create(name=self.name, phone=self.phone, kind="prospect",
                                  notes=f"من حملة/مصدر: {self.get_source_display()}")
        self.client = c
        self.save(update_fields=["client"])
        return c


class Campaign(models.Model):
    KINDS = [("promo", "ترويج وحدة متاحة"), ("rent_reminder", "تذكير بالإيجار"),
             ("renewal", "تجديد العقود"), ("leads_followup", "متابعة العملاء المهتمين")]
    CHANNELS = [("whatsapp", "واتساب"), ("meta", "إعلان ميتا"), ("snap", "إعلان سناب شات"),
                ("tiktok", "إعلان تيك توك")]
    STATUS = [("draft", "مسودة"), ("sending", "جاري الإرسال"), ("sent", "أُرسلت إلى n8n"),
              ("done", "اكتملت"), ("failed", "فشل الإرسال")]
    DEFAULT_WINDOW = {"promo": None, "rent_reminder": 5, "renewal": 60, "leads_followup": 2}

    name = models.CharField("اسم الحملة", max_length=150)
    kind = models.CharField("النوع", max_length=15, choices=KINDS)
    channel = models.CharField("القناة", max_length=10, choices=CHANNELS, default="whatsapp")
    unit = models.ForeignKey(Unit, verbose_name="الوحدة", null=True, blank=True, on_delete=models.SET_NULL)
    message_template = models.TextField(
        "نص الرسالة / الإعلان", blank=True,
        help_text="اتركيه فارغاً لاستخدام النص الافتراضي. المتغيرات: {name} {unit} {amount} {due_date} {end_date} {price} {district} {city} {area} {bedrooms} {office}")
    window_days = models.PositiveSmallIntegerField(
        "عدد الأيام", null=True, blank=True,
        help_text="تذكير الإيجار: قبل الاستحقاق بكم يوم (تشمل المتأخر). التجديد: قبل انتهاء العقد بكم يوم. المتابعة: مضى على تسجيل العميل كم يوم.")
    budget = models.DecimalField("ميزانية الإعلان (ريال)", max_digits=10, decimal_places=2, default=0)
    status = models.CharField("الحالة", max_length=10, choices=STATUS, default="draft")
    recipients_count = models.PositiveIntegerField("عدد المستلمين", default=0)
    sent_count = models.PositiveIntegerField("تم إرسالها", default=0)
    failed_count = models.PositiveIntegerField("فشلت", default=0)
    response_note = models.CharField("ملاحظة النظام", max_length=500, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "حملة"
        verbose_name_plural = "الحملات"
        ordering = ["-created"]

    def __str__(self):
        return self.name

    @property
    def effective_window(self):
        return self.window_days if self.window_days is not None else self.DEFAULT_WINDOW[self.kind]

    @property
    def is_ad(self):
        return self.channel != "whatsapp"

    @property
    def can_send(self):
        return self.status in ("draft", "failed")
