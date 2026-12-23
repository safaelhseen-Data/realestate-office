import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.views.generic import ListView

from . import forms
from .campaigns import build_payload, build_recipients, template_for
from .models import Campaign, Integration, Lead, Unit
from .n8n import MAX_BODY, normalize_phone, post_to_n8n, verify_signature

OPEN_LEAD = ("new", "contacted", "visiting")


# ----------------------------------------------------------------- campaigns
class CampaignList(LoginRequiredMixin, ListView):
    model = Campaign
    template_name = "office/campaign_list.html"
    paginate_by = 25


@login_required
def campaign_add(request):
    form = forms.CampaignForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        c = form.save()
        messages.success(request, "تم إنشاء الحملة. راجعي المعاينة ثم أرسليها.")
        return redirect("campaign_detail", pk=c.pk)
    return render(request, "office/form.html", {"form": form, "title": "حملة جديدة",
                                                "back": reverse("campaign_list")})


@login_required
def campaign_detail(request, pk):
    c = get_object_or_404(Campaign.objects.select_related("unit__property"), pk=pk)
    recipients, skipped = build_recipients(c) if c.can_send else ([], 0)
    return render(request, "office/campaign_detail.html", {
        "c": c, "recipients": recipients[:10], "recipients_total": len(recipients),
        "skipped": skipped, "template": template_for(c),
        "integration": Integration.get(), "leads": c.leads.all()[:20],
    })


@login_required
@require_POST
def campaign_delete(request, pk):
    c = get_object_or_404(Campaign, pk=pk)
    if c.status == "sending":
        messages.error(request, "لا يمكن حذف حملة قيد الإرسال")
    else:
        c.delete()
        messages.success(request, "تم حذف الحملة")
    return redirect("campaign_list")


@login_required
@require_POST
def campaign_send(request, pk):
    c = get_object_or_404(Campaign.objects.select_related("unit__property"), pk=pk)
    integ = Integration.get()
    if not integ.configured:
        messages.error(request, "أدخلي رابط Webhook أولاً من صفحة «ربط n8n».")
        return redirect("integration")
    if c.kind == "promo" and c.unit and c.unit.status != "available":
        messages.error(request, "الوحدة لم تعد متاحة")
        return redirect("campaign_detail", pk=pk)

    recipients, _ = build_recipients(c)
    if not c.is_ad and not recipients:
        messages.error(request, "لا يوجد مستلمون مطابقون لهذه الحملة حالياً.")
        return redirect("campaign_detail", pk=pk)

    # claim atomically so a double click can't send twice
    claimed = Campaign.objects.filter(pk=pk, status__in=("draft", "failed")).update(status="sending")
    if not claimed:
        messages.error(request, "هذه الحملة أُرسلت من قبل.")
        return redirect("campaign_detail", pk=pk)

    ok, note = post_to_n8n(integ.webhook_url, integ.secret, build_payload(c, integ, recipients))
    Campaign.objects.filter(pk=pk).update(recipients_count=len(recipients), sent_at=timezone.now() if ok else None)
    # n8n may already have called back (status "done") before we got here: don't overwrite that.
    Campaign.objects.filter(pk=pk, status="sending").update(
        status="sent" if ok else "failed", response_note=note[:500])
    if ok:
        messages.success(request, f"تم تسليم الحملة إلى n8n ({len(recipients)} مستلم). سيبدأ n8n التنفيذ.")
    else:
        messages.error(request, f"فشل الإرسال: {note}")
    return redirect("campaign_detail", pk=pk)


# ---------------------------------------------------------------------- leads
@login_required
def lead_list(request):
    qs = Lead.objects.select_related("unit__property", "campaign")
    status = request.GET.get("status")
    if status:
        qs = qs.filter(status=status)
    term = request.GET.get("q", "").strip()
    if term:
        from django.db.models import Q
        qs = qs.filter(Q(name__icontains=term) | Q(phone__icontains=term))
    return render(request, "office/lead_list.html", {
        "leads": qs[:200], "status": status, "q": term, "statuses": Lead.STATUS})


@login_required
def lead_form(request, pk=None):
    lead = get_object_or_404(Lead, pk=pk) if pk else None
    form = forms.LeadForm(request.POST or None, instance=lead)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "تم الحفظ")
        return redirect("lead_list")
    return render(request, "office/form.html", {
        "form": form, "title": "تعديل عميل مهتم" if lead else "عميل مهتم جديد", "back": reverse("lead_list")})


@login_required
@require_POST
def lead_convert(request, pk):
    lead = get_object_or_404(Lead, pk=pk)
    lead.convert_to_client()
    messages.success(request, f"تم إنشاء سجل عميل لـ {lead.name}")
    return redirect("lead_list")


@login_required
@require_POST
def lead_delete(request, pk):
    get_object_or_404(Lead, pk=pk).delete()
    messages.success(request, "تم الحذف")
    return redirect("lead_list")


# ---------------------------------------------------------- integration page
@login_required
def integration(request):
    integ = Integration.get()
    form = forms.IntegrationForm(request.POST or None, instance=integ)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "تم حفظ إعدادات الربط")
        return redirect("integration")
    base = integ.public_base_url.rstrip("/")
    return render(request, "office/integration.html", {
        "form": form, "integ": integ,
        "lead_url": base + reverse("api_lead"), "result_url": base + reverse("api_campaign_result")})


@login_required
@require_POST
def integration_test(request):
    integ = Integration.get()
    if not integ.configured:
        messages.error(request, "أدخلي رابط Webhook أولاً.")
    else:
        ok, note = post_to_n8n(integ.webhook_url, integ.secret, {
            "event": "ping", "sent_at": timezone.now().isoformat()}, timeout=10)
        (messages.success if ok else messages.error)(
            request, "نجح الاتصال بـ n8n ✔" if ok else f"فشل الاتصال: {note}")
    return redirect("integration")


@login_required
@require_POST
def integration_regen(request):
    Integration.get().regenerate_secret()
    messages.success(request, "تم توليد مفتاح جديد. حدّثيه في n8n وإلا سيرفض n8n الطلبات.")
    return redirect("integration")


# ------------------------------------------------------- incoming API (n8n)
def _read_signed_json(request):
    """Return (data, error_response). Requires a valid X-Signature over the raw body."""
    body = request.body
    if len(body) > MAX_BODY:
        return None, JsonResponse({"error": "payload too large"}, status=413)
    if not verify_signature(Integration.get().secret, body, request.headers.get("X-Signature", "")):
        return None, JsonResponse({"error": "invalid signature"}, status=403)
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, JsonResponse({"error": "invalid json"}, status=400)
    if not isinstance(data, dict):
        return None, JsonResponse({"error": "json object expected"}, status=400)
    return data, None


def _int(value, default=0):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


@csrf_exempt
@require_POST
def api_lead(request):
    data, err = _read_signed_json(request)
    if err:
        return err
    name = str(data.get("name") or "").strip()[:150]
    if not name:
        return JsonResponse({"error": "name is required"}, status=400)
    phone = normalize_phone(str(data.get("phone") or "")) or str(data.get("phone") or "")[:30]
    source = data.get("source") if data.get("source") in dict(Lead.SOURCES) else "manual"
    message = str(data.get("message") or "")[:2000]
    unit = Unit.objects.filter(pk=_int(data.get("unit_id"), None)).first() if data.get("unit_id") else None
    campaign = Campaign.objects.filter(pk=_int(data.get("campaign_id"), None)).first() if data.get("campaign_id") else None

    with transaction.atomic():
        existing = None
        if phone:
            existing = Lead.objects.filter(phone=phone, status__in=OPEN_LEAD).first()
        if existing:
            if message:
                existing.notes = (existing.notes + "\n" if existing.notes else "") + \
                    f"[{timezone.localtime():%Y-%m-%d %H:%M}] {message}"[:1000]
                existing.save(update_fields=["notes"])
            return JsonResponse({"id": existing.pk, "created": False})
        lead = Lead.objects.create(name=name, phone=phone, source=source, message=message,
                                   unit=unit, campaign=campaign)
    return JsonResponse({"id": lead.pk, "created": True}, status=201)


@csrf_exempt
@require_POST
def api_campaign_result(request):
    data, err = _read_signed_json(request)
    if err:
        return err
    c = Campaign.objects.filter(pk=_int(data.get("campaign_id"), -1)).first()
    if c is None:
        return JsonResponse({"error": "campaign not found"}, status=404)
    if c.status == "draft":
        return JsonResponse({"error": "campaign was not sent"}, status=409)
    c.sent_count = _int(data.get("sent"))
    c.failed_count = _int(data.get("failed"))
    c.status = "done"
    note = str(data.get("note") or "")[:500]
    if note:
        c.response_note = note
    c.save(update_fields=["sent_count", "failed_count", "status", "response_note"])
    return JsonResponse({"ok": True})
