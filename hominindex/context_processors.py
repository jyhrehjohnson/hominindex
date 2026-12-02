from django.conf import settings


def site(request):
    """Release and citation details for every page (footer, About page)."""
    return {
        'site_version': settings.HOMINDEX_VERSION,
        'site_release_date': settings.HOMINDEX_RELEASE_DATE,
        'site_doi': settings.HOMINDEX_DOI,
        'site_repo_url': settings.HOMINDEX_REPO_URL,
        'site_issues_url': settings.HOMINDEX_ISSUES_URL,
        'site_contact_email': settings.HOMINDEX_CONTACT_EMAIL,
        'site_data_license': settings.HOMINDEX_DATA_LICENSE,
        'site_data_license_url': settings.HOMINDEX_DATA_LICENSE_URL,
        'admin_enabled': settings.ADMIN_ENABLED,
        'admin_url': '/' + settings.ADMIN_URL,
    }
