"""Public data exports: the tables offered on the Data page, the zip bundle, and NEXUS matrices.

Every export carries the release version and date it was made, so a downloaded file can always be traced
back to the release (and DOI) it came from.
"""
import csv
import io
import re
import zipfile
from datetime import date

from django.conf import settings
from django.db.models import Prefetch

from .models import (Character, CharacterPublication, CharacterRelation, CharacterState, DuplicateDecision, Fossil,
                     FossilCharacterState, Publication, SourceState, TaxonCharacterState)


def _accepted():
    return Character.objects.filter(synonym_of__isnull=True)


def characters():
    header = ['character_id', 'character', 'also_recorded_as', 'anatomical_region', 'skeletal_elements',
              'character_type', 'ordering', 'designation', 'significance', 'uberon_id', 'number_of_states',
              'states', 'description', 'sources', 'notes']
    qs = _accepted().prefetch_related(
        'skeletal_elements', 'synonyms',
        Prefetch('states', queryset=CharacterState.objects.order_by('state_order', 'state_code')),
        Prefetch('character_publications', queryset=CharacterPublication.objects.select_related('publication')),
    ).order_by('id')
    rows = []
    for c in qs:
        rows.append([
            c.pk, c.character, '; '.join(s.character for s in c.synonyms.all()),
            c.get_anatomical_region_display() if c.anatomical_region else '',
            '; '.join(e.name for e in c.skeletal_elements.all()) or (c.skeletal_element or ''),
            c.get_character_type_display() if c.character_type else '',
            c.get_multistate_type_display() if c.multistate_type else '',
            c.get_character_designation_display() if c.character_designation else '',
            c.get_character_significance_display() if c.character_significance else '',
            c.uberon_ID or '', c.number_of_states if c.states.all() else (c.number_of_states or ''),
            '; '.join(f"{s.state_name} ({s.state_code})" for s in c.states.all()),
            c.description or '',
            '; '.join(sorted({cp.publication.citation_key for cp in c.character_publications.all()})),
            c.notes or '',
        ])
    return header, rows


def states():
    header = ['state_id', 'character_id', 'character', 'state_code', 'state_name', 'state_description',
              'state_order', 'is_derived']
    qs = CharacterState.objects.filter(character__synonym_of__isnull=True).select_related('character') \
        .order_by('character_id', 'state_order', 'state_code')
    return header, [[s.pk, s.character_id, s.character.character, s.state_code, s.state_name,
                     s.state_description or '', s.state_order if s.state_order is not None else '',
                     'yes' if s.is_derived else 'no'] for s in qs]


def publications():
    header = ['citation_key', 'authors', 'year', 'title', 'journal', 'volume', 'issue', 'pages', 'doi', 'url',
              'analysis_method']
    return header, [[p.citation_key, p.authors, p.year or '', p.title or '', p.journal or '', p.volume or '',
                     p.issue or '', p.pages or '', p.doi or '', p.url or '',
                     p.get_analysis_method_display() if p.analysis_method else '']
                    for p in Publication.objects.order_by('year', 'citation_key')]


def character_sources():
    header = ['character_id', 'character', 'citation_key', 'year', 'role', 'character_number_in_source',
              'version_type', 'taken_from', 'original_wording', 'original_states', 'page']
    qs = CharacterPublication.objects.filter(character__synonym_of__isnull=True) \
        .select_related('character', 'publication', 'derived_from').order_by('character_id', 'publication__year')
    return header, [[cp.character_id, cp.character.character, cp.publication.citation_key, cp.publication.year or '',
                     cp.get_role_display(), cp.character_number or '',
                     cp.get_version_type_display() if cp.version_type else '',
                     cp.derived_from.citation_key if cp.derived_from else '',
                     cp.original_wording or '', cp.original_states or '', cp.page or '']
                    for cp in qs]


def source_states():
    header = ['character_id', 'character', 'citation_key', 'source_code', 'source_label', 'maps_to_state_codes',
              'maps_to_state_names']
    qs = SourceState.objects.filter(link__character__synonym_of__isnull=True) \
        .select_related('link__character', 'link__publication').prefetch_related('maps_to') \
        .order_by('link__character_id', 'link__publication__year', 'order')
    return header, [[s.link.character_id, s.link.character.character, s.link.publication.citation_key,
                     s.source_code, s.source_label, '/'.join(m.state_code for m in s.maps_to.all()),
                     '/'.join(m.state_name for m in s.maps_to.all())] for s in qs]


def character_relations():
    header = ['from_character_id', 'from_character', 'relation', 'to_character_id', 'to_character', 'citation_key']
    qs = CharacterRelation.objects.select_related('from_character', 'to_character', 'publication')
    return header, [[r.from_character_id, r.from_character.character, r.get_relation_type_display(),
                     r.to_character_id, r.to_character.character, r.publication.citation_key if r.publication else '']
                    for r in qs]


def duplicate_decisions():
    header = ['name_a', 'name_b', 'outcome', 'accepted_character', 'reason', 'review_status', 'decided_on']
    qs = DuplicateDecision.objects.select_related('kept').order_by('created_at')
    return header, [[d.name_a, d.name_b, d.get_outcome_display(), d.kept.character if d.kept else '', d.reason,
                     d.get_review_status_display(), d.decided_on.isoformat()] for d in qs]


def taxon_codings():
    header = ['character_id', 'character', 'citation_key', 'character_number_in_source', 'taxon_as_written',
              'taxon', 'code_as_written', 'status', 'database_state_codes']
    qs = TaxonCharacterState.objects.filter(character__synonym_of__isnull=True) \
        .select_related('character', 'publication', 'taxon_ref').prefetch_related('states') \
        .order_by('publication__year', 'publication__citation_key', 'character_id', 'taxon')
    return header, [[t.character_id, t.character.character, t.publication.citation_key, t.character_number or '',
                     t.taxon, t.taxon_ref.name if t.taxon_ref else '', t.raw_code, t.get_status_display(),
                     '/'.join(s.state_code for s in t.states.all())] for t in qs]


def fossils():
    header = ['fossil_id', 'taxon', 'element_type', 'anatomical_region', 'uberon_id', 'age', 'location',
              'short_description']
    return header, [[f.fossil_id, f.get_taxon_display() if f.taxon else '', f.element_type or '',
                     f.get_anatomical_region_display() if f.anatomical_region else '', f.uberon_ID or '',
                     f.age or '', f.location or '', f.short_description or '']
                    for f in Fossil.objects.order_by('fossil_id')]


def fossil_scores():
    header = ['fossil_id', 'character_id', 'character', 'state_code', 'state_name', 'confidence', 'citation_key',
              'page', 'assigned_by', 'assigned_date']
    qs = FossilCharacterState.objects.filter(character_state__character__synonym_of__isnull=True) \
        .select_related('fossil', 'character_state__character', 'publication') \
        .order_by('fossil__fossil_id', 'character_state__character_id')
    return header, [[f.fossil.fossil_id, f.character_state.character_id, f.character_state.character.character,
                     f.character_state.state_code, f.character_state.state_name,
                     f.get_confidence_display() if f.confidence else '',
                     f.publication.citation_key if f.publication else '', f.page or '', f.assigned_by or '',
                     f.assigned_date.isoformat() if f.assigned_date else ''] for f in qs]


def synonyms():
    header = ['synonym_id', 'synonym', 'accepted_character_id', 'accepted_character']
    qs = Character.objects.filter(synonym_of__isnull=False).select_related('synonym_of').order_by('character')
    return header, [[c.pk, c.character, c.synonym_of_id, c.synonym_of.character] for c in qs]


TABLES = {
    'characters': (characters, 'One row per character, with its states, elements and sources.'),
    'states': (states, 'One row per character state.'),
    'publications': (publications, 'Sources, with the analysis method each used.'),
    'character_sources': (character_sources, "Which source defines, describes or uses which character, with the "
                                             "source's own numbering and wording."),
    'taxon_codings': (taxon_codings, 'Species-level codings from published matrices, as written in the source.'),
    'fossils': (fossils, 'Fossil specimens.'),
    'fossil_scores': (fossil_scores, 'Specimen-level character scores.'),
    'synonyms': (synonyms, 'Duplicate characters merged into another, and the character they now belong to.'),
    'source_states': (source_states, "Each source's own states for a character, mapped to the accepted states."),
    'character_relations': (character_relations, 'Characters split from, narrower than, overlapping with, or not '
                                                 'independent of another.'),
    'duplicate_decisions': (duplicate_decisions, 'The log of duplicate decisions: what was merged, kept apart or '
                                                 'related, and why.'),
}


def table_csv(name):
    header, rows = TABLES[name][0]()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue(), len(rows)


def citation_text():
    year = (settings.HOMINDEX_RELEASE_DATE or str(date.today().year))[:4]
    doi = f" https://doi.org/{settings.HOMINDEX_DOI}" if settings.HOMINDEX_DOI else ''
    return (f"{settings.HOMINDEX_AUTHORS} ({year}). HominIndex: a database of hominin morphological characters "
            f"(version {settings.HOMINDEX_VERSION}).{doi or ' ' + settings.HOMINDEX_REPO_URL}")


def readme_text(counts):
    lines = [
        f"HominIndex data, version {settings.HOMINDEX_VERSION}"
        + (f" ({settings.HOMINDEX_RELEASE_DATE})" if settings.HOMINDEX_RELEASE_DATE else ''),
        f"Exported {date.today().isoformat()}",
        '',
        'Please cite as:',
        '  ' + citation_text(),
        'and cite the original publications for any characters or codings you use (publications.csv).',
        '',
        f"License: {settings.HOMINDEX_DATA_LICENSE} ({settings.HOMINDEX_DATA_LICENSE_URL})",
        f"Report problems: {settings.HOMINDEX_ISSUES_URL or settings.HOMINDEX_CONTACT_EMAIL}",
        '',
        'Files (UTF-8 CSV, one header row):',
    ]
    for name, (_, desc) in TABLES.items():
        lines.append(f"  {name}.csv  ({counts[name]} rows)  {desc}")
    lines += ['', 'Synonyms (merged duplicate characters) are listed in synonyms.csv and left out of the other files.',
              'Codes in taxon_codings.csv are exactly as written in each source; database_state_codes gives the '
              'matching state in this database where the numbering is known to agree.']
    return '\n'.join(lines) + '\n'


def bundle_zip():
    buf = io.BytesIO()
    counts = {}
    folder = f"hominindex-{settings.HOMINDEX_VERSION}"
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in TABLES:
            text, n = table_csv(name)
            counts[name] = n
            z.writestr(f"{folder}/{name}.csv", text)
        z.writestr(f"{folder}/README.txt", readme_text(counts))
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------------------------
# NEXUS matrix of a publication's species-level codings
# ---------------------------------------------------------------------------------------------------------------

def _nexus_name(name):
    name = ' '.join(str(name).split())
    if re.fullmatch(r'[A-Za-z0-9_.]+', name):
        return name
    return "'" + name.replace("'", "''") + "'"


def _nexus_cell(coding):
    from .management.commands.import_taxon_scores import parse_code
    status, tokens, _ = parse_code(coding.raw_code)
    if status in ('MISSING', 'UNMAPPED'):
        return '?'
    if status == 'NA':
        return '-'
    if not tokens or any(len(t) != 1 for t in tokens):
        return '?'
    return tokens[0] if len(tokens) == 1 else '(' + ''.join(tokens) + ')'


def publication_matrix(pub):
    """NEXUS text for one publication's codings, characters in the source's order. None if it has none."""
    codings = list(TaxonCharacterState.objects.filter(publication=pub, character__synonym_of__isnull=True)
                   .select_related('character'))
    if not codings:
        return None

    def order(c):
        num = re.match(r'\D*(\d+)', c[1] or '')
        return (0, int(num.group(1)), c[1]) if num else (1, 0, c[2])

    chars = sorted({(t.character_id, t.character_number or '', t.character.character) for t in codings}, key=order)
    taxa = sorted({t.taxon for t in codings})
    cell = {(t.character_id, t.taxon): _nexus_cell(t) for t in codings}
    width = max(len(_nexus_name(t)) for t in taxa) + 2
    used = {ch for v in cell.values() for ch in v if ch.isalnum()}
    symbols = ' '.join(sorted(used, key=lambda x: (not x.isdigit(), x))) or '0 1'
    lines = [
        '#NEXUS',
        f"[ Species-level codings from {pub} ({pub.citation_key}), as recorded in HominIndex",
        f"  version {settings.HOMINDEX_VERSION}, exported {date.today().isoformat()}. "
        f"Data license: {settings.HOMINDEX_DATA_LICENSE}.",
        f"  Cite: {citation_text()}",
        f"  and the original source. Codes are as written in the source; uncodable entries are '?'. ]",
        '',
        'BEGIN TAXA;',
        f"  DIMENSIONS NTAX={len(taxa)};",
        '  TAXLABELS ' + ' '.join(_nexus_name(t) for t in taxa) + ';',
        'END;',
        '',
        'BEGIN CHARACTERS;',
        f"  DIMENSIONS NCHAR={len(chars)};",
        f'  FORMAT DATATYPE=STANDARD MISSING=? GAP=- SYMBOLS="{symbols}";',
        '  CHARSTATELABELS',
        ',\n'.join(f"    {i} {_nexus_name(name)}" for i, (_, _, name) in enumerate(chars, start=1)) + ';',
        '  MATRIX',
    ]
    for t in taxa:
        lines.append('    ' + _nexus_name(t).ljust(width) + ''.join(cell.get((cid, t), '?') for cid, _, _ in chars))
    lines += ['  ;', 'END;', '']
    return '\n'.join(lines)
