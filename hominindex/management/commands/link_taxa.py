"""Match every taxon coding's name as written ('P_boisei') to the Taxon table.

Usage (from the project folder):
  python manage.py link_taxa                 # match what can be matched; list names with no taxon
  python manage.py link_taxa --create        # also create a Taxon for each unmatched name
  python manage.py link_taxa --rematch       # redo every coding, not only unmatched ones

Abbreviated genera are matched automatically (P_boisei, P. boisei -> Paranthropus boisei) unless the
abbreviation could mean two taxa. For anything else (old names, matrix labels), add an alias to the taxon
in the admin; it is used from then on.
"""
from collections import Counter

from django.core.management.base import BaseCommand

from hominindex.automation import resolve_taxon, taxon_index
from hominindex.models import Taxon, TaxonCharacterState


class Command(BaseCommand):
    help = "Link taxon codings to the Taxon table by name."

    def add_arguments(self, parser):
        parser.add_argument('--create', action='store_true', help='Create a Taxon for each unmatched name')
        parser.add_argument('--rematch', action='store_true', help='Re-match codings that already have a taxon')

    def handle(self, *args, **opts):
        qs = TaxonCharacterState.objects.all()
        if not opts['rematch']:
            qs = qs.filter(taxon_ref__isnull=True)
        index = taxon_index()
        matched, unmatched = 0, Counter()
        for ts in qs.only('id', 'taxon', 'taxon_ref_id'):
            t = resolve_taxon(ts.taxon, index)
            if t is None and opts['create']:
                name = ' '.join(ts.taxon.replace('_', ' ').split())
                t, _ = Taxon.objects.get_or_create(name=name, defaults={
                    'rank': 'SPECIES' if len(name.split()) == 2 else 'GENUS' if len(name.split()) == 1 else 'GROUP',
                    'notes': 'Created by link_taxa from a matrix label; check the name and rank.'})
                index = taxon_index()
                self.stdout.write(f"  created taxon '{t.name}'")
            if t is None:
                unmatched[ts.taxon] += 1
            elif t.pk != ts.taxon_ref_id:
                TaxonCharacterState.objects.filter(pk=ts.pk).update(taxon_ref=t)
                matched += 1
        self.stdout.write(self.style.SUCCESS(f"Matched {matched} coding(s)."))
        if unmatched:
            self.stdout.write(self.style.WARNING(f"{sum(unmatched.values())} coding(s) still have no taxon:"))
            for name, n in unmatched.most_common():
                self.stdout.write(f"  {name}  ({n} codings)")
            self.stdout.write("Add these as taxa or aliases in the admin, or rerun with --create.")
