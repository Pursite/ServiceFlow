from django.db.models import Q

from .models import BusinessCategory, Profession, ServiceTemplate


def active_entries(model, search):
    entries = model.objects.filter(is_active=True)
    if search:
        entries = entries.filter(Q(name__icontains=search) | Q(name_fa__icontains=search))
    return entries


def business_categories(search=""):
    return active_entries(BusinessCategory, search)


def professions(search="", business_category=None, medical_discipline=None):
    entries = active_entries(Profession, search)
    if business_category is not None:
        entries = entries.filter(
            business_categories__slug=business_category, business_categories__is_active=True
        )
    if medical_discipline is not None:
        entries = entries.filter(medical_discipline=medical_discipline)
    return entries


def service_templates(search="", business_category=None, profession=None):
    entries = active_entries(ServiceTemplate, search)
    if business_category is not None:
        entries = entries.filter(
            business_categories__slug=business_category, business_categories__is_active=True
        )
    if profession is not None:
        entries = entries.filter(professions__slug=profession, professions__is_active=True)
    return entries
