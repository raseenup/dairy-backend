"""Post-checkout feedback is optional and tied to an owned, confirmed order."""
from test_secure_flows import account, client, checkout
import secure_backend as sec


def test_rating_owner_eligibility_and_retry():
    buyer, _ = account()
    other, _ = account('other@example.com', phone='9898989898')
    order = checkout(buyer).json()['order']
    payload = dict(checkout_rating=True, ticket_or_order_id=order['id'], csat_score=4)
    path = '/portal/surveys'
    assert client.post(path, json=payload).status_code == 401
    assert client.post(path, headers=other, json=payload).status_code == 404
    for score in (0, 6):
        assert client.post(path, headers=buyer, json={**payload,'csat_score':score}).status_code == 422
    saved = client.post(path, headers=buyer, json=payload).json()['survey']
    assert saved['csat_score'] == 4 and saved.get('nps_score') is None
    assert client.post(path, headers=buyer, json=payload).json()['survey'] == saved
    with sec.read_transaction(maintain=False) as state:
        assert len(state['surveys']) == 1
    # The independent full survey still collects an explicit recommendation.
    payload.pop('checkout_rating')
    assert client.post(path, headers=buyer, json=payload).status_code == 422
    assert client.post(path, headers=buyer, json={**payload,'nps_score':0}).status_code == 200


def test_pending_online_payment_cannot_be_rated():
    buyer, _ = account()
    order = checkout(buyer).json()['order']
    payload = dict(checkout_rating=True, ticket_or_order_id=order['id'], csat_score=5)
    with sec.transaction() as state:
        state['orders'][order['id']].update(payment_method='Online', payment_status='pending')
    assert client.post('/portal/surveys', headers=buyer, json=payload).status_code == 409
    with sec.transaction() as state:
        state['orders'][order['id']]['payment_status'] = 'paid'
    assert client.post('/portal/surveys', headers=buyer, json=payload).status_code == 200
