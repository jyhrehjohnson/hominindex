"""Bring existing characters in line with the rules that now run automatically on save.

  1. Characters with state text but no states: create the states from the text
     ('Absent (0); Present (1)', or 'Small (); Large ()', numbered 0, 1, ... in order).
  2. Where the state text lists every state record plus some more, the missing states are added from the text.
     Where text and records agree, number_of_states is set from the records and the text is tidied
     ('Absent (0); Present (1)'). Where they disagree, nothing is changed and the character is listed
     for you to fix by hand.
  3. The skeletal_element text is linked to the matching SkeletalElement, and a blank anatomical region /
     UBERON ID is filled from the linked element(s).

Usage (from the project folder):
  python manage.py sync_characters            # dry run: lists every change, writes nothing
  python manage.py sync_characters --commit   # make the changes
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from hominindex.automation import (compare_text_and_states, parse_state_text, state_summary, sync_elements,
                                  sync_states)
from hominindex.models import Character, CharacterState


class Rollback(Exception):
    pass


class Command(BaseCommand):
    help = "Create states from state text, fix number_of_states, link skeletal elements. Dry run unless --commit."

    def add_arguments(self, parser):
        parser.add_argument('--commit', action='store_true', help='Write the changes (default: dry run)')
        parser.add_argument('--show', type=int, default=20, help='Changes to list per step (default 20)')

    def handle(self, *args, **opts):
        log = {'states created': [], 'state text unreadable': [], 'states added from text': [],
               'state count / text updated': [],
               'text and state records disagree (not changed; fix by hand)': [], 'element links and fields': []}
        try:
            with transaction.atomic():
                for c in Character.objects.prefetch_related('states').order_by('id'):
                    if not c.states.all() and c.state_code:
                        parsed = parse_state_text(c.state_code)
                        if parsed:
                            for order, (code, name) in enumerate(parsed):
                                CharacterState.objects.create(character=c, state_code=code, state_name=name,
                                                              state_order=order)
                            log['states created'].append(
                                f"{c.id} {c.character}: " + '; '.join(f"{n} ({k})" for k, n in parsed))
                        else:
                            log['state text unreadable'].append(f"{c.id} {c.character}: {c.state_code!r}")

                for c in Character.objects.order_by('id'):
                    states = list(CharacterState.objects.filter(character=c).order_by('state_order', 'state_code'))
                    if not states:
                        continue
                    status, detail = compare_text_and_states(c.state_code, states)
                    if status == 'missing':
                        start = max((s.state_order or 0) for s in states) + 1
                        for i, (code, name) in enumerate(detail):
                            CharacterState.objects.create(character=c, state_code=code, state_name=name,
                                                          state_order=start + i)
                        log['states added from text'].append(
                            f"{c.id} {c.character}: " + '; '.join(f"{n} ({k})" for k, n in detail))
                        states = list(CharacterState.objects.filter(character=c).order_by('state_order', 'state_code'))
                        status = 'match'
                    if status == 'match':
                        new_text = state_summary(states)
                        what = []
                        if c.number_of_states != len(states):
                            what.append(f"number_of_states {c.number_of_states} -> {len(states)}")
                        if (c.state_code or '') != new_text:
                            what.append('text tidied' if c.state_code else 'text filled in')
                        if what:
                            sync_states(c.id)
                            log['state count / text updated'].append(f"{c.id} {c.character}: " + '; '.join(what))
                    else:
                        log['text and state records disagree (not changed; fix by hand)'].append(
                            f"{c.id} {c.character}: " + (detail or f"text not readable: {c.state_code!r}"))

                for c in Character.objects.order_by('id'):
                    changes = sync_elements(c)
                    if changes:
                        log['element links and fields'].append(f"{c.id} {c.character}: " + '; '.join(changes))

                if not opts['commit']:
                    raise Rollback
        except Rollback:
            pass

        for step, rows in log.items():
            self.stdout.write(self.style.MIGRATE_HEADING(f"\n{step}: {len(rows)}"))
            for r in rows[:opts['show']]:
                self.stdout.write('  ' + r)
            if len(rows) > opts['show']:
                self.stdout.write(f"  ... and {len(rows) - opts['show']} more")
        if opts['commit']:
            self.stdout.write(self.style.SUCCESS('\nChanges written.'))
        else:
            self.stdout.write(self.style.WARNING('\nDry run: nothing was written. Add --commit to make these changes.'))
