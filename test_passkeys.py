"""Exercise real WebAuthn verification using a locally generated virtual ES256 credential."""
import hashlib,json,struct
import pytest
import cbor2
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives import hashes
from fastapi.testclient import TestClient
from main import app
import secure_backend as sec
from passkeys import ORIGIN,RP_ID,b64,raw
from test_secure_flows import signup,otp_for

@pytest.fixture
def browser(monkeypatch):
    monkeypatch.setenv('FMV_CUSTOMER_PASSKEYS','true')
    return TestClient(app,base_url='https://backend.firstmilkventure.com',headers={'Origin':ORIGIN,'X-FMV-Portal':'customer'})

def client_data(kind,challenge,origin=ORIGIN):
    return json.dumps({'type':kind,'challenge':challenge,'origin':origin,'crossOrigin':False},separators=(',',':')).encode()

def test_passkey_registration_login_verifies_signature_and_creates_cookie_session_without_otp(browser,monkeypatch):
    assert browser.get('/auth/passkey/status').json()=={'enabled':True,'direct_session':True}
    assert browser.get('/auth/passkey/account').status_code==401
    start=browser.post('/auth/signup',json={'email':'passkey@example.com','phone':'9876543210','password':'CorrectAccountPassword123!','full_name':'Test Buyer','address':'Kochi Kerala','portal':'customer'})
    assert start.status_code==200,start.text
    ch=start.json()['challenge_id'];otp_for(ch)
    session=browser.post('/auth/verify-otp',json={'challenge_id':ch,'otp':'123456'})
    assert session.status_code==200,session.text
    auth={'X-FMV-Session':session.json()['session_id']}
    assert browser.get('/auth/passkey/account',headers=auth).json()=={'active':False,'can_enroll':True}
    reg=browser.post('/auth/passkey/register/options',headers=auth)
    assert reg.status_code==200,reg.text
    opts=reg.json()['options'];assert opts['authenticatorSelection']['userVerification']=='required'
    private=ec.generate_private_key(ec.SECP256R1());numbers=private.public_key().public_numbers()
    cose=cbor2.dumps({1:2,3:-7,-1:1,-2:numbers.x.to_bytes(32,'big'),-3:numbers.y.to_bytes(32,'big')})
    cid=b'fmv-virtual-passkey-credential-1234';rp=hashlib.sha256(RP_ID.encode()).digest()
    auth_data=rp+b'\x45'+struct.pack('>I',0)+bytes(16)+struct.pack('>H',len(cid))+cid+cose
    cd=client_data('webauthn.create',opts['challenge'])
    cred={'id':b64(cid),'rawId':b64(cid),'type':'public-key','response':{'clientDataJSON':b64(cd),'attestationObject':b64(cbor2.dumps({'fmt':'none','attStmt':{},'authData':auth_data}))}}
    body={'challenge_id':reg.json()['challenge_id'],'credential':cred}
    finished=browser.post('/auth/passkey/register/finish',headers=auth,json=body)
    assert finished.status_code==200,finished.text
    assert browser.post('/auth/passkey/register/finish',headers=auth,json=body).status_code==400
    assert browser.post('/auth/logout',headers=auth).status_code==200
    login=browser.post('/auth/passkey/login/options');assert login.status_code==200
    cd=client_data('webauthn.get',login.json()['options']['challenge'])
    ad=rp+b'\x05'+struct.pack('>I',1)
    sig=private.sign(ad+hashlib.sha256(cd).digest(),ec.ECDSA(hashes.SHA256()))
    assertion={'id':b64(cid),'rawId':b64(cid),'type':'public-key','response':{'clientDataJSON':b64(cd),'authenticatorData':b64(ad),'signature':b64(sig),'userHandle':opts['user']['id']}}
    body={'challenge_id':login.json()['challenge_id'],'credential':assertion,'direct_session':True}
    monkeypatch.setattr(sec,'send_code',lambda *a,**k:pytest.fail('Passkey login must not send OTP'))
    answer=browser.post('/auth/passkey/login/finish',json=body);assert answer.status_code==200,answer.text
    assert answer.json()['otp_required'] is False and 'session_id' in answer.json() and 'access_token' not in answer.json()
    assert 'HttpOnly' in answer.headers['set-cookie'] and 'Secure' in answer.headers['set-cookie']
    assert browser.post('/auth/passkey/login/finish',json=body).status_code==400
    assert answer.json()['user']['email']=='passkey@example.com'
    auth={'X-FMV-Session':answer.json()['session_id']}
    assert browser.get('/products',headers=auth).status_code==200
    assert browser.get('/auth/passkey/account',headers=auth).json()=={'active':True,'can_enroll':False}
    assert browser.post('/auth/passkey/register/options',headers=auth).status_code==403
    assert browser.delete('/auth/passkey/all',headers=auth).status_code==200
    with sec.read_transaction(maintain=False) as s:assert not s['customer_passkeys']
    assert browser.get('/auth/passkey/account',headers=auth).json()=={'active':False,'can_enroll':False}

def test_passkey_wrong_origin_and_disabled(browser,monkeypatch):
    assert browser.post('/auth/passkey/register/options').status_code==401
    assert browser.post('/auth/passkey/login/options',headers={'Origin':'https://evil.example'}).status_code==403
    monkeypatch.setenv('FMV_CUSTOMER_PASSKEYS','false')
    assert browser.get('/auth/passkey/status').json()=={'enabled':False}
    assert browser.post('/auth/passkey/login/options').status_code==404

def test_authenticated_password_change_revokes_sessions_and_passkeys(browser):
    old='CorrectAccountPassword123!'
    new='DifferentSecurePassword456!'
    start=browser.post('/auth/signup',json={'email':'change@example.com','phone':'9876543210','password':old,'full_name':'Test Buyer','address':'Kochi Kerala','portal':'customer'})
    assert start.status_code==200,start.text
    ch=start.json()['challenge_id'];otp_for(ch)
    login=browser.post('/auth/verify-otp',json={'challenge_id':ch,'otp':'123456'})
    assert login.status_code==200,login.text
    auth={'X-FMV-Session':login.json()['session_id']}
    data={'current_password':old,'new_password':new}
    assert browser.post('/auth/password/change',json=data).status_code==401
    assert browser.post('/auth/password/change',headers=auth,json={**data,'current_password':'wrong'}).status_code==400
    assert browser.post('/auth/password/change',headers=auth,json={**data,'new_password':old}).status_code==400
    with sec.transaction() as s:
        u=s['users']['customer:change@example.com']
        s.setdefault('customer_passkeys',{})['test']={'owner':u['id'],'version':0}
    changed=browser.post('/auth/password/change',headers=auth,json=data)
    assert changed.status_code==200,changed.text
    assert browser.get('/products',headers=auth).status_code==401
    with sec.read_transaction(maintain=False) as s:assert not s['customer_passkeys']
    assert browser.post('/auth/signin',json={'identifier':'change@example.com','password':old,'portal':'customer'}).status_code==401
    result=browser.post('/auth/signin',json={'identifier':'change@example.com','password':new,'portal':'customer'})
    assert result.status_code==200 and result.json()['otp_required'] and 'session_id' not in result.json()


def test_enrollment_window_rechecked_by_server(browser):
    start = browser.post('/auth/signup', json=dict(email='fresh@example.com', phone='9876543210',
                         password='CorrectAccountPassword123!', full_name='Test Buyer', address='Kochi Kerala', portal='customer'))
    cid = start.json()['challenge_id']
    login = browser.post('/auth/verify-otp', json=dict(challenge_id=cid, otp=otp_for(cid)))
    sid = login.json()['session_id']
    auth = {'X-FMV-Session': sid}
    with sec.transaction() as state:
        state['sessions'][sid]['expires'] -= 310
    assert browser.get('/auth/passkey/account', headers=auth).json() == {'active':False, 'can_enroll':False}
    assert browser.post('/auth/passkey/register/options', headers=auth).status_code == 403
