from django.db import models
import os

CHARTYPE_CHOICES = (('C', 'Continuous'), ('D', 'Discrete'))
ORDER_CHOICES = (('UM', 'Unordered Multistate'), ('OM', 'Ordered Multistate'))
REGIONAL_CHOICES = (('CR', 'Cranial'), ('DEN', 'Dental'), ('CF', 'Craniofacial'),('POST', 'Postcranial'))
CHARDESIGNATION_CHOICES = (('TAX', 'Taxonomic'), ('PHY', 'Phylogenetic'), ('BOTH', 'Both'))
CHARSIGNIFICANCE_CHOICES = (('D', 'Diagnostic'), ('ND', 'Non-diagnostic'))
#STATETYPE_CHOICES = (('A', 'Absent'), ('P', 'Present'), ('SM', 'Small'), ('I', 'Intermediate'), ('M', 'Medium'),
                    # ('L', 'Large'), ('VL', 'Very Large'))
TAXA_CHOICES = (('AA', 'Australopithecus afarensis'), ('ANA', 'Australopithecus anamensis'),
                ('PA', 'Paranthropus aethiopicus'),('PB', 'Paranthropus boisei'), ('A', 'Australopithecus'),
                ('H', 'Hominini'), ('HH', 'Homo habils'), ('HE', 'Homo erectus'), ('HO', 'Homo'),
                ('HER', 'Homo ergaster'), ('KP', 'Kenyanthropus platyops'))

class Character(models.Model):
    #character_code = models.IntegerField(default=0, null=True, blank=True)
    character = models.CharField(max_length=100, null=False)
    skeletal_element = models.CharField(max_length=20, null=True, blank=True)
    anatomical_region = models.CharField(max_length=100, null=True, blank=True, choices=REGIONAL_CHOICES)
    character_type = models.CharField(max_length=100, null=False, blank=True, choices=CHARTYPE_CHOICES)
    multistate_type = models.CharField(max_length=100, null=False, blank=True, choices=ORDER_CHOICES)
    character_designation = models.CharField(max_length=50, null=True, blank=True, choices=CHARDESIGNATION_CHOICES)
    character_significance = models.CharField(max_length=50, null=True, blank=True, choices=CHARSIGNIFICANCE_CHOICES)
    #discrete_state_type = models.CharField(max_length=100, null=True, choices=STATETYPE_CHOICES)
    #continuous_state_type = models.CharField(max_length=5, null=True, blank=True)
    uberon_ID = models.CharField(max_length=100, null=True, blank=True)
    state_code = models.TextField(null=True, blank=True)
    number_of_states = models.IntegerField(default=2, null=True, blank=True)
    taxa_found = models.CharField(max_length=200, null=True, blank=True, choices=TAXA_CHOICES)
    description = models.TextField(null=True, blank=True)
    notes = models.TextField(null=True, blank=True)
    #origins = models.BooleanField(default=False) #this allows for checkbox
    skeletal_elements = models.ManyToManyField('SkeletalElement', related_name='characters', blank=True,
                                               help_text="Skeletal element(s) this character is scored on")
    publications = models.ManyToManyField('Publication', through='CharacterPublication',
                                          through_fields=('character', 'publication'),
                                          related_name='characters', blank=True,
                                          help_text="Publications that define, describe or use this character")
    synonym_of = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='synonyms', verbose_name='synonym of',
                                   help_text="Set by 'Merge characters': this name is a duplicate of that character. "
                                             "Synonyms are hidden from public lists and redirect to the accepted character.")

    def __str__(self):
        return self.character

class CharacterState(models.Model):
    character = models.ForeignKey(Character, on_delete=models.CASCADE,
                                  related_name='states',
                                  help_text="The character this state belongs to")
    state_code = models.CharField(max_length=10, null=False, blank=False,
                                  help_text="Code for this state (e.g., 0, 1, 2, A, B)")
    state_name = models.CharField(max_length=100, null=False, blank=False,
                                  help_text="Name/label of the state")
    state_description = models.TextField(null=True, blank=True,
                                        help_text="Detailed description of this state")
    state_order = models.IntegerField(default=0, null=True, blank=True,
                                     help_text="Order of this state (for ordered multistate characters)")
    is_derived = models.BooleanField(default=False, null=True, blank=True,
                                    help_text="Whether this is a derived state")
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['character', 'state_order', 'state_code']
        verbose_name = 'Character State'
        verbose_name_plural = 'Character States'
        unique_together = ['character', 'state_code']

    def __str__(self):
        return f"{self.character.character} - State {self.state_code}: {self.state_name}"


class Fossil(models.Model):
    fossil_id = models.CharField(max_length=50, unique=True, null=False, blank=True,
                                 help_text="Catalog Number for the fossil specimen")
    age = models.CharField(max_length=5,null=True, blank=True)
    taxon = models.CharField(max_length=100, null=False, blank=True, choices=TAXA_CHOICES,
                             help_text="Taxonomic name of the fossil")
    element_type = models.CharField(max_length=100, null=False, blank=True,
                                    help_text="Type of skeletal element (e.g., femur, cranium, mandible)")
    anatomical_region = models.CharField(max_length=100, null=False, blank=False,
                                         choices=REGIONAL_CHOICES,
                                         help_text="Anatomical region of the fossil")
    uberon_ID = models.CharField(max_length=100, null=True, blank=True)
    short_description = models.TextField(null=True, blank=True)
    long_description = models.TextField(null=True, blank=True)
    notes = models.TextField(null=True, blank=True)

    # Many-to-many relationship with CharacterState
    character_states = models.ManyToManyField(CharacterState, 
                                              through='FossilCharacterState',
                                              related_name='fossils',
                                              blank=True,
                                              help_text="Character states associated with this fossil")

    # Optional additional fields that might be useful
    discovery_date = models.DateField(null=True, blank=True)
    location = models.CharField(max_length=200, null=True, blank=True)
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['fossil_id']
        verbose_name = 'Fossil'
        verbose_name_plural = 'Fossils'

    def __str__(self):
        return f"{self.fossil_id} - {self.element_type}"
    
    def get_characters(self):
        """Returns all unique characters associated with this fossil"""
        return Character.objects.filter(states__fossils=self).distinct()
    
    def get_character_state_pairs(self):
        """Returns a list of (character, state) tuples for this fossil"""
        return [(fcs.character_state.character, fcs.character_state) 
                for fcs in self.fossil_character_states.select_related('character_state__character')]


class FossilCharacterState(models.Model):
    """Intermediary model linking fossils to their character states"""
    fossil = models.ForeignKey(Fossil, on_delete=models.CASCADE,
                               related_name='fossil_character_states',
                               help_text="The fossil specimen")
    character_state = models.ForeignKey(CharacterState, on_delete=models.CASCADE,
                                        related_name='fossil_character_states',
                                        help_text="The character state observed in this fossil")
    confidence = models.CharField(max_length=20, null=True, blank=True,
                                  choices=(
                                      ('HIGH', 'High Confidence'),
                                      ('MEDIUM', 'Medium Confidence'),
                                      ('LOW', 'Low Confidence'),
                                      ('UNCERTAIN', 'Uncertain')
                                  ),
                                  help_text="Confidence level of this character state assignment")
    notes = models.TextField(null=True, blank=True,
                            help_text="Notes about this specific character state observation")
    assigned_by = models.CharField(max_length=100, null=True, blank=True,
                                   help_text="Person who assigned this state")
    assigned_date = models.DateField(null=True, blank=True,
                                     help_text="Date when this state was assigned")
    publication = models.ForeignKey('Publication', on_delete=models.PROTECT, null=True, blank=True,
                                    related_name='fossil_scores',
                                    help_text="Published source of this score. Leave blank for your own observations.")
    page = models.CharField(max_length=30, null=True, blank=True,
                            help_text="Page, table or figure in the source")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # the same fossil can carry the same state from more than one source
        unique_together = ['fossil', 'character_state', 'publication']
        ordering = ['fossil', 'character_state__character', 'character_state__state_order']
        verbose_name = 'Fossil Character State'
        verbose_name_plural = 'Fossil Character States'

    def __str__(self):
        return f"{self.fossil.fossil_id} - {self.character_state}"
    
    @property
    def character(self):
        """Quick access to the character"""
        return self.character_state.character


SOURCE_ROLE_CHOICES = (
    ('CHAR', 'Character definition'),   # character taken from this source's character list / matrix
    ('DESC', 'Character description'),  # wording of the description taken from this source
    ('STATE', 'State definitions'),     # states / state coding taken from this source
    ('USE', 'Used or cited'),           # character used, scored or discussed in this source
)


class SkeletalElement(models.Model):
    """A skeletal element (bone, tooth class, or composite structure) that characters are scored on."""
    name = models.CharField(max_length=100, unique=True,
                            help_text="Element name (e.g., Temporal, Mandible, Femur)")
    anatomical_region = models.CharField(max_length=100, null=True, blank=True, choices=REGIONAL_CHOICES,
                                         help_text="Default region; leave blank if characters on this element span regions")
    uberon_ID = models.CharField(max_length=100, null=True, blank=True,
                                 help_text="UBERON ID for the element itself, not the character-level structure")
    description = models.TextField(null=True, blank=True)
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'Skeletal Element'
        verbose_name_plural = 'Skeletal Elements'

    def __str__(self):
        return self.name


ANALYSIS_METHOD_CHOICES = (
    ('PARS', 'Parsimony'),
    ('BAYES', 'Bayesian'),
    ('BOTH', 'Parsimony and Bayesian'),
    ('OTHER', 'Other analysis (e.g. distance, likelihood, morphometric)'),
    ('NONE', 'No phylogenetic analysis (description, diagnosis, scoring standard)'),
)


class Publication(models.Model):
    """A publication or other source (e.g., ASUDAS) that defines, describes or uses characters."""
    citation_key = models.CharField(max_length=50, unique=True, blank=True,
                                    help_text="Short unique key, e.g. Strait1997, Dembo2015. "
                                              "Leave blank to have one made from the first author and year.")
    authors = models.CharField(max_length=500, help_text="Author list, e.g. 'Strait, D.S., Grine, F.E., Moniz, M.A.'")
    year = models.IntegerField(null=True, blank=True)
    title = models.TextField(null=True, blank=True)
    journal = models.CharField(max_length=200, null=True, blank=True, help_text="Journal or book/volume title")
    volume = models.CharField(max_length=20, null=True, blank=True)
    issue = models.CharField(max_length=20, null=True, blank=True)
    pages = models.CharField(max_length=30, null=True, blank=True)
    doi = models.CharField(max_length=100, null=True, blank=True, verbose_name='DOI')
    url = models.URLField(null=True, blank=True, verbose_name='URL')
    analysis_method = models.CharField(max_length=10, choices=ANALYSIS_METHOD_CHOICES, null=True, blank=True,
                                       help_text="How this source analyzed its characters. Leave blank if not yet checked.")
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['authors', 'year']
        verbose_name = 'Publication'
        verbose_name_plural = 'Publications'

    def __str__(self):
        return f"{self.authors} ({self.year})" if self.year else self.authors

    def save(self, *args, **kwargs):
        if not self.citation_key:
            from .automation import suggest_citation_key
            self.citation_key = suggest_citation_key(self.authors, self.year, exclude_pk=self.pk)
        super().save(*args, **kwargs)


VERSION_TYPE_CHOICES = (
    ('ORIGINAL', 'Original definition'),
    ('SAME', 'Same (unchanged from an earlier source)'),
    ('REWORDED', 'Reworded (same states)'),
    ('RECODED', 'Recoded (same states, different codes or order)'),
    ('STATES', 'States changed (added, removed, merged, split or redefined)'),
)


class CharacterPublication(models.Model):
    """How a given publication uses a given character -- the 'uses' record."""
    character = models.ForeignKey(Character, on_delete=models.CASCADE, related_name='character_publications')
    publication = models.ForeignKey(Publication, on_delete=models.CASCADE, related_name='character_publications')
    role = models.CharField(max_length=10, choices=SOURCE_ROLE_CHOICES, default='USE',
                            help_text="What this publication contributes for this character")
    character_number = models.CharField(max_length=20, null=True, blank=True,
                                        help_text="Character number in the source's list or matrix")
    original_wording = models.TextField(null=True, blank=True,
                                        help_text="Character definition as worded in the source")
    original_states = models.TextField(null=True, blank=True,
                                       help_text="States/coding as given in the source, if they differ")
    page = models.CharField(max_length=30, null=True, blank=True, help_text="Page, table or figure in the source")
    version_type = models.CharField(max_length=10, choices=VERSION_TYPE_CHOICES, null=True, blank=True,
                                    help_text="How this source's version relates to earlier ones. Blank = not yet assessed.")
    derived_from = models.ForeignKey('Publication', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='derived_character_links',
                                     help_text="Earlier publication this source took the character from, if it says so "
                                               "or the wording shows it")
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ['character', 'publication', 'role']
        ordering = ['character', 'publication__year']
        verbose_name = 'Character Publication'
        verbose_name_plural = 'Character Publications'

    def __str__(self):
        return f"{self.character} - {self.publication} ({self.get_role_display()})"


TAXON_SCORE_STATUS_CHOICES = (
    ('SCORED', 'Scored (one state)'),
    ('POLY', 'Polymorphic or uncertain (several states)'),
    ('MISSING', 'Missing / unknown (?)'),
    ('NA', 'Inapplicable (-)'),
    ('UNMAPPED', 'Code not matched to a state in this database'),
)


TAXON_RANK_CHOICES = (
    ('SPECIES', 'Species'),
    ('GENUS', 'Genus'),
    ('HIGHER', 'Tribe or higher'),
    ('GROUP', 'Composite or informal group'),
)


class Taxon(models.Model):
    """One taxon, so that codings written differently in different sources ('P_boisei', 'P. boisei',
    'Paranthropus boisei') can be counted together. Abbreviated genus forms are matched automatically;
    add anything else (old names, misspellings, matrix labels) as an alias."""
    name = models.CharField(max_length=100, unique=True, help_text="Accepted name, e.g. Paranthropus boisei")
    rank = models.CharField(max_length=10, choices=TAXON_RANK_CHOICES, default='SPECIES')
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        verbose_name_plural = 'Taxa'

    def __str__(self):
        return self.name


class TaxonAlias(models.Model):
    taxon = models.ForeignKey(Taxon, on_delete=models.CASCADE, related_name='aliases')
    alias = models.CharField(max_length=100, unique=True,
                             help_text="Another way a source writes this taxon, e.g. 'Zinjanthropus boisei' or 'OH5'")
    notes = models.CharField(max_length=200, null=True, blank=True)

    class Meta:
        ordering = ['alias']
        verbose_name_plural = 'Taxon aliases'

    def __str__(self):
        return f"{self.alias} -> {self.taxon}"


class TaxonCharacterState(models.Model):
    """How a source coded a character for a species (or other taxon).

    Kept separate from FossilCharacterState: these are species-level codings from matrices,
    not observations on individual specimens.
    """
    character = models.ForeignKey(Character, on_delete=models.CASCADE, related_name='taxon_scores')
    publication = models.ForeignKey('Publication', on_delete=models.PROTECT, related_name='taxon_scores',
                                    help_text="Source of this coding")
    taxon = models.CharField(max_length=100,
                             help_text="Taxon as named in the source, e.g. 'Paranthropus boisei' or 'P_boisei'")
    taxon_ref = models.ForeignKey(Taxon, on_delete=models.SET_NULL, null=True, blank=True, related_name='codings',
                                  verbose_name='matched taxon',
                                  help_text="Filled in automatically from the name as written; set by hand if it is not")
    raw_code = models.CharField(max_length=50, blank=True,
                                help_text="The code exactly as written in the source, e.g. 0, 0/1, ?, -")
    status = models.CharField(max_length=10, choices=TAXON_SCORE_STATUS_CHOICES, default='SCORED')
    states = models.ManyToManyField(CharacterState, blank=True, related_name='taxon_scores',
                                    help_text="Database state(s) this code corresponds to (two or more if polymorphic)")
    character_number = models.CharField(max_length=20, null=True, blank=True,
                                        help_text="Character number or label in the source matrix")
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ['character', 'publication', 'taxon']
        ordering = ['character', 'taxon', 'publication']
        verbose_name = 'Taxon Character State'
        verbose_name_plural = 'Taxon Character States'

    def __str__(self):
        return f"{self.taxon} - {self.character} = {self.raw_code} ({self.publication.citation_key})"


class SourceState(models.Model):
    """A state exactly as one source defines it, mapped to the accepted state(s) in this database.

    One source state mapped to two accepted states = the source lumped them; two source states mapped to one
    accepted state = the source split it."""
    link = models.ForeignKey(CharacterPublication, on_delete=models.CASCADE, related_name='source_states',
                             help_text="The source's version of the character this state belongs to")
    source_code = models.CharField(max_length=10, help_text="Code in the source (0, 1, 2, A...)")
    source_label = models.CharField(max_length=300, help_text="State name as written in the source")
    description = models.TextField(null=True, blank=True)
    order = models.IntegerField(default=0)
    maps_to = models.ManyToManyField(CharacterState, blank=True, related_name='source_states',
                                     help_text="Accepted state(s) this source state corresponds to")
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['link', 'order', 'source_code']
        unique_together = ['link', 'source_code']
        verbose_name = 'Source state'

    def __str__(self):
        return f"{self.link.publication.citation_key}: {self.source_label} ({self.source_code})"


RELATION_TYPE_CHOICES = (
    ('SPLIT_INTO', 'was split into'),
    ('NARROWER', 'is narrower than'),
    ('OVERLAPS', 'overlaps with'),
    ('NOT_INDEPENDENT', 'is not independent of'),
)


class CharacterRelation(models.Model):
    """Two distinct accepted characters that are connected: 'A was split into B', 'A is narrower than B'..."""
    from_character = models.ForeignKey(Character, on_delete=models.CASCADE, related_name='relations_out')
    relation_type = models.CharField(max_length=20, choices=RELATION_TYPE_CHOICES)
    to_character = models.ForeignKey(Character, on_delete=models.CASCADE, related_name='relations_in')
    publication = models.ForeignKey('Publication', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='character_relations',
                                    help_text="Where the split or change was made, if known")
    notes = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ['from_character', 'relation_type', 'to_character']
        verbose_name = 'Character relationship'

    def __str__(self):
        return f"{self.from_character} {self.get_relation_type_display()} {self.to_character}"


OUTCOME_CHOICES = (
    ('SAME', 'Same character'),
    ('VARIANT', 'Same character, variant states'),
    ('RELATED', 'Related, not the same'),
    ('DIFFERENT', 'Different characters'),
    ('ERROR', 'Data error'),
)
REVIEW_STATUS_CHOICES = (
    ('NOT_NEEDED', 'Not needed'),
    ('PENDING', 'Pending review'),
    ('CONFIRMED', 'Confirmed'),
    ('DISPUTED', 'Disputed'),
)


class DuplicateDecision(models.Model):
    """The log of duplicate decisions (see the duplicate protocol). Names are copied in, so the log still reads
    correctly after merges and renames."""
    character_a = models.ForeignKey(Character, on_delete=models.SET_NULL, null=True, related_name='+')
    character_b = models.ForeignKey(Character, on_delete=models.SET_NULL, null=True, related_name='+')
    name_a = models.CharField(max_length=300)
    name_b = models.CharField(max_length=300)
    outcome = models.CharField(max_length=10, choices=OUTCOME_CHOICES)
    kept = models.ForeignKey(Character, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                             help_text="Accepted character after a merge")
    relation = models.ForeignKey(CharacterRelation, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')
    reason = models.TextField(blank=True)
    decided_by = models.CharField(max_length=100, blank=True)
    decided_on = models.DateField(auto_now_add=True)
    review_status = models.CharField(max_length=12, choices=REVIEW_STATUS_CHOICES, default='NOT_NEEDED')
    reviewed_by = models.CharField(max_length=100, blank=True)
    review_notes = models.TextField(blank=True)
    applied = models.BooleanField(default=False, help_text="Merges, relationships and renames have been made")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = 'Duplicate decision'

    def __str__(self):
        return f"{self.name_a} / {self.name_b}: {self.get_outcome_display()}"
