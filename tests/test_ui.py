"""Affichage : dates en heure de Paris, tailles lisibles, initiales."""
from datetime import datetime, timedelta, timezone

from app import ui


def test_dates_in_paris_time():
    now = datetime.now(timezone.utc).replace(microsecond=0)
    paris = now.astimezone(ui.PARIS)
    assert ui.friendly(now.isoformat()) == f"aujourd'hui à {paris:%H:%M}"
    assert ui.friendly((now - timedelta(days=1)).isoformat()).startswith("hier à")
    # une date saisie dans le formulaire (sans fuseau) est déjà en heure de Paris
    assert ui.friendly("2020-03-02T10:00").endswith("2 mars 2020 à 10:00")
    assert ui.friendly(None) == "" and ui.friendly("n'importe quoi") == ""


def test_labels():
    assert ui.tranche("11") == "10-19 salariés" and ui.tranche(None) == ""
    assert ui.initials("Léa Martin") == "LM" and ui.initials("") == "IA"
    assert "<svg" in ui.icon("phone")
