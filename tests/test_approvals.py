"""Approval workflow and authorization boundaries."""
from portal_backend.models import PersonalSiteAllowance


def auth(user):
    return {"Authorization": f"Bearer {user}"}


def test_personal_request_review_and_resubmission(client, session_factory):
    assert client.get('/api/v1/personal-site-request', headers=auth('alice')).json['max_sites'] == 0
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 201
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 409
    url = '/api/v1/approvals/personal-site/alice'
    assert client.post(url, headers=auth('alice'), json={'action': 'approve'}).status_code == 403
    assert client.post(url, headers=auth('root'), json={'action': 'reject'}).status_code == 400
    assert client.post(url, headers=auth('root'), json={'action': 'reject', 'reason': 'Please revise'}).status_code == 200
    assert client.get('/api/v1/personal-site-request', headers=auth('alice')).json['reason'] == 'Please revise'
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 201
    assert client.post(url, headers=auth('root'), json={'action': 'approve'}).json['max_sites'] == 1
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 409
    assert client.post(url, headers=auth('root'), json={'action': 'remove'}).json['max_sites'] == 0
    assert client.post('/api/v1/personal-site-request', headers=auth('alice')).status_code == 201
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
    assert client.post(url, headers=auth('root'), json={'action': 'reject', 'reason': 'Need details'}).status_code == 200
    assert client.get(f'/api/v1/orgs/{entity_id}', headers=auth('alice')).json['approval_reason'] == 'Need details'
    assert client.post(url, headers=auth('alice'), json={'action': 'resubmit'}).status_code == 200
    assert client.post(url, headers=auth('root'), json={'action': 'approve'}).status_code == 200
    created = client.post('/api/v1/sites', headers=auth('alice'), json=site)
    assert created.status_code == 201
    assert client.post(url, headers=auth('root'), json={'action': 'suspend'}).status_code == 200
    assert client.patch(f"/api/v1/sites/{created.json['id']}", headers=auth('alice'), json={'description': 'changed'}).status_code == 404
    assert client.get(f"/api/v1/sites/{created.json['id']}", headers=auth('alice')).status_code == 200
    assert client.post(url, headers=auth('root'), json={'action': 'approve'}).status_code == 200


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
    client.post('/api/v1/approvals/personal-site/alice', headers=auth('root'), json={'action': 'approve'})
    assert client.post('/api/v1/sites', headers=auth('alice'), json=payload).status_code == 201
    payload['name'] = 'Second site'
    assert client.post('/api/v1/sites', headers=auth('alice'), json=payload).status_code == 409
