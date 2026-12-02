from django import template

from apps.core.money import format_usd


register = template.Library()
register.filter('usd', format_usd)
