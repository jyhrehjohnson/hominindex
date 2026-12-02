"""Write a blank scoring sheet for one or more fossils, ready to fill in and load with import_fossil_scores.

Characters are chosen from the fossil's element (Fossil.element_type matched to a SkeletalElement name);
if the element isn't in the SkeletalElement table, all characters in the fossil's anatomical region are
used. Characters already scored for the fossil are left out unless --include-scored.

Usage (from the project folder):
  python manage.py make_scoring_sheet "KNM-ER 406" --out sheets/KNM-ER_406.csv
  python manage.py make_scoring_sheet "KNM-ER 406" "OH 5" --out sheets/boisei.csv --assigned-by "J. Johnson"
  python manage.py make_scoring_sheet "KNM-ER 406" --region      # use the whole region, not the element

Fill in state_code (and confidence, notes...) and leave rows you can't score blank: blank rows are skipped
on import. The extra 'element', 'region' and 'states' columns are there to help you and are ignored on import.
Then:
  python manage.py import_fossil_scores sheets/KNM-ER_406.csv            # check
  python manage.py import_fossil_scores sheets/KNM-ER_406.csv --commit   # load
"""
import csv
import os

from django.core.management.base import BaseCommand, CommandError

from hominindex.automation import state_summary
from hominindex.models import REGIONAL_CHOICES, Character, Fossil, SkeletalElement

COLUMNS = ['fossil_id', 'character_id', 'character', 'state_code', 'source', 'page', 'confidence', 'assigned_by',
           'assigned_date', 'notes', 'element', 'region', 'states']


class Command(BaseCommand):
    help = "Write a blank scoring sheet (CSV) for fossils, for import_fossil_scores."

    def add_arguments(self, parser):
        parser.add_argument('fossil_ids', nargs='+', help='Catalog numbers, exactly as in the database')
        parser.add_argument('--out', required=True, help='CSV file to write')
        parser.add_argument('--region', action='store_true', help="Use every character in the fossil's region")
        parser.add_argument('--include-scored', action='store_true', help='Include characters already scored')
        parser.add_argument('--assigned-by', default='', help='Pre-fill the assigned_by column')
        parser.add_argument('--source', default='', help='Pre-fill the source column (citation_key)')

    def handle(self, *args, **opts):
        region_names = dict(REGIONAL_CHOICES)
        rows = []
        for fid in opts['fossil_ids']:
            fossil = Fossil.objects.filter(fossil_id__iexact=fid.strip()).first()
            if fossil is None:
                raise CommandError(f"No fossil with catalog number '{fid}'")
            element = None if opts['region'] else \
                SkeletalElement.objects.filter(name__iexact=(fossil.element_type or '').strip()).first()
            if element:
                chars = element.characters.all()
                basis = f"element '{element.name}'"
            elif fossil.anatomical_region:
                chars = Character.objects.filter(anatomical_region=fossil.anatomical_region)
                basis = f"region '{region_names.get(fossil.anatomical_region)}'"
                if not opts['region']:
                    basis += f" (element '{fossil.element_type}' is not in the SkeletalElement table)"
            else:
                raise CommandError(f"{fossil.fossil_id} has no element or region to choose characters by")
            if not opts['include_scored']:
                chars = chars.exclude(states__fossil_character_states__fossil=fossil)
            chars = chars.distinct().prefetch_related('states', 'skeletal_elements').order_by('character')
            n = 0
            for c in chars:
                rows.append([fossil.fossil_id, c.id, c.character, '', opts['source'], '', '', opts['assigned_by'],
                             '', '', ', '.join(e.name for e in c.skeletal_elements.all()),
                             region_names.get(c.anatomical_region, ''), state_summary(c.states.all())])
                n += 1
            self.stdout.write(f"{fossil.fossil_id}: {n} characters from {basis}")
        folder = os.path.dirname(opts['out'])
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(opts['out'], 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(COLUMNS)
            w.writerows(rows)
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(rows)} rows to {opts['out']}"))
