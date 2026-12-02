"""Apply a filled-in duplicate worksheet (see duplicate_worksheet and the duplicate protocol).

Usage (from the project folder):
  python manage.py apply_duplicate_decisions review/temporal.csv            # dry run: shows what would happen
  python manage.py apply_duplicate_decisions review/temporal.csv --commit   # apply

Everything is applied together: if any row has a problem, nothing is applied and every problem is listed.
Rows are applied in order, so a character merged in one row can appear in a later row: the later row then
uses the character it was merged into.

  SAME       merge into keep_id; the other becomes a synonym
  VARIANT    merge into keep_id, keeping the other's states as its sources' own states (always reviewed)
  RELATED    keep both; record the relationship (always reviewed)
  DIFFERENT  keep both; apply any renames
  ERROR      logged for fixing by hand; any renames are applied
Every decided row is added to the duplicate decision log.
"""
import csv

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from hominindex.automation import merge_characters
from hominindex.models import Character, CharacterRelation, DuplicateDecision, Publication

OUTCOMES = {'SAME', 'VARIANT', 'RELATED', 'DIFFERENT', 'ERROR'}
RELATIONS = {'SPLIT_INTO', 'NARROWER', 'OVERLAPS', 'NOT_INDEPENDENT'}
YES = {'yes', 'y', 'true', '1', 'x'}


class Rollback(Exception):
    pass


def accepted(pk):
    c = Character.objects.filter(pk=pk).first()
    while c is not None and c.synonym_of_id:
        c = c.synonym_of
    return c


class Command(BaseCommand):
    help = "Apply duplicate decisions from a worksheet. Dry run unless --commit."

    def add_arguments(self, parser):
        parser.add_argument('csv_path')
        parser.add_argument('--commit', action='store_true')

    def handle(self, *args, **opts):
        with open(opts['csv_path'], newline='', encoding='utf-8-sig') as f:
            rows = [{k.strip(): (v or '').strip() for k, v in r.items() if k} for r in csv.DictReader(f)]
        if rows and 'outcome' not in rows[0]:
            raise CommandError("This file has no 'outcome' column. Make it with duplicate_worksheet.")
        errors, done, counts = [], [], {}
        try:
            with transaction.atomic():
                for n, r in enumerate(rows, start=2):  # row 1 is the header
                    outcome = r.get('outcome', '').upper()
                    if not outcome:
                        continue
                    where = f"row {n} ({r.get('a_name', '')} / {r.get('b_name', '')})"
                    if outcome not in OUTCOMES:
                        errors.append(f"{where}: outcome '{outcome}' is not one of {', '.join(sorted(OUTCOMES))}")
                        continue
                    if not r.get('decided_by'):
                        errors.append(f"{where}: decided_by is blank")
                        continue
                    try:
                        a_id, b_id = int(r['a_id']), int(r['b_id'])
                    except (KeyError, ValueError):
                        errors.append(f"{where}: a_id and b_id must be character ids")
                        continue
                    a, b = accepted(a_id), accepted(b_id)
                    if a is None or b is None:
                        errors.append(f"{where}: character {a_id if a is None else b_id} not found")
                        continue
                    needs_review = r.get('needs_review', '').lower() in YES
                    decision = DuplicateDecision(
                        character_a=a, character_b=b, name_a=r.get('a_name') or a.character,
                        name_b=r.get('b_name') or b.character, outcome=outcome, reason=r.get('reason', ''),
                        decided_by=r['decided_by'],
                        review_status='PENDING' if needs_review or outcome in ('VARIANT', 'RELATED') else 'NOT_NEEDED')
                    # renames first (a merged-away character is not renamed)
                    for side, char in (('a', a), ('b', b)):
                        new = r.get(f'rename_{side}', '')
                        if new and new != char.character:
                            char.character = new[:100]
                            char.save()
                            done.append(f"{where}: renamed #{char.pk} to '{char.character}'")
                    if outcome in ('SAME', 'VARIANT'):
                        if a.pk == b.pk:
                            done.append(f"{where}: already merged; logged only")
                        else:
                            try:
                                keep_given = int(r.get('keep_id') or 0)
                            except ValueError:
                                keep_given = 0
                            keep = accepted(keep_given) if keep_given in (a_id, b_id) else None
                            if keep is None:
                                errors.append(f"{where}: keep_id must be {a_id} or {b_id}")
                                continue
                            other = b if keep.pk == a.pk else a
                            try:
                                for line in merge_characters(keep, [other], variant=(outcome == 'VARIANT')):
                                    done.append(f"{where}: merged {line}")
                            except ValueError as e:
                                errors.append(f"{where}: {e}")
                                continue
                            decision.kept = keep
                        decision.applied = True
                    elif outcome == 'RELATED':
                        rel_type = r.get('relation', '').upper()
                        if rel_type not in RELATIONS:
                            errors.append(f"{where}: relation must be one of {', '.join(sorted(RELATIONS))}")
                            continue
                        src, dst = (b, a) if r.get('relation_from', 'a').lower() == 'b' else (a, b)
                        pub = None
                        if r.get('relation_source'):
                            pub = Publication.objects.filter(citation_key__iexact=r['relation_source']).first()
                            if pub is None:
                                errors.append(f"{where}: no publication '{r['relation_source']}'")
                                continue
                        rel, _ = CharacterRelation.objects.get_or_create(
                            from_character=src, relation_type=rel_type, to_character=dst,
                            defaults={'publication': pub, 'notes': r.get('reason', '')})
                        decision.relation = rel
                        decision.applied = True
                        done.append(f"{where}: '{src}' {rel.get_relation_type_display()} '{dst}'")
                    elif outcome == 'DIFFERENT':
                        decision.applied = True
                        done.append(f"{where}: kept as different characters")
                    else:  # ERROR
                        done.append(f"{where}: logged as a data error, to fix by hand")
                    decision.save()
                    counts[outcome] = counts.get(outcome, 0) + 1
                if errors or not opts['commit']:
                    raise Rollback
        except Rollback:
            pass

        for line in done:
            self.stdout.write('  ' + line)
        if errors:
            self.stdout.write(self.style.ERROR(f"\n{len(errors)} problem(s); nothing was applied:"))
            for e in errors:
                self.stdout.write(self.style.ERROR('  ' + e))
            raise CommandError('Fix the rows above and run again.')
        summary = ', '.join(f"{v} {k}" for k, v in counts.items()) or 'no decided rows'
        if opts['commit']:
            self.stdout.write(self.style.SUCCESS(f"\nApplied: {summary}."))
        else:
            self.stdout.write(self.style.WARNING(f"\nDry run ({summary}): nothing was written. Add --commit to apply."))
