import io
import json
import tempfile
from datetime import timedelta
from decimal import Decimal
from unittest import mock
from urllib.error import URLError

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (Agent, Campaign, Client, Integration, Lead, Lease, Owner,
                     Payment, Property, Unit)
from .n8n import normalize_phone, render, sign, verify_signature


class PhoneAndRenderTests(TestCase):
    def test_normalize(self):
        for raw in ["0501234567", "501234567", "+966501234567", "00966501234567",
                    "966 50 123 4567", "+966 (0) 50 123 4567"]:
            self.assertEqual(normalize_phone(raw), "966501234567", raw)

    def test_normalize_rejects(self):
        for raw in ["", None, "0112345678", "123", "+201001234567", "05012345"]:
            self.assertEqual(normalize_phone(raw), "", raw)

    def test_render_leaves_unknown(self):
        self.assertEqual(render("{name} {x}", {"name": "سارة"}), "سارة {x}")

    def test_signature(self):
        body = b'{"a":1}'
        self.assertTrue(verify_signature("k", body, sign("k", body)))
        self.assertFalse(verify_signature("k", body, sign("other", body)))
        self.assertFalse(verify_signature("", body, sign("", body)))
        self.assertFalse(verify_signature("k", body, ""))


class Base(TestCase):
    def setUp(self):
        User = get_user_model()
        User.objects.create_user("u", password="pw12345678")
        self.client.login(username="u", password="pw12345678")
        self.owner = Owner.objects.create(name="مالك")
        self.prop = Property.objects.create(title="عمارة", owner=self.owner, district="الياسمين")
        self.unit = Unit.objects.create(property=self.prop, number="1", annual_rent=36000, area=100, bedrooms=3)
        self.unit2 = Unit.objects.create(property=self.prop, number="2", annual_rent=30000)
        self.tenant = Client.objects.create(name="سعد", kind="tenant", phone="0501111111")
        self.integ = Integration.get()
        self.integ.webhook_url = "http://n8n.local/webhook/abc"
        self.integ.save()

    def post_signed(self, name, payload, secret=None):
        body = json.dumps(payload).encode()
        sig = sign(secret or self.integ.secret, body)
        return self.client.post(reverse(name), data=body, content_type="application/json",
                                HTTP_X_SIGNATURE=sig)

    def make_lease(self, unit=None, start=None, months=12, freq=3, tenant=None):
        l = Lease.objects.create(unit=unit or self.unit, tenant=tenant or self.tenant,
                                 start_date=start or timezone.localdate(), months=months,
                                 annual_rent=Decimal("36000"), frequency=freq)
        l.generate_installments()
        return l


class RecipientTests(Base):
    def campaign(self, kind, **kw):
        return Campaign.objects.create(name="ح", kind=kind, channel=kw.pop("channel", "whatsapp"), **kw)

    def test_rent_reminder_includes_overdue_and_due_soon(self):
        from .campaigns import build_recipients
        self.make_lease(start=timezone.localdate() - timedelta(days=100))   # 1st & 2nd due, overdue
        recs, skipped = build_recipients(self.campaign("rent_reminder"))
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["phone"], "966501111111")
        self.assertIn("سعد", recs[0]["message"])
        self.assertIn("18,000.00", recs[0]["message"])   # two overdue quarters of 9,000

    def test_rent_reminder_skips_fully_paid_and_far_future(self):
        from .campaigns import build_recipients
        l = self.make_lease(start=timezone.localdate() + timedelta(days=60))
        self.assertEqual(build_recipients(self.campaign("rent_reminder"))[0], [])
        l2 = self.make_lease(unit=self.unit2, start=timezone.localdate() - timedelta(days=1))
        first = l2.installments.first()
        Payment.objects.create(installment=first, amount=first.total_due)
        self.assertEqual(build_recipients(self.campaign("rent_reminder"))[0], [])

    def test_missing_phone_counted_as_skipped(self):
        from .campaigns import build_recipients
        self.tenant.phone = ""
        self.tenant.save()
        self.make_lease(start=timezone.localdate() - timedelta(days=10))
        recs, skipped = build_recipients(self.campaign("rent_reminder"))
        self.assertEqual((recs, skipped), ([], 1))

    def test_renewal_window(self):
        from .campaigns import build_recipients
        # ends in ~30 days
        self.make_lease(start=timezone.localdate() - timedelta(days=335), months=12)
        recs, _ = build_recipients(self.campaign("renewal"))
        self.assertEqual(len(recs), 1)
        self.assertIn("ينتهي بتاريخ", recs[0]["message"])
        recs, _ = build_recipients(self.campaign("renewal", window_days=5))
        self.assertEqual(recs, [])

    def test_promo_audience_dedupes_client_and_lead(self):
        from .campaigns import build_recipients
        Client.objects.create(name="مهتم", kind="prospect", phone="0502222222")
        Lead.objects.create(name="مهتم", phone="+966502222222")        # same person
        Lead.objects.create(name="آخر", phone="0503333333")
        Lead.objects.create(name="خسرناه", phone="0504444444", status="lost")
        recs, _ = build_recipients(self.campaign("promo", unit=self.unit))
        self.assertEqual(sorted(r["phone"] for r in recs), ["966502222222", "966503333333"])
        self.assertIn("الياسمين", recs[0]["message"])
        self.assertIn("36,000.00", recs[0]["message"])

    def test_leads_followup_only_old_new_leads(self):
        from .campaigns import build_recipients
        old = Lead.objects.create(name="قديم", phone="0505555555")
        Lead.objects.filter(pk=old.pk).update(created=timezone.now() - timedelta(days=3))
        Lead.objects.create(name="جديد", phone="0506666666")
        recs, _ = build_recipients(self.campaign("leads_followup"))
        self.assertEqual([r["name"] for r in recs], ["قديم"])

    def test_ad_promo_has_no_recipients(self):
        from .campaigns import build_recipients
        self.assertEqual(build_recipients(self.campaign("promo", unit=self.unit, channel="meta")), ([], 0))


class CampaignFormTests(Base):
    def test_non_promo_must_be_whatsapp(self):
        r = self.client.post(reverse("campaign_add"), {"name": "x", "kind": "renewal", "channel": "meta", "budget": "0"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Campaign.objects.count(), 0)

    def test_promo_requires_unit(self):
        r = self.client.post(reverse("campaign_add"), {"name": "x", "kind": "promo", "channel": "whatsapp", "budget": "0"})
        self.assertEqual(Campaign.objects.count(), 0)
        r = self.client.post(reverse("campaign_add"), {"name": "x", "kind": "promo", "channel": "meta",
                                                       "unit": self.unit.pk, "budget": "150"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Campaign.objects.get().budget, Decimal("150"))


class SendTests(Base):
    def reminder(self):
        self.make_lease(start=timezone.localdate() - timedelta(days=10))
        return Campaign.objects.create(name="تذكير", kind="rent_reminder", channel="whatsapp")

    @mock.patch("office.n8n.urlopen")
    def test_send_posts_signed_payload(self, urlopen):
        urlopen.return_value.__enter__.return_value.status = 200
        c = self.reminder()
        r = self.client.post(reverse("campaign_send", args=[c.pk]))
        self.assertEqual(r.status_code, 302)
        c.refresh_from_db()
        self.assertEqual((c.status, c.recipients_count), ("sent", 1))
        req = urlopen.call_args[0][0]
        self.assertEqual(req.full_url, "http://n8n.local/webhook/abc")
        self.assertTrue(verify_signature(self.integ.secret, req.data, req.get_header("X-signature")))
        payload = json.loads(req.data)
        self.assertEqual(payload["event"], "campaign.send")
        self.assertEqual(payload["recipients"][0]["phone"], "966501111111")
        self.assertTrue(payload["callback_url"].endswith("/api/n8n/campaign-result/"))

    @mock.patch("office.n8n.urlopen")
    def test_cannot_send_twice(self, urlopen):
        urlopen.return_value.__enter__.return_value.status = 200
        c = self.reminder()
        self.client.post(reverse("campaign_send", args=[c.pk]))
        self.client.post(reverse("campaign_send", args=[c.pk]))
        self.assertEqual(urlopen.call_count, 1)

    @mock.patch("office.n8n.urlopen", side_effect=URLError("refused"))
    def test_failure_is_recorded_and_retryable(self, urlopen):
        c = self.reminder()
        self.client.post(reverse("campaign_send", args=[c.pk]))
        c.refresh_from_db()
        self.assertEqual(c.status, "failed")
        self.assertIn("تعذّر", c.response_note)
        self.assertTrue(c.can_send)

    @mock.patch("office.n8n.urlopen")
    def test_not_configured_blocks_send(self, urlopen):
        self.integ.webhook_url = ""
        self.integ.save()
        c = self.reminder()
        self.client.post(reverse("campaign_send", args=[c.pk]))
        urlopen.assert_not_called()
        c.refresh_from_db()
        self.assertEqual(c.status, "draft")

    @mock.patch("office.n8n.urlopen")
    def test_no_recipients_blocks_send(self, urlopen):
        c = Campaign.objects.create(name="فاضية", kind="renewal", channel="whatsapp")
        self.client.post(reverse("campaign_send", args=[c.pk]))
        urlopen.assert_not_called()

    @mock.patch("office.n8n.urlopen")
    def test_ad_payload_has_ad_block(self, urlopen):
        urlopen.return_value.__enter__.return_value.status = 200
        c = Campaign.objects.create(name="إعلان", kind="promo", channel="snap", unit=self.unit, budget=200)
        self.client.post(reverse("campaign_send", args=[c.pk]))
        payload = json.loads(urlopen.call_args[0][0].data)
        self.assertEqual(payload["recipients"], [])
        self.assertIn("الياسمين", payload["ad"]["text"])
        self.assertEqual(payload["campaign"]["budget"], "200.00")

    @mock.patch("office.n8n.urlopen")
    def test_fast_callback_during_send_is_not_overwritten(self, urlopen):
        """n8n replies with the result before our own POST has returned."""
        c = self.reminder()

        def fake(req, timeout=None):
            r = self.post_signed("api_campaign_result", {"campaign_id": c.pk, "sent": 1, "failed": 0})
            assert r.status_code == 200, r.content
            cm = mock.MagicMock()
            cm.__enter__.return_value.status = 200
            return cm
        urlopen.side_effect = fake
        self.client.post(reverse("campaign_send", args=[c.pk]))
        c.refresh_from_db()
        self.assertEqual((c.status, c.sent_count, c.recipients_count), ("done", 1, 1))

    @mock.patch("office.n8n.urlopen")
    def test_ping(self, urlopen):
        urlopen.return_value.__enter__.return_value.status = 200
        self.client.post(reverse("integration_test"))
        self.assertEqual(json.loads(urlopen.call_args[0][0].data)["event"], "ping")


class ApiTests(Base):
    def test_unsigned_and_bad_signature_rejected(self):
        r = self.client.post(reverse("api_lead"), data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 403)
        r = self.post_signed("api_lead", {"name": "x"}, secret="wrong")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Lead.objects.count(), 0)

    def test_api_works_without_login_but_needs_signature(self):
        self.client.logout()
        r = self.post_signed("api_lead", {"name": "منى", "phone": "0507777777", "source": "snap"})
        self.assertEqual(r.status_code, 201)
        lead = Lead.objects.get()
        self.assertEqual((lead.phone, lead.source), ("966507777777", "snap"))

    def test_lead_dedupe_appends_note(self):
        self.post_signed("api_lead", {"name": "منى", "phone": "0507777777"})
        r = self.post_signed("api_lead", {"name": "منى", "phone": "+966507777777", "message": "أبغى سعر"})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["created"])
        self.assertEqual(Lead.objects.count(), 1)
        self.assertIn("أبغى سعر", Lead.objects.get().notes)

    def test_lead_validation_and_linking(self):
        self.assertEqual(self.post_signed("api_lead", {"phone": "0507777777"}).status_code, 400)
        c = Campaign.objects.create(name="ح", kind="promo", channel="meta", unit=self.unit)
        r = self.post_signed("api_lead", {"name": "ن", "source": "bogus", "unit_id": self.unit.pk,
                                          "campaign_id": c.pk, "phone": "0508888888"})
        lead = Lead.objects.get(pk=r.json()["id"])
        self.assertEqual((lead.source, lead.unit, lead.campaign), ("manual", self.unit, c))

    def test_malformed_json_and_oversize(self):
        body = b"not json"
        r = self.client.post(reverse("api_lead"), data=body, content_type="application/json",
                             HTTP_X_SIGNATURE=sign(self.integ.secret, body))
        self.assertEqual(r.status_code, 400)
        body = b" " * (64 * 1024 + 1)
        r = self.client.post(reverse("api_lead"), data=body, content_type="application/json",
                             HTTP_X_SIGNATURE=sign(self.integ.secret, body))
        self.assertEqual(r.status_code, 413)

    def test_get_not_allowed(self):
        self.assertEqual(self.client.get(reverse("api_lead")).status_code, 405)

    def test_campaign_result(self):
        c = Campaign.objects.create(name="ح", kind="renewal", status="sent", recipients_count=5)
        r = self.post_signed("api_campaign_result", {"campaign_id": c.pk, "sent": 4, "failed": 1, "note": "تم"})
        self.assertEqual(r.status_code, 200)
        c.refresh_from_db()
        self.assertEqual((c.status, c.sent_count, c.failed_count, c.response_note), ("done", 4, 1, "تم"))

    def test_campaign_result_rejects_draft_and_unknown(self):
        c = Campaign.objects.create(name="ح", kind="renewal")   # draft
        self.assertEqual(self.post_signed("api_campaign_result", {"campaign_id": c.pk}).status_code, 409)
        self.assertEqual(self.post_signed("api_campaign_result", {"campaign_id": 9999}).status_code, 404)

    def test_campaign_result_after_timeout_marks_done(self):
        c = Campaign.objects.create(name="ح", kind="renewal", status="failed")
        self.assertEqual(self.post_signed("api_campaign_result", {"campaign_id": c.pk, "sent": 2}).status_code, 200)
        c.refresh_from_db()
        self.assertEqual(c.status, "done")

    def test_regenerated_secret_invalidates_old(self):
        old = self.integ.secret
        self.client.post(reverse("integration_regen"))
        self.assertEqual(self.post_signed("api_lead", {"name": "x"}, secret=old).status_code, 403)


class PagesAndPhotoTests(Base):
    def test_pages_render(self):
        c = Campaign.objects.create(name="ح", kind="promo", channel="meta", unit=self.unit)
        Lead.objects.create(name="ل", phone="0501234567", campaign=c)
        for name, args in [("campaign_list", []), ("campaign_add", []), ("campaign_detail", [c.pk]),
                           ("lead_list", []), ("lead_add", []), ("integration", [])]:
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200)

    def test_pages_need_login(self):
        self.client.logout()
        for name in ["campaign_list", "lead_list", "integration"]:
            self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_lead_convert_is_idempotent(self):
        lead = Lead.objects.create(name="ل", phone="0501234567")
        self.client.post(reverse("lead_convert", args=[lead.pk]))
        self.client.post(reverse("lead_convert", args=[lead.pk]))
        self.assertEqual(Client.objects.filter(name="ل").count(), 1)

    def test_unit_photo_upload(self):
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (10, 10), "red").save(buf, "PNG")
        with tempfile.TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp):
            r = self.client.post(reverse("unit_edit", args=[self.unit.pk]), {
                "property": self.prop.pk, "number": "1", "purpose": "rent", "area": "100", "bedrooms": 3,
                "bathrooms": 0, "annual_rent": "36000", "sale_price": "0",
                "photo": SimpleUploadedFile("a.png", buf.getvalue(), content_type="image/png")})
            self.assertEqual(r.status_code, 302, r.content.decode()[:300])
            self.unit.refresh_from_db()
            self.assertTrue(self.unit.photo.name.startswith("units/"))
            # a non-image is rejected
            r = self.client.post(reverse("unit_edit", args=[self.unit.pk]), {
                "property": self.prop.pk, "number": "1", "purpose": "rent", "bedrooms": 3, "bathrooms": 0,
                "annual_rent": "36000", "sale_price": "0",
                "photo": SimpleUploadedFile("a.png", b"not an image", content_type="image/png")})
            self.assertEqual(r.status_code, 200)
