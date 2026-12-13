"""Customer passkeys with verified direct sessions; password sign-in still requires email OTP."""
import json
import os
import time
import secrets
import base64
import hashlib
from fastapi import Request, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
import secure_backend as c
from webauthn import generate_registration_options, generate_authentication_options, verify_registration_response, verify_authentication_response, options_to_json
from webauthn.helpers.structs import AuthenticatorSelectionCriteria, AuthenticatorAttachment, ResidentKeyRequirement, UserVerificationRequirement, PublicKeyCredentialDescriptor

ORIGIN='https://customer.firstmilkventure.com'
RP_ID='customer.firstmilkventure.com'
TTL=120
ENROLLMENT_WINDOW=300
def enabled():
    return os.getenv('FMV_CUSTOMER_PASSKEYS','').lower()=='true'
def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')
def raw(value):
    return base64.urlsafe_b64decode(value+'='*(-len(value)%4))
def handle(user):
    return hashlib.sha256(('fmv-customer-passkey:'+user['id']).encode()).digest()
def valid_request(request):
    c.require(enabled(),'Passkeys are not enabled.',404)
    c.require(request.headers.get('origin')==ORIGIN and request.headers.get('x-fmv-portal')=='customer','Use the secure customer website.',403)
    ip=request.client.host if request.client else 'unknown'
    c.rate_limit('passkey:'+ip,30,300)
def can_enroll(session):
    return (session.get('auth_method','otp')=='otp' and
            session['expires']-time.time()>=c.SESSION_SECONDS-ENROLLMENT_WINDOW)

def fresh(s,request):
    u,sid=c.actor(s,request,'customer')
    c.require(can_enroll(s['sessions'][sid]),'Sign in again with your password and email code to enable Face ID.',403)
    return u,sid
def credentials(s):
    return s.setdefault('customer_passkeys',{})
def challenges(s):
    return s.setdefault('customer_passkey_challenges',{})
def remember(s,purpose,options,**binding):
    store=challenges(s)
    for key in list(store):
        if store[key]['expires']<=time.time():del store[key]
    c.require(len(store)<2000,'Too many pending requests. Try again shortly.',429)
    ident=secrets.token_urlsafe(24)
    store[ident]=dict(purpose=purpose,challenge=b64(options.challenge),expires=time.time()+TTL,**binding)
    return {'challenge_id':ident,'options':json.loads(options_to_json(options))}
def consume(s,ident,purpose,**binding):
    item=challenges(s).get(ident)
    c.require(item and item['purpose']==purpose and item['expires']>time.time() and all(item.get(k)==v for k,v in binding.items()),'Verification expired. Try again.',400)
    del challenges(s)[ident]
    return item
def check_otp_binding(s,ch):
    u=s['users'].get('customer:'+ch['email'])
    record=credentials(s).get(ch['passkey_credential'])
    c.require(enabled() and u and record and record['owner']==u['id'] and record['version']==u.get('token_version',0)==ch['passkey_version'],'Passkey changed. Start sign-in again.',401)
class Finish(BaseModel):
    challenge_id:str=Field(min_length=20,max_length=80)
    credential:dict
    direct_session:bool=False

class ChangePassword(BaseModel):
    current_password:str=Field(min_length=1,max_length=128)
    new_password:str=Field(min_length=10,max_length=128)
def install_passkeys(app):
    @app.get('/auth/passkey/status')
    def status(request:Request):
        if enabled() and request.headers.get('origin')==ORIGIN and request.headers.get('x-fmv-portal')=='customer':
            return {'enabled':True,'direct_session':True}
        return {'enabled':False}
    @app.get('/auth/passkey/account')
    def account_status(request:Request):
        valid_request(request)
        with c.read_transaction(maintain=False) as s:
            u,sid=c.actor(s,request,'customer')
            active=any(v['owner']==u['id'] and v['version']==u.get('token_version',0) for v in credentials(s).values())
            return {'active':active,'can_enroll':can_enroll(s['sessions'][sid])}
    @app.post('/auth/passkey/register/options')
    def registration_options(request:Request):
        valid_request(request)
        with c.transaction() as s:
            u,sid=fresh(s,request)
            existing=[v for v in credentials(s).values() if v['owner']==u['id'] and v['version']==u.get('token_version',0)]
            c.require(len(existing)<5,'Remove an old passkey before adding another.',409)
            opts=generate_registration_options(rp_id=RP_ID,rp_name='First Milk Venture',user_id=handle(u),user_name=u['email'],user_display_name=u['full_name'],timeout=60000,
                authenticator_selection=AuthenticatorSelectionCriteria(authenticator_attachment=AuthenticatorAttachment.PLATFORM,resident_key=ResidentKeyRequirement.REQUIRED,user_verification=UserVerificationRequirement.REQUIRED),
                exclude_credentials=[PublicKeyCredentialDescriptor(id=raw(v['id'])) for v in existing])
            return remember(s,'register',opts,owner=u['id'],sid=sid,version=u.get('token_version',0))
    @app.post('/auth/passkey/register/finish')
    def registration_finish(request:Request,body:Finish):
        valid_request(request)
        with c.transaction() as s:
            u,sid=fresh(s,request)
            ch=consume(s,body.challenge_id,'register',owner=u['id'],sid=sid,version=u.get('token_version',0))
        # Single-use challenge is committed before checking untrusted credentials.
        try:
            verified=verify_registration_response(credential=body.credential,expected_challenge=raw(ch['challenge']),expected_rp_id=RP_ID,expected_origin=ORIGIN,require_user_verification=True)
        except Exception:
            raise HTTPException(400,'Passkey verification failed. Try again.')
        cid=b64(verified.credential_id)
        with c.transaction() as s:
            u,sid=fresh(s,request)
            c.require(u['id']==ch['owner'] and sid==ch['sid'] and u.get('token_version',0)==ch['version'],'Account changed. Try again.',409)
            store=credentials(s)
            c.require(cid not in store,'This passkey is already registered.',409)
            c.require(sum(v['owner']==u['id'] and v['version']==ch['version'] for v in store.values())<5,'Remove an old passkey first.',409)
            store[cid]={'id':cid,'owner':u['id'],'email':u['email'],'version':ch['version'],'key':b64(verified.credential_public_key),'count':verified.sign_count}
            c.audit(s,u['email'],'CUSTOMER_PASSKEY_ADDED')
        return {'message':'Device passkey registered.'}
    @app.post('/auth/passkey/login/options')
    def login_options(request:Request):
        valid_request(request)
        with c.transaction() as s:
            opts=generate_authentication_options(rp_id=RP_ID,timeout=60000,user_verification=UserVerificationRequirement.REQUIRED)
            return remember(s,'login',opts)
    @app.post('/auth/passkey/login/finish')
    def login_finish(request:Request,body:Finish):
        valid_request(request)
        cid=body.credential.get('id')
        c.require(isinstance(cid,str) and 0<len(cid)<=2048,'Passkey verification failed.',400)
        with c.transaction() as s:
            ch=consume(s,body.challenge_id,'login')
            record=dict(credentials(s).get(cid,{}))
            user=dict(s['users'].get('customer:'+record.get('email',''),{}))
        c.require(record and user and user['approved'] and user['id']==record['owner'] and user.get('token_version',0)==record['version'],'Passkey verification failed. Use password and email OTP.',401)
        try:
            c.require(body.credential.get('response',{}).get('userHandle')==b64(handle(user)),'Passkey verification failed.',400)
            verified=verify_authentication_response(credential=body.credential,expected_challenge=raw(ch['challenge']),expected_rp_id=RP_ID,expected_origin=ORIGIN,credential_public_key=raw(record['key']),credential_current_sign_count=record['count'],require_user_verification=True)
        except Exception:
            raise HTTPException(400,'Passkey verification failed. Try again.')
        c.require(b64(verified.credential_id)==cid,'Passkey verification failed.',400)
        c.rate_limit('passkey-email:'+hashlib.sha256(user['email'].encode()).hexdigest(),5,300)
        with c.transaction() as s:
            live=s['users'].get('customer:'+user['email'])
            c.require(live and live['approved'] and live['id']==record['owner'] and live.get('token_version',0)==record['version'] and credentials(s).get(cid)==record,'Account changed. Start again.',409)
            credentials(s)[cid]['count']=verified.new_sign_count
            c.audit(s,live['email'],'CUSTOMER_PASSKEY_VERIFIED')
            if body.direct_session:
                data=c.session(s,live,browser=True)
                s['sessions'][data['session_id']]['auth_method']='passkey'
                token=data.pop('access_token');data.pop('token_type')
                data.update(message='Device verification successful.',otp_required=False)
                response=JSONResponse(data)
                response.set_cookie(c.cookie_name('customer',data['session_id']),token,max_age=c.SESSION_SECONDS,path='/',secure=True,httponly=True,samesite='strict')
                return response
        # Send email outside the state transaction, then recheck account/credential.
        with c.read_transaction(maintain=False) as snapshot:
            live=snapshot['users'].get('customer:'+user['email'])
            c.require(live and live['approved'] and live['id']==record['owner'] and live.get('token_version',0)==record['version'] and cid in credentials(snapshot),'Account changed. Start again.',409)
            result=c.issue_challenge(snapshot,live,'signin')
            prepared=snapshot['challenges'][result['challenge_id']]
            prepared.update(browser_portal='customer',passkey_credential=cid,passkey_version=record['version'])
        with c.transaction() as s:
            check_otp_binding(s,prepared)
            for key in list(s['challenges']):
                old=s['challenges'][key]
                if old['expires']<time.time() or (old['email']==prepared['email'] and old['portal']=='customer'):del s['challenges'][key]
            s['challenges'][result['challenge_id']]=prepared
        return result
    @app.delete('/auth/passkey/all')
    def revoke(request:Request):
        valid_request(request)
        with c.transaction() as s:
            u,sid=c.actor(s,request,'customer')
            store=credentials(s)
            for key in list(store):
                if store[key]['owner']==u['id']:del store[key]
            for key in list(challenges(s)):
                if challenges(s)[key].get('owner')==u['id']:del challenges(s)[key]
            for key in list(s['challenges']):
                ch=s['challenges'][key]
                if ch.get('passkey_credential') and ch['email']==u['email'] and ch['portal']=='customer':del s['challenges'][key]
            for key in list(s['sessions']):
                other=s['sessions'][key]
                if key!=sid and other['portal']=='customer' and other['email']==u['email'] and other.get('auth_method')=='passkey':del s['sessions'][key]
            c.audit(s,u['email'],'CUSTOMER_PASSKEYS_REVOKED')
        return {'message':'All account passkeys removed.'}

    @app.post('/auth/password/change')
    def change_password(request:Request,body:ChangePassword):
        # This remains available even when passkey enrollment is disabled.
        with c.read_transaction(maintain=False) as s:
            u,sid=c.actor(s,request,'customer')
            owner=u['id'];email=u['email'];previous=u['password_hash'];version=u.get('token_version',0)
        c.rate_limit('change-password:'+hashlib.sha256(owner.encode()).hexdigest(),5,300)
        c.require(c.password_ok(body.current_password,previous),'Current password is incorrect.',400)
        c.valid_password(body.new_password)
        c.require(not c.password_ok(body.new_password,previous),'Choose a different new password.',400)
        replacement=c.password_hash(body.new_password)
        with c.transaction() as s:
            u,live_sid=c.actor(s,request,'customer')
            c.require(live_sid==sid and u['id']==owner and u['password_hash']==previous and u.get('token_version',0)==version,'Account changed. Sign in again.',409)
            u['password_hash']=replacement;u['token_version']=version+1
            for key in list(s['sessions']):
                item=s['sessions'][key]
                if item['portal']=='customer' and item['email']==email:del s['sessions'][key]
            for key in list(s['challenges']):
                item=s['challenges'][key]
                if item['portal']=='customer' and item['email']==email:del s['challenges'][key]
            for key in list(credentials(s)):
                if credentials(s)[key]['owner']==owner:del credentials(s)[key]
            for key in list(challenges(s)):
                if challenges(s)[key].get('owner')==owner:del challenges(s)[key]
            c.audit(s,email,'CUSTOMER_PASSWORD_CHANGED')
        response=JSONResponse({'message':'Password changed. Sign in with your new password and email OTP. Device passkeys were removed.'})
        if request.headers.get('x-fmv-portal')=='customer':
            response.delete_cookie(c.cookie_name('customer',sid),path='/',secure=True,httponly=True,samesite='strict')
        return response
