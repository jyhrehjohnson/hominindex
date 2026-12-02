"""Shared helpers for HominIndex's automations.

Used by the admin, the signals in signals.py and the management commands, so that every way of entering
data follows the same rules:

  * character-name matching (duplicate warnings, matrix import, check_data)
  * keeping derived Character fields in step with its states and skeletal elements
  * turning state text such as "Absent (0); Present (1)" into CharacterState rows
  * filling publication details from a DOI (Crossref) and suggesting citation keys
  * matching taxon names as written in sources ("P_boisei") to the Taxon table
"""
import difflib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

from django.conf import settings

# ---------------------------------------------------------------------------------------------------------------
# Character-name matching
# ---------------------------------------------------------------------------------------------------------------

STOPWORDS = {'a', 'an', 'the', 'of', 'in', 'at', 'to', 'and', 'on', 'for', 'relative', 'least', 'presumptive',
             'males', 'male'}

# Words that make two otherwise similar names different characters (Anterior vs Posterior contour,
# Maxillary vs Mandibular canine, Premolar vs Molar crown area). Names that differ only in these words,
# or in a number (P3 vs P4, M1 vs M2, C6 vs C7), are not flagged as possible duplicates.
CONTRAST = {
    'anterior', 'posterior', 'superior', 'inferior', 'medial', 'lateral', 'mesial', 'distal', 'proximal',
    'buccal', 'lingual', 'labial', 'dorsal', 'ventral', 'cranial', 'caudal', 'upper', 'lower', 'left', 'right',
    'superius', 'inferius', 'maxillary', 'mandibular', 'submandibular', 'premolar', 'premolars', 'molar', 'molars',
    'canine', 'canines', 'incisor', 'incisors', 'metacarpal', 'metacarpals', 'metatarsal', 'metatarsals',
    'manual', 'pedal', 'hand', 'foot', 'radius', 'ulna', 'tibia', 'fibula', 'humerus', 'femur',
    'length', 'width', 'breadth', 'height', 'depth', 'angle', 'area', 'shape', 'size', 'number',
    'cervical', 'thoracic', 'lumbar', 'sacral', 'first', 'second', 'third', 'fourth', 'fifth',
    'i', 'ii', 'iii', 'iv', 'v',
}


def norm(name):
    """Lower case, punctuation removed, single spaces."""
    return ' '.join(re.sub(r'[^a-z0-9 ]', ' ', (name or '').lower()).split())


def words(name):
    """Content words, ignoring order: 'Height of the masseter origin' == 'Masseter origin height'."""
    return frozenset(w for w in norm(name).split() if w not in STOPWORDS)


def contrasting(a, b):
    """True if two normalized names differ only by numbers or contrasting anatomical words."""
    diff = set(a.split()) ^ set(b.split())
    return bool(diff) and all(any(ch.isdigit() for ch in w) or w in CONTRAST for w in diff)


def duplicate_reason(name_a, name_b, threshold=0.9):
    """Why two character names look like the same character, or None."""
    sa, sb = norm(name_a), norm(name_b)
    if not sa or not sb:
        return None
    if sa == sb:
        return 'same name (ignoring case and punctuation)'
    wa, wb = words(name_a), words(name_b)
    if wa and wa == wb:
        return 'same words in a different order'
    m = difflib.SequenceMatcher(None, sa, sb)
    if m.real_quick_ratio() < threshold or m.quick_ratio() < threshold:
        return None
    r = m.ratio()
    if r < threshold or contrasting(sa, sb):
        return None
    return f'similar spelling ({r:.2f})'


def similar_characters(name, exclude_pk=None, threshold=0.9):
    """[(Character, reason)] for existing characters whose names look like `name`."""
    from .models import Character
    out = []
    for c in Character.objects.exclude(pk=exclude_pk).only('id', 'character'):
        why = duplicate_reason(name, c.character, threshold)
        if why:
            out.append((c, why))
    return out


# ---------------------------------------------------------------------------------------------------------------
# Character states and derived Character fields
# ---------------------------------------------------------------------------------------------------------------

def state_summary(states):
    """'Absent (0); Present (1)' from an iterable of CharacterState."""
    return '; '.join(f"{s.state_name} ({s.state_code})" for s in states)


STATE_ITEM = re.compile(r'\s*(?P<name>[^;]?.*?)\s*\((?P<code>[0-9A-Za-z+\-]{0,10})\)\s*(?:;\s*|$|(?=\S))')


def parse_state_text(text):
    """Split state text into [(code, name)].

    Each state is a name followed by its code in brackets: 'Tapered (0); Expanded (1)'. Also handles text
    broken over several lines, names that contain semicolons or brackets ('Monomorphic; small canines (3)',
    'U shaped (dental arcade) (0)'), states with no separator between them, ASUDAS-style grades ('(5-)'), and
    empty brackets ('Small (); Large ()'), which are numbered 0, 1, 2... in order. Returns None if any part
    of the text isn't a state with a code, so it is left for you to enter by hand.
    """
    if not text or not text.strip():
        return None
    flat = ' '.join(text.split()).strip().rstrip(';').strip()
    out, pos = [], 0
    for m in STATE_ITEM.finditer(flat):
        if m.start() != pos or not m.group('name').strip(' ;'):
            return None
        out.append((m.group('code') or str(len(out)), m.group('name').strip(' ;')))
        pos = m.end()
    if not out or pos != len(flat):
        return None
    codes = [c for c, _ in out]
    if len(set(codes)) != len(codes):
        return None
    return out


def _norm_state(code, name):
    return (str(code).strip().lower(), ' '.join(str(name).split()).lower())


def text_matches_states(text, states):
    """True if the state text lists exactly these states (ignoring case and spacing), or is blank."""
    if not text or not text.strip():
        return True
    parsed = parse_state_text(text)
    if parsed is None:
        return False
    return sorted(_norm_state(c, n) for c, n in parsed) == \
        sorted(_norm_state(s.state_code, s.state_name) for s in states)


def compare_text_and_states(text, states):
    """How a character's state text relates to its state records.

    Returns (status, detail):
      'match'      the text lists the same states (or is blank)
      'missing'    the records are a subset of the text; detail = [(code, name)] to add from the text
      'conflict'   they disagree; detail = a short description
      'unreadable' the text can't be read as a list of states
    """
    if text_matches_states(text, states):
        return 'match', None
    parsed = parse_state_text(text)
    if parsed is None:
        return 'unreadable', None
    in_text = {_norm_state(c, n)[0]: (c, n) for c, n in parsed}
    recs = {_norm_state(s.state_code, s.state_name)[0]: s for s in states}
    differ = [code for code, s in recs.items()
              if code not in in_text or _norm_state(*in_text[code]) != _norm_state(s.state_code, s.state_name)]
    if not differ:
        return 'missing', [in_text[c] for c in in_text if c not in recs]
    parts = []
    for code in differ:
        s = recs[code]
        parts.append(f"state {s.state_code}: record '{s.state_name}' vs text "
                     + (f"'{in_text[code][1]}'" if code in in_text else 'has no such state'))
    extra = [c for c in in_text if c not in recs]
    if extra:
        parts.append(f"text also lists {', '.join(in_text[c][0] for c in extra)}")
    return 'conflict', '; '.join(parts)


def sync_states(character_id, update_text=True):
    """Set number_of_states, and (if update_text) the state_code summary text, from the states entered."""
    from .models import Character, CharacterState
    states = list(CharacterState.objects.filter(character_id=character_id).order_by('state_order', 'state_code'))
    if not states:
        return False
    fields = {'number_of_states': len(states)}
    if update_text:
        fields['state_code'] = state_summary(states)
    return Character.objects.filter(pk=character_id).update(**fields) > 0


def sync_elements(character):
    """Link the skeletal_element text to a SkeletalElement and fill region / UBERON ID from the linked elements.

    Only blank fields are filled. The region is copied only when every linked element has the same default
    region; the UBERON ID only when exactly one element is linked. Returns a list of what changed.
    """
    from .models import Character, SkeletalElement
    changes = []
    if character.skeletal_element:
        el = SkeletalElement.objects.filter(name__iexact=character.skeletal_element.strip()).first()
        if el and not character.skeletal_elements.filter(pk=el.pk).exists():
            character.skeletal_elements.add(el)
            changes.append(f"linked skeletal element '{el.name}'")
    elements = list(character.skeletal_elements.all())
    update = {}
    if elements and not character.anatomical_region:
        regions = {e.anatomical_region for e in elements}
        if len(regions) == 1 and None not in regions and '' not in regions:
            update['anatomical_region'] = regions.pop()
    if len(elements) == 1 and not character.uberon_ID and elements[0].uberon_ID:
        update['uberon_ID'] = elements[0].uberon_ID
    if update:
        Character.objects.filter(pk=character.pk).update(**update)
        for k, v in update.items():
            setattr(character, k, v)
            changes.append(f"{k} set to {v}")
    return changes


# ---------------------------------------------------------------------------------------------------------------
# Publications: DOI lookup and citation keys
# ---------------------------------------------------------------------------------------------------------------

DOI_PREFIX = re.compile(r'^(https?://(dx\.)?doi\.org/|doi:\s*)', re.I)


def clean_doi(doi):
    return DOI_PREFIX.sub('', (doi or '').strip()).strip()


def fetch_crossref(doi, timeout=10):
    """Publication details for a DOI from Crossref, as Publication field values. Raises ValueError."""
    doi = clean_doi(doi)
    if not doi:
        raise ValueError('No DOI given')
    mailto = getattr(settings, 'CROSSREF_MAILTO', '')
    agent = 'HominIndex/1.0' + (f' (mailto:{mailto})' if mailto else '')
    req = urllib.request.Request('https://api.crossref.org/works/' + urllib.parse.quote(doi),
                                 headers={'User-Agent': agent})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            msg = json.load(r)['message']
    except urllib.error.HTTPError as e:
        raise ValueError(f"Crossref has no record for DOI {doi} ({e.code})") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ValueError(f"Could not reach Crossref: {e}") from e

    def first(key):
        v = msg.get(key) or []
        return v[0].strip() if v else None

    authors = []
    for a in msg.get('author', []):
        family = a.get('family') or a.get('name') or ''
        initials = ''.join(f"{p[0]}." for p in re.split(r'[\s.\-]+', a.get('given', '')) if p)
        authors.append(f"{family}, {initials}" if initials else family)
    year = None
    for key in ('published-print', 'published-online', 'issued', 'created'):
        parts = (msg.get(key) or {}).get('date-parts') or [[None]]
        if parts[0] and parts[0][0]:
            year = parts[0][0]
            break
    return {
        'authors': ', '.join(authors)[:500] or None,
        'year': year,
        'title': first('title'),
        'journal': (first('container-title') or '')[:200] or None,
        'volume': (msg.get('volume') or '')[:20] or None,
        'issue': (msg.get('issue') or '')[:20] or None,
        'pages': (msg.get('page') or '')[:30] or None,
        'url': msg.get('URL') or None,
        'doi': doi,
    }


def apply_crossref(pub, overwrite=False):
    """Fill a Publication's fields from its DOI. Only blank fields unless overwrite. Returns changed names."""
    data = fetch_crossref(pub.doi)
    changed = []
    for field, value in data.items():
        if value in (None, ''):
            continue
        current = getattr(pub, field)
        if field == 'doi' or overwrite or current in (None, ''):
            if current != value:
                setattr(pub, field, value)
                changed.append(field)
    return changed


def suggest_citation_key(authors, year, exclude_pk=None):
    """'Strait1997' from 'Strait, D.S., Grine, F.E.' and 1997; adds a, b, c... if the key is taken."""
    from .models import Publication
    first_author = re.split(r'[,;]| and | & ', authors or '')[0].strip()
    surname = re.sub(r'[^A-Za-z]', '', first_author.split()[-1] if ' ' in first_author and ',' not in (authors or '')
                     else first_author) or 'Source'
    base = f"{surname[0].upper()}{surname[1:]}{year or ''}"
    taken = set(Publication.objects.exclude(pk=exclude_pk).filter(citation_key__istartswith=base)
                .values_list('citation_key', flat=True))
    taken = {t.lower() for t in taken}
    if base.lower() not in taken:
        return base
    for letter in 'abcdefghijklmnopqrstuvwxyz':
        if f"{base}{letter}".lower() not in taken:
            return f"{base}{letter}"
    return base


# ---------------------------------------------------------------------------------------------------------------
# Taxon names
# ---------------------------------------------------------------------------------------------------------------

def taxon_key(name):
    """'P_boisei', 'P. boisei' and 'p boisei' all become 'p boisei'."""
    return ' '.join(re.sub(r'[_.\-]', ' ', (name or '').lower()).split())


def taxon_keys(name):
    """Keys a taxon can be found by: the full name and, for a binomial, the abbreviated genus."""
    key = taxon_key(name)
    keys = {key}
    parts = key.split()
    if len(parts) >= 2 and len(parts[0]) > 1:
        keys.add(' '.join([parts[0][0]] + parts[1:]))
    return keys


def taxon_index():
    """{key: Taxon}; keys shared by two different taxa are dropped so they are never guessed."""
    from .models import Taxon, TaxonAlias
    index, clashes = {}, set()

    def put(key, taxon):
        if key in index and index[key].pk != taxon.pk:
            clashes.add(key)
        index[key] = taxon

    for t in Taxon.objects.all():
        for k in taxon_keys(t.name):
            put(k, t)
    for a in TaxonAlias.objects.select_related('taxon'):
        put(taxon_key(a.alias), a.taxon)  # an alias you entered wins over a generated abbreviation
    for k in clashes:
        index.pop(k, None)
    return index


def resolve_taxon(raw, index=None):
    index = taxon_index() if index is None else index
    return index.get(taxon_key(raw))


# ---------------------------------------------------------------------------------------------------------------
# Merging duplicate characters
# ---------------------------------------------------------------------------------------------------------------

SCALAR_FIELDS = ['skeletal_element', 'anatomical_region', 'character_type', 'multistate_type', 'character_designation',
                 'character_significance', 'uberon_ID', 'taxa_found', 'description']


def merge_conflicts(keep, duplicates, variant=False):
    """Problems that would stop a merge. Returns a list of sentences (empty = safe to merge).

    SAME merge: a state with the same code but a different name in the two records.
    VARIANT merge: a specimen score on a duplicate state that has no single accepted state to go to.
    Both: two different codings of the same taxon by the same source.
    """
    problems = []
    keep_states = {s.state_code.strip().lower(): s for s in keep.states.all()}
    keep_codings = {(t.publication_id, t.taxon): t for t in keep.taxon_scores.all()}
    for d in duplicates:
        if d.pk == keep.pk:
            continue
        for s in d.states.all():
            if variant:
                if s.fossil_character_states.exists() and _variant_target(keep, s) is None:
                    problems.append(f"'{d}' state '{s.state_name}' ({s.state_code}) has specimen scores but no "
                                    f"accepted state in '{keep}' with the same name. Rename it to match the accepted "
                                    f"state it corresponds to, or move those scores by hand, before merging.")
                continue
            k = keep_states.get(s.state_code.strip().lower())
            if k and _norm_state(k.state_code, k.state_name) != _norm_state(s.state_code, s.state_name):
                problems.append(f"State {s.state_code} is '{k.state_name}' in '{keep}' but '{s.state_name}' in "
                                f"'{d}'. If the states really differ, decide the pair as VARIANT instead.")
        for t in d.taxon_scores.select_related('publication'):
            k = keep_codings.get((t.publication_id, t.taxon))
            if k and k.raw_code.strip() != t.raw_code.strip():
                problems.append(f"{t.publication.citation_key} codes {t.taxon} as '{k.raw_code}' for '{keep}' but "
                                f"'{t.raw_code}' for '{d}'.")
    return problems


def _variant_target(keep, state):
    """The accepted state of `keep` with the same name as `state` (ignoring case and spacing), or None."""
    want = ' '.join(state.state_name.split()).lower()
    for k in keep.states.all():
        if ' '.join(k.state_name.split()).lower() == want:
            return k
    return None


def _move_link(cp, keep, wording):
    """Move a source link (and its source states) to `keep`, combining it with an existing link if needed."""
    from .models import CharacterPublication, SourceState
    if not cp.original_wording:
        cp.original_wording = wording
    existing = CharacterPublication.objects.filter(character=keep, publication=cp.publication_id,
                                                   role=cp.role).first()
    if existing is None:
        cp.character = keep
        cp.save()
        return cp
    for field in ('character_number', 'original_wording', 'original_states', 'page', 'notes', 'version_type',
                  'derived_from'):
        if not getattr(existing, field) and getattr(cp, field):
            setattr(existing, field, getattr(cp, field))
    existing.save()
    for ss in SourceState.objects.filter(link=cp):
        if not SourceState.objects.filter(link=existing, source_code=ss.source_code).exists():
            ss.link = existing
            ss.save()
    cp.delete()
    return existing


def merge_characters(keep, duplicates, variant=False):
    """Merge duplicate characters into `keep`.

    SAME (variant=False): states with the same code and name are combined and their specimen scores and taxon
    codings follow; other states are moved over.
    VARIANT (variant=True): the duplicate's states are NOT added to the accepted states. They are kept as each of
    the duplicate's sources' own states (source states), mapped to the accepted state with the same name where
    there is one; specimen scores and taxon codings move to that accepted state.
    Both: source links (with the duplicate's name kept as the source's original wording), taxon codings,
    relationships, skeletal elements and blank descriptive fields move to `keep`, and the duplicate becomes a
    synonym of `keep`. Raises ValueError, changing nothing, if merge_conflicts() finds a problem.
    """
    from django.db import transaction
    from .models import (CharacterPublication, CharacterRelation, CharacterState, FossilCharacterState, SourceState,
                         TaxonCharacterState)

    duplicates = [d for d in duplicates if d.pk != keep.pk]
    problems = merge_conflicts(keep, duplicates, variant=variant)
    if problems:
        raise ValueError(' '.join(problems))
    log = []
    with transaction.atomic():
        for d in duplicates:
            moved = Counter()
            dup_states = list(d.states.order_by('state_order', 'state_code'))
            # --- source links first, so VARIANT states can be attached to them
            links = [_move_link(cp, keep, d.character) for cp in CharacterPublication.objects.filter(character=d)]
            moved['source links'] += len(links)

            def retarget(s, target):
                for fs in FossilCharacterState.objects.filter(character_state=s):
                    if FossilCharacterState.objects.filter(fossil=fs.fossil_id, character_state=target,
                                                           publication=fs.publication_id).exists():
                        fs.delete()
                    else:
                        fs.character_state = target
                        fs.save()
                    moved['specimen scores'] += 1
                for ts in TaxonCharacterState.objects.filter(states=s):
                    ts.states.remove(s)
                    ts.states.add(target)

            if variant:
                for i, s in enumerate(dup_states):
                    target = _variant_target(keep, s)
                    for link in links:
                        ss, made = SourceState.objects.get_or_create(
                            link=link, source_code=s.state_code,
                            defaults={'source_label': s.state_name, 'description': s.state_description,
                                      'order': s.state_order if s.state_order is not None else i})
                        if target is not None:
                            ss.maps_to.add(target)
                        moved['source states'] += made
                        if not link.version_type:
                            link.version_type = 'STATES'
                            link.save()
                    if target is not None:
                        retarget(s, target)
                    for ts in TaxonCharacterState.objects.filter(states=s):
                        ts.states.remove(s)
                    s.delete()
            else:
                for s in dup_states:
                    target = CharacterState.objects.filter(character=keep,
                                                           state_code__iexact=s.state_code.strip()).first()
                    if target is None:
                        s.character = keep
                        s.save()
                        moved['states moved'] += 1
                        continue
                    retarget(s, target)
                    for field in ('state_description', 'notes'):
                        if not getattr(target, field) and getattr(s, field):
                            setattr(target, field, getattr(s, field))
                    target.save()
                    s.delete()
                    moved['states combined'] += 1
            # --- species-level codings
            for ts in list(TaxonCharacterState.objects.filter(character=d)):
                if TaxonCharacterState.objects.filter(character=keep, publication=ts.publication_id,
                                                      taxon=ts.taxon).exists():
                    ts.delete()  # same code (merge_conflicts checked)
                else:
                    ts.character = keep
                    ts.save()
                moved['taxon codings'] += 1
            # --- relationships
            for rel in list(CharacterRelation.objects.filter(from_character=d)):
                if rel.to_character_id == keep.pk or CharacterRelation.objects.filter(
                        from_character=keep, relation_type=rel.relation_type, to_character=rel.to_character).exists():
                    rel.delete()
                else:
                    rel.from_character = keep
                    rel.save()
            for rel in list(CharacterRelation.objects.filter(to_character=d)):
                if rel.from_character_id == keep.pk or CharacterRelation.objects.filter(
                        from_character=rel.from_character, relation_type=rel.relation_type, to_character=keep).exists():
                    rel.delete()
                else:
                    rel.to_character = keep
                    rel.save()
            # --- elements and blank fields
            keep.skeletal_elements.add(*d.skeletal_elements.all())
            for field in SCALAR_FIELDS:
                if not getattr(keep, field) and getattr(d, field):
                    setattr(keep, field, getattr(d, field))
            note = f"Merged from #{d.pk} '{d.character}'" + (' (variant states)' if variant else '') + '.'
            if variant and dup_states and not links:  # no source to keep them under: record them in the note
                note += ' Its states were: ' + state_summary(dup_states) + '.'
            keep.notes = f"{keep.notes}\n{note}" if keep.notes else note
            keep.save()
            # --- the duplicate becomes a synonym; synonyms of the duplicate now point to keep
            type(d).objects.filter(synonym_of=d).update(synonym_of=keep)
            d.skeletal_elements.clear()
            d.synonym_of = keep
            d.notes = f"{d.notes}\nMerged into #{keep.pk} '{keep.character}'." if d.notes else \
                f"Merged into #{keep.pk} '{keep.character}'."
            d.save()
            log.append(f"'{d.character}' -> '{keep.character}': " +
                       (', '.join(f"{n} {k}" for k, n in moved.items()) or 'nothing attached'))
        sync_states(keep.pk, update_text=not keep.state_code or
                    text_matches_states(keep.state_code, keep.states.all()))
    return log
