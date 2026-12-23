from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.db.models import Count, ProtectedError, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.utils import timezone
from django.views import View
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, ListView, UpdateView

from . import forms
from .models import (Agent, Client, Commission, Installment, Invoice, Lease,
                     Owner, Payment, Property, Sale, Unit)


# ------------------------------------------------------------- generic CRUD
class CrudList(LoginRequiredMixin, ListView):
    template_name = "office/list.html"
    paginate_by = 25
    title = ""
    columns = []          # [(label, "attr__path")]
    url_prefix = ""       # e.g. "owner" -> owner_add / owner_edit / owner_delete
    search_fields = ()
    can_add = True

    def get_queryset(self):
        qs = super().get_queryset()
        term = self.request.GET.get("q", "").strip()
        if term and self.search_fields:
            from django.db.models import Q
            cond = Q()
            for f in self.search_fields:
                cond |= Q(**{f"{f}__icontains": term})
            qs = qs.filter(cond)
        return qs

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx.update(title=self.title, columns=self.columns, prefix=self.url_prefix,
                   can_add=self.can_add, q=self.request.GET.get("q", ""),
                   searchable=bool(self.search_fields))
        return ctx


class CrudForm(LoginRequiredMixin):
    template_name = "office/form.html"
    title = ""
    list_url = ""

    def get_success_url(self):
        return reverse_lazy(self.list_url)

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx.update(title=self.title, back=reverse_lazy(self.list_url))
        return ctx

    def form_valid(self, form):
        messages.success(self.request, "تم الحفظ بنجاح")
        return super().form_valid(form)


class CrudCreate(CrudForm, CreateView):
    pass


class CrudUpdate(CrudForm, UpdateView):
    pass


class CrudDelete(LoginRequiredMixin, DeleteView):
    template_name = "office/confirm_delete.html"
    list_url = ""

    def get_success_url(self):
        return reverse_lazy(self.list_url)

    def post(self, request, *args, **kwargs):
        try:
            response = super().post(request, *args, **kwargs)
            messages.success(request, "تم الحذف")
            return response
        except ProtectedError:
            messages.error(request, "لا يمكن الحذف لوجود سجلات مرتبطة (عقود أو عقارات).")
            return redirect(self.list_url)

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["back"] = reverse_lazy(self.list_url)
        return ctx


def make_crud(prefix, model, form, title, columns, search=(), list_qs=None):
    """Return (list, add, edit, delete) view classes for a simple model."""
    list_name = f"{prefix}_list"
    List = type(f"{model.__name__}List", (CrudList,), dict(
        model=model, title=title, columns=columns, url_prefix=prefix, search_fields=search,
        **({"queryset": list_qs} if list_qs is not None else {})))
    Add = type(f"{model.__name__}Add", (CrudCreate,), dict(
        model=model, form_class=form, title=f"إضافة - {title}", list_url=list_name))
    Edit = type(f"{model.__name__}Edit", (CrudUpdate,), dict(
        model=model, form_class=form, title=f"تعديل - {title}", list_url=list_name))
    Delete = type(f"{model.__name__}Delete", (CrudDelete,), dict(model=model, list_url=list_name))
    return List, Add, Edit, Delete


OwnerList, OwnerAdd, OwnerEdit, OwnerDelete = make_crud(
    "owner", Owner, forms.OwnerForm, "الملاك",
    [("الاسم", "name"), ("الجوال", "phone"), ("الهوية", "national_id")], ("name", "phone", "national_id"))

ClientList, ClientAdd, ClientEdit, ClientDelete = make_crud(
    "client", Client, forms.ClientForm, "العملاء",
    [("الاسم", "name"), ("النوع", "get_kind_display"), ("الجوال", "phone"), ("الهوية", "national_id")],
    ("name", "phone", "national_id"))

AgentList, AgentAdd, AgentEdit, AgentDelete = make_crud(
    "agent", Agent, forms.AgentForm, "الوسطاء",
    [("الاسم", "name"), ("الجوال", "phone"), ("نسبة الوسيط %", "default_share"), ("نشط", "active")],
    ("name", "phone"))

PropertyList, PropertyAdd, PropertyEdit, PropertyDelete = make_crud(
    "property", Property, forms.PropertyForm, "العقارات",
    [("العقار", "title"), ("المالك", "owner__name"), ("النوع", "get_kind_display"),
     ("المدينة", "city"), ("الحي", "district")],
    ("title", "district", "city", "owner__name"), Property.objects.select_related("owner"))

UnitList, UnitAdd, UnitEdit, UnitDelete = make_crud(
    "unit", Unit, forms.UnitForm, "الوحدات",
    [("العقار", "property__title"), ("الوحدة", "number"), ("الغرض", "get_purpose_display"),
     ("الإيجار السنوي", "annual_rent"), ("سعر البيع", "sale_price"), ("الحالة", "get_status_display")],
    ("number", "property__title", "property__district"), Unit.objects.select_related("property"))


# ---------------------------------------------------------------- dashboard
@login_required
def dashboard(request):
    today = timezone.localdate()
    in30 = today + timedelta(days=30)
    open_inst = [i for i in Installment.objects.select_related("lease__unit__property", "lease__tenant")
                 .filter(lease__status="active").prefetch_related("payments") if i.remaining > 0]
    overdue = sorted([i for i in open_inst if i.due_date < today], key=lambda i: i.due_date)
    upcoming = sorted([i for i in open_inst if today <= i.due_date <= in30], key=lambda i: i.due_date)

    month_start = today.replace(day=1)
    collected = Payment.objects.filter(date__gte=month_start).aggregate(s=Sum("amount"))["s"] or Decimal("0")
    unit_counts = {r["status"]: r["n"] for r in Unit.objects.values("status").annotate(n=Count("id"))}
    pending_agent = Commission.objects.filter(agent__isnull=False, agent_paid=False).aggregate(s=Sum("agent_amount"))["s"] or 0
    ctx = dict(
        overdue=overdue[:10], overdue_total=sum((i.remaining for i in overdue), Decimal("0")),
        overdue_count=len(overdue), upcoming=upcoming[:10],
        upcoming_total=sum((i.remaining for i in upcoming), Decimal("0")),
        collected=collected, unit_counts=unit_counts,
        active_leases=Lease.objects.filter(status="active").count(),
        expiring=Lease.objects.filter(status="active").select_related("unit__property", "tenant"),
        pending_agent=pending_agent,
        uninvoiced=Commission.objects.filter(invoice__isnull=True).count(),
    )
    ctx["expiring"] = sorted([l for l in ctx["expiring"] if today <= l.end_date <= today + timedelta(days=60)],
                             key=lambda l: l.end_date)
    return render(request, "office/dashboard.html", ctx)


# ------------------------------------------------------------------ leases
class LeaseList(LoginRequiredMixin, ListView):
    model = Lease
    template_name = "office/lease_list.html"
    paginate_by = 25

    def get_queryset(self):
        qs = Lease.objects.select_related("unit__property", "tenant")
        status = self.request.GET.get("status")
        return qs.filter(status=status) if status else qs


@login_required
def lease_add(request):
    form = forms.LeaseForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            lease = form.save()
            lease.generate_installments()
            lease.create_commission()
            Unit.objects.filter(pk=lease.unit_id).update(status="rented")
        messages.success(request, "تم إنشاء العقد وجدول الدفعات والعمولة")
        return redirect("lease_detail", pk=lease.pk)
    return render(request, "office/form.html", {"form": form, "title": "عقد إيجار جديد", "back": reverse_lazy("lease_list")})


@login_required
def lease_detail(request, pk):
    lease = get_object_or_404(Lease.objects.select_related("unit__property__owner", "tenant", "agent"), pk=pk)
    installments = lease.installments.prefetch_related("payments")
    return render(request, "office/lease_detail.html", {"lease": lease, "installments": installments})


@login_required
@require_POST
def lease_close(request, pk):
    lease = get_object_or_404(Lease, pk=pk)
    new_status = request.POST.get("status")
    if new_status not in ("ended", "cancelled"):
        return redirect("lease_detail", pk=pk)
    with transaction.atomic():
        lease.status = new_status
        lease.save(update_fields=["status"])
        Unit.objects.filter(pk=lease.unit_id).update(status="available")
    messages.success(request, "تم تحديث حالة العقد وتحرير الوحدة")
    return redirect("lease_detail", pk=pk)


@login_required
def payment_add(request, installment_id):
    inst = get_object_or_404(Installment.objects.select_related("lease__tenant", "lease__unit__property"), pk=installment_id)
    if inst.lease.status != "active":
        messages.error(request, "العقد غير ساري")
        return redirect("lease_detail", pk=inst.lease_id)
    form = forms.PaymentForm(request.POST or None, installment=inst)
    if request.method == "POST" and form.is_valid():
        pay = form.save(commit=False)
        pay.installment = inst
        pay.save()
        messages.success(request, f"تم تسجيل الدفعة - سند {pay.receipt_no}")
        return redirect("receipt", pk=pay.pk)
    return render(request, "office/form.html", {
        "form": form, "back": reverse_lazy("lease_detail", args=[inst.lease_id]),
        "title": f"تسجيل دفعة - {inst.lease.tenant} - دفعة {inst.number} (المتبقي {inst.remaining})"})


@login_required
def receipt(request, pk):
    pay = get_object_or_404(Payment.objects.select_related("installment__lease__tenant", "installment__lease__unit__property"), pk=pk)
    return render(request, "office/receipt.html", {"pay": pay, "inst": pay.installment})


# ------------------------------------------------------------------- sales
class SaleList(LoginRequiredMixin, ListView):
    model = Sale
    template_name = "office/sale_list.html"
    paginate_by = 25
    queryset = Sale.objects.select_related("unit__property", "buyer", "agent")


@login_required
def sale_add(request):
    form = forms.SaleForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            sale = form.save()
            sale.create_commission()
            Unit.objects.filter(pk=sale.unit_id).update(status="sold")
        messages.success(request, "تم تسجيل عملية البيع والعمولة")
        return redirect("sale_list")
    return render(request, "office/form.html", {"form": form, "title": "عملية بيع جديدة", "back": reverse_lazy("sale_list")})


# ------------------------------------------------------ commissions/invoices
class CommissionList(LoginRequiredMixin, ListView):
    model = Commission
    template_name = "office/commission_list.html"
    paginate_by = 25
    queryset = Commission.objects.select_related("agent", "invoice")


@login_required
@require_POST
def commission_pay_agent(request, pk):
    c = get_object_or_404(Commission, pk=pk)
    if c.agent_id and not c.agent_paid:
        c.agent_paid = True
        c.agent_paid_date = timezone.localdate()
        c.save()
        messages.success(request, f"تم تسجيل صرف مستحقات {c.agent}")
    return redirect("commission_list")


@login_required
@require_POST
def invoice_issue(request, commission_id):
    c = get_object_or_404(Commission, pk=commission_id)
    if hasattr(c, "invoice"):
        return redirect("invoice_detail", pk=c.invoice.pk)
    inv = Invoice.issue_for(c, customer_vat=request.POST.get("customer_vat", "").strip())
    messages.success(request, f"تم إصدار الفاتورة {inv.number}")
    return redirect("invoice_detail", pk=inv.pk)


@login_required
def invoice_detail(request, pk):
    inv = get_object_or_404(Invoice, pk=pk)
    from django.conf import settings
    return render(request, "office/invoice.html", {
        "inv": inv,
        "settings_office_name": settings.OFFICE_NAME,
        "settings_vat_number": settings.OFFICE_VAT_NUMBER,
    })


class InvoiceList(LoginRequiredMixin, ListView):
    model = Invoice
    template_name = "office/invoice_list.html"
    paginate_by = 25


# ----------------------------------------------------------------- reports
@login_required
def reports(request):
    today = timezone.localdate()
    year = int(request.GET.get("year", today.year))
    monthly = defaultdict(lambda: Decimal("0"))
    for p in Payment.objects.filter(date__year=year):
        monthly[p.date.month] += p.amount
    months = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
    monthly_rows = [(months[m - 1], monthly[m]) for m in range(1, 13)]

    agents = []
    for a in Agent.objects.all():
        cs = a.commission_set.all()
        agents.append({
            "agent": a, "count": cs.count(),
            "earned": sum((c.agent_amount for c in cs), Decimal("0")),
            "unpaid": sum((c.agent_amount for c in cs if not c.agent_paid), Decimal("0")),
        })
    comm = Commission.objects.aggregate(o=Sum("office_amount"), a=Sum("agent_amount"))
    office_total = comm["o"] or Decimal("0")
    agent_total = comm["a"] or Decimal("0")
    return render(request, "office/reports.html", {
        "year": year, "monthly_rows": monthly_rows, "year_total": sum(monthly.values(), Decimal("0")),
        "agents": agents, "office_total": office_total, "agent_total": agent_total,
        "net_total": office_total - agent_total,
    })
