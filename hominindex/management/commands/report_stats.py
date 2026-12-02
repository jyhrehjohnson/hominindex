"""Write summary statistics for the database to a folder of CSV files.

Usage (from the project folder):
  python manage.py report_stats                      # writes to reports/<today>/
  python manage.py report_stats --out reports/denne  # choose the folder
  python manage.py report_stats --roles CHAR USE DESC STATE   # count every kind of source link

Files written:
  summary.csv            totals and headline numbers (including the duplication rate from merged synonyms)
  by_region.csv          characters per anatomical region
  by_element.csv         characters per skeletal element (from the linked skeletal elements)
  by_publication.csv     characters per publication, split by anatomical region and by link role
  analysis_method.csv    one row per character: how many parsimony / Bayesian sources use it
  pairwise_overlap.csv   one row per pair of publications: characters in common

A character counts as "used" by a publication when it is linked to that publication with one of the
--roles (default: CHAR = character definition and USE = used or cited) or when that publication has a
taxon coding for it. Each publication's method comes from its "analysis method" field; publications
with no method recorded are reported as "not recorded" so you can see what is left to fill in.
"""
import csv
import os
from collections import Counter, defaultdict
from datetime import date
from itertools import combinations

from django.core.management.base import BaseCommand
from django.db.models import Count, Q

from hominindex.models import (ANALYSIS_METHOD_CHOICES, REGIONAL_CHOICES, SOURCE_ROLE_CHOICES, Character,
                               CharacterPublication, CharacterState, Fossil, FossilCharacterState, Publication,
                               SkeletalElement, TaxonCharacterState)

REGION = dict(REGIONAL_CHOICES)
METHOD = dict(ANALYSIS_METHOD_CHOICES)
PARSIMONY = {'PARS', 'BOTH'}
BAYESIAN = {'BAYES', 'BOTH'}


def pct(n, d):
    return round(100 * n / d, 1) if d else ''


class Command(BaseCommand):
    help = "Write summary statistics (counts, analysis-method usage, pairwise overlap) to CSV files."

    def add_arguments(self, parser):
        parser.add_argument('--out', default=None, help="Output folder (default: reports/<today>)")
        parser.add_argument('--roles', nargs='+', default=['CHAR', 'USE'],
                            choices=[r for r, _ in SOURCE_ROLE_CHOICES],
                            help="Link roles that count as a publication using a character (default: CHAR USE)")

    def write(self, name, header, rows):
        path = os.path.join(self.out, name)
        with open(path, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
        self.stdout.write(f"  {path}")

    def handle(self, *args, **opts):
        self.out = opts['out'] or os.path.join('reports', date.today().isoformat())
        os.makedirs(self.out, exist_ok=True)

        chars = {c.id: c for c in Character.objects.filter(synonym_of__isnull=True).prefetch_related('skeletal_elements')}
        n_synonyms = Character.objects.filter(synonym_of__isnull=False).count()
        pubs = {p.id: p for p in Publication.objects.all()}

        # character id -> set of publication ids that use it
        uses = defaultdict(set)
        role_counts = defaultdict(Counter)  # pub id -> role -> n characters
        for cp in CharacterPublication.objects.filter(character__synonym_of__isnull=True).values(
                'character_id', 'publication_id', 'role'):
            role_counts[cp['publication_id']][cp['role']] += 1
            if cp['role'] in opts['roles']:
                uses[cp['character_id']].add(cp['publication_id'])
        for ts in TaxonCharacterState.objects.filter(character__synonym_of__isnull=True).values(
                'character_id', 'publication_id').distinct():
            uses[ts['character_id']].add(ts['publication_id'])

        used_by = defaultdict(set)  # pub id -> character ids
        for cid, pids in uses.items():
            for pid in pids:
                used_by[pid].add(cid)

        # --- analysis method, one row per character
        method_rows, category = [], Counter()
        for cid, c in sorted(chars.items(), key=lambda kv: kv[1].character.lower()):
            pids = uses.get(cid, set())
            methods = [pubs[p].analysis_method for p in pids]
            n_pars = sum(m in PARSIMONY for m in methods)
            n_bayes = sum(m in BAYESIAN for m in methods)
            n_unrec = sum(m is None or m == '' for m in methods)
            if not pids:
                cat = 'not linked to any source'
            elif n_pars and n_bayes:
                cat = 'parsimony and Bayesian'
            elif n_pars:
                cat = 'parsimony only'
            elif n_bayes:
                cat = 'Bayesian only'
            elif n_unrec:
                cat = 'method not recorded'
            else:
                cat = 'no parsimony or Bayesian source'
            category[cat] += 1
            method_rows.append([cid, c.character, REGION.get(c.anatomical_region, ''), len(pids), n_pars, n_bayes,
                                n_unrec, cat, '; '.join(sorted(pubs[p].citation_key for p in pids))])

        # --- summary
        n = len(chars)
        n_used = sum(1 for c in chars if uses.get(c))
        n_multi = sum(1 for c in chars if len(uses.get(c, ())) > 1)
        unrecorded = [p.citation_key for p in pubs.values() if not p.analysis_method]
        summary = [
            ['Characters (accepted)', n, ''],
            ['Synonyms (duplicate characters merged into another)', n_synonyms, ''],
            ['Duplication rate: synonyms / all character records', n_synonyms,
             pct(n_synonyms, n + n_synonyms)],
            ['Character states', CharacterState.objects.count(), ''],
            ['Skeletal elements', SkeletalElement.objects.count(), ''],
            ['Publications', len(pubs), ''],
            ['Fossils', Fossil.objects.count(), ''],
            ['Fossil scores', FossilCharacterState.objects.count(), ''],
            ['Taxon codings', TaxonCharacterState.objects.count(), ''],
            ['Characters used by at least one source', n_used, pct(n_used, n)],
            ['Characters used by more than one source', n_multi, pct(n_multi, n)],
        ]
        for cat in ['parsimony only', 'Bayesian only', 'parsimony and Bayesian', 'no parsimony or Bayesian source',
                    'method not recorded', 'not linked to any source']:
            summary.append([f'Characters: {cat}', category[cat], pct(category[cat], n)])
        summary.append(['Publications with no analysis method recorded', len(unrecorded), '; '.join(sorted(unrecorded))])
        summary.append(['Roles counted as "used"', ' '.join(opts['roles']), ''])

        self.stdout.write(f"Writing reports to {self.out}/")
        self.write('summary.csv', ['measure', 'value', 'percent of characters / notes'], summary)

        # --- by region
        reg = Counter(c.anatomical_region or '' for c in chars.values())
        self.write('by_region.csv', ['region_code', 'region', 'characters', 'percent'],
                   [[k, REGION.get(k, '(none)'), v, pct(v, n)] for k, v in reg.most_common()])

        # --- by element
        el_rows = []
        for el in SkeletalElement.objects.annotate(
                nc=Count('characters', filter=Q(characters__synonym_of__isnull=True))).order_by('-nc', 'name'):
            el_rows.append([el.name, REGION.get(el.anatomical_region, ''), el.nc, pct(el.nc, n)])
        no_el = sum(1 for c in chars.values() if not c.skeletal_elements.all())
        el_rows.append(['(no element linked)', '', no_el, pct(no_el, n)])
        self.write('by_element.csv', ['element', 'default_region', 'characters', 'percent'], el_rows)

        # --- by publication
        reg_codes = [r for r, _ in REGIONAL_CHOICES]
        role_codes = [r for r, _ in SOURCE_ROLE_CHOICES]
        pub_rows = []
        for p in sorted(pubs.values(), key=lambda p: (p.year or 0, p.citation_key)):
            cids = used_by.get(p.id, set())
            r = Counter(chars[c].anatomical_region for c in cids)
            pub_rows.append([p.citation_key, p.year or '', METHOD.get(p.analysis_method, 'not recorded'), len(cids)]
                            + [r[x] for x in reg_codes] + [role_counts[p.id][x] for x in role_codes]
                            + [TaxonCharacterState.objects.filter(publication=p).count()])
        self.write('by_publication.csv',
                   ['citation_key', 'year', 'analysis_method', 'characters_used']
                   + [f'used_{REGION[x].lower()}' for x in reg_codes]
                   + [f'links_{x}' for x in role_codes] + ['taxon_codings'], pub_rows)

        self.write('analysis_method.csv',
                   ['character_id', 'character', 'region', 'n_sources', 'n_parsimony_sources', 'n_bayesian_sources',
                    'n_sources_method_not_recorded', 'category', 'sources'], method_rows)

        # --- pairwise overlap
        pair_rows = []
        active = sorted((p for p in pubs.values() if used_by.get(p.id)), key=lambda p: (p.year or 0, p.citation_key))
        for a, b in combinations(active, 2):
            sa, sb = used_by[a.id], used_by[b.id]
            shared = len(sa & sb)
            union = len(sa | sb)
            pair_rows.append([a.citation_key, b.citation_key, len(sa), len(sb), shared,
                              pct(shared, len(sa)), pct(shared, len(sb)), round(shared / union, 3) if union else ''])
        self.write('pairwise_overlap.csv',
                   ['source_a', 'source_b', 'n_a', 'n_b', 'shared', 'pct_of_a_shared', 'pct_of_b_shared', 'jaccard'],
                   pair_rows)

        self.stdout.write(self.style.SUCCESS(
            f"{n} characters; {n_used} used by a source, {n_multi} by more than one. "
            f"{len(unrecorded)} publication(s) still need an analysis method."))
