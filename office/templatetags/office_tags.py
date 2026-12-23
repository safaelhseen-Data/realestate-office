from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def cell(obj, path):
    """Resolve 'a__b' or method/property names on an object for list tables."""
    value = obj
    for part in path.split("__"):
        if value is None:
            return ""
        value = getattr(value, part, "")
        if callable(value):
            value = value()
    if value is True:
        return "نعم"
    if value is False:
        return "لا"
    return "" if value is None else value


@register.filter
def money(value):
    try:
        return f"{Decimal(value):,.2f}"
    except Exception:
        return value


@register.filter
def status_badge(status):
    return {"paid": "success", "overdue": "danger", "partial": "warning", "pending": "secondary",
            "active": "success", "ended": "secondary", "cancelled": "dark",
            "available": "success", "rented": "primary", "sold": "dark"}.get(status, "secondary")
