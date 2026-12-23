from django.urls import path

from . import views as v
from . import views_campaigns as vc

urlpatterns = [
    path("", v.dashboard, name="dashboard"),

    path("owners/", v.OwnerList.as_view(), name="owner_list"),
    path("owners/add/", v.OwnerAdd.as_view(), name="owner_add"),
    path("owners/<int:pk>/edit/", v.OwnerEdit.as_view(), name="owner_edit"),
    path("owners/<int:pk>/delete/", v.OwnerDelete.as_view(), name="owner_delete"),

    path("clients/", v.ClientList.as_view(), name="client_list"),
    path("clients/add/", v.ClientAdd.as_view(), name="client_add"),
    path("clients/<int:pk>/edit/", v.ClientEdit.as_view(), name="client_edit"),
    path("clients/<int:pk>/delete/", v.ClientDelete.as_view(), name="client_delete"),

    path("agents/", v.AgentList.as_view(), name="agent_list"),
    path("agents/add/", v.AgentAdd.as_view(), name="agent_add"),
    path("agents/<int:pk>/edit/", v.AgentEdit.as_view(), name="agent_edit"),
    path("agents/<int:pk>/delete/", v.AgentDelete.as_view(), name="agent_delete"),

    path("properties/", v.PropertyList.as_view(), name="property_list"),
    path("properties/add/", v.PropertyAdd.as_view(), name="property_add"),
    path("properties/<int:pk>/edit/", v.PropertyEdit.as_view(), name="property_edit"),
    path("properties/<int:pk>/delete/", v.PropertyDelete.as_view(), name="property_delete"),

    path("units/", v.UnitList.as_view(), name="unit_list"),
    path("units/add/", v.UnitAdd.as_view(), name="unit_add"),
    path("units/<int:pk>/edit/", v.UnitEdit.as_view(), name="unit_edit"),
    path("units/<int:pk>/delete/", v.UnitDelete.as_view(), name="unit_delete"),

    path("leases/", v.LeaseList.as_view(), name="lease_list"),
    path("leases/add/", v.lease_add, name="lease_add"),
    path("leases/<int:pk>/", v.lease_detail, name="lease_detail"),
    path("leases/<int:pk>/close/", v.lease_close, name="lease_close"),
    path("installments/<int:installment_id>/pay/", v.payment_add, name="payment_add"),
    path("receipts/<int:pk>/", v.receipt, name="receipt"),

    path("sales/", v.SaleList.as_view(), name="sale_list"),
    path("sales/add/", v.sale_add, name="sale_add"),

    path("commissions/", v.CommissionList.as_view(), name="commission_list"),
    path("commissions/<int:pk>/pay-agent/", v.commission_pay_agent, name="commission_pay_agent"),
    path("commissions/<int:commission_id>/invoice/", v.invoice_issue, name="invoice_issue"),
    path("invoices/", v.InvoiceList.as_view(), name="invoice_list"),
    path("invoices/<int:pk>/", v.invoice_detail, name="invoice_detail"),

    path("reports/", v.reports, name="reports"),

    path("campaigns/", vc.CampaignList.as_view(), name="campaign_list"),
    path("campaigns/add/", vc.campaign_add, name="campaign_add"),
    path("campaigns/<int:pk>/", vc.campaign_detail, name="campaign_detail"),
    path("campaigns/<int:pk>/send/", vc.campaign_send, name="campaign_send"),
    path("campaigns/<int:pk>/delete/", vc.campaign_delete, name="campaign_delete"),
    path("leads/", vc.lead_list, name="lead_list"),
    path("leads/add/", vc.lead_form, name="lead_add"),
    path("leads/<int:pk>/edit/", vc.lead_form, name="lead_edit"),
    path("leads/<int:pk>/convert/", vc.lead_convert, name="lead_convert"),
    path("leads/<int:pk>/delete/", vc.lead_delete, name="lead_delete"),
    path("n8n/", vc.integration, name="integration"),
    path("n8n/test/", vc.integration_test, name="integration_test"),
    path("n8n/regenerate-secret/", vc.integration_regen, name="integration_regen"),
    path("api/n8n/lead/", vc.api_lead, name="api_lead"),
    path("api/n8n/campaign-result/", vc.api_campaign_result, name="api_campaign_result"),
]
