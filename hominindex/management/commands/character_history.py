"""Write each character's history through the literature to CSV files.

Usage (from the project folder):
  python manage.py character_history                    # writes to reports/history-<today>/
  python manage.py character_history --out reports/history

Files:
  timeline.csv     one row per character per source, oldest first: version type, where it was taken from,
                   the source's number, wording and states
  stability.csv    one row per character: how many sources use it, its first source, how often it was
                   changed (by version type), how many distinct state schemes, synonyms and relationships
  borrowing.csv    one row per pair of sources: characters they share, and how many the later one says it
                   took from the earlier one
  relations.csv    relationships between characters (split into, narrower than, overlaps, not independent)
  decisions.csv    the duplicate decision log, with review status
  summary.csv      headline numbers, including how much of the history has been recorded so far
"""
import csv
import os
from collections import Counter, defaultdict
from datetime import date
from itertools import combinations

from django.core.management.base import BaseCommand
from django.db.models import Prefetch

from hominindex.models import (VERSION_TYPE_CHOICES, Character, CharacterPublication, CharacterRelation,
                               DuplicateDecision)

VERSION = dict(VERSION_TYPE_CHOICES)


def scheme(link):
    """A source's state scheme, as a comparable key (labels only, case and spacing ignored)."""
    states = list(link.source_states.all())
    if not states:
        return None
    return tuple(sorted(' '.join(s.source_label.split()).lower() for s in states))


class Command(BaseCommand):
    help = "Write character timelines, stability, borrowing between sources, relationships and decisions."

    def add_arguments(self, parser):
        parser.add_argument('--out', default=None)

    def write(self, name, header, rows):
        path = os.path.join(self.out, name)
        with open(path, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
        self.stdout.write(f"  {path}")

    def handle(self, *args, **opts):
        self.out = opts['out'] or os.path.join('reports', f"history-{date.today().isoformat()}")
        os.makedirs(self.out, exist_ok=True)
        self.stdout.write(f"Writing to {self.out}/")
        links_qs = CharacterPublication.objects.select_related('publication', 'derived_from') \
            .prefetch_related('source_states__maps_to').order_by('publication__year', 'publication__citation_key')
        chars = list(Character.objects.filter(synonym_of__isnull=True)
                     .prefetch_related(Prefetch('character_publications', queryset=links_qs), 'synonyms')
                     .order_by('character'))
        rel_count = Counter()
        for r in CharacterRelation.objects.all():
            rel_count[r.from_character_id] += 1
            rel_count[r.to_character_id] += 1

        timeline, stability = [], []
        assessed = total_links = with_states = with_derived = 0
        for c in chars:
            per_pub = {}
            for link in c.character_publications.all():
                cur = per_pub.get(link.publication_id)
                score = (bool(link.version_type), bool(link.derived_from_id), len(link.source_states.all()))
                if cur is None or score > cur[0]:
                    per_pub[link.publication_id] = (score, link)
            links = sorted((l for _, l in per_pub.values()),
                           key=lambda l: (l.publication.year or 9999, l.publication.citation_key))
            for l in links:
                total_links += 1
                assessed += bool(l.version_type)
                with_states += bool(l.source_states.all())
                with_derived += bool(l.derived_from_id)
                timeline.append([
                    c.pk, c.character, l.publication.year or '', l.publication.citation_key, l.get_role_display(),
                    l.character_number or '', VERSION.get(l.version_type, ''),
                    l.derived_from.citation_key if l.derived_from else '', l.original_wording or '',
                    '; '.join(f"{s.source_label} ({s.source_code})" +
                              (' -> ' + '/'.join(m.state_code for m in s.maps_to.all()) if s.maps_to.all() else '')
                              for s in l.source_states.all())])
            versions = Counter(l.version_type for l in links if l.version_type)
            schemes = {scheme(l) for l in links} - {None}
            wordings = {' '.join(l.original_wording.split()).lower() for l in links if l.original_wording}
            first = links[0] if links else None
            original = next((l for l in links if l.version_type == 'ORIGINAL'), None)
            years = [l.publication.year for l in links if l.publication.year]
            stability.append([
                c.pk, c.character, len(links),
                (original or first).publication.citation_key if links else '',
                'recorded' if original else ('earliest linked' if first else ''),
                min(years) if years else '', max(years) if years else '',
                sum(1 for l in links if l.version_type), len(links) - sum(1 for l in links if l.version_type)]
                + [versions.get(k, 0) for k in VERSION]
                + [len(schemes), len(wordings), c.synonyms.count(), rel_count[c.pk]])

        self.write('timeline.csv', ['character_id', 'character', 'year', 'source', 'role', 'number_in_source',
                                    'version_type', 'taken_from', 'original_wording', 'source_states'], timeline)
        self.write('stability.csv', ['character_id', 'character', 'n_sources', 'first_source', 'first_source_is',
                                     'first_year', 'last_year', 'n_assessed', 'n_not_assessed']
                   + [f"n_{k.lower()}" for k in VERSION]
                   + ['n_state_schemes', 'n_distinct_wordings', 'n_synonyms', 'n_relationships'], stability)

        # borrowing between sources
        pubs_of = defaultdict(set)
        derived = Counter()
        pub_info = {}
        for l in CharacterPublication.objects.filter(character__synonym_of__isnull=True).select_related(
                'publication', 'derived_from'):
            pubs_of[l.character_id].add(l.publication_id)
            pub_info[l.publication_id] = l.publication
            if l.derived_from_id:
                derived[(l.derived_from_id, l.publication_id)] += 1
                pub_info[l.derived_from_id] = l.derived_from
        shared = Counter()
        for pubs in pubs_of.values():
            for a, b in combinations(sorted(pubs), 2):
                shared[(a, b)] += 1
        borrow = []
        for (a, b), n in shared.items():
            pa, pb = pub_info[a], pub_info[b]
            early, late = (pa, pb) if (pa.year or 0, pa.citation_key) <= (pb.year or 0, pb.citation_key) else (pb, pa)
            borrow.append([early.citation_key, early.year or '', late.citation_key, late.year or '', n,
                           derived[(early.pk, late.pk)]])
        for (src, dst), n in derived.items():
            if frozenset((src, dst)) not in {frozenset(k) for k in shared}:
                borrow.append([pub_info[src].citation_key, pub_info[src].year or '', pub_info[dst].citation_key,
                               pub_info[dst].year or '', 0, n])
        borrow.sort(key=lambda r: (-r[4], r[0], r[2]))
        self.write('borrowing.csv', ['earlier_source', 'earlier_year', 'later_source', 'later_year',
                                     'shared_characters', 'later_says_taken_from_earlier'], borrow)

        self.write('relations.csv', ['from_id', 'from_character', 'relation', 'to_id', 'to_character', 'source'],
                   [[r.from_character_id, r.from_character.character, r.get_relation_type_display(),
                     r.to_character_id, r.to_character.character,
                     r.publication.citation_key if r.publication else '']
                    for r in CharacterRelation.objects.select_related('from_character', 'to_character',
                                                                      'publication')])
        self.write('decisions.csv', ['date', 'name_a', 'name_b', 'outcome', 'kept', 'reason', 'decided_by',
                                     'review_status', 'reviewed_by', 'applied'],
                   [[d.decided_on, d.name_a, d.name_b, d.get_outcome_display(), d.kept.character if d.kept else '',
                     d.reason, d.decided_by, d.get_review_status_display(), d.reviewed_by, d.applied]
                    for d in DuplicateDecision.objects.select_related('kept').order_by('created_at')])

        dec = Counter(DuplicateDecision.objects.values_list('outcome', flat=True))
        review = Counter(DuplicateDecision.objects.values_list('review_status', flat=True))
        pct = lambda n, d: f"{100 * n / d:.1f}%" if d else ''  # noqa: E731
        summary = [
            ['Accepted characters', len(chars), ''],
            ['Source versions (character x source)', total_links, ''],
            ['Source versions with a version type', assessed, pct(assessed, total_links)],
            ['Source versions with source states', with_states, pct(with_states, total_links)],
            ['Source versions with "taken from"', with_derived, pct(with_derived, total_links)],
            ['Characters with a recorded original definition', sum(1 for r in stability if r[4] == 'recorded'), ''],
            ['Relationships between characters', CharacterRelation.objects.count(), ''],
        ] + [[f"Decisions: {k}", v, ''] for k, v in sorted(dec.items())] + \
            [[f"Review status: {k}", v, ''] for k, v in sorted(review.items())]
        self.write('summary.csv', ['measure', 'value', 'percent'], summary)
        self.stdout.write(self.style.SUCCESS(
            f"{len(chars)} characters; {assessed} of {total_links} source versions assessed so far."))
