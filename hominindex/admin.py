from datetime import date

from django.contrib import messages
from django.db import transaction
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from django.contrib import admin
from .models import (Character, CharacterState, Fossil, FossilCharacterState,
                     SkeletalElement, Publication, CharacterPublication, TaxonCharacterState,
                     ANALYSIS_METHOD_CHOICES, Taxon, TaxonAlias)
from .automation import (apply_crossref, parse_state_text, resolve_taxon, similar_characters, sync_elements,
                         taxon_index, text_matches_states)
from import_export.admin import ImportExportModelAdmin
from import_export import resources, fields, widgets
from django.urls import include, path
from django.contrib import admin
from django.conf.urls.static import static
from django.conf import settings
from django.views import generic
from django.db.models import Q


#  set the header of the admin page
admin.site.site_header = "HominIndex"

# Define custom resources for better import/export control
class CharacterResource(resources.ModelResource):
    class Meta:
        model = Character
        import_id_fields = ['id']  # or ['character_code'] if you want to match on that
        fields = ('id', 'character', 'skeletal_element',
                  'anatomical_region', 'character_type', 'multistate_type',
                  'character_designation', 'character_significance', 'uberon_ID',
                  'state_code', 'number_of_states', 'taxa_found', 'description', 'notes')
        skip_unchanged = False
        report_skipped = False

class CharacterStateResource(resources.ModelResource):
    class Meta:
        model = CharacterState
        import_id_fields = ['id']  # Use ID to match existing records
        fields = ('id', 'character', 'state_code', 'state_name', 
                  'state_description', 'state_order', 'is_derived', 'notes')
        skip_unchanged = False
        report_skipped = False

class FossilResource(resources.ModelResource):
    # Explicitly define the anatomical_region field
    anatomical_region = fields.Field(
        column_name='anatomical_region',
        attribute='anatomical_region',
        widget=widgets.CharWidget()
    )
    
    # Explicitly define taxon field to handle choices
    taxon = fields.Field(
        column_name='taxon',
        attribute='taxon',
        widget=widgets.CharWidget()
    )
    
    # Explicitly define uberon_ID field
    uberon_ID = fields.Field(
        column_name='uberon_ID',
        attribute='uberon_ID',
        widget=widgets.CharWidget()
    )
    
    class Meta:
        model = Fossil
        import_id_fields = ['fossil_id']
        fields = ('id', 'fossil_id', 'age', 'taxon', 'element_type', 'anatomical_region', 'uberon_ID',
                  'short_description','long_description','notes')
        skip_unchanged = False  # Make sure this is False
        report_skipped = False
        
    def before_import_row(self, row, **kwargs):
        """Debug and validate before import"""
        fossil_id = row.get('fossil_id', '')
        anatomical_region = row.get('anatomical_region', '')
        taxon = row.get('taxon', '')
        uberon_id = row.get('uberon_ID', '')
        
        print(f"Importing {fossil_id}:")
        print(f"  - anatomical_region = '{anatomical_region}'")
        print(f"  - taxon = '{taxon}'")
        print(f"  - uberon_ID = '{uberon_id}'")
        
        # Validate anatomical_region (old spreadsheets used PC for postcranial; convert it to POST)
        if anatomical_region == 'PC':
            anatomical_region = row['anatomical_region'] = 'POST'
        valid_region_codes = ['CR', 'DEN', 'CF', 'POST']
        if anatomical_region and anatomical_region not in valid_region_codes:
            raise ValueError(f"Invalid anatomical_region '{anatomical_region}' for {fossil_id}. Must be one of: {valid_region_codes}")
        
        # Validate taxon
        valid_taxa_codes = ['AA', 'ANA', 'PA', 'PB', 'A', 'H', 'HH', 'HE', 'HO', 'HER', 'KP']
        if taxon and taxon not in valid_taxa_codes:
            raise ValueError(f"Invalid taxon code '{taxon}' for {fossil_id}. Must be one of: {valid_taxa_codes}")

class FossilCharacterStateResource(resources.ModelResource):
    class Meta:
        model = FossilCharacterState
        import_id_fields = ['id']  # or ['fossil', 'character_state'] for the unique_together
        fields = ('id', 'fossil', 'character_state', 'publication', 'page', 'confidence',
                  'assigned_by', 'assigned_date', 'notes')
        skip_unchanged = False
        report_skipped = False

class CharacterStateInline(admin.TabularInline):
    model = CharacterState
    extra = 1
    fields = ['state_code', 'state_name', 'state_description', 'state_order', 'is_derived', 'notes']
    ordering = ['state_order', 'state_code']

# ---------------------------------------------------------------------------
# Skeletal elements and publications
# ---------------------------------------------------------------------------

class CharacterPublicationInline(admin.TabularInline):
    """Publications that define, describe or use a character (shown on the Character page)."""
    model = CharacterPublication
    extra = 1
    autocomplete_fields = ['publication']
    fields = ['publication', 'role', 'character_number', 'page', 'original_wording', 'original_states', 'notes']


class SkeletalElementResource(resources.ModelResource):
    class Meta:
        model = SkeletalElement
        import_id_fields = ['id']
        fields = ('id', 'name', 'anatomical_region', 'uberon_ID', 'description', 'notes')


class PublicationResource(resources.ModelResource):
    class Meta:
        model = Publication
        import_id_fields = ['citation_key']
        fields = ('id', 'citation_key', 'authors', 'year', 'title', 'journal', 'volume',
                  'issue', 'pages', 'doi', 'url', 'analysis_method', 'notes')


class CharacterPublicationResource(resources.ModelResource):
    class Meta:
        model = CharacterPublication
        import_id_fields = ['id']
        fields = ('id', 'character', 'publication', 'role', 'character_number', 'page',
                  'original_wording', 'original_states', 'notes')


class SkeletalElementAdmin(ImportExportModelAdmin, admin.ModelAdmin):
    resource_class = SkeletalElementResource
    list_display = ['name', 'anatomical_region', 'uberon_ID', 'character_count']
    list_filter = ['anatomical_region']
    search_fields = ['name', 'uberon_ID']

    def character_count(self, obj):
        return obj.characters.count()
    character_count.short_description = 'Characters'

admin.site.register(SkeletalElement, SkeletalElementAdmin)


class PublicationAdmin(ImportExportModelAdmin, admin.ModelAdmin):
    resource_class = PublicationResource
    list_display = ['citation_key', 'authors', 'year', 'title', 'journal', 'analysis_method', 'character_count']
    list_filter = ['analysis_method', 'year']
    actions = ['fill_from_doi', 'set_parsimony', 'set_bayesian', 'set_both', 'set_other', 'set_none']

    def save_model(self, request, obj, form, change):
        # New DOI entered: fill the blank fields from Crossref before saving
        if obj.doi and (not change or 'doi' in form.changed_data):
            try:
                changed = apply_crossref(obj)
                if changed:
                    self.message_user(request, "Filled from the DOI (Crossref): " + ', '.join(changed)
                                      + ". Check them.", messages.INFO)
            except ValueError as e:
                self.message_user(request, f"DOI lookup failed: {e}", messages.WARNING)
        was_blank = not obj.citation_key
        super().save_model(request, obj, form, change)
        if was_blank:
            self.message_user(request, f"Citation key set to '{obj.citation_key}'.", messages.INFO)

    @admin.action(description='Fill blank fields from DOI (Crossref)')
    def fill_from_doi(self, request, queryset):
        done, failed = 0, []
        for p in queryset.exclude(doi__isnull=True).exclude(doi=''):
            try:
                if apply_crossref(p):
                    p.save()
                    done += 1
            except ValueError as e:
                failed.append(f"{p.citation_key}: {e}")
        self.message_user(request, f"Updated {done} publication(s) from their DOI.")
        for f in failed[:10]:
            self.message_user(request, f, messages.WARNING)
    search_fields = ['citation_key', 'authors', 'title', 'journal', 'doi']
    # The character links are NOT shown as an editable inline here: a source with hundreds of
    # characters makes the form exceed Django's 1,000-field limit (TooManyFieldsSent) on save.
    # Instead this links to the Character Publication list filtered to this publication.
    readonly_fields = ['linked_characters']

    def linked_characters(self, obj):
        if not obj or not obj.pk:
            return 'Save the publication first, then link characters to it.'
        n = obj.character_publications.count()
        url = reverse('admin:hominindex_characterpublication_changelist') + f'?publication__id__exact={obj.pk}'
        return format_html('<a href="{}">View or edit the {} character links for this publication</a>', url, n)
    linked_characters.short_description = 'Character links'

    def character_count(self, obj):
        return obj.characters.distinct().count()
    character_count.short_description = 'Characters'

    def _set_method(self, request, queryset, code):
        n = queryset.update(analysis_method=code)
        label = dict(ANALYSIS_METHOD_CHOICES)[code]
        self.message_user(request, f"Set analysis method to '{label}' for {n} publication(s).")

    @admin.action(description='Set analysis method: Parsimony')
    def set_parsimony(self, request, queryset):
        self._set_method(request, queryset, 'PARS')

    @admin.action(description='Set analysis method: Bayesian')
    def set_bayesian(self, request, queryset):
        self._set_method(request, queryset, 'BAYES')

    @admin.action(description='Set analysis method: Parsimony and Bayesian')
    def set_both(self, request, queryset):
        self._set_method(request, queryset, 'BOTH')

    @admin.action(description='Set analysis method: Other analysis')
    def set_other(self, request, queryset):
        self._set_method(request, queryset, 'OTHER')

    @admin.action(description='Set analysis method: No phylogenetic analysis')
    def set_none(self, request, queryset):
        self._set_method(request, queryset, 'NONE')

admin.site.register(Publication, PublicationAdmin)


class CharacterPublicationAdmin(ImportExportModelAdmin, admin.ModelAdmin):
    resource_class = CharacterPublicationResource
    list_display = ['character', 'publication', 'role', 'character_number', 'page']
    list_filter = ['role', 'publication']
    search_fields = ['character__character', 'publication__citation_key', 'publication__authors']
    autocomplete_fields = ['character', 'publication']

admin.site.register(CharacterPublication, CharacterPublicationAdmin)


class CharacterAdmin(ImportExportModelAdmin, admin.ModelAdmin):
    resource_class = CharacterResource
    fieldsets = [  # create the field sets for user input
        ('Character Information',
         {'fields': ['character', 'skeletal_element', 'skeletal_elements', 'anatomical_region', 'character_type', 'multistate_type',
                     'character_designation','character_significance', 'uberon_ID', 'description', 'number_of_states',
                     'state_code', 'taxa_found', 'notes' ]}
         ),
    ]

    #readonly_fields = ('default_image',)
    list_display = [  # create the list display
        'character', 'skeletal_element', 'display_anatomical_region', 'display_character_type', 'display_multistate_type', 'display_character_designation',
        'display_character_significance', 'uberon_ID', 'state_code']
    list_filter = ['anatomical_region','character_type', 'character_designation', 'character_significance']  # set what can be filtered
    search_fields = ['character', 'anatomical_region', 'character_type','character_designation']  # set what can be searched

    filter_horizontal = ['skeletal_elements']
    inlines = [CharacterStateInline, CharacterPublicationInline]
    actions = ['create_states_from_text', 'link_elements_from_text']

    def get_readonly_fields(self, request, obj=None):
        # Once states are entered, these two are kept up to date from them automatically.
        # (the text only while it agrees with the states; otherwise you can still correct it here)
        ro = list(super().get_readonly_fields(request, obj))
        if obj and obj.states.exists():
            ro.append('number_of_states')
            if text_matches_states(obj.state_code, obj.states.all()):
                ro.append('state_code')
        return ro

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change or 'character' in form.changed_data:
            similar = similar_characters(obj.character, exclude_pk=obj.pk)
            if similar:
                links = format_html_join(
                    '; ', '<a href="{}">{}</a> ({})',
                    ((reverse('admin:hominindex_character_change', args=[c.pk]), c.character, why)
                     for c, why in similar[:5]))
                self.message_user(request, format_html(
                    "'{}' looks like an existing character: {}. If it is the same character, merge them "
                    "rather than keeping both.", obj.character, links), messages.WARNING)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        # runs after the form has set the skeletal elements, so the text link is not undone
        for note in sync_elements(form.instance):
            self.message_user(request, f"Filled automatically: {note}.", messages.INFO)

    @admin.action(description='Create states from the state text (characters with no states yet)')
    def create_states_from_text(self, request, queryset):
        made, skipped = 0, []
        with transaction.atomic():
            for c in queryset:
                if c.states.exists():
                    continue
                parsed = parse_state_text(c.state_code)
                if not parsed:
                    skipped.append(c.character)
                    continue
                for order, (code, name) in enumerate(parsed):
                    CharacterState.objects.create(character=c, state_code=code, state_name=name, state_order=order)
                made += 1
        self.message_user(request, f"Created states for {made} character(s).")
        if skipped:
            self.message_user(request, f"Could not read the state text for {len(skipped)} character(s): "
                              + '; '.join(skipped[:10]), messages.WARNING)

    @admin.action(description='Link skeletal element from text and fill blank region / UBERON ID')
    def link_elements_from_text(self, request, queryset):
        n = sum(1 for c in queryset if sync_elements(c))
        self.message_user(request, f"Updated {n} character(s).")
    
    def display_anatomical_region(self, obj):
        """Display the human-readable anatomical region"""
        return obj.get_anatomical_region_display() if obj.anatomical_region else '-'
    display_anatomical_region.short_description = 'Anatomical Region'
    display_anatomical_region.admin_order_field = 'anatomical_region'  # Allows column sorting

    def display_character_type(self, obj):
        """Display the human-readable anatomical region"""
        return obj.get_character_type_display() if obj.character_type else '-'
    display_character_type.short_description = 'Character Type'
    display_character_type.admin_order_field = 'character_type'  # Allows column sorting

    def display_multistate_type(self, obj):
        """Display the human-readable anatomical region"""
        return obj.get_multistate_type_display() if obj.multistate_type else '-'
    display_multistate_type.short_description = 'Multistate Type'
    display_multistate_type.admin_order_field = 'multistate_type'  # Allows column sorting

    def display_character_designation(self, obj):
        """Display the human-readable anatomical region"""
        return obj.get_character_designation_display() if obj.character_designation else '-'
    display_character_designation.short_description = 'Character Designation'
    display_character_designation.admin_order_field = 'character_designation'  # Allows column sorting

    def display_character_significance(self, obj):
        """Display the human-readable anatomical region"""
        return obj.get_character_significance_display() if obj.character_significance else '-'
    display_character_significance.short_description = 'character_significance'
    display_character_significance.admin_order_field = 'character_significance'  # Allows column sorting


admin.site.register(Character, CharacterAdmin)  # register the classes to the admin site

class CharacterStateAdmin(ImportExportModelAdmin, admin.ModelAdmin):
    resource_class = CharacterStateResource
    #list_select_related = ('character',) # optimizes query by joining character table in queries. may need to test performance
    fieldsets = [
        ('State Information',
         {'fields': ['character', 'state_code', 'state_name', 'state_description']}
         ),
        ('Additional Properties',
         {'fields': ['state_order', 'is_derived', 'notes'],
          'classes': ['collapse']}
         ),
    ]

    readonly_fields = ('created_at', 'updated_at')

    list_display = [
        'character',
        'state_code',
        'state_name',
        'state_order',
        'is_derived',
        'created_at'
    ]

    list_filter = [
        'is_derived',
        'created_at'
    ]

    search_fields = [
        'state_code',
        'state_name',
        'state_description',
        'character__character'
    ]

    autocomplete_fields = ['character']
    list_per_page = 50
    ordering = ['character', 'state_order', 'state_code']

admin.site.register(CharacterState, CharacterStateAdmin)


def scorer_name(request):
    return request.user.get_full_name() or request.user.get_username()


class FossilCharacterStateInline(admin.TabularInline):
    model = FossilCharacterState
    extra = 1
    fields = ['character_state', 'confidence', 'assigned_by', 'assigned_date', 'notes']
    autocomplete_fields = ['character_state']
    verbose_name = 'Character State'
    verbose_name_plural = 'Character States'

    def get_formset(self, request, obj=None, **kwargs):
        # new rows start with you as the scorer and today's date
        formset = super().get_formset(request, obj, **kwargs)
        formset.form.base_fields['assigned_by'].initial = scorer_name(request)
        formset.form.base_fields['assigned_date'].initial = date.today
        return formset
    
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Optionally filter character states based on fossil's anatomical region"""
        if db_field.name == "character_state":
            # You can add filtering logic here if needed
            pass
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class FossilAdmin(ImportExportModelAdmin, admin.ModelAdmin):
    resource_class = FossilResource
    fieldsets = [
        ('Fossil Identification',
         {'fields': ['fossil_id', 'age', 'taxon', 'element_type', 'anatomical_region', 'uberon_ID', 'short_description',
                     'long_description']}
         ),
        ('Additional Information',
         {'fields': ['discovery_date', 'location', 'notes'],
          'classes': ['collapse']}  # This makes the section collapsible
         ),
        ('Character scores', {'fields': ['character_scores']}),
    ]

    readonly_fields = ('created_at', 'updated_at', 'character_scores')

    list_display = [
        'fossil_id',
        'age',
        'taxon',
        'element_type',
        'uberon_ID',
        'display_anatomical_region',  # Changed this line
        'get_character_count',
    ]

    list_filter = [
        'taxon',
        'anatomical_region',
        'element_type',
        'discovery_date',
        'created_at'
    ]

    search_fields = [
        'taxon',
        'fossil_id',
        'element_type',
        'location',
        'notes'
    ]

    # Scores are edited on their own list (see character_scores) rather than in an inline here.
    list_per_page = 50

    def character_scores(self, obj):
        if not obj or not obj.pk:
            return 'Save the fossil first, then add character scores.'
        n = obj.fossil_character_states.count()
        list_url = reverse('admin:hominindex_fossilcharacterstate_changelist') + f'?fossil__id__exact={obj.pk}'
        add_url = reverse('admin:hominindex_fossilcharacterstate_add') + f'?fossil={obj.pk}'
        return format_html('<a href="{}">View or edit the {} character scores for this fossil</a>'
                           ' &nbsp;|&nbsp; <a href="{}">Add a score</a>', list_url, n, add_url)
    character_scores.short_description = 'Character scores'
    date_hierarchy = 'created_at'
    
    def get_character_count(self, obj):
        """Display the number of character states assigned to this fossil"""
        return obj.character_states.count()
    get_character_count.short_description = 'Character States'
    
    def display_anatomical_region(self, obj):
        """Display the human-readable anatomical region"""
        return obj.get_anatomical_region_display() if obj.anatomical_region else '-'
    display_anatomical_region.short_description = 'Anatomical Region'
    display_anatomical_region.admin_order_field = 'anatomical_region'  # Allows column sorting

    def display_age(self, obj):
        """Display the human-readable age"""
        return obj.get_age_display() if obj.age else '-'
    display_age.short_description = 'Age'
    display_age.admin_order_field = 'age'  # Allows column sorting

    def display_taxon(self, obj):
        """Display the human-readable taxon"""
        return obj.get_taxon_display() if obj.age else '-'
    display_taxon.short_description = 'Taxon'
    display_taxon.admin_order_field = 'taxon'  # Allows column sorting


admin.site.register(Fossil, FossilAdmin)


class FossilCharacterStateAdmin(ImportExportModelAdmin, admin.ModelAdmin):
    resource_class = FossilCharacterStateResource
    fieldsets = [
        ('Assignment Information',
         {'fields': ['fossil', 'character_state', 'confidence', 'publication', 'page']}
         ),
        ('Details',
         {'fields': ['assigned_by', 'assigned_date', 'notes'],
          'classes': ['collapse']}
         ),
    ]

    readonly_fields = ('created_at', 'updated_at')

    list_display = [
        'fossil',
        'get_character',
        'character_state',
        'confidence',
        'publication',
        'assigned_by',
        'assigned_date',
        'created_at'
    ]

    list_filter = [
        'confidence',
        'publication',
        'character_state__character',
        'assigned_date',
        'created_at'
    ]

    search_fields = [
        'fossil__fossil_id',
        'character_state__state_name',
        'character_state__character__character',
        'assigned_by',
        'notes'
    ]

    autocomplete_fields = ['fossil', 'character_state', 'publication']
    list_per_page = 50
    date_hierarchy = 'created_at'
    ordering = ['fossil', 'character_state__character', 'character_state__state_order']

    def get_character(self, obj):
        """Display the character name"""
        return obj.character_state.character.character
    get_character.short_description = 'Character'
    get_character.admin_order_field = 'character_state__character__character'

    def get_changeform_initial_data(self, request):
        initial = super().get_changeform_initial_data(request)
        initial.setdefault('assigned_by', scorer_name(request))
        initial.setdefault('assigned_date', date.today())
        return initial


admin.site.register(FossilCharacterState, FossilCharacterStateAdmin)


# Home page view
def home(request):
    """Public home page with overview statistics"""
    context = {
        'total_characters': Character.objects.count(),
        'total_fossils': Fossil.objects.count(),
        'total_states': CharacterState.objects.count(),
        'taxa_list': Fossil.objects.values_list('taxon', flat=True).distinct().exclude(taxon=''),
    }
    return render(request, 'hominindex/home.html', context)


# Character views
class CharacterListView(generic.ListView):
    """List all characters with filtering options"""
    model = Character
    template_name = 'hominindex/character_list.html'
    context_object_name = 'characters'
    paginate_by = 20
    
    def get_queryset(self):
        queryset = Character.objects.all().prefetch_related('states')
        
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
                Q(description__icontains=search) |
                Q(skeletal_element__icontains=search)
            )
        
        return queryset.order_by('character')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['regions'] = dict(Character._meta.get_field('anatomical_region').choices)
        context['char_types'] = dict(Character._meta.get_field('character_type').choices)
        context['current_region'] = self.request.GET.get('region', '')
        context['current_type'] = self.request.GET.get('type', '')
        context['search_query'] = self.request.GET.get('search', '')
        return context


class CharacterDetailView(generic.DetailView):
    """Detailed view of a single character"""
    model = Character
    template_name = 'hominindex/character_detail.html'
    context_object_name = 'character'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        character = self.get_object()
        
        # Get all states for this character
        context['states'] = character.states.all().order_by('state_order', 'state_code')
        
        # Get fossils that have any of these states
        context['fossils'] = Fossil.objects.filter(
            character_states__character=character
        ).distinct().select_related().prefetch_related('character_states')
        
        return context


# Fossil views
class FossilListView(generic.ListView):
    """List all fossils with filtering options"""
    model = Fossil
    template_name = 'hominindex/fossil_list.html'
    context_object_name = 'fossils'
    paginate_by = 20
    
    def get_queryset(self):
        queryset = Fossil.objects.all().prefetch_related('character_states')
        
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
        context['character_state_assignments'] = fossil.fossil_character_states.select_related(
            'character_state__character'
        ).order_by('character_state__character__character')
        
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
    query = request.GET.get('q', '')
    
    context = {
        'query': query,
        'characters': [],
        'fossils': [],
    }
    
    if query:
        # Search characters
        context['characters'] = Character.objects.filter(
            Q(character__icontains=query) |
            Q(description__icontains=query) |
            Q(skeletal_element__icontains=query)
        )[:10]
        
        # Search fossils
        context['fossils'] = Fossil.objects.filter(
            Q(fossil_id__icontains=query) |
            Q(short_description__icontains=query) |
            Q(element_type__icontains=query)
        )[:10]
    
    return render(request, 'hominindex/search.html', context)


# Legacy view for items (keep if needed)
def public_page(request):
    items = Item.objects.all().order_by('-created_at')
    return render(request, 'public_page.html', {'items': items})


# ---------------------------------------------------------------------------
# Species-level (taxon) scores from published matrices
# ---------------------------------------------------------------------------

class TaxonCharacterStateResource(resources.ModelResource):
    class Meta:
        model = TaxonCharacterState
        import_id_fields = ['id']
        fields = ('id', 'character', 'publication', 'taxon', 'taxon_ref', 'raw_code', 'status', 'states',
                  'character_number', 'notes')


class TaxonCharacterStateAdmin(ImportExportModelAdmin, admin.ModelAdmin):
    resource_class = TaxonCharacterStateResource
    list_display = ['taxon', 'taxon_ref', 'character', 'raw_code', 'status', 'publication', 'character_number']
    list_filter = ['publication', 'status', 'taxon_ref', 'taxon']
    actions = ['rematch_taxa']

    @admin.action(description='Match taxon names to the Taxon table again (after adding taxa or aliases)')
    def rematch_taxa(self, request, queryset):
        index, n, missing = taxon_index(), 0, set()
        for ts in queryset:
            t = resolve_taxon(ts.taxon, index)
            if t is None:
                missing.add(ts.taxon)
            elif t.pk != ts.taxon_ref_id:
                TaxonCharacterState.objects.filter(pk=ts.pk).update(taxon_ref=t)
                n += 1
        self.message_user(request, f"Matched {n} coding(s).")
        if missing:
            self.message_user(request, f"No taxon found for: {', '.join(sorted(missing)[:20])}. "
                              "Add them as taxa or aliases.", messages.WARNING)
    search_fields = ['taxon', 'character__character', 'publication__citation_key', 'raw_code']
    autocomplete_fields = ['character', 'publication', 'states']
    readonly_fields = ('created_at', 'updated_at')
    list_per_page = 50

admin.site.register(TaxonCharacterState, TaxonCharacterStateAdmin)


class TaxonAliasInline(admin.TabularInline):
    model = TaxonAlias
    extra = 1
    fields = ['alias', 'notes']


class TaxonAdmin(admin.ModelAdmin):
    list_display = ['name', 'rank', 'alias_list', 'coding_count']
    list_filter = ['rank']
    search_fields = ['name', 'aliases__alias']
    inlines = [TaxonAliasInline]

    def alias_list(self, obj):
        return ', '.join(a.alias for a in obj.aliases.all())
    alias_list.short_description = 'Aliases'

    def coding_count(self, obj):
        return obj.codings.count()
    coding_count.short_description = 'Codings'

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        # codings that did not match before may match this taxon now
        index = taxon_index()
        n = 0
        for ts in TaxonCharacterState.objects.filter(taxon_ref__isnull=True):
            t = resolve_taxon(ts.taxon, index)
            if t is not None:
                TaxonCharacterState.objects.filter(pk=ts.pk).update(taxon_ref=t)
                n += 1
        if n:
            self.message_user(request, f"Matched {n} previously unmatched coding(s) to taxa.", messages.INFO)


admin.site.register(Taxon, TaxonAdmin)
