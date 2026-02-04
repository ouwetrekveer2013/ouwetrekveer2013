from django import template

register = template.Library()


@register.filter
def startswith(value, arg):
    if not value:
        return False
    return str(value).startswith(str(arg))
