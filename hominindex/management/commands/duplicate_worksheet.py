"""Write a worksheet of candidate duplicate pairs to decide (see the duplicate protocol).

Usage (from the project folder):
  python manage.py duplicate_worksheet --out review/all.csv
  python manage.py duplicate_worksheet --element Temporal --out review/temporal.csv
  python manage.py duplicate_worksheet --region DEN --out review/dental.csv
  python manage.py duplicate_worksheet --add 41,169 --add 12,300 --out review/extra.csv   # pairs found by browsing

Pairs are found by name (same name, same words reordered, near-identical spelling) and, for characters on the
same skeletal element, by shared content words (--word-overlap, default 0.6). Pairs already in the decision
log are left out unless --include-decided.

Fill in, per row (open the file in Excel or Numbers; save as CSV):
  outcome        SAME, VARIANT, RELATED, DIFFERENT or ERROR (blank = not decided yet; the row is skipped)
  keep_id        SAME / VARIANT: the id of the character to keep (a_id or b_id)
  relation       RELATED: SPLIT_INTO, NARROWER, OVERLAPS or NOT_INDEPENDENT, read as "from <relation> to"
  relation_from  RELATED: a or b, the character the relation reads from (default a)
  relation_source  RELATED, optional: citation_key of the publication where the split or change was made
  rename_a / rename_b   optional new names
  reason         why (goes into the decision log)
  decided_by     your name or initials (required)
  needs_review   yes if a second reviewer should check it (VARIANT and RELATED always get reviewed)
Then:  python manage.py apply_duplicate_decisions review/temporal.csv   (dry run; add --commit)
"""
import csv
import os
from itertools import combinations

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Prefetch, Q

from hominindex.automation import contrasting, duplicate_reason, norm, words
from hominindex.models import Character, CharacterPublication, DuplicateDecision, SkeletalElement

COLUMNS = ['pair', 'a_id', 'a_name', 'a_description', 'a_states', 'a_elements', 'a_sources',
           'b_id', 'b_name', 'b_description', 'b_states', 'b_elements', 'b_sources', 'found_by',
           'outcome', 'keep_id', 'relation', 'relation_from', 'relation_source', 'rename_a', 'rename_b', 'reason',
           'decided_by', 'needs_review']


def describe(c):
    states = '; '.join(f"{s.state_name} ({s.state_code})" for s in c.states.all()) or (c.state_code or '')
    elements = '; '.join(e.name for e in c.skeletal_elements.all()) or (c.skeletal_element or '')
    sources = '; '.join(f"{cp.publication.citation_key}" + (f" #{cp.character_number}" if cp.character_number else '')
                        for cp in c.character_publications.all())
    return [c.pk, c.character, c.description or '', states, elements, sources]


class Command(BaseCommand):
    help = "Write candidate duplicate pairs to a CSV worksheet for review."

    def add_arguments(self, parser):
        parser.add_argument('--out', required=True)
        parser.add_argument('--element', help='Only pairs involving this skeletal element (name)')
        parser.add_argument('--region', help='Only pairs involving this region code (CR, DEN, CF, POST)')
        parser.add_argument('--similarity', type=float, default=0.9, help='Name similarity threshold (0-1)')
        parser.add_argument('--word-overlap', type=float, default=0.6,
                            help='Shared content words for same-element pairs (0-1; 0 turns this pass off)')
        parser.add_argument('--add', action='append', default=[], metavar='ID,ID',
                            help='Add a pair by hand (repeatable)')
        parser.add_argument('--include-decided', action='store_true')

    def handle(self, *args, **opts):
        chars = list(Character.objects.filter(synonym_of__isnull=True).prefetch_related(
            'states', 'skeletal_elements',
            Prefetch('character_publications',
                     queryset=CharacterPublication.objects.select_related('publication')
                     .order_by('publication__year'))).order_by('id'))
        by_id = {c.pk: c for c in chars}
        scope = set(by_id)
        if opts['element']:
            el = SkeletalElement.objects.filter(name__iexact=opts['element']).first()
            if el is None:
                raise CommandError(f"No skeletal element '{opts['element']}'")
            scope = {c.pk for c in chars if el in c.skeletal_elements.all()
                     or (c.skeletal_element or '').strip().lower() == el.name.lower()}
        if opts['region']:
            scope &= {c.pk for c in chars if c.anatomical_region == opts['region'].upper()}

        decided = set()
        if not opts['include_decided']:
            for a, b in DuplicateDecision.objects.values_list('character_a_id', 'character_b_id'):
                decided.add(frozenset((a, b)))

        def elements(c):
            names = {e.name.lower() for e in c.skeletal_elements.all()}
            if c.skeletal_element:
                names.add(c.skeletal_element.strip().lower())
            return names

        pairs = {}
        for a, b in combinations(chars, 2):
            if a.pk not in scope and b.pk not in scope:
                continue
            key = frozenset((a.pk, b.pk))
            if key in decided:
                continue
            why = duplicate_reason(a.character, b.character, opts['similarity'])
            if not why and opts['word_overlap'] and elements(a) & elements(b):
                wa, wb = words(a.character), words(b.character)
                if wa and wb:
                    share = len(wa & wb) / len(wa | wb)
                    if share >= opts['word_overlap'] and not contrasting(norm(a.character), norm(b.character)):
                        why = f"same element, {share:.0%} shared words"
            if why:
                pairs[key] = (a, b, why)
        for spec in opts['add']:
            try:
                ia, ib = (int(x) for x in spec.split(','))
                pairs[frozenset((ia, ib))] = (by_id[ia], by_id[ib], 'added by hand')
            except (ValueError, KeyError):
                raise CommandError(f"--add {spec}: give two ids of accepted characters, e.g. --add 41,169")

        folder = os.path.dirname(opts['out'])
        if folder:
            os.makedirs(folder, exist_ok=True)
        rows = sorted(pairs.values(), key=lambda p: (p[2] != 'added by hand', p[0].character.lower()))
        with open(opts['out'], 'w', newline='', encoding='utf-8-sig') as f:  # -sig: Excel reads accents correctly
            w = csv.writer(f)
            w.writerow(COLUMNS)
            for i, (a, b, why) in enumerate(rows, start=1):
                w.writerow([i] + describe(a) + describe(b) + [why] + [''] * 10)
        self.stdout.write(self.style.SUCCESS(f"Wrote {len(rows)} candidate pair(s) to {opts['out']}"))
        if not opts['include_decided'] and decided:
            self.stdout.write(f"({len(decided)} pair(s) already in the decision log were left out.)")
