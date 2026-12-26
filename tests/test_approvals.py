"""Approval workflow and authorization boundaries."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from portal_backend.models import PersonalSiteAllowance


def auth(user):
    return {"Authorization": f"Bearer {user}"}


def submission_id(client):
    return client.get('/api/v1/approvals', headers=auth('root')).json['requests'][0]['submission_id']


def entity_action(client, entity_id, action, user='root', **data):
    entity = client.get(f'/api/v1/orgs/{entity_id}', headers=auth(user)).json
    return client.post(f'/api/v1/orgs/{entity_id}/approval', headers=auth(user), json={
        'action': action, 'approval_version': entity['approval_version'], **data,
    })


@pytest.mark.parametrize("action", [[], {}, None, 1, True])
def test_invalid_action_types_are_rejected(client, action):
    assert client.post('/api/v1/approvals/personal-site/alice', headers=auth('root'), json={'action': action}).status_code == 400
    assert client.post('/api/v1/orgs/1/approval', headers=auth('alice'), json={'action': action}).status_code == 400


def test_personal_request_review_and_resubmission(client, session_factory):
    assert client.get('/api/v1/personal-site-request', headers=auth('alice')).json['max_sites'] == 0
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 201
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 409
    url = '/api/v1/approvals/personal-site/alice'
    assert client.post(url, headers=auth('alice'), json={'action': 'approve'}).status_code == 403
    assert client.post(url, headers=auth('root'), json={'action': 'reject'}).status_code == 400
    first_submission = submission_id(client)
    assert client.post(url, headers=auth('root'), json={'action': 'reject', 'reason': 'Please revise', 'submission_id': first_submission}).status_code == 200
    assert client.get('/api/v1/personal-site-request', headers=auth('alice')).json['reason'] == 'Please revise'
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 201
    assert client.post(url, headers=auth('root'), json={'action': 'approve', 'submission_id': first_submission}).status_code == 409
    assert client.post(url, headers=auth('root'), json={'action': 'approve', 'submission_id': submission_id(client)}).json['max_sites'] == 1
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 409
    assert client.post(url, headers=auth('root'), json={'action': 'remove'}).json['max_sites'] == 0
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 201
    assert client.post(url, headers=auth('root'), json={'action': 'remove'}).status_code == 409
    assert client.get('/api/v1/personal-site-request', headers=auth('alice')).json['status'] == 'pending'
    history = client.get('/api/v1/approvals/history/personal_site/alice', headers=auth('alice')).json['events']
    assert [event['action'] for event in history] == ['submitted', 'reject', 'submitted', 'approve', 'remove', 'submitted']


def test_entity_approval_transitions_and_shared_state(client, session_factory, monkeypatch):
    monkeypatch.setattr('portal_backend.routes.sites.resolve_site_location', lambda *args: ('FN03', 43.5, -79.0, 'CA'))
    response = client.post('/api/v1/orgs', headers=auth('alice'), json={'name': 'Club', 'entity_type': 'club'})
    assert response.status_code == 201
    entity_id = response.json['id']
    assert response.json['approval_status'] == 'pending'
    site = {'name': 'Club Site', 'grid_square': 'FN03', 'site_code': '25', 'owner_entity_id': entity_id}
    assert client.post('/api/v1/sites', headers=auth('alice'), json=site).status_code == 403
    url = f'/api/v1/orgs/{entity_id}/approval'
    assert client.post(url, headers=auth('alice'), json={'action': 'approve'}).status_code == 403
    stale_version = response.json['approval_version']
    assert entity_action(client, entity_id, 'reject', reason='Need details').status_code == 200
    assert client.get(f'/api/v1/orgs/{entity_id}', headers=auth('alice')).json['approval_reason'] == 'Need details'
    assert entity_action(client, entity_id, 'resubmit', user='alice').status_code == 200
    assert client.post(url, headers=auth('root'), json={'action': 'approve', 'approval_version': stale_version}).status_code == 409
    assert entity_action(client, entity_id, 'approve').status_code == 200
    created = client.post('/api/v1/sites', headers=auth('alice'), json=site)
    assert created.status_code == 201
    approved_version = client.get(f'/api/v1/orgs/{entity_id}', headers=auth('root')).json['approval_version']
    assert entity_action(client, entity_id, 'suspend').status_code == 200
    assert client.patch(f"/api/v1/sites/{created.json['id']}", headers=auth('alice'), json={'description': 'changed'}).status_code == 404
    assert client.get(f"/api/v1/sites/{created.json['id']}", headers=auth('alice')).status_code == 200
    assert client.post(url, headers=auth('root'), json={'action': 'approve', 'approval_version': approved_version}).status_code == 409
    assert entity_action(client, entity_id, 'approve').status_code == 409
    suspended_version = client.get(f'/api/v1/orgs/{entity_id}', headers=auth('root')).json['approval_version']
    assert entity_action(client, entity_id, 'reapprove').status_code == 200
    assert entity_action(client, entity_id, 'suspend').status_code == 200
    assert client.post(url, headers=auth('root'), json={'action': 'reapprove', 'approval_version': suspended_version}).status_code == 409
    assert entity_action(client, entity_id, 'reapprove').status_code == 200


def test_review_version_allows_latest_profile_edits_but_requires_version(client):
    created = client.post('/api/v1/orgs', headers=auth('alice'), json={'name': 'Before', 'entity_type': 'club'}).json
    url = f"/api/v1/orgs/{created['id']}"
    assert client.post(f'{url}/approval', headers=auth('root'), json={'action': 'approve'}).status_code == 409
    assert client.post(f'{url}/approval', headers=auth('root'), json={'action': 'approve', 'approval_version': True}).status_code == 409
    assert client.patch(url, headers=auth('alice'), json={'name': 'After'}).status_code == 200
    result = client.post(f'{url}/approval', headers=auth('root'), json={'action': 'approve', 'approval_version': created['approval_version']})
    assert result.status_code == 200
    assert client.get(url, headers=auth('alice')).json['name'] == 'After'


def test_entity_rejection_reason_is_visible_only_to_managers(client):
    entity = client.post('/api/v1/orgs', headers=auth('alice'), json={
        'name': 'Club', 'entity_type': 'club', 'members': [{'user_id': 'viewer', 'role': 'Viewer'}]
    }).json
    url = f"/api/v1/orgs/{entity['id']}"
    assert entity_action(client, entity['id'], 'reject', reason='Private review').status_code == 200
    assert client.get(url, headers=auth('alice')).json['approval_reason'] == 'Private review'
    assert client.get(url, headers=auth('viewer')).json['approval_reason'] is None


def test_lowered_entity_site_limit_preserves_existing_sites(client, monkeypatch):
    monkeypatch.setattr('portal_backend.routes.sites.resolve_site_location', lambda *args: ('FN03', 43.5, -79.0, 'CA'))
    entity = client.post('/api/v1/orgs', headers=auth('root'), json={'name': 'Club', 'entity_type': 'club'}).json
    site = {'name': 'Existing Site', 'grid_square': 'FN03', 'site_code': '25', 'owner_entity_id': entity['id']}
    created = client.post('/api/v1/sites', headers=auth('root'), json=site)
    assert created.status_code == 201
    assert client.patch(f"/api/v1/orgs/{entity['id']}", headers=auth('root'), json={'max_sites': 0}).status_code == 200
    assert client.get(f"/api/v1/sites/{created.json['id']}", headers=auth('root')).status_code == 200
    site['name'] = 'Another Site'
    assert client.post('/api/v1/sites', headers=auth('root'), json=site).status_code == 409


def test_locked_personal_site_remains_visible(client, session_factory, site_factory):
    site_id = site_factory()
    with session_factory.begin() as session:
        session.get(PersonalSiteAllowance, 'alice').max_sites = 1
    assert client.patch(f'/api/v1/sites/{site_id}', headers=auth('alice'), json={'description': 'allowed'}).status_code == 200
    assert client.post('/api/v1/approvals/personal-site/alice', headers=auth('root'), json={'action': 'remove'}).status_code == 200
    assert client.get(f'/api/v1/sites/{site_id}', headers=auth('alice')).status_code == 200
    assert client.patch(f'/api/v1/sites/{site_id}', headers=auth('alice'), json={'description': 'blocked'}).status_code == 404
    assert client.post(f'/api/v1/sites/{site_id}/repeaters', headers=auth('alice'), json={}).status_code == 404


def test_personal_site_limit_enforced(client, monkeypatch):
    monkeypatch.setattr('portal_backend.routes.sites.resolve_site_location', lambda *args: ('FN03', 43.5, -79.0, 'CA'))
    payload = {'name': 'Personal site', 'grid_square': 'FN03', 'site_code': '25'}
    assert client.post('/api/v1/sites', headers=auth('alice'), json=payload).status_code == 403
    client.post('/api/v1/personal-site-request', headers=auth('alice'))
    client.post('/api/v1/approvals/personal-site/alice', headers=auth('root'), json={'action': 'approve', 'submission_id': submission_id(client)})
    assert client.post('/api/v1/sites', headers=auth('alice'), json=payload).status_code == 201
    payload['name'] = 'Second site'
    assert client.post('/api/v1/sites', headers=auth('alice'), json=payload).status_code == 409


def test_sqlite_serializes_conflicting_personal_decisions(app, client, monkeypatch):
    from portal_backend.routes import approvals

    client.post('/api/v1/personal-site-request', headers=auth('alice'))
    current_submission = submission_id(client)
    first_locked, release, second_started = Event(), Event(), Event()
    original_event, original_begin = approvals.event, approvals.begin_write

    def hold_first(session, kind, target, action, actor, reason=None):
        if action == 'approve':
            first_locked.set()
            assert release.wait(5)
        return original_event(session, kind, target, action, actor, reason)

    def signal_second(session):
        if first_locked.is_set():
            second_started.set()
        return original_begin(session)

    monkeypatch.setattr(approvals, 'event', hold_first)
    monkeypatch.setattr(approvals, 'begin_write', signal_second)

    def decide(action):
        with app.test_client() as thread_client:
            return thread_client.post('/api/v1/approvals/personal-site/alice', headers=auth('root'), json={'action': action, 'reason': 'Review', 'submission_id': current_submission}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(decide, 'approve')
        assert first_locked.wait(5)
        second = pool.submit(decide, 'reject')
        assert second_started.wait(5)
        with pytest.raises(TimeoutError):
            second.result(timeout=0.15)
        release.set()
        assert first.result(timeout=5) == 200
        assert second.result(timeout=5) == 404
    status = client.get('/api/v1/personal-site-request', headers=auth('alice')).json
    assert (status['status'], status['max_sites']) == ('approved', 1)


def test_sqlite_suspension_precedes_concurrent_site_creation(app, client, monkeypatch):
    from portal_backend.routes import approvals, sites

    monkeypatch.setattr(sites, 'resolve_site_location', lambda *args: ('FN03', 43.5, -79.0, 'CA'))
    entity = client.post('/api/v1/orgs', headers=auth('alice'), json={'name': 'Club', 'entity_type': 'club'}).json
    url = f"/api/v1/orgs/{entity['id']}/approval"
    assert entity_action(client, entity['id'], 'approve').status_code == 200
    version = client.get(f"/api/v1/orgs/{entity['id']}", headers=auth('root')).json['approval_version']
    first_locked, release, second_started = Event(), Event(), Event()
    original_event, original_begin = approvals.event, sites.begin_write

    def hold_suspension(session, kind, target, action, actor, reason=None):
        if action == 'suspend':
            first_locked.set()
            assert release.wait(5)
        return original_event(session, kind, target, action, actor, reason)

    def signal_site(session):
        second_started.set()
        return original_begin(session)

    monkeypatch.setattr(approvals, 'event', hold_suspension)
    monkeypatch.setattr(sites, 'begin_write', signal_site)

    def suspend():
        with app.test_client() as c:
            return c.post(url, headers=auth('root'), json={'action': 'suspend', 'approval_version': version}).status_code

    def create():
        with app.test_client() as c:
            return c.post('/api/v1/sites', headers=auth('alice'), json={'name': 'Site', 'grid_square': 'FN03', 'site_code': '25', 'owner_entity_id': entity['id']}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(suspend)
        assert first_locked.wait(5)
        second = pool.submit(create)
        assert second_started.wait(5)
        with pytest.raises(TimeoutError):
            second.result(timeout=0.15)
        release.set()
        assert first.result(timeout=5) == 200
        assert second.result(timeout=5) == 403


def test_sqlite_removal_precedes_concurrent_site_edit(app, client, monkeypatch, site_factory):
    from portal_backend.routes import approvals, sites

    site_id = site_factory()
    first_locked, release, second_started = Event(), Event(), Event()
    original_event, original_begin = approvals.event, sites.begin_write

    def hold_removal(session, kind, target, action, actor, reason=None):
        if action == 'remove':
            first_locked.set()
            assert release.wait(5)
        return original_event(session, kind, target, action, actor, reason)

    def signal_edit(session):
        second_started.set()
        return original_begin(session)

    monkeypatch.setattr(approvals, 'event', hold_removal)
    monkeypatch.setattr(sites, 'begin_write', signal_edit)

    def remove():
        with app.test_client() as c:
            return c.post('/api/v1/approvals/personal-site/alice', headers=auth('root'), json={'action': 'remove'}).status_code

    def edit():
        with app.test_client() as c:
            return c.patch(f'/api/v1/sites/{site_id}', headers=auth('alice'), json={'description': 'changed'}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(remove)
        assert first_locked.wait(5)
        second = pool.submit(edit)
        assert second_started.wait(5)
        with pytest.raises(TimeoutError):
            second.result(timeout=0.15)
        release.set()
        assert first.result(timeout=5) == 200
        assert second.result(timeout=5) == 404


def test_sqlite_serializes_personal_site_quota(app, client, monkeypatch):
    from portal_backend.routes import sites

    monkeypatch.setattr(sites, 'resolve_site_location', lambda *args: ('FN03', 43.5, -79.0, 'CA'))
    client.post('/api/v1/personal-site-request', headers=auth('alice'))
    client.post('/api/v1/approvals/personal-site/alice', headers=auth('root'), json={'action': 'approve', 'submission_id': submission_id(client)})
    first_locked, release, second_started = Event(), Event(), Event()
    original_allocate, original_begin = sites.allocate_site_id, sites.begin_write

    def hold_allocation(*args, **kwargs):
        first_locked.set()
        assert release.wait(5)
        return original_allocate(*args, **kwargs)

    def signal_second(session):
        if first_locked.is_set():
            second_started.set()
        return original_begin(session)

    monkeypatch.setattr(sites, 'allocate_site_id', hold_allocation)
    monkeypatch.setattr(sites, 'begin_write', signal_second)

    def create(name):
        with app.test_client() as c:
            return c.post('/api/v1/sites', headers=auth('alice'), json={'name': name, 'grid_square': 'FN03', 'site_code': '25'}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(create, 'First')
        assert first_locked.wait(5)
        second = pool.submit(create, 'Second')
        assert second_started.wait(5)
        with pytest.raises(TimeoutError):
            second.result(timeout=0.15)
        release.set()
        assert first.result(timeout=5) == 201
        assert second.result(timeout=5) == 409
