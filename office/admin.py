from django.contrib import admin

from . import models

for m in (models.Owner, models.Client, models.Agent, models.Property, models.Unit,
          models.Lease, models.Installment, models.Payment, models.Sale,
          models.Commission, models.Invoice):
    admin.site.register(m)
