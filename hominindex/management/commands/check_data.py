"""Check the database for gaps and inconsistencies. Changes nothing.

Usage (from the project folder):
  python manage.py check_data                         # print a summary with a few examples per check
  python manage.py check_data --csv reports/issues.csv   # also write every issue to a CSV
  python manage.py check_data --show 20               # show more examples per check
  python manage.py check_data --similarity 0.85       # duplicate-name threshold (default 0.9)
  python manage.py check_data --strict                # exit with an error if any ERROR-level issue is found

Levels:
  ERROR    data that is wrong or contradictory (e.g. number_of_states does not match the states entered)
  WARNING  something missing that the reports depend on (e.g. a character with no source)
  INFO     worth a look but often fine (e.g. fossil scores that are your own observations)
"""
import csv
import os
import re
from collections import defaultdict
from itertools import combinations

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q

from hominindex.automation import compare_text_and_states, duplicate_reason
from hominindex.models import (CharacterRelation, DuplicateDecision, SourceState,
                               Character, CharacterPublication, FossilCharacterState, Publication, SkeletalElement,
                               TaxonCharacterState)

UBERON = re.compile(r'UBERON:\d{7}')
# Garbled characters left by a text-encoding problem (e.g. symbols that came through as ? or ◊)
GARBLED = re.compile(r'\?{2,}|\ufffd|◊|Ã|Â')



class Command(BaseCommand):
    help = "Report missing links, mismatched counts and possible duplicate characters. Read-only."

    def add_arguments(self, parser):
        parser.add_argument('--csv', help="Write every issue to this CSV file")
        parser.add_argument('--show', type=int, default=5, help="Examples to print per check (default 5)")
        parser.add_argument('--similarity', type=float, default=0.9,
                            help="Name similarity (0-1) above which two characters are flagged as possible duplicates")
        parser.add_argument('--strict', action='store_true', help="Exit with an error if any ERROR is found")

    def handle(self, *args, **opts):
        self.issues = []  # (level, check, model, id, name, detail)
        checks = defaultdict(list)

        def add(level, check, model, obj_id, name, detail=''):
            row = (level, check, model, obj_id, name, detail)
            self.issues.append(row)
            checks[(level, check)].append(row)

        chars = list(Character.objects.filter(synonym_of__isnull=True).annotate(
            n_states=Count('states', distinct=True),
            n_pubs=Count('character_publications', distinct=True),
            n_elements=Count('skeletal_elements', distinct=True),
            n_taxon=Count('taxon_scores', distinct=True)).order_by('id'))
        element_names = {e.name.lower() for e in SkeletalElement.objects.all()}

        # ---------------- characters
        for c in chars:
            name = c.character
            if c.n_pubs == 0 and c.n_taxon == 0:
                add('WARNING', 'Character has no source publication', 'Character', c.id, name)
            if c.n_elements == 0:
                detail = f"text field says '{c.skeletal_element}'" if c.skeletal_element else ''
                add('WARNING', 'Character has no linked skeletal element', 'Character', c.id, name, detail)
            if c.skeletal_element and c.skeletal_element.strip().lower() not in element_names:
                add('INFO', 'Skeletal element text does not match any SkeletalElement name', 'Character', c.id,
                    name, c.skeletal_element)
            if not c.anatomical_region:
                add('WARNING', 'Character has no anatomical region', 'Character', c.id, name)
            if not c.character_type:
                add('WARNING', 'Character has no character type (continuous/discrete)', 'Character', c.id, name)
            if c.character_type == 'D' and c.n_states == 0:
                add('WARNING', 'Discrete character has no states entered', 'Character', c.id, name)
            if c.n_states and c.number_of_states is not None and c.number_of_states != c.n_states:
                add('ERROR', 'number_of_states does not match the states entered', 'Character', c.id, name,
                    f"number_of_states={c.number_of_states}, states entered={c.n_states}")
            if c.character_type == 'D' and c.n_states == 1:
                add('ERROR', 'Discrete character has only one state', 'Character', c.id, name)
            if GARBLED.search(name) or GARBLED.search(c.description or ''):
                add('ERROR', 'Garbled text (encoding problem) in character name or description', 'Character',
                    c.id, name)
            if c.uberon_ID and not UBERON.fullmatch(c.uberon_ID.strip()):
                add('INFO', 'UBERON ID is not in the form UBERON:0000000', 'Character', c.id, name, c.uberon_ID)

        # state text vs. state records
        for c in Character.objects.filter(synonym_of__isnull=True).prefetch_related('states'):
            states = list(c.states.all())
            if not states or not c.state_code:
                continue
            status, detail = compare_text_and_states(c.state_code, states)
            if status == 'conflict':
                add('ERROR', 'State records disagree with the state text', 'Character', c.id, c.character, detail)
            elif status == 'missing':
                add('WARNING', 'State text lists states that have no record (sync_characters adds them)',
                    'Character', c.id, c.character, '; '.join(f"{n} ({k})" for k, n in detail))

        # ordered multistate characters whose states have no order
        for c in Character.objects.filter(multistate_type='OM', synonym_of__isnull=True).annotate(
                unordered=Count('states', filter=Q(states__state_order__isnull=True) | Q(states__state_order=0)),
                n=Count('states')).filter(n__gt=2, unordered__gt=1):
            add('WARNING', 'Ordered multistate character has states without a state_order', 'Character', c.id,
                c.character, f"{c.unordered} of {c.n} states have no order")

        # ---------------- possible duplicate characters
        thr = opts['similarity']
        for a, b in combinations(chars, 2):
            why = duplicate_reason(a.character, b.character, thr)
            if why:
                add('WARNING', 'Possible duplicate characters', 'Character', f"{a.id} & {b.id}",
                    f"{a.character}  |  {b.character}", why)

        # ---------------- synonyms (merged duplicates) should have nothing attached
        for c in Character.objects.filter(synonym_of__isnull=False).annotate(
                n=Count('states', distinct=True) + Count('character_publications', distinct=True)
                + Count('taxon_scores', distinct=True)).filter(n__gt=0):
            add('ERROR', 'Synonym still has states, sources or codings attached (merge it again)', 'Character',
                c.id, c.character, f"synonym of #{c.synonym_of_id}")

        # ---------------- history and duplicate decisions
        for ss in SourceState.objects.filter(maps_to__isnull=True, link__character__synonym_of__isnull=True) \
                .select_related('link__character', 'link__publication'):
            add('WARNING', 'Source state not mapped to an accepted state', 'SourceState', ss.id,
                f"{ss.link.character} / {ss.link.publication.citation_key}", f"{ss.source_label} ({ss.source_code})")
        for r in CharacterRelation.objects.filter(Q(from_character__synonym_of__isnull=False)
                                                  | Q(to_character__synonym_of__isnull=False)):
            add('ERROR', 'Relationship points to a synonym (merge it again or re-point it)', 'CharacterRelation',
                r.id, str(r))
        for d in DuplicateDecision.objects.filter(outcome='ERROR', applied=False):
            add('WARNING', 'Data error logged in a duplicate decision, not yet fixed (set applied when fixed)',
                'DuplicateDecision', d.id, f"{d.name_a}  |  {d.name_b}", d.reason)
        for d in DuplicateDecision.objects.filter(review_status__in=['PENDING', 'DISPUTED']):
            add('INFO', f"Duplicate decision {d.get_review_status_display().lower()}", 'DuplicateDecision', d.id,
                f"{d.name_a}  |  {d.name_b}", d.get_outcome_display())

        # ---------------- publications
        for p in Publication.objects.annotate(n=Count('character_publications')).order_by('citation_key'):
            if not p.analysis_method:
                add('WARNING', 'Publication has no analysis method recorded', 'Publication', p.id, p.citation_key)
            if not p.year:
                add('WARNING', 'Publication has no year', 'Publication', p.id, p.citation_key)
            if not p.title:
                add('INFO', 'Publication has no title', 'Publication', p.id, p.citation_key)
            if not p.doi and not p.url:
                add('INFO', 'Publication has no DOI or URL', 'Publication', p.id, p.citation_key)
            if p.n == 0 and not p.taxon_scores.exists() and not p.fossil_scores.exists():
                add('INFO', 'Publication is not linked to anything', 'Publication', p.id, p.citation_key)

        # character linked to a publication with a role but no character number for a matrix source
        for cp in CharacterPublication.objects.filter(role='CHAR', character_number__isnull=True).select_related(
                'character', 'publication'):
            add('INFO', 'Character-definition link has no character number from the source', 'CharacterPublication',
                cp.id, f"{cp.character} / {cp.publication.citation_key}")

        # ---------------- taxon codings
        for ts in TaxonCharacterState.objects.filter(status='UNMAPPED').select_related('character', 'publication'):
            add('WARNING', 'Taxon coding not matched to a database state', 'TaxonCharacterState', ts.id,
                f"{ts.taxon} / {ts.character}", f"{ts.publication.citation_key}: '{ts.raw_code}'")
        for ts in TaxonCharacterState.objects.filter(status__in=['SCORED', 'POLY']).annotate(
                n=Count('states')).filter(n=0).select_related('character', 'publication'):
            add('INFO', 'Taxon coding has a code but no linked state (imported without --map-states)',
                'TaxonCharacterState', ts.id, f"{ts.taxon} / {ts.character}",
                f"{ts.publication.citation_key}: '{ts.raw_code}'")

        # ---------------- fossil scores
        for fs in FossilCharacterState.objects.filter(publication__isnull=True, assigned_by__isnull=True) \
                .select_related('fossil', 'character_state__character'):
            add('INFO', 'Fossil score has no source and no assigned_by', 'FossilCharacterState', fs.id,
                str(fs))

        # ---------------- output
        order = {'ERROR': 0, 'WARNING': 1, 'INFO': 2}
        totals = defaultdict(int)
        for (level, check), rows in sorted(checks.items(), key=lambda kv: (order[kv[0][0]], kv[0][1])):
            totals[level] += len(rows)
            style = {'ERROR': self.style.ERROR, 'WARNING': self.style.WARNING}.get(level, lambda s: s)
            self.stdout.write(style(f"\n[{level}] {check}: {len(rows)}"))
            for _, _, model, obj_id, name, detail in rows[:opts['show']]:
                self.stdout.write(f"    {model} {obj_id}: {name}" + (f"  ({detail})" if detail else ''))
            if len(rows) > opts['show']:
                self.stdout.write(f"    ... and {len(rows) - opts['show']} more")

        if opts['csv']:
            folder = os.path.dirname(opts['csv'])
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(opts['csv'], 'w', newline='', encoding='utf-8') as f:
                w = csv.writer(f)
                w.writerow(['level', 'check', 'model', 'id', 'name', 'detail'])
                w.writerows(sorted(self.issues, key=lambda r: (order[r[0]], r[1])))
            self.stdout.write(f"\nAll issues written to {opts['csv']}")

        summary = f"\n{totals['ERROR']} error(s), {totals['WARNING']} warning(s), {totals['INFO']} info."
        if not self.issues:
            self.stdout.write(self.style.SUCCESS("No issues found."))
        else:
            self.stdout.write(summary)
        if opts['strict'] and totals['ERROR']:
            raise CommandError(f"{totals['ERROR']} error(s) found.")
