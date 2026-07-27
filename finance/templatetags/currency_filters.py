from django import template

register = template.Library()

@register.filter
def idr(value):
    try:
        amount = float(value)
    except (TypeError, ValueError):
        return value

    formatted = f"{amount:,.0f}"
    return formatted.replace(",", ".")
