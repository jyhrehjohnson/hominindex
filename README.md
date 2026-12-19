# hominindex
## Automations

### Run automatically when data is saved (admin, imports, shell)
- **Character states → character:** adding, editing or deleting a state updates `number_of_states`, and the
  state summary text if it agreed with the states before the change. Text that disagrees is never overwritten.
- **Skeletal element:** the `skeletal_element` text is linked to the matching SkeletalElement; a blank
  anatomical region / UBERON ID is filled from the linked element.
- **Duplicate warning:** saving a new or renamed character in the admin warns about existing characters
  with the same or very similar name (names differing only by tooth/vertebra number or side are not flagged).
- **Publications:** entering a DOI fills blank fields from Crossref; a blank citation key is made from the
  first author and year (Strait1997, Strait1997a...). Set `CROSSREF_MAILTO` in settings to be polite to Crossref.
- **Taxa:** taxon codings are matched to the Taxon table (P_boisei, P. boisei → Paranthropus boisei; add
  aliases in the admin for anything else).
- **Scoring:** new fossil scores start with you as `assigned_by` and today's date.

### Commands (dry run unless `--commit`, where they change data)
| Command | What it does |
|---|---|
| `check_data [--csv FILE] [--strict]` | Lists errors, gaps and possible duplicates. Read-only. |
| `report_stats [--out DIR]` | Summary statistics, parsimony vs. Bayesian use, pairwise overlap → CSVs. |
| `sync_characters [--commit]` | Applies the save-time rules above to existing characters; creates states from state text. |
| `fill_from_doi [--overwrite] [--commit]` | Fills publication details from DOIs. |
| `link_taxa [--create]` | Matches taxon codings to taxa; lists names with no taxon. |
| `make_scoring_sheet FOSSIL_ID --out FILE` | Blank scoring sheet for `import_fossil_scores`. |
| `import_taxon_scores FILE --source KEY` | Now also reads NEXUS (.nex) and TNT (.tnt) matrices directly. |

Admin actions: set analysis method, fill from DOI (Publications); create states from text, link element from
text (Characters); re-match taxa (Taxon codings).

## Publishing

<!-- - **Data downloads** are at `/data/`: every table as CSV, a zip of everything with a README, and a NEXUS file for
  each publication's species-level codings. Each file records the version it came from.-->
- **About and How to cite** are at `/about/`. Release details (version, date, DOI, contact) are set in
  `config/settings.py` as `HOMININDEX_*` settings, or through environment variables (see `.env.example`).
  Each has a default in `hominindex/conf.py`. The old `HOMINDEX_*` names still work but are deprecated.
<!-- - **Duplicate characters:** in the admin, select the duplicates, choose *Merge selected characters*, pick the one
  to keep. The others become synonyms: hidden from lists, their pages redirect, and searching their names still
  finds the merged character. `report_stats` reports the duplication rate from these. -->
- **Licenses:** code under MIT (`LICENSE`), data under CC BY 4.0 (`DATA_LICENSE.md`). Citation details are in
  `CITATION.cff`; add your ORCID there.

### Tests
`python manage.py test hominindex` (uses a temporary database). The same tests run on GitHub for every push
(`.github/workflows/tests.yml`).

### Running on a server
Set the variables in `.env.example` (at least `DJANGO_DEBUG=false`, `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`
and the database settings), then:

    pip install -r requirements.txt
    python manage.py migrate
    python manage.py collectstatic --noinput
    gunicorn config.wsgi

Give the admin a less guessable address with `DJANGO_ADMIN_URL`, or turn it off on the public server with
`DJANGO_ADMIN_ENABLED=false` and curate on a private copy.

## Duplicates and character history

The full protocol (outcomes, naming rules, review) is in the project's protocol document. In short:

| Command | What it does |
|---|---|
| `duplicate_worksheet --out FILE [--element NAME] [--region CODE] [--add ID,ID]` | Candidate duplicate pairs, side by side, with columns for your decisions. |
| `apply_duplicate_decisions FILE [--commit]` | Applies a filled-in worksheet: SAME / VARIANT merges, RELATED relationships, renames; logs every decision. All or nothing. |
| `build_source_states [--from-accepted --source KEY] [--commit]` | Creates each source's own states from its state text (or from the accepted states for one source), mapped to accepted states. |
| `character_history [--out DIR]` | Timeline per character, stability across sources, borrowing between sources, relationships, decision log. |

In the admin: *Merge selected characters* (tick *Variant states* for VARIANT); each source link has a version type,
a "taken from" source and its source states; *Duplicate decisions* has Confirm / Dispute actions for the second reviewer.

## Installing in another Django project

HominIndex is also a Django app that other sites can install; Paleo Core mounts it at
`paleocore.org/hominindex/`. The standalone site above is unchanged by this.

1. Install a released version (Python 3.12+, Django 5.2), pinned to a tag:

       pip install "hominindex @ git+https://github.com/jyhrehjohnson/hominindex@v0.2.0"

   This brings Django and django-import-export; the database driver is the project's choice.

2. Add the app, and django-import-export for the admin's import/export buttons, to `INSTALLED_APPS`:

       INSTALLED_APPS = [
           ...
           'import_export',
           'hominindex.apps.HominindexConfig',
       ]

3. Mount its URLs under any prefix. The namespace is `hominindex`, and every link and the skeleton explorer's
   data requests follow the prefix:

       path('hominindex/', include('hominindex.urls')),

   The footer's "Curator login" link goes to the project's admin (`admin:index`) if it has one.

4. Settings are optional; set only what differs from the defaults in `hominindex/conf.py`:

   | Setting | Default |
   |---|---|
   | `HOMININDEX_VERSION` | `'0.9.0'` (the data release) |
   | `HOMININDEX_RELEASE_DATE`, `HOMININDEX_DOI`, `HOMININDEX_CONTACT_EMAIL` | `''` |
   | `HOMININDEX_AUTHORS` | `'Johnson, J.'` |
   | `HOMININDEX_REPO_URL` | this repository |
   | `HOMININDEX_ISSUES_URL` | this repository's issues (`''` to use the contact email) |
   | `HOMININDEX_DATA_LICENSE`, `HOMININDEX_DATA_LICENSE_URL` | CC BY 4.0 |
   | `CROSSREF_MAILTO` | `''` (an email for Crossref's polite pool, used by `fill_from_doi`) |

   No context processor is needed: HominIndex's pages get these values from its own template tag, so nothing
   is added to the host site's other pages.

5. Create the tables and collect the static files:

       python manage.py migrate hominindex
       python manage.py collectstatic

To build the package yourself: `pip install build && python -m build` (the wheel and source archive go in
`dist/`). CI builds it on every push, installs it into a fresh environment and checks that templates, static
files and migrations are included.
