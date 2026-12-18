"""Checks a built HominIndex wheel: templates, static files, migrations and commands are included and work.

Run from outside the checkout, in a fresh venv with only the wheel installed (see .github/workflows/tests.yml).
"""
import pathlib
import django
from django.conf import settings

settings.configure(
    INSTALLED_APPS=['django.contrib.admin', 'django.contrib.auth', 'django.contrib.contenttypes',
                    'django.contrib.sessions', 'django.contrib.messages', 'django.contrib.staticfiles',
                    'import_export', 'hominindex'],
    DATABASES={'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': ':memory:'}},
    TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'APP_DIRS': True}],
    STATIC_URL='static/', ROOT_URLCONF='hominindex.urls', USE_TZ=True,
)
django.setup()
import hominindex
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.db.migrations.loader import MigrationLoader
from django.template.loader import get_template

where = pathlib.Path(hominindex.__file__).parent
assert 'site-packages' in str(where), where
for name in ('base', 'home', 'about', 'downloads', 'skeleton_explorer', 'character_detail'):
    get_template(f'hominindex/{name}.html')
get_template('admin/hominindex/character/merge.html')
assert finders.find('hominindex/site.css'), 'site.css missing'
migrations = [k for k in MigrationLoader(None, ignore_no_migrations=True).disk_migrations if k[0] == 'hominindex']
assert len(migrations) >= 49, len(migrations)
call_command('makemigrations', 'hominindex', '--check', '--dry-run')
call_command('migrate', verbosity=0)  # every migration runs (in memory)
from django.core.management import get_commands
assert get_commands()['check_data'] == 'hominindex'  # management commands are found
print(f'OK: installed at {where}; templates, static, {len(migrations)} migrations, commands')
