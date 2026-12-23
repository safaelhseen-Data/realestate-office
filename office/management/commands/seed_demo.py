from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from office.models import (Agent, Client, Commission, Invoice, Lease, Owner,
                           Payment, Property, Sale, Unit)


class Command(BaseCommand):
    help = "Load demo data (and an admin/admin user if none exists)."

    def handle(self, *args, **opts):
        User = get_user_model()
        if not User.objects.filter(username="admin").exists():
            User.objects.create_superuser("admin", "admin@example.com", "admin12345")
            self.stdout.write("created user admin / admin12345  (غيّر كلمة المرور!)")

        if Owner.objects.exists():
            self.stdout.write("demo data already present - skipping")
            return

        today = timezone.localdate()
        o1 = Owner.objects.create(name="عبدالله القحطاني", phone="0501111111", national_id="1000000001")
        o2 = Owner.objects.create(name="شركة الأفق للعقارات", phone="0552222222", national_id="7000000002")
        a1 = Agent.objects.create(name="خالد العتيبي", phone="0503333333", default_share=Decimal("40"))
        a2 = Agent.objects.create(name="سارة الدوسري", phone="0544444444", default_share=Decimal("50"))
        t1 = Client.objects.create(name="محمد الشمري", kind="tenant", phone="0565555555", national_id="1000000003")
        t2 = Client.objects.create(name="مؤسسة النور التجارية", kind="tenant", phone="0566666666", vat_number="300000000000003")
        b1 = Client.objects.create(name="فهد المطيري", kind="buyer", phone="0577777777")

        p1 = Property.objects.create(title="عمارة الياسمين", owner=o1, kind="building", district="الياسمين")
        p2 = Property.objects.create(title="مجمع الأفق التجاري", owner=o2, kind="shop", district="العليا")
        p3 = Property.objects.create(title="فيلا النرجس", owner=o1, kind="villa", district="النرجس")

        u1 = Unit.objects.create(property=p1, number="101", annual_rent=36000, bedrooms=3, bathrooms=2, area=140)
        Unit.objects.create(property=p1, number="102", annual_rent=33000, bedrooms=2, bathrooms=2, area=120)
        u3 = Unit.objects.create(property=p2, number="M-5", annual_rent=90000, area=60)
        u4 = Unit.objects.create(property=p3, number="Villa", purpose="sale", sale_price=1800000, bedrooms=5, bathrooms=5, area=420)

        # residential lease, started 5 months ago -> some overdue
        start = today - timedelta(days=150)
        l1 = Lease.objects.create(unit=u1, tenant=t1, agent=a1, start_date=start, months=12,
                                  annual_rent=u1.annual_rent, frequency=3)
        l1.generate_installments()
        l1.create_commission()
        Unit.objects.filter(pk=u1.pk).update(status="rented")
        first = l1.installments.first()
        Payment.objects.create(installment=first, amount=first.total_due, date=start, method="transfer")

        # commercial lease with VAT
        l2 = Lease.objects.create(unit=u3, tenant=t2, agent=a2, start_date=today - timedelta(days=20), months=12,
                                  annual_rent=u3.annual_rent, frequency=6, vat_applicable=True)
        l2.generate_installments()
        c2 = l2.create_commission()
        Invoice.issue_for(c2, customer_vat="300000000000003")
        Unit.objects.filter(pk=u3.pk).update(status="rented")

        # sale
        s = Sale.objects.create(unit=u4, buyer=b1, agent=a1, price=Decimal("1750000"), office_rate=Decimal("2.5"))
        s.create_commission()
        Unit.objects.filter(pk=u4.pk).update(status="sold")

        self.stdout.write(self.style.SUCCESS("demo data loaded"))
