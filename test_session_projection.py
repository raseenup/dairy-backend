"""Check live authorization and private response policy without external services."""
import pytest
import secure_backend as sec
from test_secure_flows import account, client


@pytest.mark.parametrize('portal', ['customer', 'driver', 'admin'])
def test_resume_and_poll_only_read_signed_session(monkeypatch, portal):
    headers, expected = account(portal=portal)
    checks = []
    verify = sec.session_claims

    def checked(request):
        checks.append(request.url.path)
        return verify(request)

    def unexpected_read():
        pytest.fail('Full application state loaded for session check')

    monkeypatch.setattr(sec, 'session_claims', checked)
    monkeypatch.setattr(sec, 'read_transaction', unexpected_read)
    restored = client.get('/auth/session', headers=headers)
    assert restored.status_code == 200
    assert set(restored.json()) == {'revision', 'user'}
    assert restored.json()['user'] == expected
    assert restored.headers['cache-control'] == 'no-store'
    poll = client.get('/sync', headers=headers)
    assert poll.json()['revision'] == restored.json()['revision']
    assert poll.json()['portal'] == portal
    assert checks == ['/auth/session', '/sync']
    assert client.post('/auth/logout', headers=headers).status_code == 200
    for path in ['/auth/session', '/sync']:
        assert client.get(path, headers=headers).status_code == 401


def test_projection_refuses_changed_identity_and_revocation():
    headers, user = account()
    with sec.transaction() as state:
        record = state['users']['customer:' + user['email']]
        record['email'] = 'changed@example.com'
        for session in state['sessions'].values():
            session['email'] = record['email']
    for path in ['/auth/session', '/sync']:
        assert client.get(path, headers=headers).status_code == 401


def test_private_customer_api_responses_never_cached():
    headers, _ = account()
    for path in ['/customer/payment/upi', '/customer/returns', '/customer/return-collections', '/portal/snapshot']:
        ok = client.get(path, headers=headers)
        denied = client.get(path)
        assert ok.status_code == 200
        assert denied.status_code == 401
        assert ok.headers['cache-control'] == denied.headers['cache-control'] == 'no-store'


def test_wallet_checks_owner_once_and_filters_foreign_transfers(monkeypatch):
    headers, user = account()
    with sec.transaction() as state:
        state['upi_transfers'] = {str(i): {'id': str(i), 'owner': user['email'] if i == 2 else 'other@example.com'}
                                  for i in range(12)}
    checks = []
    verify = sec.session_claims

    def checked(request):
        checks.append(request.url.path)
        return verify(request)

    monkeypatch.setattr(sec, 'session_claims', checked)
    response = client.get('/customer/payment/upi', headers=headers)
    assert response.json()['transfers'] == [{'id': '2', 'owner': user['email']}]
    assert checks == ['/customer/payment/upi']


def test_rejects_retired_key_templates_and_padded_short_keys():
    for prefix in ('REPLACE_', 'Change_', 'super-secret-', 'YOUR-JWT-SECRET'):
        assert not sec.valid_signing_key('  ' + prefix + 'x' * 40)
    assert not sec.valid_signing_key('weak'.ljust(36))
    assert sec.valid_signing_key(sec.secrets.token_hex(32))
