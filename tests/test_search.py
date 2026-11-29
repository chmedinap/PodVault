"""Library-wide episode search (1.5.0 T11)."""

import time
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from podvault import config, services
from podvault.database.connection import get_db_connection


def _podcast(feed_df_factory, name, episodes):
    df = feed_df_factory(podcast_name=name, episodes=episodes)
    with patch('podvault.services.feeds.collect_data', return_value=df):
        assert services.add_feed(f'https://example.com/{name}.xml').success


def _set_summary(name, episode_id, text):
    with get_db_connection() as conn:
        conn.execute(f'UPDATE "{name}" SET summary = ? WHERE id = ?', (text, episode_id))
        conn.commit()


@pytest.fixture
def library(isolated_env, feed_df_factory):
    _podcast(feed_df_factory, 'science_hour', [
        {'id': 's1', 'title': 'Black holes explained', 'published': '2024-01-01'},
        {'id': 's2', 'title': 'The 1000 year storm', 'published': '2024-03-01'},
    ])
    _podcast(feed_df_factory, 'money_talk', [
        {'id': 'm1', 'title': 'Interest rates', 'published': '2024-02-01'},
        {'id': 'm2', 'title': 'A 100% honest budget', 'published': '2024-04-01'},
    ])
    _set_summary('money_talk', 'm1', 'Why central banks fear BLACK swans')


def _ids(result):
    return [(h.podcast_name, h.episode.episode_id) for h in result.hits]


def test_finds_titles_and_descriptions_across_podcasts_newest_first(library):
    assert _ids(services.search_episodes('black')) == [('money_talk', 'm1'), ('science_hour', 's1')]


def test_short_or_empty_queries_search_nothing(library):
    assert services.search_episodes('').hits == []
    assert services.search_episodes(' b ').hits == []


def test_percent_and_underscore_are_literal(library):
    assert _ids(services.search_episodes('100%')) == [('money_talk', 'm2')]  # not "1000 year storm"
    assert services.search_episodes('_nterest').hits == []                   # _ isn't a wildcard


def test_custom_titles_are_searched(library):
    from podvault.database.schema import add_download_columns_to_table
    with get_db_connection() as conn:
        add_download_columns_to_table(conn, 'science_hour')  # what any service does before touching the table
        conn.execute('UPDATE science_hour SET custom_title = ? WHERE id = ?', ('Supermassive special', 's2'))
        conn.commit()
    assert _ids(services.search_episodes('supermassive')) == [('science_hour', 's2')]


def test_results_are_capped(library):
    result = services.search_episodes('es', limit=2)  # holes, Interest, honest
    assert len(result.hits) == 2 and result.truncated


def test_search_page_lists_podcasts_and_episodes(library):
    from podvault.web.app import app
    html = TestClient(app).get('/search', params={'q': 'money'}).text
    assert 'href="/podcasts/money_talk"' in html  # podcast name match
    html = TestClient(app).get('/search', params={'q': 'black holes'}).text
    assert 'href="/podcasts/science_hour/episodes/s1"' in html and 'Black holes explained' in html
    assert 'No episode title or description contains' in TestClient(app).get('/search', params={'q': 'zzzz'}).text


def test_topbar_search_goes_to_the_search_page(isolated_env):
    from podvault.web.app import app
    assert 'action="/search"' in TestClient(app).get('/').text


def test_search_is_fast_on_a_large_library(isolated_env):
    rows = [{'id': f'e{i}', 'title': f'Episode {i} about topic {i % 37}', 'summary': 'lorem ipsum ' * 40,
             'published': f'2023-01-{1 + i % 28:02d}', 'status': 'not downloaded'} for i in range(200)]
    with get_db_connection() as conn:
        for p in range(50):
            pd.DataFrame(rows).to_sql(f'show_{p}', conn, index=False)
    services.search_episodes('warmup')  # first touch adds PodVault's columns to the tables, once (a synced library has them)
    start = time.perf_counter()
    result = services.search_episodes('topic 3')
    elapsed = time.perf_counter() - start
    assert result.hits and elapsed < 0.5, f'{elapsed:.3f}s for 10,000 episodes'
