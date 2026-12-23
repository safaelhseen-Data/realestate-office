from django import forms
from django.utils import timezone

from .models import (Agent, Campaign, Client, Integration, Lead, Lease, Owner, Payment, Property, Sale, Unit)


class BootstrapMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            w = field.widget
            if isinstance(w, forms.CheckboxInput):
                w.attrs["class"] = "form-check-input"
            elif isinstance(w, forms.Select):
                w.attrs["class"] = "form-select"
            else:
                w.attrs["class"] = "form-control"
            if isinstance(w, forms.DateInput):
                w.input_type = "date"
                w.format = "%Y-%m-%d"
            if isinstance(w, forms.Textarea):
                w.attrs["rows"] = 3


class DateField(forms.DateField):
    widget = forms.DateInput(format="%Y-%m-%d")


def _form(model, fields=None, exclude=None, date_fields=()):
    meta = type("Meta", (), {
        "model": model,
        **({"fields": fields} if fields else {"fields": "__all__"}),
        **({"exclude": exclude} if exclude else {}),
    })
    attrs = {"Meta": meta}
    for f in date_fields:
        attrs[f] = DateField(label=model._meta.get_field(f).verbose_name)
    return type(f"{model.__name__}Form", (BootstrapMixin, forms.ModelForm), attrs)


OwnerForm = _form(Owner)
ClientForm = _form(Client)
AgentForm = _form(Agent)
PropertyForm = _form(Property)


class UnitForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Unit
        exclude = ["status"]

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        if photo and hasattr(photo, "size") and photo.size > 5 * 1024 * 1024:
            raise forms.ValidationError("حجم الصورة أكبر من 5 ميجا")
        return photo



class LeaseForm(BootstrapMixin, forms.ModelForm):
    start_date = DateField(label="بداية العقد", initial=timezone.localdate)

    class Meta:
        model = Lease
        fields = [
            "unit", "tenant", "agent", "start_date", "months", "annual_rent",
            "frequency", "vat_applicable", "office_rate", "contract_ref", "notes",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # only units that are free (or the one this lease already holds)
        qs = Unit.objects.filter(purpose="rent", status="available")
        if self.instance.pk:
            qs = Unit.objects.filter(pk=self.instance.unit_id) | qs
        self.fields["unit"].queryset = qs.select_related("property")
        self.fields["tenant"].queryset = Client.objects.all()
        self.fields["agent"].queryset = Agent.objects.filter(active=True)

    def clean(self):
        data = super().clean()
        if data.get("months") is not None and data["months"] < 1:
            self.add_error("months", "المدة يجب أن تكون شهراً على الأقل")
        if data.get("annual_rent") is not None and data["annual_rent"] <= 0:
            self.add_error("annual_rent", "الإيجار يجب أن يكون أكبر من صفر")
        return data


class SaleForm(BootstrapMixin, forms.ModelForm):
    date = DateField(label="تاريخ البيع", initial=timezone.localdate)

    class Meta:
        model = Sale
        fields = ["unit", "buyer", "agent", "price", "date", "office_rate", "notes"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["unit"].queryset = Unit.objects.filter(purpose="sale", status="available").select_related("property")
        self.fields["agent"].queryset = Agent.objects.filter(active=True)

    def clean_price(self):
        price = self.cleaned_data["price"]
        if price <= 0:
            raise forms.ValidationError("السعر يجب أن يكون أكبر من صفر")
        return price


class PaymentForm(BootstrapMixin, forms.ModelForm):
    date = DateField(label="التاريخ", initial=timezone.localdate)

    class Meta:
        model = Payment
        fields = ["amount", "date", "method", "reference"]

    def __init__(self, *args, installment=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.installment = installment
        if installment is not None and not self.is_bound:
            self.fields["amount"].initial = installment.remaining

    def clean_amount(self):
        amount = self.cleaned_data["amount"]
        if amount <= 0:
            raise forms.ValidationError("المبلغ يجب أن يكون أكبر من صفر")
        if self.installment and amount > self.installment.remaining:
            raise forms.ValidationError(
                f"المبلغ أكبر من المتبقي على هذه الدفعة ({self.installment.remaining})"
            )
        return amount


class LeadForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Lead
        fields = ["name", "phone", "source", "unit", "status", "message", "notes"]


class IntegrationForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Integration
        fields = ["webhook_url", "public_base_url"]


class CampaignForm(BootstrapMixin, forms.ModelForm):
    class Meta:
        model = Campaign
        fields = ["name", "kind", "channel", "unit", "message_template", "window_days", "budget"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["unit"].queryset = Unit.objects.filter(status="available").select_related("property")
        self.fields["unit"].help_text = "مطلوبة في حملات الترويج"

    def clean(self):
        data = super().clean()
        kind, channel = data.get("kind"), data.get("channel")
        if kind and channel:
            if kind != "promo" and channel != "whatsapp":
                self.add_error("channel", "هذا النوع من الحملات يُرسل عبر واتساب فقط")
            if kind == "promo" and not data.get("unit"):
                self.add_error("unit", "اختاري الوحدة المراد الترويج لها")
            if data.get("budget") and data["budget"] < 0:
                self.add_error("budget", "الميزانية لا يمكن أن تكون سالبة")
        return data
