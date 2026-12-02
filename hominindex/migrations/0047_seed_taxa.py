# Seeds the Taxon table with the taxa in TAXA_CHOICES (plus a few others common in hominin matrices) and
# matches any existing taxon codings to them. Add or rename taxa in the admin; nothing here is final.
import re

from django.db import migrations

TAXA = [
    ('Hominini', 'HIGHER'),
    ('Ardipithecus ramidus', 'SPECIES'),
    ('Australopithecus', 'GENUS'),
    ('Australopithecus anamensis', 'SPECIES'),
    ('Australopithecus afarensis', 'SPECIES'),
    ('Australopithecus africanus', 'SPECIES'),
    ('Australopithecus garhi', 'SPECIES'),
    ('Australopithecus sediba', 'SPECIES'),
    ('Kenyanthropus platyops', 'SPECIES'),
    ('Paranthropus aethiopicus', 'SPECIES'),
    ('Paranthropus boisei', 'SPECIES'),
    ('Paranthropus robustus', 'SPECIES'),
    ('Homo', 'GENUS'),
    ('Homo habilis', 'SPECIES'),
    ('Homo rudolfensis', 'SPECIES'),
    ('Homo ergaster', 'SPECIES'),
    ('Homo erectus', 'SPECIES'),
    ('Homo sapiens', 'SPECIES'),
    ('Pan', 'GENUS'),
    ('Gorilla', 'GENUS'),
]


def key(name):
    return ' '.join(re.sub(r'[_.\-]', ' ', (name or '').lower()).split())


def seed(apps, schema_editor):
    Taxon = apps.get_model('hominindex', 'Taxon')
    Coding = apps.get_model('hominindex', 'TaxonCharacterState')
    for name, rank in TAXA:
        Taxon.objects.get_or_create(name=name, defaults={'rank': rank})
    index, clashes = {}, set()
    for t in Taxon.objects.all():
        k = key(t.name)
        keys = {k}
        parts = k.split()
        if len(parts) >= 2:
            keys.add(' '.join([parts[0][0]] + parts[1:]))
        for kk in keys:
            if kk in index and index[kk] != t.pk:
                clashes.add(kk)
            index[kk] = t.pk
    for kk in clashes:
        index.pop(kk, None)
    for c in Coding.objects.filter(taxon_ref__isnull=True):
        pk = index.get(key(c.taxon))
        if pk:
            Coding.objects.filter(pk=c.pk).update(taxon_ref_id=pk)


class Migration(migrations.Migration):

    dependencies = [
        ('hominindex', '0046_taxa_citation_key'),
    ]

    operations = [
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
