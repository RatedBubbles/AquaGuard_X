import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from unittest.mock import MagicMock, Mock

import pytest

import storage as storage_module
from storage import Storage, diagnosis_cache_key, diagnosis_request_hash, model_version


def rds_env():
    return {
        'AGX_RDS_HOST': 'rds-placeholder',
        'AGX_RDS_USER': 'user-placeholder',
        'AGX_RDS_PASSWORD': 'password-placeholder',
        'AGX_RDS_DATABASE': 'database-placeholder',
    }


def mysql_double():
    connection = MagicMock()
    cursor = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    return connection, cursor


def diagnosis_result(version=1):
    return {'fusion': {'model': {'version': version}, 'candidates': []}}


def test_unconfigured_noop_does_not_import_drivers(monkeypatch):
    load = Mock()
    monkeypatch.setattr(storage_module.importlib, 'import_module', load)
    store = Storage(environ={})

    assert store.save_diagnosis(54, {'A': 1.0}, [], 'high') is False
    assert store.save_disposal('api_dispatch', 54, {'A': 1.0}, [], 'high', 'B',
                               '离线', None, 'report', [], None) is False
    assert store.get_diagnosis(54, {'A': 1.0}) is None
    assert store.set_diagnosis(54, {'A': 1.0}, diagnosis_result()) is False
    load.assert_not_called()


def test_partial_rds_configuration_warns_without_connection(monkeypatch, caplog):
    load = Mock()
    monkeypatch.setattr(storage_module.importlib, 'import_module', load)
    with caplog.at_level(logging.WARNING):
        store = Storage(environ={'AGX_RDS_HOST': 'partial-host'})

    assert store.save_diagnosis(54, {'A': 1.0}, [], None) is False
    load.assert_not_called()
    assert 'RDS configuration disabled: ValueError' in caplog.text
    assert 'partial-host' not in caplog.text


@pytest.mark.parametrize('env', [
    {'AGX_REDIS_HOST': 'redis-placeholder', 'AGX_REDIS_PORT': 'invalid'},
    {'AGX_REDIS_HOST': 'redis-placeholder', 'AGX_REDIS_TIMEOUT': '0'},
    {'AGX_REDIS_HOST': 'redis-placeholder', 'AGX_REDIS_TTL_SECONDS': 'invalid'},
])
def test_invalid_redis_configuration_disables_cache(env, caplog):
    with caplog.at_level(logging.WARNING):
        store = Storage(environ=env)
    assert store.get_diagnosis(54, {'A': 1.0}) is None
    assert 'disabled: ValueError' in caplog.text


def test_cache_key_is_stable_and_input_sensitive():
    first = diagnosis_cache_key(54, {'B': 1.5, 'A': -2.0})
    reordered = diagnosis_cache_key('54.0', {'A': -2.0, 'B': 1.5})
    other_head = diagnosis_cache_key(55, {'A': -2.0, 'B': 1.5})
    other_delta = diagnosis_cache_key(54, {'A': -2.1, 'B': 1.5})

    assert first == reordered
    assert first != other_head
    assert first != other_delta
    assert first.startswith('agx:diagnose:v1:54:')
    assert len(first.rsplit(':', 1)[1]) == 64


def test_request_hash_is_stable_and_separate_from_cache_hash():
    first = diagnosis_request_hash(54, {'B': 1.5, 'A': -2.0})
    reordered = diagnosis_request_hash(54.0, {'A': -2.0, 'B': 1.5})
    canonical = json.dumps({'source_head': '54', 'deltas': {'A': -2.0, 'B': 1.5}},
                           ensure_ascii=False, sort_keys=True, separators=(',', ':'))

    assert first == reordered
    assert first == hashlib.sha256(canonical.encode('utf-8')).hexdigest()
    assert first not in diagnosis_cache_key(54, {'A': -2.0, 'B': 1.5})


def test_model_version_uses_protocol_version(monkeypatch, tmp_path):
    path = tmp_path / 'fusion.json'
    path.write_text(json.dumps({'version': 7, 'created': 'metadata-only'}), encoding='utf-8')
    monkeypatch.setattr(storage_module, 'MODEL_PATH', path)
    assert model_version() == '7'


def test_model_version_read_failure_warns_and_returns_none(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(storage_module, 'MODEL_PATH', tmp_path / 'missing.json')
    with caplog.at_level(logging.WARNING):
        assert model_version() is None
    assert 'Fusion model version read failed: FileNotFoundError' in caplog.text


def test_diagnosis_insert_is_parameterized_utc_and_has_no_ddl(monkeypatch):
    connection, cursor = mysql_double()
    connect = Mock(return_value=connection)
    monkeypatch.setattr(storage_module, 'model_version', lambda: 'v-test')
    store = Storage(environ=rds_env(), mysql_connect=connect)
    before = datetime.now(timezone.utc).replace(tzinfo=None)

    assert store.save_diagnosis(54, {'A': -1.5}, [{'pipe': 'P12'}], 'high') is True
    after = datetime.now(timezone.utc).replace(tzinfo=None)

    sql, params = cursor.execute.call_args.args
    assert sql.startswith('INSERT INTO agx_diagnosis_records')
    assert 'CREATE TABLE' not in sql
    assert sql.count('%s') == 8
    assert str(uuid.UUID(params[0])) == params[0]
    assert before <= params[1] <= after
    assert params[1].tzinfo is None
    assert params[2:] == (
        54.0, '{"A":-1.5}', '[{"pipe":"P12"}]', 'high',
        diagnosis_request_hash(54, {'A': -1.5}), 'v-test')
    connection.commit.assert_called_once_with()
    connection.close.assert_called_once_with()
    connection.rollback.assert_not_called()


def test_disposal_insert_uses_all_schema_fields(monkeypatch):
    connection, cursor = mysql_double()
    monkeypatch.setattr(storage_module, 'model_version', lambda: 'v-test')
    store = Storage(environ=rds_env(), mysql_connect=Mock(return_value=connection))

    assert store.save_disposal('agent_dispatch', 54, {'A': -1.5}, [{'pipe': 'P12'}], 'high',
                               'B', '离线', None, '报告', [{'tool': 'localize'}], None) is True

    sql, params = cursor.execute.call_args.args
    assert sql.startswith('INSERT INTO agx_disposal_records')
    assert sql.count('%s') == 15
    assert params[2] == 'agent_dispatch'
    assert params[7:12] == ('B', '离线', None, '报告', '[{"tool":"localize"}]')
    assert params[12] is None


def test_disposal_rejects_unknown_source_without_connecting():
    connect = Mock()
    store = Storage(environ=rds_env(), mysql_connect=connect)
    assert store.save_disposal('other', 54, {}, [], None, 'B', None, None, '', [], None) is False
    connect.assert_not_called()


def test_rds_connection_failure_warns_without_credentials(caplog):
    connect = Mock(side_effect=ConnectionError('password-placeholder'))
    env = rds_env()
    store = Storage(environ=env, mysql_connect=connect)
    with caplog.at_level(logging.WARNING):
        assert store.save_diagnosis(54, {'A': 1.0}, [], None) is False
    assert 'RDS INSERT failed: ConnectionError' in caplog.text
    assert env['AGX_RDS_PASSWORD'] not in caplog.text


def test_rds_insert_failure_rolls_back_and_closes():
    connection, cursor = mysql_double()
    cursor.execute.side_effect = RuntimeError('insert failed')
    store = Storage(environ=rds_env(), mysql_connect=Mock(return_value=connection))

    assert store.save_diagnosis(54, {'A': 1.0}, [], None) is False
    connection.rollback.assert_called_once_with()
    connection.close.assert_called_once_with()
    connection.commit.assert_not_called()


def test_record_serialization_failure_does_not_connect(caplog):
    connect = Mock()
    store = Storage(environ=rds_env(), mysql_connect=connect)
    with caplog.at_level(logging.WARNING):
        assert store.save_diagnosis(54, {'A': float('nan')}, [], None) is False
    connect.assert_not_called()
    assert 'Diagnosis record serialization failed: ValueError' in caplog.text


def test_missing_drivers_degrade_to_warning(monkeypatch, caplog):
    monkeypatch.setattr(storage_module.importlib, 'import_module', Mock(side_effect=ImportError()))
    env = rds_env()
    env['AGX_REDIS_HOST'] = 'redis-placeholder'
    store = Storage(environ=env)
    with caplog.at_level(logging.WARNING):
        assert store.save_diagnosis(54, {'A': 1.0}, [], None) is False
        assert store.get_diagnosis(54, {'A': 1.0}) is None
    assert 'RDS INSERT failed: ImportError' in caplog.text
    assert 'Redis GET failed: ImportError' in caplog.text


def test_redis_setex_and_get_reuse_client_with_ttl(monkeypatch):
    client = MagicMock()
    client.get.return_value = json.dumps(diagnosis_result())
    factory = Mock(return_value=client)
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    store = Storage(environ={'AGX_REDIS_HOST': 'redis-placeholder', 'AGX_REDIS_TTL_SECONDS': '120'},
                    redis_factory=factory)
    result = diagnosis_result()

    assert store.set_diagnosis(54, {'A': 1.0}, result) is True
    key = diagnosis_cache_key(54, {'A': 1.0})
    client.setex.assert_called_once_with(key, 120, json.dumps(result, sort_keys=True, separators=(',', ':')))
    assert store.get_diagnosis(54, {'A': 1.0}) == result
    client.get.assert_called_once_with(key)
    factory.assert_called_once()


def test_redis_model_version_mismatch_deletes_cache(monkeypatch):
    client = MagicMock()
    client.get.return_value = json.dumps(diagnosis_result(version=0))
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    store = Storage(environ={'AGX_REDIS_HOST': 'redis-placeholder'}, redis_factory=Mock(return_value=client))

    assert store.get_diagnosis(54, {'A': 1.0}) is None
    client.delete.assert_called_once_with(diagnosis_cache_key(54, {'A': 1.0}))


def test_redis_corrupted_json_warns_and_deletes(monkeypatch, caplog):
    client = MagicMock()
    client.get.return_value = 'not-json'
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    store = Storage(environ={'AGX_REDIS_HOST': 'redis-placeholder'}, redis_factory=Mock(return_value=client))

    with caplog.at_level(logging.WARNING):
        assert store.get_diagnosis(54, {'A': 1.0}) is None
    assert 'Redis cached JSON decode failed: JSONDecodeError' in caplog.text
    client.delete.assert_called_once()


def test_redis_get_setex_and_delete_failures_do_not_escape(monkeypatch, caplog):
    client = MagicMock()
    client.get.side_effect = ConnectionError()
    client.setex.side_effect = TimeoutError()
    client.delete.side_effect = ConnectionError()
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    store = Storage(environ={'AGX_REDIS_HOST': 'redis-placeholder'}, redis_factory=Mock(return_value=client))

    with caplog.at_level(logging.WARNING):
        assert store.get_diagnosis(54, {'A': 1.0}) is None
        assert store.set_diagnosis(54, {'A': 1.0}, diagnosis_result()) is False
        store._delete_cache('key')
    assert 'Redis GET failed: ConnectionError' in caplog.text
    assert 'Redis SETEX failed: TimeoutError' in caplog.text
    assert 'Redis DEL failed: ConnectionError' in caplog.text


def blind_api_client():
    from fastapi.testclient import TestClient
    import app as app_module
    return app_module, TestClient(app_module.app)


def blind_payload():
    return {
        'source_head': 54.0,
        'deltas': {'A': -1.0, 'B': 0.5, 'C': 1.5, 'D': -2.0},
    }


def blind_api_result(version=1):
    return {
        'candidates': [{'pipe': 'P04', 'error': 0.1}],
        'fusion': {
            'model': {'version': version},
            'candidates': [
                {'pipe': 'P01', 'rank': 1},
                {'pipe': 'P02', 'rank': 2},
                {'pipe': 'P03', 'rank': 3},
                {'pipe': 'P04', 'rank': 4},
            ],
            'agreement': {'level': 'high'},
        },
    }


def test_diagnose_cache_hit_returns_cached_result_and_saves_record(monkeypatch):
    app_module, client = blind_api_client()
    store = MagicMock()
    result = blind_api_result()
    store.get_diagnosis.return_value = result
    diagnose = Mock()
    monkeypatch.setattr(storage_module, 'storage', store)
    monkeypatch.setattr(app_module, 'diagnose', diagnose)
    payload = blind_payload()

    response = client.post('/api/diagnose', json=payload)

    assert response.status_code == 200
    assert response.json() == result
    store.get_diagnosis.assert_called_once_with(54.0, payload['deltas'])
    diagnose.assert_not_called()
    store.set_diagnosis.assert_not_called()
    store.save_diagnosis.assert_called_once_with(
        54.0, payload['deltas'], result['fusion']['candidates'][:3], 'high')


def test_diagnose_cache_miss_computes_sets_cache_and_saves_record(monkeypatch):
    app_module, client = blind_api_client()
    store = MagicMock()
    store.get_diagnosis.return_value = None
    result = blind_api_result()
    diagnose = Mock(return_value=result)
    monkeypatch.setattr(storage_module, 'storage', store)
    monkeypatch.setattr(app_module, 'diagnose', diagnose)
    payload = blind_payload()
    sequence = MagicMock()
    sequence.attach_mock(store.get_diagnosis, 'get_cache')
    sequence.attach_mock(diagnose, 'diagnose')
    sequence.attach_mock(store.set_diagnosis, 'set_cache')
    sequence.attach_mock(store.save_diagnosis, 'save_record')

    response = client.post('/api/diagnose', json=payload)

    assert response.status_code == 200
    assert response.json() == result
    diagnose.assert_called_once_with(54.0, payload['deltas'])
    store.set_diagnosis.assert_called_once_with(54.0, payload['deltas'], result)
    store.save_diagnosis.assert_called_once_with(
        54.0, payload['deltas'], result['fusion']['candidates'][:3], 'high')
    assert [call[0] for call in sequence.mock_calls] == [
        'get_cache', 'diagnose', 'set_cache', 'save_record']


@pytest.mark.parametrize('cached', [
    'not-json',
    json.dumps(diagnosis_result(version=0)),
])
def test_diagnose_invalid_cache_recomputes_and_overwrites(monkeypatch, cached):
    app_module, client = blind_api_client()
    redis_client = MagicMock()
    redis_client.get.return_value = cached
    store = Storage(environ={'AGX_REDIS_HOST': 'redis-placeholder'},
                    redis_factory=Mock(return_value=redis_client))
    result = blind_api_result()
    diagnose = Mock(return_value=result)
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    monkeypatch.setattr(storage_module, 'storage', store)
    monkeypatch.setattr(app_module, 'diagnose', diagnose)
    payload = blind_payload()

    response = client.post('/api/diagnose', json=payload)

    key = diagnosis_cache_key(54.0, payload['deltas'])
    assert response.status_code == 200
    assert response.json() == result
    diagnose.assert_called_once_with(54.0, payload['deltas'])
    redis_client.get.assert_called_once_with(key)
    redis_client.delete.assert_called_once_with(key)
    redis_client.setex.assert_called_once_with(
        key, 3600, json.dumps(result, sort_keys=True, separators=(',', ':')))


def test_diagnose_cloud_failures_preserve_response_and_redact_secrets(monkeypatch, caplog):
    app_module, client = blind_api_client()
    env = rds_env()
    env.update({
        'AGX_REDIS_HOST': 'redis-placeholder',
        'AGX_REDIS_PASSWORD': 'redis-password-placeholder',
    })
    redis_client = MagicMock()
    redis_client.get.side_effect = ConnectionError(env['AGX_REDIS_PASSWORD'])
    redis_client.setex.side_effect = TimeoutError('socket details')
    mysql_connect = Mock(side_effect=ConnectionError(env['AGX_RDS_PASSWORD']))
    store = Storage(environ=env, mysql_connect=mysql_connect,
                    redis_factory=Mock(return_value=redis_client))
    result = blind_api_result()
    diagnose = Mock(return_value=result)
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    monkeypatch.setattr(storage_module, 'storage', store)
    monkeypatch.setattr(app_module, 'diagnose', diagnose)
    payload = blind_payload()

    with caplog.at_level(logging.WARNING):
        response = client.post('/api/diagnose', json=payload)

    assert response.status_code == 200
    assert response.json() == result
    diagnose.assert_called_once_with(54.0, payload['deltas'])
    mysql_connect.assert_called_once_with(store._rds_config)
    assert 'Redis GET failed: ConnectionError' in caplog.text
    assert 'Redis SETEX failed: TimeoutError' in caplog.text
    assert 'RDS INSERT failed: ConnectionError' in caplog.text
    assert env['AGX_RDS_PASSWORD'] not in caplog.text
    assert env['AGX_REDIS_PASSWORD'] not in caplog.text


def test_diagnose_missing_cloud_drivers_preserve_response(monkeypatch, caplog):
    app_module, client = blind_api_client()
    env = rds_env()
    env['AGX_REDIS_HOST'] = 'redis-placeholder'
    store = Storage(environ=env)
    result = blind_api_result()
    diagnose = Mock(return_value=result)
    load = Mock(side_effect=ImportError('driver details'))
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    monkeypatch.setattr(storage_module, 'storage', store)
    monkeypatch.setattr(app_module, 'diagnose', diagnose)
    monkeypatch.setattr(storage_module.importlib, 'import_module', load)
    payload = blind_payload()

    with caplog.at_level(logging.WARNING):
        response = client.post('/api/diagnose', json=payload)

    assert response.status_code == 200
    assert response.json() == result
    diagnose.assert_called_once_with(54.0, payload['deltas'])
    assert [call.args[0] for call in load.call_args_list] == ['redis', 'redis', 'pymysql']
    assert 'Redis GET failed: ImportError' in caplog.text
    assert 'Redis SETEX failed: ImportError' in caplog.text
    assert 'RDS INSERT failed: ImportError' in caplog.text


def test_diagnose_value_error_remains_400_without_cache_write_or_record(monkeypatch):
    app_module, client = blind_api_client()
    store = MagicMock()
    store.get_diagnosis.return_value = None
    diagnose = Mock(side_effect=ValueError('未知监测节点或无效压差'))
    monkeypatch.setattr(storage_module, 'storage', store)
    monkeypatch.setattr(app_module, 'diagnose', diagnose)

    response = client.post('/api/diagnose', json=blind_payload())

    assert response.status_code == 400
    assert response.json() == {'detail': '未知监测节点或无效压差'}
    store.set_diagnosis.assert_not_called()
    store.save_diagnosis.assert_not_called()