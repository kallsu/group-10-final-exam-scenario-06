"""Temporary display provider. Replace with a live provider in PR 06."""
from ingestion.s06_fixtures import typed_fixtures

def fixture_readings():
    return tuple(item.reading for item in typed_fixtures())
