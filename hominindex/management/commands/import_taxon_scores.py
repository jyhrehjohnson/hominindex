"""Import species-level codings from a published character matrix (CSV).

Expected layout (one row per character, one column per taxon), e.g. Strait & Grine 2004 Table 3:

    Label, Character,                          Gorilla, Pan, P_boisei, ...
    SG1,   Projection of nasal bones above...,  0,      0,   1,  ...

Use --transpose if the matrix has one row per taxon and one column per character instead.

NEXUS (.nex/.nexus/.nxs, e.g. a MorphoBank download) and TNT (.tnt/.ss) files are read directly, with
character names taken from CHARSTATELABELS / CHARLABELS or cnames:
     python manage.py import_taxon_scores sources/dembo2015.nex --source Dembo2015 \\
         --write-mapping sources/dembo2015_mapping.csv

Two steps:

1. Match the matrix rows to characters in the database and write the matching for you to check:
     python manage.py import_taxon_scores sources/strait2004.csv --source Strait2004 \\
         --name-column Character --number-column Label --write-mapping sources/strait2004_mapping.csv
   Open the mapping file. Only rows with a character_id are imported:
     exact       the names match; character_id is filled in
     check       near-identical spelling (e.g. Antero-medial / Anteromedial) or the same words in another
                 order (Inclination of foramen magnum / Foramen magnum inclination); filled in, but confirm it
     suggestion  a similar name that may be a different character (e.g. Premolar vs. Molar crown area);
                 NOT filled in - copy suggested_id into character_id only if it is the same character
     none        no similar name in the database; fill in character_id yourself or leave blank to skip
   Then:

2. Import using the checked mapping (dry run first, then --commit):
     python manage.py import_taxon_scores sources/strait2004.csv --source Strait2004 \\
         --name-column Character --number-column Label --mapping sources/strait2004_mapping.csv
     ... add --commit to write.

Codes are always stored exactly as written (raw_code). Add --map-states ONLY if the source numbers its
states the same way this database does; then each code is also linked to the matching CharacterState.

Every matched character is also linked to the source as a Character definition (with its number in the
source). --prune-pooled-links additionally removes this source's Character-definition links for characters
that are NOT in the matrix (e.g. links created from a pooled "Traits from Strait, 1997;2004 & Dembo, 2015"
note), so the source is linked to exactly the characters in its matrix.
"""
import csv
import difflib
import re
from collections import Counter

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from hominindex.automation import STOPWORDS, norm, words  # noqa: F401  (shared with check_data and the admin)
from hominindex.models import Character, CharacterPublication, CharacterState, Publication, TaxonCharacterState

MISSING = {'', '?'}
INAPPLICABLE = {'-', '–', 'n/a'}
NA_WORDS = {'na'}  # "NA": missing data by default (R/Excel export); see --na-means
BRACKETED = re.compile(r'[({\[](\d+)[)}\]]')  # Nexus/PAUP polymorphism, e.g. (01) or {123}
VARIABLE_WORDS = {'variable', 'polymorphic'}
SPLIT = re.compile(r'\s*(?:/|&|,|\+|\bor\b)\s*')


def parse_code(raw, na_means='missing'):
    """Return (status, list of code tokens, note)."""
    code = raw.strip()
    low = code.lower()
    if low in NA_WORDS:
        return ('NA', [], '') if na_means == 'inapplicable' else ('MISSING', [], '')
    if low in MISSING:
        return 'MISSING', [], ''
    if low in INAPPLICABLE:
        return 'NA', [], ''
    if ':' in code:  # e.g. "Colobus:2 Papio:0" for a composite outgroup
        return 'UNMAPPED', [], 'Composite coding for more than one taxon'
    if low in VARIABLE_WORDS:
        return 'POLY', [], 'Coded as variable in the source'
    m = BRACKETED.fullmatch(code)
    if m:  # (01) = polymorphic or uncertain between single-digit states 0 and 1
        tokens = list(dict.fromkeys(m.group(1)))
        return ('POLY', tokens, '') if len(tokens) > 1 else ('SCORED', tokens, '')
    tokens = [t for t in SPLIT.split(code) if t]
    # a state code is a number (0, 1, 12) or a single letter (A, B); anything else is a word
    if not tokens or not all(re.fullmatch(r'\d+|[A-Za-z]', t) for t in tokens):
        # words rather than codes, e.g. Strait 1997's "Projected, expanded" or "Small or absent"
        return 'UNMAPPED', [], 'Descriptive coding in the source (not a state code)'
    if len(tokens) > 1:
        return 'POLY', tokens, ''
    return 'SCORED', tokens, ''


# ---- NEXUS and TNT matrices -----------------------------------------------------------------------------

def _strip_brackets(text, open_='[', close=']'):
    """Remove [comments] (nested ones too)."""
    out, depth = [], 0
    for ch in text:
        if ch == open_:
            depth += 1
        elif ch == close and depth:
            depth -= 1
        elif not depth:
            out.append(ch)
    return ''.join(out)


NEXUS_TOKEN = re.compile(r"'((?:[^']|'')*)'|\"([^\"]*)\"|([^\s,;/]+)|([,;/])")


def _nexus_tokens(text):
    for m in NEXUS_TOKEN.finditer(text):
        if m.group(1) is not None:
            yield ('word', m.group(1).replace("''", "'"))
        elif m.group(2) is not None:
            yield ('word', m.group(2))
        elif m.group(3) is not None:
            yield ('word', m.group(3).replace('_', ' '))
        else:
            yield ('punct', m.group(4))


def _split_cells(seq, polymorph_open='({', polymorph_close=')}'):
    """'01(01)?{12}-' -> ['0', '1', '(01)', '?', '(12)', '-']; polymorphic sets are written as (..)."""
    cells, i = [], 0
    seq = ''.join(seq.split())
    while i < len(seq):
        ch = seq[i]
        if ch in polymorph_open:
            j = i + 1
            while j < len(seq) and seq[j] not in polymorph_close:
                j += 1
            inner = re.sub(r'[\s,&/]', '', seq[i + 1:j])
            cells.append(f"({inner})")
            i = j + 1
        else:
            cells.append(ch)
            i += 1
    return cells


def read_nexus(path):
    """Characters and taxa from the DATA or CHARACTERS block of a NEXUS file (e.g. from MorphoBank or Mesquite).

    Character names (and the source's numbering) come from CHARSTATELABELS or CHARLABELS; if there are none
    the characters are called 'Character 1', 'Character 2'... and you match them by hand in the mapping file.
    Interleaved matrices, (01) and {01} polymorphisms, and custom MISSING / GAP symbols are handled.
    """
    with open(path, encoding='utf-8-sig', errors='replace') as f:
        text = _strip_brackets(f.read())
    block = re.search(r'begin\s+(?:data|characters)\s*;(.*?)\bend(?:block)?\s*;', text, re.I | re.S)
    if not block:
        raise CommandError('No DATA or CHARACTERS block found in the NEXUS file')
    body = block.group(1)
    fmt = re.search(r'\bformat\b(.*?);', body, re.I | re.S)
    fmt = fmt.group(1) if fmt else ''
    missing = re.search(r'missing\s*=\s*(\S)', fmt, re.I)
    gap = re.search(r'gap\s*=\s*(\S)', fmt, re.I)
    missing, gap = (missing.group(1) if missing else '?'), (gap.group(1) if gap else '-')
    if re.search(r'\btokens\b', fmt, re.I) and not re.search(r'\bnotokens\b', fmt, re.I):
        raise CommandError('NEXUS files in TOKENS format are not supported; export with single-symbol states')
    nchar = re.search(r'nchar\s*=\s*(\d+)', body, re.I)
    nchar = int(nchar.group(1)) if nchar else None

    names = {}
    labels = re.search(r'\bcharstatelabels\b(.*?);', body, re.I | re.S)
    if labels:
        tokens = list(_nexus_tokens(labels.group(1)))
        i = 0
        while i < len(tokens):
            kind, val = tokens[i]
            if kind == 'word' and val.isdigit() and i + 1 < len(tokens) and tokens[i + 1][0] == 'word':
                names[int(val)] = tokens[i + 1][1].strip()
                i += 2
                while i < len(tokens) and tokens[i] != ('punct', ','):  # skip "/ state labels"
                    i += 1
            i += 1
    else:
        cl = re.search(r'\bcharlabels\b(.*?);', body, re.I | re.S)
        if cl:
            for n, (kind, val) in enumerate((t for t in _nexus_tokens(cl.group(1)) if t[0] == 'word'), start=1):
                names[n] = val.strip()

    mat = re.search(r'\bmatrix\b(.*?);', body, re.I | re.S)
    if not mat:
        raise CommandError('No MATRIX found in the NEXUS file')
    seqs, order = {}, []
    for line in mat.group(1).splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"'((?:[^']|'')*)'\s*(.*)$|(\S+)\s*(.*)$", line)
        taxon = (m.group(1).replace("''", "'") if m.group(1) is not None else m.group(3)).strip()
        rest = m.group(2) if m.group(1) is not None else m.group(4)
        if taxon not in seqs:
            seqs[taxon] = ''
            order.append(taxon)
        seqs[taxon] += rest
    return _build(seqs, order, names, nchar, missing, gap, first_number=1)


def read_tnt(path):
    """Characters and taxa from a TNT file (xread ... ;). Names come from a cnames block if there is one.

    TNT numbers characters from 0; those numbers are kept as the source's character numbers.
    """
    with open(path, encoding='utf-8-sig', errors='replace') as f:
        text = f.read()
    m = re.search(r'\bxread\b(.*?);', text, re.I | re.S)
    if not m:
        raise CommandError('No xread block found in the TNT file')
    body = re.sub(r"'[^']*'", ' ', m.group(1), count=1)  # optional title in quotes
    dims = re.match(r'\s*(\d+)\s+(\d+)\s*(.*)$', body, re.S)
    if not dims:
        raise CommandError('Could not read the number of characters and taxa after xread')
    nchar, rest = int(dims.group(1)), dims.group(3)
    seqs, order = {}, []
    for line in rest.splitlines():
        line = line.strip()
        if not line or line.startswith('&'):
            continue  # '&[num]' starts the next interleaved block
        parts = line.split(None, 1)
        taxon, codes = parts[0], (parts[1] if len(parts) > 1 else '')
        if taxon not in seqs:
            seqs[taxon] = ''
            order.append(taxon)
        seqs[taxon] += codes.replace('[', '(').replace(']', ')')
    names = {}
    cn = re.search(r'\bcnames\b(.*?)\n\s*;', text, re.I | re.S)
    if cn:
        for entry in re.finditer(r'\{\s*(\d+)\s+(\S+)', cn.group(1)):
            names[int(entry.group(1))] = entry.group(2).replace('_', ' ')
    return _build(seqs, order, names, nchar, '?', '-', first_number=0)


def _build(seqs, order, names, nchar, missing, gap, first_number):
    cells = {}
    for taxon in order:
        cells[taxon] = ['?' if c == missing else '-' if c == gap else c for c in _split_cells(seqs[taxon])]
    lengths = {len(v) for v in cells.values()}
    if len(lengths) != 1:
        bad = ', '.join(f"{t} ({len(v)})" for t, v in cells.items())
        raise CommandError(f"Taxa have different numbers of characters: {bad}")
    width = lengths.pop()
    if nchar and width != nchar:
        raise CommandError(f"The matrix has {width} characters per taxon but the file says {nchar}")
    chars = []
    for k in range(width):
        number = k + first_number
        chars.append({'name': names.get(number) or f"Character {number}", 'number': str(number),
                      'codes': {t: cells[t][k] for t in order}})
    return chars, order


class Command(BaseCommand):
    help = "Import species-level character codings from a matrix CSV (two steps: --write-mapping, then --mapping)."

    def add_arguments(self, parser):
        parser.add_argument('csv_path', help='Matrix file: .csv, or a NEXUS (.nex, .nexus, .nxs) or TNT (.tnt, .ss) '
                                             'file, read directly (--name-column etc. are only used for CSV)')
        parser.add_argument('--source', required=True, help='citation_key of the publication, e.g. Strait2004')
        parser.add_argument('--name-column', default='Character', help='Column with character names')
        parser.add_argument('--number-column', default=None, help="Column with the source's character numbers")
        parser.add_argument('--transpose', action='store_true',
                            help='Matrix has one row per taxon (first column = taxon) and one column per character')
        parser.add_argument('--skip-columns', default='',
                            help='Comma-separated columns that are not taxa (e.g. "No.,Anatomical Region")')
        parser.add_argument('--write-mapping', metavar='PATH', help='Step 1: write the character matching and stop')
        parser.add_argument('--mapping', metavar='PATH', help='Step 2: use this checked matching')
        parser.add_argument('--threshold', type=float, default=0.85, help='Name similarity for a suggested match')
        parser.add_argument('--map-states', action='store_true',
                            help="Link codes to this database's states (only if the source uses the same numbering)")
        parser.add_argument('--prune-pooled-links', action='store_true',
                            help="Remove this source's Character-definition links to characters not in the matrix")
        parser.add_argument('--na-means', choices=['missing', 'inapplicable'], default='missing',
                            help='How to read "NA" cells (default: missing data, as in R/Excel exports)')
        parser.add_argument('--commit', action='store_true', help='Write to the database (default: dry run)')

    # ---- reading ---------------------------------------------------------------
    def read_matrix(self, opts):
        ext = opts['csv_path'].lower().rsplit('.', 1)[-1]
        if ext in ('nex', 'nexus', 'nxs'):
            return read_nexus(opts['csv_path'])
        if ext in ('tnt', 'ss'):
            return read_tnt(opts['csv_path'])
        with open(opts['csv_path'], newline='', encoding='utf-8-sig') as f:
            rows = [[c.strip() for c in r] for r in csv.reader(f)]
        rows = [r for r in rows if any(r)]
        if not rows:
            raise CommandError('The CSV is empty')
        if opts['transpose']:
            width = max(len(r) for r in rows)
            rows = [r + [''] * (width - len(r)) for r in rows]
            rows = [list(col) for col in zip(*rows)]
            rows[0][0] = opts['name_column']
        header = rows[0]
        if opts['name_column'] not in header:
            raise CommandError(f"Column '{opts['name_column']}' not found. Columns: {header}")
        name_i = header.index(opts['name_column'])
        num_i = header.index(opts['number_column']) if opts['number_column'] in header else None
        if opts['number_column'] and num_i is None:
            raise CommandError(f"Column '{opts['number_column']}' not found. Columns: {header}")
        skip = {s.strip() for s in opts['skip_columns'].split(',') if s.strip()}
        taxa = [(i, h) for i, h in enumerate(header)
                if i not in (name_i, num_i) and h and h not in skip]
        if not taxa:
            raise CommandError('No taxon columns found')
        chars = []
        for r in rows[1:]:
            r = r + [''] * (len(header) - len(r))
            if not r[name_i]:
                continue
            chars.append({'name': r[name_i], 'number': r[num_i] if num_i is not None else '',
                          'codes': {h: r[i] for i, h in taxa}})
        return chars, [h for _, h in taxa]

    # ---- step 1 ----------------------------------------------------------------
    def write_mapping(self, chars, path, threshold):
        db = list(Character.objects.all())
        by_norm = {}
        for c in db:
            by_norm.setdefault(norm(c.character), []).append(c)
        names = list(by_norm)
        db_words = [(words(c.character), c) for c in db]
        by_words = {}
        for ws, c in db_words:
            by_words.setdefault(ws, []).append(c)
        counts = Counter()
        digits = lambda s: re.findall(r'\d+', s)
        with open(path, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['row', 'source_number', 'source_name', 'character_id', 'suggested_id',
                        'database_name', 'similarity', 'match'])
            for i, ch in enumerate(chars, start=1):
                n = norm(ch['name'])
                if n in by_norm and len(by_norm[n]) == 1:
                    c = by_norm[n][0]
                    w.writerow([i, ch['number'], ch['name'], c.pk, '', c.character, '1.00', 'exact'])
                    counts['exact'] += 1
                    continue
                best = difflib.get_close_matches(n, names, n=1, cutoff=threshold)
                sim = difflib.SequenceMatcher(None, n, best[0]).ratio() if best else 0
                if best and sim >= 0.95 and digits(n) == digits(best[0]) and len(by_norm[best[0]]) == 1:
                    # near-identical spelling (e.g. Antero-medial / Anteromedial): filled in, but check it
                    c = by_norm[best[0]][0]
                    w.writerow([i, ch['number'], ch['name'], c.pk, '', c.character, f'{sim:.2f}', 'check'])
                    counts['check'] += 1
                    continue
                ws = words(ch['name'])
                same = by_words.get(ws, []) if ws else []
                if len(same) == 1 and digits(n) == digits(norm(same[0].character)):
                    # same words in another order (e.g. Inclination of foramen magnum / Foramen magnum
                    # inclination): filled in, but check it
                    c = same[0]
                    w.writerow([i, ch['number'], ch['name'], c.pk, '', c.character, '1.00', 'check'])
                    counts['check'] += 1
                    continue
                if best:
                    # only a suggestion: copy suggested_id into character_id if it is the same character
                    c = by_norm[best[0]][0]
                    w.writerow([i, ch['number'], ch['name'], '', c.pk, c.character, f'{sim:.2f}', 'suggestion'])
                    counts['suggestion'] += 1
                    continue
                # most shared content words (e.g. Postglenoid process size and position / Postglenoid process size)
                score, c = max(((len(ws & cw) / len(ws | cw), c) for cw, c in db_words if ws | cw),
                               key=lambda t: t[0], default=(0, None))
                if c is not None and score >= 0.5:
                    w.writerow([i, ch['number'], ch['name'], '', c.pk, c.character, f'{score:.2f}', 'suggestion'])
                    counts['suggestion'] += 1
                else:
                    w.writerow([i, ch['number'], ch['name'], '', '', '', '', 'none'])
                    counts['none'] += 1
        self.stdout.write(f"{len(chars)} characters in the matrix: {counts['exact']} exact matches, "
                          f"{counts['check']} near-exact (filled in, please check), "
                          f"{counts['suggestion']} suggestions (NOT filled in), {counts['none']} with no match.")
        self.stdout.write(f"Mapping written to {path}. Review it - only rows with a character_id are imported - "
                          f"then run again with --mapping {path}")

    # ---- step 2 ----------------------------------------------------------------
    def handle(self, *args, **opts):
        pub = Publication.objects.filter(citation_key__iexact=opts['source']).first()
        if pub is None:
            raise CommandError(f"No publication with citation_key '{opts['source']}'. Add it in the admin first.")
        chars, taxa = self.read_matrix(opts)
        if opts['write_mapping']:
            self.write_mapping(chars, opts['write_mapping'], opts['threshold'])
            return
        if not opts['mapping']:
            raise CommandError('Run step 1 with --write-mapping first, check the file, then pass it with --mapping')

        db_chars = {c.pk: c for c in Character.objects.all()}
        errors, mapping = [], {}
        with open(opts['mapping'], newline='', encoding='utf-8-sig') as f:
            for r in csv.DictReader(f):
                row, cid = (r.get('row') or '').strip(), (r.get('character_id') or '').strip()
                if not row.isdigit():
                    continue
                if not cid:
                    continue  # deliberately skipped
                if not cid.isdigit() or int(cid) not in db_chars:
                    errors.append(f"mapping row {row}: character_id '{cid}' not found")
                    continue
                mapping[int(row)] = db_chars[int(cid)]
        used = Counter(c.pk for c in mapping.values())
        for pk, k in used.items():
            if k > 1:
                errors.append(f"character_id {pk} is mapped from {k} matrix rows; each character may appear once")
        if errors:
            for e in errors:
                self.stdout.write(self.style.ERROR('  ' + e))
            raise CommandError('Nothing was written. Fix the mapping file and run again.')

        states = {}
        if opts['map_states']:
            for s in CharacterState.objects.filter(character__in=mapping.values()):
                states.setdefault(s.character_id, {})[s.state_code.strip().lower()] = s

        planned, status_counts, unmatched_codes = [], Counter(), []
        for i, ch in enumerate(chars, start=1):
            char = mapping.get(i)
            if char is None:
                continue
            for taxon in taxa:
                raw = ch['codes'].get(taxon, '')
                status, tokens, note = parse_code(raw, opts['na_means'])
                linked = []
                if opts['map_states'] and tokens:
                    found = [states.get(char.pk, {}).get(t.lower()) for t in tokens]
                    if all(found):
                        linked = found
                    else:
                        status = 'UNMAPPED'
                        missing = [t for t, s in zip(tokens, found) if s is None]
                        note = (note + f" Code(s) {', '.join(missing)} not defined for this character.").strip()
                        unmatched_codes.append(f"{taxon} / {char.character}: {raw}")
                status_counts[status] += 1
                planned.append(dict(char=char, taxon=taxon, raw=raw, status=status, states=linked,
                                    number=ch['number'] or None, note=note or None))

        n_skipped = len(chars) - len(mapping)
        self.stdout.write(f"{len(mapping)} characters x {len(taxa)} taxa = {len(planned)} codings "
                          f"({n_skipped} matrix rows skipped, no character_id).")
        self.stdout.write('  ' + ', '.join(f"{k}: {v}" for k, v in sorted(status_counts.items())))
        if not opts['map_states']:
            self.stdout.write("  Codes stored as written; not linked to database states (no --map-states).")
        elif unmatched_codes:
            self.stdout.write(self.style.WARNING(f"  {len(unmatched_codes)} codes have no matching state "
                                                 f"(stored as UNMAPPED), e.g. {unmatched_codes[:3]}"))

        existing_links = CharacterPublication.objects.filter(publication=pub, role='CHAR')
        to_prune = existing_links.exclude(character__in=mapping.values())
        if opts['prune_pooled_links']:
            self.stdout.write(f"  Will remove {to_prune.count()} Character-definition links from {pub.citation_key} "
                              f"to characters not in this matrix.")
        else:
            self.stdout.write(f"  {to_prune.count()} existing Character-definition links from {pub.citation_key} "
                              f"point to characters not in this matrix (kept; --prune-pooled-links removes them).")

        if not opts['commit']:
            self.stdout.write(self.style.WARNING('Dry run: nothing written. Add --commit to import.'))
            return

        with transaction.atomic():
            created = updated = 0
            for p in planned:
                obj, made = TaxonCharacterState.objects.update_or_create(
                    character=p['char'], publication=pub, taxon=p['taxon'],
                    defaults=dict(raw_code=p['raw'], status=p['status'],
                                  character_number=p['number'], notes=p['note']))
                obj.states.set(p['states'])
                created += made
                updated += not made
            linked = 0
            for i, char in mapping.items():
                number = chars[i - 1]['number'] or None
                link, made = CharacterPublication.objects.get_or_create(
                    character=char, publication=pub, role='CHAR', defaults={'character_number': number})
                if not made and number and link.character_number != number:
                    link.character_number = number
                    link.save(update_fields=['character_number', 'updated_at'])
                linked += made
            pruned = 0
            if opts['prune_pooled_links']:
                pruned = to_prune.count()
                to_prune.delete()
        self.stdout.write(self.style.SUCCESS(
            f"Imported: {created} new codings, {updated} updated; {linked} new character links"
            f"{f', {pruned} pooled links removed' if opts['prune_pooled_links'] else ''}."))
