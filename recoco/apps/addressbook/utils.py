from django.contrib.sites import models as sites

from recoco.apps.addressbook import models as addressbook


def get_or_create_organization(site: sites.Site, name: str) -> addressbook.Organization:
    """Return (new) organization with the given name or None"""
    if not name:
        return None
    organization = addressbook.Organization.get_or_create(name)
    organization.sites.add(site)
    return organization
