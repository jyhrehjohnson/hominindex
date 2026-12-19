"""HominIndex's settings, with defaults.

A project that installs HominIndex sets only what differs, as HOMININDEX_<NAME> in its settings:

    HOMININDEX_VERSION = '1.0.0'
    HOMININDEX_DOI = '10.5281/zenodo.0000000'

The old names (HOMINDEX_<NAME>) still work but are deprecated; rename them when convenient.
Read values through `app_settings`, e.g. `app_settings.VERSION`.
"""
import warnings

from django.conf import settings

REPO_URL = 'https://github.com/jyhrehjohnson/hominindex'

DEFAULTS = {
    'VERSION': '0.9.0',                 # the data release shown in the footer, About page and downloads
    'RELEASE_DATE': '',                 # e.g. 2027-03-01
    'DOI': '',                          # Zenodo DOI once released
    'AUTHORS': 'Johnson, J.',
    'REPO_URL': REPO_URL,
    'ISSUES_URL': REPO_URL + '/issues',  # "Report a problem" links; '' to use the contact email instead
    'CONTACT_EMAIL': '',
    'DATA_LICENSE': 'CC BY 4.0',
    'DATA_LICENSE_URL': 'https://creativecommons.org/licenses/by/4.0/',
}


class AppSettings:
    prefix = 'HOMININDEX_'
    old_prefix = 'HOMINDEX_'

    def __getattr__(self, name):
        if name not in DEFAULTS:
            raise AttributeError(f'HominIndex has no setting {name}')
        if hasattr(settings, self.prefix + name):
            return getattr(settings, self.prefix + name)
        if hasattr(settings, self.old_prefix + name):
            warnings.warn(f'{self.old_prefix}{name} is deprecated; rename it {self.prefix}{name}.',
                          DeprecationWarning, stacklevel=2)
            return getattr(settings, self.old_prefix + name)
        return DEFAULTS[name]


app_settings = AppSettings()
