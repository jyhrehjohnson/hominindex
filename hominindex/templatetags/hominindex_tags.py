from django import template
from django.urls import NoReverseMatch, reverse

from ..conf import app_settings

register = template.Library()


@register.simple_tag
def hominindex_site():
    """Release and citation details for HominIndex's own pages (footer, About, Data).

    base.html does `{% hominindex_site as hominindex %}`, so the values reach only pages that extend it,
    not every page of a site that installs HominIndex.
    """
    try:
        admin_url = reverse('admin:index')  # absent when the project doesn't mount the admin
    except NoReverseMatch:
        admin_url = ''
    return {
        'version': app_settings.VERSION,
        'release_date': app_settings.RELEASE_DATE,
        'doi': app_settings.DOI,
        'repo_url': app_settings.REPO_URL,
        'issues_url': app_settings.ISSUES_URL,
        'contact_email': app_settings.CONTACT_EMAIL,
        'data_license': app_settings.DATA_LICENSE,
        'data_license_url': app_settings.DATA_LICENSE_URL,
        'admin_url': admin_url,
    }
