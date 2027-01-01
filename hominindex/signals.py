"""Automatic updates when data is saved (admin, imports and the shell alike).

* Adding, editing or deleting a CharacterState updates its character's number_of_states, and the
  state_code summary text ('Absent (0); Present (1)') if that text agreed with the states before the
  change. Text that disagrees with the state records is left alone (check_data reports it), so a
  correct list in the text is never overwritten by incomplete records.
* Saving a Character links its skeletal_element text to the matching SkeletalElement, and fills a blank
  anatomical region / UBERON ID from the linked element(s).
* Saving a TaxonCharacterState matches the taxon name as written to the Taxon table.

Nothing runs while loading fixtures (loaddata), so restoring a backup never changes the data.
"""
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_delete, pre_save
from django.dispatch import receiver

from .automation import resolve_taxon, sync_elements, sync_states, text_matches_states
from .models import Character, CharacterState, TaxonCharacterState


@receiver(pre_save, sender=CharacterState)
@receiver(pre_delete, sender=CharacterState)
def remember_text_in_sync(sender, instance, raw=False, **kwargs):
    if raw:
        return
    char = Character.objects.filter(pk=instance.character_id).only('state_code').first()
    if char is None:
        instance._text_in_sync = False
        return
    before = CharacterState.objects.filter(character_id=instance.character_id)
    instance._text_in_sync = text_matches_states(char.state_code, before)


@receiver(post_save, sender=CharacterState)
@receiver(post_delete, sender=CharacterState)
def character_state_changed(sender, instance, raw=False, **kwargs):
    if raw:
        return
    sync_states(instance.character_id, update_text=getattr(instance, '_text_in_sync', False))


@receiver(post_save, sender=Character)
def character_saved(sender, instance, raw=False, **kwargs):
    if raw:
        instance._loading_fixture = True
        return
    sync_elements(instance)


@receiver(m2m_changed, sender=Character.skeletal_elements.through)
def character_elements_changed(sender, instance, action, reverse, **kwargs):
    if getattr(instance, '_loading_fixture', False):
        return
    if action == 'post_add' and not reverse:
        sync_elements(instance)


@receiver(pre_save, sender=TaxonCharacterState)
def match_taxon(sender, instance, raw=False, **kwargs):
    if raw or instance.taxon_ref_id:
        return
    instance.taxon_ref = resolve_taxon(instance.taxon)
