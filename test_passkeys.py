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

def test_passkey_registration_login_requires_otp_and_consumes_challenge(browser):
    start=browser.post('/auth/signup',json={'email':'passkey@example.com','phone':'9876543210','password':'CorrectAccountPassword123!','full_name':'Test Buyer','address':'Kochi Kerala','portal':'customer'})
    assert start.status_code==200,start.text
    ch=start.json()['challenge_id'];otp_for(ch)
    session=browser.post('/auth/verify-otp',json={'challenge_id':ch,'otp':'123456'})
    assert session.status_code==200,session.text
    auth={'X-FMV-Session':session.json()['session_id']}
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
    body={'challenge_id':login.json()['challenge_id'],'credential':assertion}
    answer=browser.post('/auth/passkey/login/finish',json=body);assert answer.status_code==200,answer.text
    assert answer.json()['otp_required'] and 'session_id' not in answer.json() and 'access_token' not in answer.json()
    assert browser.post('/auth/passkey/login/finish',json=body).status_code==400
    otp=answer.json()['challenge_id'];otp_for(otp)
    logged=browser.post('/auth/verify-otp',json={'challenge_id':otp,'otp':'123456'});assert logged.status_code==200,logged.text
    assert logged.json()['user']['email']=='passkey@example.com'
    auth={'X-FMV-Session':logged.json()['session_id']}
    assert browser.delete('/auth/passkey/all',headers=auth).status_code==200
    with sec.read_transaction(maintain=False) as s:assert not s['customer_passkeys']

def test_passkey_wrong_origin_and_disabled(browser,monkeypatch):
    assert browser.post('/auth/passkey/register/options').status_code==401
    assert browser.post('/auth/passkey/login/options',headers={'Origin':'https://evil.example'}).status_code==403
    monkeypatch.setenv('FMV_CUSTOMER_PASSKEYS','false')
    assert browser.get('/auth/passkey/status').json()=={'enabled':False}
    assert browser.post('/auth/passkey/login/options').status_code==404
