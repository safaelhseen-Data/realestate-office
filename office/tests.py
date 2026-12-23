import base64
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import (Agent, Client, Commission, Installment, Invoice, Lease,
                     Owner, Payment, Property, Unit, add_months)


class Base(TestCase):
    def setUp(self):
        self.owner = Owner.objects.create(name="مالك")
        self.prop = Property.objects.create(title="عمارة", owner=self.owner)
        self.unit = Unit.objects.create(property=self.prop, number="1", annual_rent=30000)
        self.tenant = Client.objects.create(name="مستأجر", kind="tenant")
        self.agent = Agent.objects.create(name="وسيط", default_share=Decimal("40"))

    def lease(self, **kw):
        data = dict(unit=self.unit, tenant=self.tenant, agent=self.agent,
                    start_date=date(2026, 1, 31), months=12, annual_rent=Decimal("30000"), frequency=3)
        data.update(kw)
        return Lease.objects.create(**data)


class ScheduleTests(Base):
    def test_add_months_clamps_day(self):
        self.assertEqual(add_months(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(add_months(date(2026, 11, 15), 3), date(2027, 2, 15))

    def test_quarterly_schedule_sums_to_total(self):
        l = self.lease()
        l.generate_installments()
        rows = list(l.installments.all())
        self.assertEqual(len(rows), 4)
        self.assertEqual(sum(r.amount for r in rows), Decimal("30000.00"))

    def test_rounding_remainder_goes_to_last(self):
        l = self.lease(annual_rent=Decimal("10000.00"), frequency=1, months=3)  # 2500 total /3
        l.generate_installments()
        amounts = [r.amount for r in l.installments.all()]
        self.assertEqual(sum(amounts), Decimal("2500.00"))
        self.assertEqual(amounts, [Decimal("833.33"), Decimal("833.33"), Decimal("833.34")])

    def test_vat_on_commercial(self):
        l = self.lease(vat_applicable=True, frequency=12)
        l.generate_installments()
        i = l.installments.get()
        self.assertEqual(i.vat_amount, Decimal("4500.00"))
        self.assertEqual(i.total_due, Decimal("34500.00"))

    def test_cannot_reschedule_after_payment(self):
        l = self.lease()
        l.generate_installments()
        Payment.objects.create(installment=l.installments.first(), amount=Decimal("100"))
        with self.assertRaises(ValueError):
            l.generate_installments()

    def test_installment_status(self):
        l = self.lease(start_date=date(2020, 1, 1))
        l.generate_installments()
        i = l.installments.first()
        self.assertEqual(i.status, "overdue")
        Payment.objects.create(installment=i, amount=i.total_due)
        self.assertEqual(Installment.objects.get(pk=i.pk).status, "paid")


class CommissionInvoiceTests(Base):
    def test_commission_math(self):
        l = self.lease()
        c = l.create_commission()
        self.assertEqual(c.office_amount, Decimal("750.00"))   # 2.5% of 30000
        self.assertEqual(c.agent_amount, Decimal("300.00"))    # 40% of 750
        self.assertEqual(c.net_to_office, Decimal("450.00"))

    def test_commission_idempotent(self):
        l = self.lease()
        self.assertEqual(l.create_commission().pk, l.create_commission().pk)
        self.assertEqual(Commission.objects.count(), 1)

    def test_no_agent_no_agent_amount(self):
        l = self.lease(agent=None)
        self.assertEqual(l.create_commission().agent_amount, Decimal("0.00"))

    def test_invoice_vat_and_zatca_qr(self):
        c = self.lease().create_commission()
        inv = Invoice.issue_for(c)
        self.assertEqual(inv.subtotal, Decimal("750.00"))
        self.assertEqual(inv.vat_amount, Decimal("112.50"))
        self.assertEqual(inv.total, Decimal("862.50"))
        raw = base64.b64decode(inv.qr_payload())
        # parse TLV
        fields, pos = {}, 0
        while pos < len(raw):
            tag, ln = raw[pos], raw[pos + 1]
            fields[tag] = raw[pos + 2:pos + 2 + ln].decode()
            pos += 2 + ln
        self.assertEqual(sorted(fields), [1, 2, 3, 4, 5])
        self.assertEqual(fields[4], "862.50")
        self.assertEqual(fields[5], "112.50")
        self.assertTrue(fields[3].endswith("Z"))
        self.assertTrue(inv.qr_data_uri().startswith("data:image/png;base64,"))


class WebFlowTests(Base):
    def setUp(self):
        super().setUp()
        User = get_user_model()
        User.objects.create_user("u", password="pw12345678")
        self.client.login(username="u", password="pw12345678")

    def test_login_required(self):
        self.client.logout()
        r = self.client.get(reverse("dashboard"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login/", r["Location"])

    def test_create_lease_end_to_end(self):
        r = self.client.post(reverse("lease_add"), {
            "unit": self.unit.pk, "tenant": self.tenant.pk, "agent": self.agent.pk,
            "start_date": "2026-03-01", "months": 12, "annual_rent": "24000",
            "frequency": 3, "office_rate": "2.5",
        })
        self.assertEqual(r.status_code, 302, r.content.decode()[:500])
        lease = Lease.objects.get()
        self.assertEqual(lease.installments.count(), 4)
        self.assertTrue(hasattr(lease, "commission"))
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.status, "rented")
        # unit no longer offered for a second lease
        r = self.client.get(reverse("lease_add"))
        self.assertNotIn(self.unit, list(r.context["form"].fields["unit"].queryset))

    def test_overpayment_rejected_and_receipt(self):
        l = self.lease()
        l.generate_installments()
        inst = l.installments.first()
        url = reverse("payment_add", args=[inst.pk])
        r = self.client.post(url, {"amount": str(inst.remaining + 1), "date": "2026-02-01", "method": "cash"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Payment.objects.count(), 0)
        r = self.client.post(url, {"amount": str(inst.remaining), "date": "2026-02-01", "method": "cash"})
        self.assertEqual(r.status_code, 302)
        pay = Payment.objects.get()
        self.assertEqual(self.client.get(reverse("receipt", args=[pay.pk])).status_code, 200)

    def test_close_lease_frees_unit(self):
        l = self.lease()
        Unit.objects.filter(pk=self.unit.pk).update(status="rented")
        self.client.post(reverse("lease_close", args=[l.pk]), {"status": "ended"})
        self.unit.refresh_from_db()
        l.refresh_from_db()
        self.assertEqual((l.status, self.unit.status), ("ended", "available"))

    def test_delete_protected_owner_shows_error(self):
        r = self.client.post(reverse("owner_delete", args=[self.owner.pk]), follow=True)
        self.assertTrue(Owner.objects.filter(pk=self.owner.pk).exists())
        self.assertContains(r, "لا يمكن الحذف")


class DemoPagesTests(TestCase):
    def setUp(self):
        call_command("seed_demo", verbosity=0)
        self.client.login(username="admin", password="admin12345")

    def test_all_pages_render_with_demo_data(self):
        call_command("seed_demo", verbosity=0)
        names = ["dashboard", "owner_list", "client_list", "agent_list", "property_list", "unit_list",
                 "lease_list", "lease_add", "sale_list", "sale_add", "commission_list", "invoice_list",
                 "reports", "owner_add", "client_add", "agent_add", "property_add", "unit_add"]
        for n in names:
            with self.subTest(page=n):
                self.assertEqual(self.client.get(reverse(n)).status_code, 200, n)
        lease = Lease.objects.first()
        self.assertEqual(self.client.get(reverse("lease_detail", args=[lease.pk])).status_code, 200)
        inv = Invoice.objects.first()
        self.assertEqual(self.client.get(reverse("invoice_detail", args=[inv.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("owner_edit", args=[Owner.objects.first().pk])).status_code, 200)
        # search
        r = self.client.get(reverse("owner_list"), {"q": "القحطاني"})
        self.assertContains(r, "عبدالله القحطاني")
