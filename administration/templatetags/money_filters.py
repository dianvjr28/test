from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def rupiah(value):
    """Format a numeric value as Indonesian Rupiah with comma thousands."""
    if value is None or value == "":
        return "Rp 0"
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return value
    return f"Rp {amount:,.0f}"


@register.filter
def comma0(value):
    """Format a numeric value with comma thousands and no decimals."""
    if value is None or value == "":
        return "0"
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return value
    return f"{amount:,.0f}"
