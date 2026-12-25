"""Optional local Windows Hello/passkey verification. No biometric data is collected."""
import base64
import hashlib
import json
import threading
from config import SecretStore
from core.guardian_challenge import Challenges

RP_ID = 'localhost'
KEY = 'guardian_local_passkey_v1'
challenges = Challenges()
lock = threading.Lock()


def library():
    try:
        import webauthn
        from webauthn.helpers import structs
        return webauthn, structs
    except ImportError as exc:
        raise ValueError('Windows Hello support needs the optional webauthn package. See GUARDIAN-RELEASE.md.') from exc


def binding(session_id=''):
    password_hash = SecretStore.get('admin_password_hash') or ''
    return hashlib.sha256((password_hash + '\n' + session_id).encode()).hexdigest()


def _b64(data):
    return base64.urlsafe_b64encode(data).decode('ascii').rstrip('=')


def _unb64(data):
    return base64.urlsafe_b64decode(data + '=' * (-len(data) % 4))


def record():
    raw = SecretStore.get(KEY)
    if not raw:
        return None
    try:
        value = json.loads(raw)
        if value['owner'] != binding():
            return None
        return value
    except (KeyError, ValueError, TypeError):
        return None


def status():
    try:
        library()
        available = True
    except ValueError:
        available = False
    return {'available': available, 'enrolled': record() is not None, 'rp_id': RP_ID}


def begin_registration(sid):
    wa, st = library()
    if record():
        raise ValueError('A credential is already enrolled. Remove it first if replacement is needed.')
    options = wa.generate_registration_options(rp_id=RP_ID, rp_name='PATRIK Guardian', user_name='patrik-owner', user_display_name='PATRIK owner', authenticator_selection=st.AuthenticatorSelectionCriteria(authenticator_attachment=st.AuthenticatorAttachment.PLATFORM, user_verification=st.UserVerificationRequirement.REQUIRED), timeout=60000)
    return {'ok': True, 'options': json.loads(wa.options_to_json(options)), 'ticket': challenges.issue('register', binding(sid), options.challenge)}


def finish_registration(sid, ticket, credential, origin):
    wa, _ = library()
    with lock:
        challenge = challenges.consume(ticket, 'register', binding(sid))
        if record():
            raise ValueError('A credential is already enrolled.')
        try:
            v = wa.verify_registration_response(credential=credential, expected_challenge=challenge, expected_origin=origin, expected_rp_id=RP_ID, require_user_verification=True)
        except Exception as exc:
            raise ValueError('Credential verification failed. Try again.') from exc
        stored = {'id': _b64(v.credential_id), 'key': _b64(v.credential_public_key), 'count': v.sign_count, 'owner': binding()}
        if not SecretStore.set(KEY, json.dumps(stored)):
            raise ValueError('Could not save the public credential securely.')
    return {'ok': True, 'enrolled': True}


def begin_authentication():
    wa, st = library()
    r = record()
    if not r:
        raise ValueError('No Windows Hello credential enrolled.')
    options = wa.generate_authentication_options(rp_id=RP_ID, allow_credentials=[st.PublicKeyCredentialDescriptor(id=_unb64(r['id']))], user_verification=st.UserVerificationRequirement.REQUIRED, timeout=60000)
    return {'ok': True, 'options': json.loads(wa.options_to_json(options)), 'ticket': challenges.issue('login', binding(), options.challenge)}


def finish_authentication(ticket, credential, origin):
    wa, _ = library()
    with lock:
        challenge = challenges.consume(ticket, 'login', binding())
        r = record()
        if not r or not isinstance(credential, dict) or credential.get('id') != r['id']:
            raise ValueError('Credential not recognized.')
        try:
            v = wa.verify_authentication_response(credential=credential, expected_challenge=challenge, expected_origin=origin, expected_rp_id=RP_ID, credential_public_key=_unb64(r['key']), credential_current_sign_count=r['count'], require_user_verification=True)
        except Exception as exc:
            raise ValueError('Windows Hello verification failed. Use password recovery if needed.') from exc
        r['count'] = v.new_sign_count
        if not SecretStore.set(KEY, json.dumps(r)):
            raise ValueError('Could not update credential securely.')
    return True


def remove():
    with lock:
        SecretStore.delete(KEY)
        if SecretStore.get(KEY):
            raise ValueError('Credential could not be removed.')
    return {'ok': True, 'enrolled': False}
