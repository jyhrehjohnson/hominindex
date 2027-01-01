"""Tests for HominIndex.  Run with:  python manage.py test hominindex

They use a temporary empty database (your data is never touched), so your Postgres user needs permission
to create databases (it has it by default on a Mac install).
"""
import csv
import io
import json
import os
import tempfile
import warnings
import zipfile
from datetime import date

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.conf import settings
from django.contrib import admin
from django.urls import include, path, reverse

from .conf import app_settings
from .automation import (duplicate_reason, merge_characters, parse_state_text, resolve_taxon,
                         suggest_citation_key, text_matches_states)
from .management.commands.import_taxon_scores import read_nexus, read_tnt
from .models import (Character, CharacterPublication, CharacterRelation, CharacterState, DuplicateDecision, Fossil,
                     FossilCharacterState, Publication, SkeletalElement, SourceState, TaxonCharacterState)


def make_character(name, states=(('0', 'Absent'), ('1', 'Present')), **kw):
    c = Character.objects.create(character=name, character_type='D', **kw)
    for i, (code, label) in enumerate(states):
        CharacterState.objects.create(character=c, state_code=code, state_name=label, state_order=i)
    c.refresh_from_db()
    return c


class StateTextTests(TestCase):
    def test_standard_and_messy_text(self):
        self.assertEqual(parse_state_text('Tapered (0); Expanded (1)'), [('0', 'Tapered'), ('1', 'Expanded')])
        self.assertEqual(parse_state_text('Absent (0);\nWhole\nsurface (1)'), [('0', 'Absent'), ('1', 'Whole surface')])
        self.assertEqual(parse_state_text('Small (); Large ()'), [('0', 'Small'), ('1', 'Large')])
        self.assertEqual(parse_state_text('Monomorphic; small canines (3); Large (4)'),
                         [('3', 'Monomorphic; small canines'), ('4', 'Large')])
        self.assertEqual(parse_state_text('Broad curve (1) Narrow curve (2)'), [('1', 'Broad curve'), ('2', 'Narrow curve')])

    def test_unreadable_text_is_refused(self):
        self.assertIsNone(parse_state_text('None (0); An interruption groove occurs'))
        self.assertIsNone(parse_state_text(''))
        self.assertIsNone(parse_state_text('A (0); B (0)'))


class MatchingTests(TestCase):
    def test_duplicates(self):
        self.assertTrue(duplicate_reason('Depth of subarcuate fossa', 'Subarcuate fossa depth'))
        self.assertTrue(duplicate_reason('Sagittal  crest', 'sagittal crest'))

    def test_contrasting_names_are_not_duplicates(self):
        self.assertIsNone(duplicate_reason('Mandibular P3 shape', 'Mandibular P4 shape'))
        self.assertIsNone(duplicate_reason('Anterior contour of temporal squama', 'Posterior contour of temporal squama'))
        self.assertIsNone(duplicate_reason('Premolar crown area', 'Molar crown area'))

    def test_taxa_seeded_and_matched(self):
        self.assertEqual(resolve_taxon('P_boisei').name, 'Paranthropus boisei')
        self.assertEqual(resolve_taxon('A. afarensis').name, 'Australopithecus afarensis')
        self.assertIsNone(resolve_taxon('Unknownus nonexistens'))

    def test_citation_keys(self):
        self.assertEqual(suggest_citation_key('Strait, D.S., Grine, F.E.', 1997), 'Strait1997')
        Publication.objects.create(citation_key='Strait1997', authors='Strait, D.S.', year=1997)
        self.assertEqual(suggest_citation_key('Strait, D.S.', 1997), 'Strait1997a')
        p = Publication.objects.create(authors='Dembo, M., Matzke, N.J.', year=2015)
        self.assertEqual(p.citation_key, 'Dembo2015')


class SignalTests(TestCase):
    def test_loaddata_preserves_blank_character_element_fields(self):
        fixture = [
            {'model': 'hominindex.skeletalelement', 'pk': 1, 'fields': {
                'name': 'Temporal', 'anatomical_region': 'CR', 'uberon_ID': 'UBERON:0001678',
                'description': None, 'notes': None,
                'created_at': '2026-01-01T00:00:00Z', 'updated_at': '2026-01-01T00:00:00Z',
            }},
            {'model': 'hominindex.character', 'pk': 1, 'fields': {
                'character': 'Mastoid process size', 'character_type': 'D', 'multistate_type': '',
                'skeletal_elements': [1],
            }},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'fixture.json')
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump(fixture, handle)
            call_command('loaddata', path, verbosity=0)

        character = Character.objects.get(pk=1)
        self.assertEqual((character.anatomical_region, character.uberon_ID), (None, None))

    def test_states_update_count_and_text(self):
        c = make_character('Sagittal crest')
        self.assertEqual((c.number_of_states, c.state_code), (2, 'Absent (0); Present (1)'))
        CharacterState.objects.create(character=c, state_code='2', state_name='Large', state_order=2)
        c.refresh_from_db()
        self.assertEqual((c.number_of_states, c.state_code), (3, 'Absent (0); Present (1); Large (2)'))

    def test_disagreeing_text_is_not_overwritten(self):
        c = make_character('Keel')
        Character.objects.filter(pk=c.pk).update(state_code='Absent (0); Present (1); Strong (2)')
        CharacterState.objects.filter(character=c, state_code='1').update(state_name='Absent')  # an error
        CharacterState.objects.create(character=c, state_code='3', state_name='Other', state_order=3)
        c.refresh_from_db()
        self.assertEqual(c.state_code, 'Absent (0); Present (1); Strong (2)')
        self.assertEqual(c.number_of_states, 3)

    def test_element_text_is_linked(self):
        SkeletalElement.objects.create(name='Temporal', anatomical_region='CR', uberon_ID='UBERON:0001678')
        c = Character.objects.create(character='Mastoid size', skeletal_element='temporal')
        c.refresh_from_db()
        self.assertEqual(list(c.skeletal_elements.values_list('name', flat=True)), ['Temporal'])
        self.assertEqual((c.anatomical_region, c.uberon_ID), ('CR', 'UBERON:0001678'))

    def test_taxon_coding_is_matched(self):
        c = make_character('X')
        pub = Publication.objects.create(citation_key='S2004', authors='S')
        t = TaxonCharacterState.objects.create(character=c, publication=pub, taxon='P_boisei', raw_code='1')
        self.assertEqual(t.taxon_ref.name, 'Paranthropus boisei')


class MergeTests(TestCase):
    def setUp(self):
        self.pub = Publication.objects.create(citation_key='Strait1997', authors='Strait')
        self.pub2 = Publication.objects.create(citation_key='Dembo2015', authors='Dembo')
        self.keep = make_character('Depth of subarcuate fossa', states=(('0', 'Shallow'), ('1', 'Deep')))
        self.dup = make_character('Subarcuate fossa depth', states=(('0', 'Shallow'), ('1', 'Deep'), ('2', 'Very deep')))
        CharacterPublication.objects.create(character=self.keep, publication=self.pub, role='CHAR')
        CharacterPublication.objects.create(character=self.dup, publication=self.pub2, role='CHAR', character_number='12')
        self.fossil = Fossil.objects.create(fossil_id='KNM-ER 406', anatomical_region='CR')
        FossilCharacterState.objects.create(fossil=self.fossil, character_state=self.dup.states.get(state_code='1'))
        TaxonCharacterState.objects.create(character=self.dup, publication=self.pub2, taxon='Pan', raw_code='0')

    def test_merge_moves_everything_and_keeps_synonym(self):
        merge_characters(self.keep, [self.dup])
        self.dup.refresh_from_db()
        self.keep.refresh_from_db()
        self.assertEqual(self.dup.synonym_of, self.keep)
        self.assertEqual(sorted(self.keep.states.values_list('state_code', flat=True)), ['0', '1', '2'])
        self.assertEqual(self.keep.number_of_states, 3)
        self.assertEqual(self.dup.states.count(), 0)
        link = self.keep.character_publications.get(publication=self.pub2)
        self.assertEqual((link.character_number, link.original_wording), ('12', 'Subarcuate fossa depth'))
        score = FossilCharacterState.objects.get(fossil=self.fossil)
        self.assertEqual(score.character_state.character, self.keep)
        self.assertEqual(self.keep.taxon_scores.count(), 1)

    def test_conflicting_states_stop_the_merge(self):
        CharacterState.objects.filter(character=self.dup, state_code='1').update(state_name='Shallow too')
        with self.assertRaises(ValueError):
            merge_characters(self.keep, [self.dup])
        self.dup.refresh_from_db()
        self.assertIsNone(self.dup.synonym_of)
        self.assertEqual(self.dup.states.count(), 3)


class MatrixReaderTests(TestCase):
    def write(self, text, suffix):
        f = tempfile.NamedTemporaryFile('w', suffix=suffix, delete=False)
        f.write(text)
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_nexus_interleaved_with_polymorphism(self):
        path = self.write("""#NEXUS
BEGIN CHARACTERS; DIMENSIONS NCHAR=3; FORMAT SYMBOLS="012" MISSING=? GAP=- INTERLEAVE;
CHARSTATELABELS 1 'Nasal projection' / a b, 2 Orbit_shape / c d, 3 Third / e f;
MATRIX
Pan 0(01)
'A. afarensis' 1?
Pan 1
'A. afarensis' -
;
END;""", '.nex')
        chars, taxa = read_nexus(path)
        self.assertEqual(taxa, ['Pan', 'A. afarensis'])
        self.assertEqual([c['name'] for c in chars], ['Nasal projection', 'Orbit shape', 'Third'])
        self.assertEqual(chars[1]['codes'], {'Pan': '(01)', 'A. afarensis': '?'})
        self.assertEqual(chars[2]['codes'], {'Pan': '1', 'A. afarensis': '-'})

    def test_tnt(self):
        path = self.write("xread\n'demo'\n2 2\nPan 0[01]\nHomo 1?\n;\ncnames\n{0 Nasal_projection a b ;\n;\n", '.tnt')
        chars, taxa = read_tnt(path)
        self.assertEqual(chars[0]['name'], 'Nasal projection')
        self.assertEqual(chars[1]['codes'], {'Pan': '(01)', 'Homo': '?'})


class PublicSiteTests(TestCase):
    def setUp(self):
        self.pub = Publication.objects.create(citation_key='Strait1997', authors='Strait, D.S.', year=1997)
        self.c = make_character('Depth of subarcuate fossa')
        self.syn = Character.objects.create(character='Subarcuate fossa depth', synonym_of=self.c)
        CharacterPublication.objects.create(character=self.c, publication=self.pub, role='CHAR', character_number='5')
        TaxonCharacterState.objects.create(character=self.c, publication=self.pub, taxon='P_boisei', raw_code='0/1',
                                           status='POLY', character_number='5')

    def test_pages_load(self):
        for name in ('home', 'character_list', 'about', 'publication_list', 'element_list'):
            self.assertEqual(self.client.get(reverse(f'hominindex:{name}')).status_code, 200, name)
        # PREPUBLICATION: the Data page and downloads are switched off until publication.
        # At publication, add 'downloads' back to the list above and delete these two lines.
        for url in ('/data/', '/data/hominindex.zip', '/data/characters.csv'):
            self.assertEqual(self.client.get(url).status_code, 404, url)
        self.assertEqual(self.client.get(reverse('hominindex:character_detail', args=[self.c.pk])).status_code, 200)

    def test_synonyms_hidden_redirected_and_searchable(self):
        listing = self.client.get(reverse('hominindex:character_list')).content.decode()
        self.assertNotIn('>Subarcuate fossa depth<', listing)
        r = self.client.get(reverse('hominindex:character_detail', args=[self.syn.pk]))
        self.assertRedirects(r, reverse('hominindex:character_detail', args=[self.c.pk]))
        found = self.client.get(reverse('hominindex:search') + '?q=fossa+depth').context['characters']
        self.assertEqual(list(found), [self.c])

    def test_downloads(self):
        # PREPUBLICATION: the download URLs are switched off, so the views are called directly.
        # At publication this can go back to self.client.get(reverse('hominindex:download_table', ...)).
        from django.http import Http404
        from hominindex import views
        rf = RequestFactory()
        r = views.download_table(rf.get('/'), 'characters')
        self.assertEqual(r.status_code, 200)
        text = r.content.decode()
        self.assertIn('Depth of subarcuate fossa', text)
        self.assertIn('Subarcuate fossa depth', text)  # listed as "also recorded as"
        with self.assertRaises(Http404):
            views.download_table(rf.get('/'), 'nonsense')
        z = zipfile.ZipFile(io.BytesIO(views.download_bundle(rf.get('/')).content))
        self.assertTrue(any(n.endswith('README.txt') for n in z.namelist()))
        nex = views.download_matrix(rf.get('/'), 'Strait1997').content.decode()
        self.assertIn('#NEXUS', nex)
        self.assertIn('(01)', nex)


class CommandTests(TestCase):
    def test_commands_run(self):
        make_character('Sagittal crest')
        out = io.StringIO()
        call_command('check_data', stdout=out)
        call_command('sync_characters', stdout=out)
        with tempfile.TemporaryDirectory() as d:
            call_command('report_stats', out=d, stdout=out)
            self.assertTrue(os.path.exists(os.path.join(d, 'summary.csv')))


class AdminTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser('curator', 'c@example.com', 'pw')
        self.client.force_login(self.user)

    def test_admin_pages_and_merge_confirmation(self):
        a, b = make_character('Depth of subarcuate fossa'), make_character('Subarcuate fossa depth')
        for url in ('admin:hominindex_character_changelist', 'admin:hominindex_publication_add',
                    'admin:hominindex_taxon_changelist', 'admin:hominindex_fossilcharacterstate_add'):
            self.assertEqual(self.client.get(reverse(url)).status_code, 200, url)
        r = self.client.post(reverse('admin:hominindex_character_changelist'),
                             {'action': 'merge_characters', '_selected_action': [a.pk, b.pk]})
        self.assertContains(r, 'Merge characters')
        r = self.client.post(reverse('admin:hominindex_character_changelist'),
                             {'action': 'merge_characters', '_selected_action': [a.pk, b.pk], 'keep': a.pk,
                              'apply': 'Merge'}, follow=True)
        b.refresh_from_db()
        self.assertEqual(b.synonym_of, a)

    def test_scoring_defaults(self):
        r = self.client.get(reverse('admin:hominindex_fossilcharacterstate_add'))
        self.assertEqual(r.context['adminform'].form.initial['assigned_by'], 'curator')
        self.assertEqual(r.context['adminform'].form.initial['assigned_date'], date.today())


class VariantMergeTests(TestCase):
    def setUp(self):
        self.pub = Publication.objects.create(citation_key='Dembo2015', authors='Dembo', year=2015)
        self.keep = make_character('Subarcuate fossa depth', states=(('0', 'Shallow'), ('1', 'Deep')))
        self.dup = make_character('Depth of subarcuate fossa', states=(('0', 'Deep'), ('1', 'Shallow'), ('2', 'Absent')))
        CharacterPublication.objects.create(character=self.dup, publication=self.pub, role='CHAR')
        self.fossil = Fossil.objects.create(fossil_id='OH 5', anatomical_region='CR')
        FossilCharacterState.objects.create(fossil=self.fossil, character_state=self.dup.states.get(state_code='0'))

    def test_variant_keeps_source_states_mapped_by_name(self):
        merge_characters(self.keep, [self.dup], variant=True)
        self.keep.refresh_from_db()
        self.assertEqual(self.keep.states.count(), 2)  # accepted states unchanged
        link = self.keep.character_publications.get(publication=self.pub)
        self.assertEqual(link.version_type, 'STATES')
        mapped = {s.source_code: [m.state_name for m in s.maps_to.all()] for s in link.source_states.all()}
        self.assertEqual(mapped, {'0': ['Deep'], '1': ['Shallow'], '2': []})
        score = FossilCharacterState.objects.get(fossil=self.fossil)
        self.assertEqual((score.character_state.character, score.character_state.state_name), (self.keep, 'Deep'))

    def test_variant_stops_when_scores_have_nowhere_to_go(self):
        FossilCharacterState.objects.create(fossil=self.fossil, character_state=self.dup.states.get(state_code='2'))
        with self.assertRaises(ValueError):
            merge_characters(self.keep, [self.dup], variant=True)


class WorksheetTests(TestCase):
    def setUp(self):
        self.el = SkeletalElement.objects.create(name='Temporal')
        self.a = make_character('Depth of subarcuate fossa')
        self.b = make_character('Subarcuate fossa depth')
        self.c = make_character('Projection of the mastoid process relative to the cranial base')
        self.d = make_character('Mastoid process projection')
        for ch in (self.a, self.b, self.c, self.d):
            ch.skeletal_elements.add(self.el)
        self.dir = tempfile.mkdtemp()

    def sheet(self):
        path = os.path.join(self.dir, 'sheet.csv')
        call_command('duplicate_worksheet', out=path, element='Temporal', stdout=io.StringIO())
        with open(path, newline='', encoding='utf-8-sig') as f:
            return path, list(csv.DictReader(f))

    def save(self, path, rows):
        with open(path, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)

    def test_worksheet_finds_pairs_and_apply_logs_decisions(self):
        path, rows = self.sheet()
        found = {frozenset((int(r['a_id']), int(r['b_id']))) for r in rows}
        self.assertIn(frozenset((self.a.pk, self.b.pk)), found)
        self.assertIn(frozenset((self.c.pk, self.d.pk)), found)  # same element, shared words
        for r in rows:
            if {int(r['a_id']), int(r['b_id'])} == {self.a.pk, self.b.pk}:
                r.update(outcome='SAME', keep_id=str(self.b.pk), reason='reworded', decided_by='JJ')
            else:
                r.update(outcome='RELATED', relation='NOT_INDEPENDENT', decided_by='JJ')
        self.save(path, rows)
        call_command('apply_duplicate_decisions', path, stdout=io.StringIO())  # dry run
        self.assertEqual(DuplicateDecision.objects.count(), 0)
        call_command('apply_duplicate_decisions', path, commit=True, stdout=io.StringIO())
        self.a.refresh_from_db()
        self.assertEqual(self.a.synonym_of, self.b)
        self.assertEqual(CharacterRelation.objects.count(), 1)
        self.assertEqual(DuplicateDecision.objects.get(outcome='RELATED').review_status, 'PENDING')
        self.assertEqual(DuplicateDecision.objects.get(outcome='SAME').kept, self.b)
        _, rows = self.sheet()
        self.assertEqual(rows, [])  # decided pairs are not listed again

    def test_any_bad_row_applies_nothing(self):
        path, rows = self.sheet()
        rows[0].update(outcome='SAME', keep_id='999999', decided_by='JJ')
        rows[1].update(outcome='DIFFERENT', decided_by='JJ')
        self.save(path, rows)
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('apply_duplicate_decisions', path, commit=True, stdout=io.StringIO())
        self.assertEqual(DuplicateDecision.objects.count(), 0)


class HistoryTests(TestCase):
    def setUp(self):
        self.p1 = Publication.objects.create(citation_key='Strait1997', authors='Strait', year=1997)
        self.p2 = Publication.objects.create(citation_key='Dembo2015', authors='Dembo', year=2015)
        self.c = make_character('Sagittal crest')
        CharacterPublication.objects.create(character=self.c, publication=self.p1, role='CHAR', version_type='ORIGINAL')
        self.l2 = CharacterPublication.objects.create(character=self.c, publication=self.p2, role='CHAR',
                                                      derived_from=self.p1,
                                                      original_states='Absent (0); Present (1); Large (2)')

    def test_build_source_states(self):
        call_command('build_source_states', stdout=io.StringIO())
        self.assertEqual(SourceState.objects.count(), 0)  # dry run
        call_command('build_source_states', commit=True, stdout=io.StringIO())
        mapped = {s.source_label: [m.state_code for m in s.maps_to.all()] for s in self.l2.source_states.all()}
        self.assertEqual(mapped, {'Absent': ['0'], 'Present': ['1'], 'Large': []})
        call_command('build_source_states', from_accepted=True, source='Strait1997', commit=True, stdout=io.StringIO())
        self.assertEqual(SourceState.objects.filter(link__publication=self.p1).count(), 2)

    def test_history_report_page_and_downloads(self):
        call_command('build_source_states', commit=True, stdout=io.StringIO())
        with tempfile.TemporaryDirectory() as d:
            call_command('character_history', out=d, stdout=io.StringIO())
            with open(os.path.join(d, 'borrowing.csv')) as f:
                rows = list(csv.DictReader(f))
            self.assertEqual((rows[0]['earlier_source'], rows[0]['later_says_taken_from_earlier']), ('Strait1997', '1'))
        page = self.client.get(reverse('hominindex:character_detail', args=[self.c.pk])).content.decode()
        self.assertIn('History in the literature', page)
        self.assertIn('Original definition', page)
        from hominindex import views  # PREPUBLICATION: download URLs are off, so call the view directly
        for name in ('source_states', 'character_relations', 'duplicate_decisions', 'character_sources'):
            self.assertEqual(views.download_table(RequestFactory().get('/'), name).status_code, 200)


class PrefixedURLs:
    """A host project that mounts HominIndex under /hominindex/ (as Paleo Core does) and its admin elsewhere."""
    urlpatterns = [
        path('hominindex/', include('hominindex.urls')),
        path('staff/', admin.site.urls),
    ]


@override_settings(ROOT_URLCONF=PrefixedURLs)
class MountedUnderPrefixTests(TestCase):
    def test_pages_links_and_bone_data_under_the_prefix(self):
        c = make_character('Mastoid process size', uberon_ID='UBERON:0000929')
        self.assertEqual(reverse('hominindex:home'), '/hominindex/')
        for name in ('home', 'character_list', 'state_list', 'fossil_list', 'element_list', 'publication_list',
                     'browse_by_taxon', 'search', 'skeleton_explorer', 'about'):  # PREPUBLICATION: add 'downloads' back
            r = self.client.get(reverse(f'hominindex:{name}'))
            self.assertEqual(r.status_code, 200, name)
            self.assertTrue(r.request['PATH_INFO'].startswith('/hominindex/'), name)
        r = self.client.get('/hominindex/characters/%d/' % c.pk)
        self.assertEqual(r.status_code, 200)
        page = r.content.decode()
        self.assertIn('href="/hominindex/about/#cite"', page)
        self.assertIn('href="/staff/">Curator login', page)  # the admin wherever the project mounts it

        explorer = self.client.get('/hominindex/skeleton/').content.decode()
        self.assertIn('data-bone-url="/hominindex/api/bone/UBERON_ID/"', explorer)
        self.assertNotIn("fetch('/api/", explorer)
        data = self.client.get('/hominindex/api/bone/UBERON:0000929/').json()
        self.assertEqual([x['character'] for x in data['characters']], ['Mastoid process size'])
        self.assertEqual(self.client.get('/api/bone/UBERON:0000929/').status_code, 404)


class AppSettingsTests(TestCase):
    def test_defaults_new_names_and_old_names(self):
        with self.settings():
            del settings.HOMININDEX_VERSION, settings.HOMININDEX_DOI  # as in a project that sets nothing
            self.assertEqual(app_settings.VERSION, '0.9.0')  # defaults: nothing needs setting
            self.assertEqual(app_settings.DOI, '')
            with override_settings(HOMININDEX_VERSION='2.0.0'):
                self.assertEqual(app_settings.VERSION, '2.0.0')
                about = self.client.get(reverse('hominindex:about')).content.decode()
                self.assertIn('(version 2.0.0)', about)  # the citation
                # PREPUBLICATION: the footer version and the About page's release block are hidden until
                # publication. Restore these checks then:
                # self.assertIn('HominIndex v2.0.0', about)  # footer
                # self.assertIn('<dd>2.0.0</dd>', about)  # the About page's own block
            with override_settings(HOMINDEX_VERSION='1.5.0'), warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always')
                self.assertEqual(app_settings.VERSION, '1.5.0')  # the old name still works, with a warning
            self.assertTrue(any(issubclass(w.category, DeprecationWarning) for w in caught))
        with self.assertRaises(AttributeError):
            app_settings.NO_SUCH_SETTING
