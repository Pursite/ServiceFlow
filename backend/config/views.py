from django.http import HttpResponse
from django.template.loader import get_template
from django.views.decorators.http import require_safe


@require_safe
def landing(request):
    # Skip request context processors so rendering never loads user or session data.
    return HttpResponse(get_template("landing.html").render())
