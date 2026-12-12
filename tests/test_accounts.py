"""Accounts, isolation and budgets.

These tests are about a promise, not a UI: one account must not be able to see,
read or spend another account's work. The double below stands in for the engine
so the whole HTTP path runs without a GPU.
"""
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from edgeai.accounts import AccountError, Accounts
from edgeai.config import Settings
from edgeai.engine import TryOnResult
from edgeai.limits import Limited, RateLimiter
from edgeai.server import create_app

TOKEN = 'operator-token-for-tests-1234'
AUTH = {'Authorization': 'Bearer ' + TOKEN}


class QuietEngine:
    pipeline = None

    def make_mask(self, person, category, **kwargs):
        return Image.new('L', person.size, 255), person

    def generate(self, person, garment, mask, progress, **kwargs):
        progress('generating')
        return TryOnResult(person, mask, person, {'unit_test': True})


def build(tmp_path, **overrides):
    settings = Settings(model_dir=tmp_path / 'models', data_dir=tmp_path / 'data',
                        **overrides)
    return create_app(settings, TOKEN, QuietEngine())


@pytest.fixture
def app(tmp_path):
    return build(tmp_path)


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


def png(colour='white', size=(80, 120)):
    buffer = BytesIO()
    Image.new('RGB', size, colour).save(buffer, format='PNG')
    return buffer.getvalue()


def signup(client, email='ada@example.com', password='correct horse battery'):
    response = client.post('/api/auth/register',
                           json={'email': email, 'password': password, 'name': 'Ada'})
    assert response.status_code == 201, response.text
    body = response.json()
    return {'Authorization': 'Bearer ' + body['token']}, body['user']


def upload(client, headers, colour='white'):
    response = client.post('/api/assets', headers=headers,
                           files={'file': ('x.png', png(colour), 'image/png')})
    assert response.status_code == 200, response.text
    return response.json()['id']


# ── passwords and session tokens ────────────────────────────────────────

def test_passwords_are_never_stored_in_the_clear(tmp_path):
    accounts = Accounts(tmp_path / 'users.db')
    accounts.register('ada@example.com', 'correct horse battery')
    row = accounts.conn.execute("SELECT password_hash FROM users").fetchone()
    assert 'correct horse battery' not in row['password_hash']
    assert row['password_hash'].startswith('scrypt$')
    # The same password hashed twice must differ: the salt is per user.
    first = accounts._user('ada@example.com')['password_hash']
    accounts.register('bob@example.com', 'correct horse battery')
    second = accounts._user('bob@example.com')['password_hash']
    assert first != second


def test_session_token_is_stored_only_as_a_digest(tmp_path):
    accounts = Accounts(tmp_path / 'users.db')
    issued = accounts.register('ada@example.com', 'correct horse battery')
    token = issued['token']
    stored = [r[0] for r in accounts.conn.execute("SELECT token_hash FROM sessions")]
    assert token not in stored
    assert len(stored) == 1 and len(stored[0]) == 64
    assert accounts.authenticate(token)['email'] == 'ada@example.com'
    assert accounts.authenticate(token[:-1] + ('a' if token[-1] != 'a' else 'b')) is None


def test_login_refuses_bad_credentials_without_revealing_which_part_failed(tmp_path):
    accounts = Accounts(tmp_path / 'users.db')
    accounts.register('ada@example.com', 'correct horse battery')
    with pytest.raises(AccountError) as missing:
        accounts.login('nobody@example.com', 'correct horse battery')
    with pytest.raises(AccountError) as wrong:
        accounts.login('ada@example.com', 'wrong horse battery')
    assert str(missing.value) == str(wrong.value)


def test_short_passwords_and_bad_emails_are_refused(tmp_path):
    accounts = Accounts(tmp_path / 'users.db')
    with pytest.raises(AccountError):
        accounts.register('ada@example.com', 'short')
    with pytest.raises(AccountError):
        accounts.register('not-an-email', 'correct horse battery')
    assert accounts.count() == 0


def test_duplicate_address_is_refused_case_insensitively(tmp_path):
    accounts = Accounts(tmp_path / 'users.db')
    accounts.register('ada@example.com', 'correct horse battery')
    with pytest.raises(AccountError):
        accounts.register('ADA@example.com', 'different password here')
    assert accounts.count() == 1


def test_logout_and_password_change_revoke_sessions(tmp_path):
    accounts = Accounts(tmp_path / 'users.db')
    first = accounts.register('ada@example.com', 'correct horse battery')
    second = accounts.login('ada@example.com', 'correct horse battery')['token']
    assert accounts.authenticate(first['token']) is not None
    assert accounts.logout(first['token']) is True
    assert accounts.authenticate(first['token']) is None
    assert accounts.authenticate(second) is not None
    accounts.change_password(first['user']['id'], 'correct horse battery',
                             'a brand new passphrase')
    assert accounts.authenticate(second) is None
    assert accounts.login('ada@example.com', 'a brand new passphrase')['token']


def test_expired_sessions_stop_working(tmp_path):
    accounts = Accounts(tmp_path / 'users.db')
    token = accounts.register('ada@example.com', 'correct horse battery')['token']
    accounts.conn.execute("UPDATE sessions SET expires_at = 0")
    accounts.conn.commit()
    assert accounts.authenticate(token) is None


# ── HTTP surface ────────────────────────────────────────────────────────

def test_register_login_me_and_logout(client):
    headers, user = signup(client)
    me = client.get('/api/auth/me', headers=headers)
    assert me.status_code == 200
    assert me.json()['kind'] == 'user' and me.json()['email'] == 'ada@example.com'
    assert me.json()['remaining']['render'] == 40

    again = client.post('/api/auth/login',
                        json={'email': 'ada@example.com',
                              'password': 'correct horse battery'})
    assert again.status_code == 200
    assert again.json()['user']['id'] == user['id']

    assert client.post('/api/auth/logout', headers=headers).status_code == 200
    assert client.get('/api/auth/me', headers=headers).status_code == 401

    # The operator token is untouched by a user's logout.
    assert client.get('/api/auth/me', headers=AUTH).json()['kind'] == 'operator'


def test_login_answer_is_generic_for_unknown_addresses(client):
    signup(client)
    unknown = client.post('/api/auth/login',
                          json={'email': 'nobody@example.com', 'password': 'whatever it is'})
    wrong = client.post('/api/auth/login',
                        json={'email': 'ada@example.com', 'password': 'whatever it is'})
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json()['detail'] == wrong.json()['detail']


def test_sign_up_can_be_closed(tmp_path):
    app = build(tmp_path, allow_signup=False)
    with TestClient(app) as client:
        response = client.post('/api/auth/register',
                               json={'email': 'ada@example.com',
                                     'password': 'correct horse battery'})
        assert response.status_code == 403
        assert 'pairing token' in response.json()['detail']


def test_two_accounts_cannot_read_each_others_assets(client):
    ada, _ = signup(client, 'ada@example.com')
    bob, _ = signup(client, 'bob@example.com')
    ada_asset = upload(client, ada, 'red')

    assert client.get(f'/api/assets/{ada_asset}', headers=ada).status_code == 200
    # Same key, different account: the key is simply not there.
    assert client.get(f'/api/assets/{ada_asset}', headers=bob).status_code == 404
    # The operator keeps its own flat directory and its own files.
    assert client.get(f'/api/assets/{ada_asset}', headers=AUTH).status_code == 404

    # A render cannot be started pointing at another account's upload either.
    job = client.post('/api/jobs', headers=bob,
                      json={'person': ada_asset, 'garment': ada_asset})
    assert job.status_code == 404


def test_jobs_are_scoped_to_their_owner(client):
    ada, _ = signup(client, 'ada@example.com')
    bob, _ = signup(client, 'bob@example.com')
    person = upload(client, ada)
    garment = upload(client, ada)

    response = client.post('/api/jobs', headers=ada,
                           json={'person': person, 'garment': garment})
    assert response.status_code == 202
    job_id = response.json()['id']
    client.app.state.worker.pending.join()

    assert client.get(f'/api/jobs/{job_id}', headers=ada).status_code == 200
    # Not "forbidden": another account's job must not even be confirmed to exist.
    assert client.get(f'/api/jobs/{job_id}', headers=bob).status_code == 404
    assert client.delete(f'/api/jobs/{job_id}', headers=bob).status_code == 404


def test_favourites_and_looks_are_per_account(client):
    ada, ada_user = signup(client, 'ada@example.com')
    bob, _ = signup(client, 'bob@example.com')

    # Give the catalogue one product to point at.
    from clothing_pipeline.database.models import Product
    catalog = client.app.state.catalog
    images = catalog.pipeline.image_dir
    images.mkdir(parents=True, exist_ok=True)
    shot = images / 'linen.png'
    Image.new('RGB', (120, 160), (110, 120, 130)).save(shot)
    product_id = catalog.pipeline.db.insert_product(Product(
        source='test', source_url='https://example.com/p/1', title='Linen shirt',
        brand='Test', price=1000, currency='INR', category='shirt',
        image_path=str(shot.resolve())))

    assert client.post(f'/api/catalog/products/{product_id}/favourite',
                       headers=ada).json()['favourite'] is True
    assert [p['id'] for p in client.get('/api/catalog/favourites',
                                        headers=ada).json()['products']] == [product_id]
    assert client.get('/api/catalog/favourites', headers=bob).json()['products'] == []
    # The operator sees its own namespace, which is where pre-account rows live.
    assert client.get('/api/catalog/favourites', headers=AUTH).json()['products'] == []

    look = client.post('/api/looks', headers=ada, json={'name': 'Wedding guest'})
    assert look.status_code == 201
    assert [item['name'] for item in client.get('/api/looks', headers=ada).json()['looks']] \
        == ['Wedding guest']
    assert client.get('/api/looks', headers=bob).json()['looks'] == []
    assert client.delete(f"/api/looks/{look.json()['id']}", headers=bob).status_code == 404
    assert client.delete(f"/api/looks/{look.json()['id']}", headers=ada).status_code == 200


def test_clearing_a_session_leaves_the_other_account_alone(client):
    ada, _ = signup(client, 'ada@example.com')
    bob, _ = signup(client, 'bob@example.com')
    ada_asset = upload(client, ada)
    bob_asset = upload(client, bob)

    assert client.delete('/api/session', headers=ada).status_code == 200
    assert client.get(f'/api/assets/{ada_asset}', headers=ada).status_code == 404
    assert client.get(f'/api/assets/{bob_asset}', headers=bob).status_code == 200


def test_render_budget_is_per_account_and_resets(tmp_path):
    app = build(tmp_path, hourly_limits={'render': 2})
    with TestClient(app) as client:
        ada, _ = signup(client, 'ada@example.com')
        bob, _ = signup(client, 'bob@example.com')
        person = upload(client, ada)
        garment = upload(client, ada)

        for _ in range(2):
            assert client.post('/api/jobs', headers=ada,
                               json={'person': person, 'garment': garment}).status_code == 202
            client.app.state.worker.pending.join()

        limited = client.post('/api/jobs', headers=ada,
                              json={'person': person, 'garment': garment})
        assert limited.status_code == 429
        assert int(limited.headers['Retry-After']) >= 1
        # A different account has its own budget, and the operator is exempt.
        assert client.post('/api/jobs', headers=bob,
                           json={'person': upload(client, bob),
                                 'garment': upload(client, bob)}).status_code == 202
        client.app.state.worker.pending.join()
        assert client.post('/api/jobs', headers=AUTH,
                           json={'person': upload(client, AUTH),
                                 'garment': upload(client, AUTH)}).status_code == 202
        client.app.state.worker.pending.join()


def test_credential_attempts_are_bounded_even_with_limits_off():
    limiter = RateLimiter({})
    for _ in range(30):
        limiter.check('ip:127.0.0.1', 'credential')
    with pytest.raises(Limited):
        limiter.check('ip:127.0.0.1', 'credential')
    # Another address is unaffected.
    limiter.check('ip:10.0.0.2', 'credential')


def test_bucket_refills_over_time():
    bucket_limiter = RateLimiter({'render': 3600})
    bucket_limiter.buckets[('ada', 'render')] = __import__(
        'edgeai.limits', fromlist=['Bucket']).Bucket(1, 3600 / 3600.0)
    bucket_limiter.check('ada', 'render')
    with pytest.raises(Limited):
        bucket_limiter.check('ada', 'render')
    bucket = bucket_limiter.buckets[('ada', 'render')]
    # Pretend a second has passed.
    bucket.updated -= 1.0
    bucket_limiter.check('ada', 'render')