"""Build campaign audiences and the payload sent to n8n."""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from .models import Campaign, Client, Lead, Lease
from .n8n import normalize_phone, render

DEFAULT_TEMPLATES = {
    "promo": ("🏠 {unit} متاح الآن في {district}، {city}\n"
              "المساحة {area} م² - {bedrooms} غرف\nالسعر: {price} ريال\n"
              "للمعاينة والتواصل: {office}"),
    "rent_reminder": ("السلام عليكم {name}،\nنذكّركم بأن دفعة إيجار {unit} بمبلغ {amount} ريال "
                      "مستحقة بتاريخ {due_date}.\nشاكرين تعاونكم، {office}"),
    "renewal": ("السلام عليكم {name}،\nعقد إيجار {unit} ينتهي بتاريخ {end_date}. "
                "نود التواصل معكم بخصوص التجديد.\n{office}"),
    "leads_followup": ("السلام عليكم {name}،\nشكراً لتواصلكم مع {office}. "
                       "هل ما زلتم مهتمين بالعقار؟ يسعدنا خدمتكم."),
}


def money(v):
    return f"{Decimal(v):,.2f}"


def unit_vars(unit):
    if unit is None:
        return {}
    price = unit.sale_price if unit.purpose == "sale" else unit.annual_rent
    return {
        "unit": str(unit), "district": unit.property.district or "", "city": unit.property.city,
        "area": f"{unit.area:g}" if unit.area is not None else "-", "bedrooms": unit.bedrooms,
        "price": money(price),
    }


def template_for(campaign):
    return campaign.message_template.strip() or DEFAULT_TEMPLATES[campaign.kind]


def build_recipients(campaign):
    """Return (recipients, skipped). Each recipient: {name, phone, message}.
    `skipped` counts people left out because they have no valid Saudi mobile."""
    today = timezone.localdate()
    window = campaign.effective_window
    base = {"office": settings.OFFICE_NAME}
    people = []   # (name, raw_phone, variables)

    if campaign.kind == "promo":
        if campaign.is_ad or campaign.unit is None:
            return [], 0
        uv = {**base, **unit_vars(campaign.unit)}
        for c in Client.objects.filter(kind="prospect"):
            people.append((c.name, c.phone, {**uv, "name": c.name}))
        for l in Lead.objects.filter(status__in=("new", "contacted")):
            people.append((l.name, l.phone, {**uv, "name": l.name}))

    elif campaign.kind == "rent_reminder":
        leases = (Lease.objects.filter(status="active")
                  .select_related("tenant", "unit__property").prefetch_related("installments__payments"))
        for lease in leases:
            due = [i for i in lease.installments.all()
                   if i.remaining > 0 and i.due_date <= today + timedelta(days=window)]
            if not due:
                continue
            people.append((lease.tenant.name, lease.tenant.phone, {
                **base, **unit_vars(lease.unit), "name": lease.tenant.name,
                "amount": money(sum((i.remaining for i in due), Decimal("0"))),
                "due_date": min(i.due_date for i in due).strftime("%Y-%m-%d")}))

    elif campaign.kind == "renewal":
        leases = Lease.objects.filter(status="active").select_related("tenant", "unit__property")
        for lease in leases:
            if today <= lease.end_date <= today + timedelta(days=window):
                people.append((lease.tenant.name, lease.tenant.phone, {
                    **base, **unit_vars(lease.unit), "name": lease.tenant.name,
                    "end_date": lease.end_date.strftime("%Y-%m-%d")}))

    elif campaign.kind == "leads_followup":
        cutoff = timezone.now() - timedelta(days=window)
        for l in Lead.objects.filter(status="new", created__lte=cutoff).select_related("unit__property"):
            people.append((l.name, l.phone, {**base, **unit_vars(l.unit), "name": l.name}))

    template = template_for(campaign)
    out, seen, skipped = [], set(), 0
    for name, raw, values in people:
        phone = normalize_phone(raw)
        if not phone:
            skipped += 1
            continue
        message = render(template, values)
        if (phone, message) in seen:
            continue
        seen.add((phone, message))
        out.append({"name": name, "phone": phone, "message": message})
    return out, skipped


def build_payload(campaign, integration, recipients):
    base = integration.public_base_url.rstrip("/")
    unit = campaign.unit
    unit_info = None
    if unit is not None:
        unit_info = {**unit_vars(unit), "id": unit.pk, "purpose": unit.purpose,
                     "description": unit.description,
                     "image_url": (base + unit.photo.url) if unit.photo else ""}
    payload = {
        "event": "campaign.send",
        "campaign": {"id": campaign.pk, "name": campaign.name, "kind": campaign.kind,
                     "channel": campaign.channel, "budget": str(campaign.budget)},
        "unit": unit_info,
        "recipients": recipients,
        "callback_url": base + reverse("api_campaign_result"),
        "lead_url": base + reverse("api_lead"),
    }
    if campaign.is_ad:
        payload["ad"] = {"text": render(template_for(campaign), {**{"office": settings.OFFICE_NAME},
                                                                  **unit_vars(unit)}),
                         "image_url": unit_info["image_url"] if unit_info else ""}
    return payload
