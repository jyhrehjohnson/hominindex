import re
from django.conf import settings
from django.shortcuts import redirect, render
from django.http import JsonResponse
from django.views import generic
from itertools import groupby
from django.db.models import Q, Count, Prefetch
from .models import (Character, CharacterState, Fossil, FossilCharacterState,
                     SkeletalElement, Publication, CharacterPublication, TaxonCharacterState)


def issue_link(title, page_url=''):
    """Link for 'Report a problem': a new GitHub issue (or an email) with the title filled in."""
    from urllib.parse import quote
    issues = getattr(settings, 'HOMINDEX_ISSUES_URL', '')
    if issues:
        return f"{issues.rstrip('/')}/new?title={quote(title)}&body={quote('Page: ' + page_url + chr(10) * 2)}"
    email = getattr(settings, 'HOMINDEX_CONTACT_EMAIL', '')
    return f"mailto:{email}?subject={quote(title)}" if email else ''


# Home page view
def home(request):
    """Public home page with overview statistics"""
    accepted = Character.objects.filter(synonym_of__isnull=True)
    total_characters = accepted.count()
    by_region = dict(accepted.values_list('anatomical_region').annotate(n=Count('id')))
    region_counts = []
    for code, label in Character._meta.get_field('anatomical_region').choices:
        region_counts.append({'code': code, 'label': label, 'count': by_region.get(code, 0)})
    unscored = sum(n for code, n in by_region.items() if not code)
    if unscored:
        region_counts.append({'code': '', 'label': 'Not recorded', 'count': unscored})
    for r in region_counts:
        r['share'] = round(100 * r['count'] / total_characters, 2) if total_characters else 0
    context = {
        'total_characters': total_characters,
        'total_fossils': Fossil.objects.count(),
        'total_states': CharacterState.objects.count(),
        'total_elements': SkeletalElement.objects.count(),
        'total_publications': Publication.objects.count(),
        'total_fossil_scores': FossilCharacterState.objects.filter(publication__isnull=False).count(),  # PREPUBLICATION
        'region_counts': region_counts,
        'taxa_list': Fossil.objects.values_list('taxon', flat=True).distinct().exclude(taxon=''),
    }
    return render(request, 'hominindex/home.html', context)


# Character views
class CharacterListView(generic.ListView):
    """List all characters with filtering options"""
    model = Character
    template_name = 'hominindex/character_list.html'
    context_object_name = 'characters'
    paginate_by = 50
    
    def get_queryset(self):
        queryset = (Character.objects.filter(synonym_of__isnull=True).prefetch_related('skeletal_elements')
                    .annotate(state_count=Count('states', distinct=True),
                              source_count=Count('character_publications__publication', distinct=True)))
        
        # Filter by anatomical region
        region = self.request.GET.get('region')
        if region:
            queryset = queryset.filter(anatomical_region=region)
        
        # Filter by character type
        char_type = self.request.GET.get('type')
        if char_type:
            queryset = queryset.filter(character_type=char_type)
        
        # Search by character name or description
        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(character__icontains=search) | 
                Q(synonyms__character__icontains=search) |
                Q(description__icontains=search) |
                Q(skeletal_element__icontains=search) |
                Q(skeletal_elements__name__icontains=search)
            ).distinct()

        # Filter by linked skeletal element
        element = self.request.GET.get('element')
        if element and element.isdigit():
            queryset = queryset.filter(skeletal_elements__pk=element).distinct()

        # Filter by linked publication
        publication = self.request.GET.get('publication')
        if publication and publication.isdigit():
            queryset = queryset.filter(character_publications__publication__pk=publication).distinct()

        return queryset.order_by('character')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['regions'] = dict(Character._meta.get_field('anatomical_region').choices)
        context['char_types'] = dict(Character._meta.get_field('character_type').choices)
        context['current_region'] = self.request.GET.get('region', '')
        context['current_type'] = self.request.GET.get('type', '')
        context['search_query'] = self.request.GET.get('search', '')
        context['elements'] = SkeletalElement.objects.order_by('name')
        context['publications'] = Publication.objects.order_by('year', 'authors')
        context['current_element'] = self.request.GET.get('element', '')
        context['current_publication'] = self.request.GET.get('publication', '')
        # current filters minus the page number, for pagination links
        params = self.request.GET.copy()
        params.pop('page', None)
        context['filter_query'] = params.urlencode()
        return context


class CharacterDetailView(generic.DetailView):
    """Detailed view of a single character"""
    model = Character
    template_name = 'hominindex/character_detail.html'
    context_object_name = 'character'

    def get(self, request, *args, **kwargs):
        # a merged duplicate's page leads to the accepted character
        obj = self.get_object()
        if obj.synonym_of_id:
            accepted = obj.synonym_of
            while accepted.synonym_of_id:
                accepted = accepted.synonym_of
            return redirect('hominindex:character_detail', pk=accepted.pk)
        return super().get(request, *args, **kwargs)
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        character = self.object
        context['synonyms'] = character.synonyms.order_by('character')
        history = list(character.character_publications
                       .select_related('publication', 'derived_from')
                       .prefetch_related('source_states__maps_to')
                       .order_by('publication__year', 'publication__citation_key', 'role'))
        best = {}
        for link in history:  # one row per source: the link carrying the most history
            score = (bool(link.version_type), bool(link.derived_from_id), len(link.source_states.all()),
                     link.role == 'CHAR')
            if link.publication_id not in best or score > best[link.publication_id][0]:
                best[link.publication_id] = (score, link)
        ordered = sorted((link for _, link in best.values()),
                         key=lambda l: (l.publication.year or 9999, l.publication.citation_key))
        if any(l.version_type or l.derived_from_id or l.source_states.all() for l in ordered):
            context['history'] = ordered
        from .models import CharacterRelation
        context['relations'] = list(CharacterRelation.objects.filter(Q(from_character=character) | Q(to_character=character))
                                    .select_related('from_character', 'to_character', 'publication'))
        context['issues_url'] = issue_link(f"Correction: {character.character} (#{character.pk})",
                                           self.request.build_absolute_uri())
        
        # Get all states for this character
        context['states'] = (character.states.all()
                             .annotate(fossil_count=Count('fossil_character_states__fossil', distinct=True),
                                       taxon_count=Count('taxon_scores', distinct=True))
                             .order_by('state_order', 'state_code'))
        
        # Get fossils that have any of these states
        context['fossils'] = Fossil.objects.filter(
            character_states__character=character
        ).distinct().select_related().prefetch_related('character_states')

        # Skeletal elements and publications linked to this character
        context['elements'] = character.skeletal_elements.all()
        links = (character.character_publications
                 .select_related('publication')
                 .order_by('publication__year', 'publication__authors', 'role'))
        context['source_rows'] = [
            {'publication': pub, 'links': list(group)}
            for pub, group in groupby(links, key=lambda link: link.publication)
        ]

        # Species-level codings from published matrices, grouped by source
        taxon_scores = (character.taxon_scores
                        .select_related('publication')
                        .prefetch_related('states')
                        .order_by('publication__year', 'publication__authors', 'taxon'))
        context['taxon_rows'] = [
            {'publication': pub, 'scores': list(group)}
            for pub, group in groupby(taxon_scores, key=lambda t: t.publication)
        ]
        context['taxon_score_count'] = len(taxon_scores)

        # Specimen-level scores for this character
        context['fossil_scores'] = (FossilCharacterState.objects
                                    .filter(character_state__character=character)
                                    .filter(publication__isnull=False)  # PREPUBLICATION: hide unpublished 'Database observation' scores
                                    .select_related('fossil', 'character_state', 'publication')
                                    .order_by('fossil__fossil_id'))

        return context


# Fossil views
class FossilListView(generic.ListView):
    """List all fossils with filtering options"""
    model = Fossil
    template_name = 'hominindex/fossil_list.html'
    context_object_name = 'fossils'
    paginate_by = 50
    
    def get_queryset(self):
        queryset = Fossil.objects.all().annotate(score_count=Count(  # PREPUBLICATION: published scores only
            'fossil_character_states', filter=Q(fossil_character_states__publication__isnull=False)))
        
        # Filter by taxon
        taxon = self.request.GET.get('taxon')
        if taxon:
            queryset = queryset.filter(taxon=taxon)
        
        # Filter by anatomical region
        region = self.request.GET.get('region')
        if region:
            queryset = queryset.filter(anatomical_region=region)
        
        # Filter by element type
        element = self.request.GET.get('element')
        if element:
            queryset = queryset.filter(element_type__icontains=element)
        
        # Search by fossil ID or description
        search = self.request.GET.get('search')
        if search:
            queryset = queryset.filter(
                Q(fossil_id__icontains=search) | 
                Q(short_description__icontains=search) |
                Q(element_type__icontains=search)
            )
        
        return queryset.order_by('fossil_id')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['taxa'] = dict(Fossil._meta.get_field('taxon').choices)
        context['regions'] = dict(Fossil._meta.get_field('anatomical_region').choices)
        context['current_taxon'] = self.request.GET.get('taxon', '')
        context['current_region'] = self.request.GET.get('region', '')
        context['search_query'] = self.request.GET.get('search', '')
        params = self.request.GET.copy()
        params.pop('page', None)
        context['filter_query'] = params.urlencode()
        return context


class FossilDetailView(generic.DetailView):
    """Detailed view of a single fossil"""
    model = Fossil
    template_name = 'hominindex/fossil_detail.html'
    context_object_name = 'fossil'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        fossil = self.get_object()
        
        # Get character state assignments with related data
        context['character_state_assignments'] = fossil.fossil_character_states.filter(publication__isnull=False)  # PREPUBLICATION: hide unpublished 'Database observation' scores
        context['character_state_assignments'] = context['character_state_assignments'].select_related(
            'character_state__character', 'publication'
        ).order_by('character_state__character__character', 'publication__year')
        
        return context


# Browse by taxon
def browse_by_taxon(request):
    """View to browse characters organized by taxon"""
    taxa_data = []
    
    # Get all taxa choices
    taxa_choices = dict(Fossil._meta.get_field('taxon').choices)
    
    for taxon_code, taxon_name in taxa_choices.items():
        fossils = Fossil.objects.filter(taxon=taxon_code).prefetch_related('character_states')
        if fossils.exists():
            taxa_data.append({
                'code': taxon_code,
                'name': taxon_name,
                'fossil_count': fossils.count(),
                'fossils': fossils[:5]  # Show first 5
            })
    
    context = {
        'taxa_data': taxa_data
    }
    return render(request, 'hominindex/browse_by_taxon.html', context)


# Search view
def search(request):
    """Universal search across characters and fossils"""
    query = request.GET.get('q', '').strip()
    
    context = {
        'query': query,
        'characters': [],
        'fossils': [],
        'elements': [],
        'publications': [],
    }
    
    if query:
        # Search characters
        context['characters'] = Character.objects.filter(synonym_of__isnull=True).filter(
            Q(character__icontains=query) |
            Q(synonyms__character__icontains=query) |
            Q(description__icontains=query) |
            Q(skeletal_element__icontains=query)
        ).distinct().prefetch_related('skeletal_elements').order_by('character')[:25]
        
        # Search fossils
        context['fossils'] = Fossil.objects.filter(
            Q(fossil_id__icontains=query) |
            Q(short_description__icontains=query) |
            Q(element_type__icontains=query)
        ).order_by('fossil_id')[:25]

        context['elements'] = SkeletalElement.objects.filter(name__icontains=query).order_by('name')
        context['publications'] = Publication.objects.filter(
            Q(authors__icontains=query) | Q(title__icontains=query) |
            Q(journal__icontains=query) | Q(citation_key__icontains=query)
        ).order_by('year', 'authors')
    
    return render(request, 'hominindex/search.html', context)


def skeleton_view(request):
    """Render the interactive skeleton template"""
    return render(request, 'hominindex/skeleton_explorer.html')  # Note: hominindex/ prefix

def bone_data(request, uberon_id):
    """API endpoint to get bone data by Uberon ID"""
    # Get fossils with this Uberon ID
    fossils = Fossil.objects.filter(uberon_ID=uberon_id).values(
        'id', 'fossil_id', 'taxon', 'element_type', 'anatomical_region', 
        'short_description', 'age'
    )
    
    # Get characters with this Uberon ID
    characters = Character.objects.filter(uberon_ID=uberon_id, synonym_of__isnull=True).values(
        'id', 'character', 'skeletal_element', 'anatomical_region', 
        'character_type', 'description'
    )
    
    data = {
        'uberon_id': uberon_id,
        'fossils': list(fossils),
        'characters': list(characters),
        'fossil_count': len(fossils),
        'character_count': len(characters)
    }
    
    return JsonResponse(data)


# ---------------------------------------------------------------------------
# Skeletal elements and publications (public pages)
# ---------------------------------------------------------------------------

class SkeletalElementListView(generic.ListView):
    """All skeletal elements, with how many characters are scored on each"""
    model = SkeletalElement
    template_name = 'hominindex/element_list.html'
    context_object_name = 'elements'

    def get_queryset(self):
        qs = SkeletalElement.objects.annotate(character_count=Count('characters', distinct=True))
        region = self.request.GET.get('region')
        if region:
            qs = qs.filter(anatomical_region=region)
        return qs.order_by('name')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['regions'] = dict(SkeletalElement._meta.get_field('anatomical_region').choices)
        context['current_region'] = self.request.GET.get('region', '')
        return context


class SkeletalElementDetailView(generic.DetailView):
    """One skeletal element: its characters and the publications that use them"""
    model = SkeletalElement
    template_name = 'hominindex/element_detail.html'
    context_object_name = 'element'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        element = self.object
        context['characters'] = (element.characters
                                 .annotate(state_count=Count('states', distinct=True))
                                 .prefetch_related(Prefetch('publications',
                                                            queryset=Publication.objects.distinct().order_by('year')))
                                 .order_by('character'))
        context['publications'] = (Publication.objects
                                   .filter(characters__skeletal_elements=element)
                                   .annotate(character_count=Count('characters', distinct=True))
                                   .order_by('year', 'authors'))
        return context


class PublicationListView(generic.ListView):
    """All publications/sources, with how many characters each contributes"""
    model = Publication
    template_name = 'hominindex/publication_list.html'
    context_object_name = 'publications'

    def get_queryset(self):
        qs = Publication.objects.annotate(
            character_count=Count('character_publications__character', distinct=True))
        search = self.request.GET.get('search')
        if search:
            qs = qs.filter(Q(citation_key__icontains=search) | Q(authors__icontains=search) |
                           Q(title__icontains=search) | Q(journal__icontains=search))
        return qs.order_by('year', 'authors')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['search_query'] = self.request.GET.get('search', '')
        return context


class PublicationDetailView(generic.DetailView):
    """One publication: every character it defines, describes or uses, and how"""
    model = Publication
    template_name = 'hominindex/publication_detail.html'
    context_object_name = 'publication'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        pub = self.object
        links = (pub.character_publications
                 .select_related('character')
                 .prefetch_related('character__skeletal_elements')
                 .order_by('character__character', 'role'))
        # one row per character, listing every role this publication plays for it
        rows = []
        for character, group in groupby(links, key=lambda link: link.character):
            group = list(group)
            rows.append({'character': character, 'links': group})
        def source_order(row):
            numbers = [l.character_number for l in row['links'] if l.character_number]
            if not numbers:
                return (1, '', 0, row['character'].character.lower())
            m = re.match(r'([^0-9]*)([0-9]+)', numbers[0])
            return (0, m.group(1), int(m.group(2)), '') if m else (0, numbers[0], 0, '')
        rows.sort(key=source_order)
        context['rows'] = rows
        context['elements'] = (SkeletalElement.objects
                               .filter(characters__character_publications__publication=pub)
                               .annotate(character_count=Count('characters', distinct=True))
                               .order_by('-character_count', 'name'))
        context['role_counts'] = (pub.character_publications.values('role')
                                  .annotate(n=Count('id')).order_by('role'))
        context['role_labels'] = dict(CharacterPublication._meta.get_field('role').choices)
        return context


# ---------------------------------------------------------------------------
# Character states (public pages)
# ---------------------------------------------------------------------------

class CharacterStateListView(generic.ListView):
    """Every character state, with how many specimens and taxon codings carry it"""
    model = CharacterState
    template_name = 'hominindex/state_list.html'
    context_object_name = 'states'
    paginate_by = 50

    def get_queryset(self):
        qs = (CharacterState.objects.select_related('character')
              .annotate(fossil_count=Count('fossil_character_states__fossil', distinct=True),
                        taxon_count=Count('taxon_scores', distinct=True)))
        search = self.request.GET.get('search')
        if search:
            qs = qs.filter(Q(state_name__icontains=search) | Q(state_description__icontains=search) |
                           Q(character__character__icontains=search))
        region = self.request.GET.get('region')
        if region:
            qs = qs.filter(character__anatomical_region=region)
        if self.request.GET.get('derived') == '1':
            qs = qs.filter(is_derived=True)
        if self.request.GET.get('scored') == '1':
            qs = qs.filter(fossil_count__gt=0)
        return qs.order_by('character__character', 'state_order', 'state_code')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['regions'] = dict(Character._meta.get_field('anatomical_region').choices)
        context['current_region'] = self.request.GET.get('region', '')
        context['search_query'] = self.request.GET.get('search', '')
        context['derived_only'] = self.request.GET.get('derived') == '1'
        context['scored_only'] = self.request.GET.get('scored') == '1'
        params = self.request.GET.copy()
        params.pop('page', None)
        context['filter_query'] = params.urlencode()
        return context


class CharacterStateDetailView(generic.DetailView):
    """One state: its character, the other states of that character, and who has it"""
    model = CharacterState
    template_name = 'hominindex/state_detail.html'
    context_object_name = 'state'

    def get_queryset(self):
        return CharacterState.objects.select_related('character')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        state = self.object
        context['siblings'] = (state.character.states.all()
                               .annotate(fossil_count=Count('fossil_character_states__fossil', distinct=True,  # PREPUBLICATION
                                                            filter=Q(fossil_character_states__publication__isnull=False)))
                               .order_by('state_order', 'state_code'))
        context['fossil_scores'] = (state.fossil_character_states
                                    .filter(publication__isnull=False)  # PREPUBLICATION: hide unpublished 'Database observation' scores
                                    .select_related('fossil', 'publication')
                                    .order_by('fossil__fossil_id'))
        context['taxon_scores'] = (state.taxon_scores
                                   .select_related('publication')
                                   .prefetch_related('states')
                                   .order_by('taxon', 'publication__year'))
        context['elements'] = state.character.skeletal_elements.all()
        return context


# ---------------------------------------------------------------------------
# Data downloads and About page
# ---------------------------------------------------------------------------

def downloads(request):
    from . import exports
    from .models import TaxonCharacterState
    tables = []
    for name, (_, desc) in exports.TABLES.items():
        tables.append({'name': name, 'description': desc})
    matrices = (Publication.objects.filter(taxon_scores__isnull=False)
                .annotate(n_codings=Count('taxon_scores'),
                          n_chars=Count('taxon_scores__character', distinct=True),
                          n_taxa=Count('taxon_scores__taxon', distinct=True))
                .order_by('year', 'citation_key'))
    return render(request, 'hominindex/downloads.html', {
        'tables': tables, 'matrices': matrices, 'citation': exports.citation_text(),
        'n_characters': Character.objects.filter(synonym_of__isnull=True).count(),
    })


def _version_slug():
    return re.sub(r'[^0-9A-Za-z.]+', '-', settings.HOMINDEX_VERSION)


def download_table(request, name):
    from django.http import Http404, HttpResponse
    from . import exports
    if name not in exports.TABLES:
        raise Http404('No such table')
    text, _ = exports.table_csv(name)
    response = HttpResponse(text, content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="hominindex-{_version_slug()}-{name}.csv"'
    return response


def download_bundle(request):
    from django.http import HttpResponse
    from . import exports
    response = HttpResponse(exports.bundle_zip(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="hominindex-{_version_slug()}.zip"'
    return response


def download_matrix(request, citation_key):
    from django.http import Http404, HttpResponse
    from django.shortcuts import get_object_or_404
    from . import exports
    pub = get_object_or_404(Publication, citation_key=citation_key)
    text = exports.publication_matrix(pub)
    if text is None:
        raise Http404('This publication has no species-level codings')
    response = HttpResponse(text, content_type='text/plain; charset=utf-8')
    safe = re.sub(r'[^0-9A-Za-z_-]+', '_', pub.citation_key)
    response['Content-Disposition'] = f'attachment; filename="{safe}-hominindex-{_version_slug()}.nex"'
    return response


def about(request):
    from . import exports
    from .models import SOURCE_ROLE_CHOICES, TAXON_SCORE_STATUS_CHOICES
    return render(request, 'hominindex/about.html', {
        'citation': exports.citation_text(),
        'roles': SOURCE_ROLE_CHOICES,
        'statuses': TAXON_SCORE_STATUS_CHOICES,
        'publications': Publication.objects.order_by('year', 'authors'),
        'n_characters': Character.objects.filter(synonym_of__isnull=True).count(),
        'n_synonyms': Character.objects.filter(synonym_of__isnull=False).count(),
    })
