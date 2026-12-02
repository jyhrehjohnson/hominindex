"""Create source states (each source's own states, mapped to the accepted states).

Two ways, both dry runs unless --commit, both skip source links that already have source states:

  python manage.py build_source_states
      For every source link with state text in 'original_states' ('Absent (0); Present (1)'), create a source
      state per state, and map it to the accepted state with the same name.

  python manage.py build_source_states --from-accepted --source Strait1997
      For that source's character-definition links, copy the character's accepted states as the source's
      states, mapped one to one. Use this only for a source whose states you entered as the accepted ones.

Source states whose names match no accepted state are left unmapped: map them in the admin (Character
publications page) or check_data lists them.
"""
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from hominindex.automation import parse_state_text
from hominindex.models import CharacterPublication, Publication, SourceState


class Rollback(Exception):
    pass


def _key(name):
    return ' '.join((name or '').split()).lower()


class Command(BaseCommand):
    help = "Create source states from state text, or from the accepted states for one source. Dry run unless --commit."

    def add_arguments(self, parser):
        parser.add_argument('--from-accepted', action='store_true',
                            help="Copy the accepted states as the source's states (needs --source)")
        parser.add_argument('--source', help='Only this publication (citation_key)')
        parser.add_argument('--commit', action='store_true')
        parser.add_argument('--show', type=int, default=15)

    def handle(self, *args, **opts):
        links = CharacterPublication.objects.filter(character__synonym_of__isnull=True, source_states__isnull=True) \
            .select_related('character', 'publication').prefetch_related('character__states')
        if opts['source']:
            pub = Publication.objects.filter(citation_key__iexact=opts['source']).first()
            if pub is None:
                raise CommandError(f"No publication '{opts['source']}'")
            links = links.filter(publication=pub)
        if opts['from_accepted']:
            if not opts['source']:
                raise CommandError('--from-accepted needs --source: only use it for a source whose states you entered')
            links = links.filter(role='CHAR')
        log, counts = [], Counter()
        try:
            with transaction.atomic():
                for link in links.order_by('character__character'):
                    accepted = list(link.character.states.all())
                    by_name = {_key(s.state_name): s for s in accepted}
                    if opts['from_accepted']:
                        if not accepted:
                            counts['no accepted states'] += 1
                            continue
                        for s in accepted:
                            ss = SourceState.objects.create(link=link, source_code=s.state_code,
                                                            source_label=s.state_name,
                                                            description=s.state_description,
                                                            order=s.state_order or 0)
                            ss.maps_to.add(s)
                        counts['links done'] += 1
                        counts['source states'] += len(accepted)
                        continue
                    if not link.original_states:
                        continue
                    parsed = parse_state_text(link.original_states)
                    if not parsed:
                        counts['state text not readable'] += 1
                        log.append(f"not readable: {link.character} / {link.publication.citation_key}: "
                                   f"{link.original_states!r}")
                        continue
                    unmapped = []
                    for order, (code, label) in enumerate(parsed):
                        ss = SourceState.objects.create(link=link, source_code=code, source_label=label, order=order)
                        target = by_name.get(_key(label))
                        if target:
                            ss.maps_to.add(target)
                            counts['mapped by name'] += 1
                        else:
                            unmapped.append(f"{label} ({code})")
                            counts['left unmapped'] += 1
                    counts['links done'] += 1
                    if unmapped:
                        log.append(f"to map by hand: {link.character} / {link.publication.citation_key}: "
                                   + '; '.join(unmapped))
                if not opts['commit']:
                    raise Rollback
        except Rollback:
            pass
        for line in log[:opts['show']]:
            self.stdout.write('  ' + line)
        if len(log) > opts['show']:
            self.stdout.write(f"  ... and {len(log) - opts['show']} more")
        self.stdout.write(', '.join(f"{k}: {v}" for k, v in counts.items()) or 'Nothing to do.')
        if not opts['commit']:
            self.stdout.write(self.style.WARNING('Dry run: nothing was written. Add --commit to make these changes.'))
