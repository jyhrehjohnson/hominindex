"""Fill publication details (authors, year, title, journal, volume, issue, pages, URL) from each DOI via Crossref.

Usage (from the project folder):
  python manage.py fill_from_doi                     # dry run: shows what would change
  python manage.py fill_from_doi --commit            # fill blank fields
  python manage.py fill_from_doi --overwrite --commit   # replace existing values with Crossref's too
  python manage.py fill_from_doi --only Strait1997 Dembo2015

Set CROSSREF_MAILTO = 'you@utexas.edu' in config/settings.py to use Crossref's faster "polite" service.
Publications with no DOI are listed so you can add one.
"""
from django.core.management.base import BaseCommand

from hominindex.automation import apply_crossref
from hominindex.models import Publication


class Command(BaseCommand):
    help = "Fill publication fields from their DOI (Crossref). Dry run unless --commit."

    def add_arguments(self, parser):
        parser.add_argument('--commit', action='store_true')
        parser.add_argument('--overwrite', action='store_true', help='Replace existing values, not only blanks')
        parser.add_argument('--only', nargs='+', metavar='CITATION_KEY')

    def handle(self, *args, **opts):
        qs = Publication.objects.order_by('citation_key')
        if opts['only']:
            qs = qs.filter(citation_key__in=opts['only'])
        no_doi = []
        for p in qs:
            if not p.doi:
                no_doi.append(p.citation_key)
                continue
            before = {f: getattr(p, f) for f in ('authors', 'year', 'title', 'journal', 'volume', 'issue',
                                                 'pages', 'url', 'doi')}
            try:
                changed = apply_crossref(p, overwrite=opts['overwrite'])
            except ValueError as e:
                self.stdout.write(self.style.ERROR(f"{p.citation_key}: {e}"))
                continue
            if not changed:
                self.stdout.write(f"{p.citation_key}: nothing to fill")
                continue
            self.stdout.write(self.style.MIGRATE_HEADING(p.citation_key))
            for f in changed:
                self.stdout.write(f"  {f}: {before[f]!r} -> {getattr(p, f)!r}")
            if opts['commit']:
                p.save()
        if no_doi:
            self.stdout.write(self.style.WARNING(f"\nNo DOI recorded for: {', '.join(no_doi)}"))
        if not opts['commit']:
            self.stdout.write(self.style.WARNING('\nDry run: nothing was written. Add --commit to save.'))
