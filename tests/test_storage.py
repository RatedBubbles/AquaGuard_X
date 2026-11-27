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

DISPATCH_SCENARIO = {'fault': 'P07', 'leak_lps': 23.5, 'source_head': 60.0,
                     'sensor_count': 6, 'seed': 42}
DISPATCH_DELTAS = {'A': -3.25, 'B': 1.75, 'C': 0.5, 'D': -0.125}
DISPATCH_MODES = [
    ('offline', None, None),
    ('maas', None, 'maas-model-x'),
    ('offline', 'TimeoutError: handshake', None),
]


def dispatch_payload(start='C'):
    payload = blind_payload()
    payload['start'] = start
    return payload


def disposal_agent_result(mode='offline', fallback_reason=None):
    out = {
        'engine': '华为云 MaaS · maas-model-x' if mode == 'maas' else '离线规则模板',
        'report': '一、最可能漏点\n二、关阀分段与巡检顺序',
        'tool_trace': [
            {'tool': 'inspection_route', 'args': {'candidates': ['P01'], 'start': 'B'},
             'result': {'顺序': ['P01']}},
            {'tool': 'isolation_plan', 'args': {'pipe': 'P01'},
             'result': {'停水分段管段': ['P01', 'P02']}},
        ],
        'mode': mode,
        'maas': {'model': 'maas-model-x', 'mode': mode},
    }
    if fallback_reason is not None:
        out['fallback_reason'] = fallback_reason
    return out


def expected_agent_trace(out):
    return [{'tool': t['tool'], 'args': t['args'], 'result': t['result']}
            for t in out['tool_trace']]


def stub_api_dispatch(monkeypatch, app_module, result, agent_out):
    monkeypatch.setattr(app_module, 'diagnose', Mock(return_value=result))
    monkeypatch.setattr(app_module, 'dispatch', Mock(return_value=agent_out))
    monkeypatch.setattr(app_module, 'DemoTools', Mock())
    monkeypatch.setattr(app_module, 'tool_payload', Mock(return_value={'融合候选': []}))


def stub_agent_dispatch(monkeypatch, result, out, deltas=None):
    import agent as agent_module
    deltas = DISPATCH_DELTAS if deltas is None else deltas
    sample = Mock(return_value=(None, None, deltas))
    monkeypatch.setattr(agent_module, 'sample_scenario', sample)
    monkeypatch.setattr(agent_module, 'diagnose', Mock(return_value=result))
    monkeypatch.setattr(agent_module.disposal, 'dispatch', Mock(return_value=out))
    monkeypatch.setattr(agent_module, 'DemoTools', Mock())
    monkeypatch.setattr(agent_module, 'tool_payload', Mock(return_value={'融合候选': []}))
    monkeypatch.setattr(agent_module, 'tool_simulate', Mock(return_value={
        'closed': ['P01', 'P02'], 'boost': 0, 'raw': {'service_pct': 90.0},
        'summary': {'目标分值': 12.3}}))
    return sample


def agent_dispatch_request():
    return {'question': '', 'mode': 'dispatch', 'scenario': DISPATCH_SCENARIO}


@pytest.mark.parametrize('mode,fallback_reason,expected_model', DISPATCH_MODES)
def test_api_dispatch_saves_whitelisted_record_without_cache(monkeypatch, mode,
                                                             fallback_reason, expected_model):
    app_module, client = blind_api_client()
    store = MagicMock()
    monkeypatch.setattr(storage_module, 'storage', store)
    result = blind_api_result()
    agent_out = disposal_agent_result(mode, fallback_reason)
    stub_api_dispatch(monkeypatch, app_module, result, agent_out)
    payload = dispatch_payload()

    response = client.post('/api/dispatch', json=payload)

    assert response.status_code == 200
    assert response.json() == {
        'fusion': result['fusion'],
        'physics_candidates': result['candidates'][:3],
        'agent': agent_out,
    }
    store.save_disposal.assert_called_once_with(
        'api_dispatch', 54.0, payload['deltas'], result['fusion']['candidates'][:3], 'high',
        'C', agent_out['engine'], expected_model, agent_out['report'],
        agent_out['tool_trace'], fallback_reason)
    record = store.save_disposal.call_args.args
    assert len(record) == 11
    assert set(record[2]) == {'A', 'B', 'C', 'D'}
    assert 'fault' not in record[2] and 'leak_lps' not in record[2]
    assert record[3] == result['fusion']['candidates'][:3]
    store.get_diagnosis.assert_not_called()
    store.set_diagnosis.assert_not_called()
    store.save_diagnosis.assert_not_called()


def test_api_dispatch_rejected_requests_save_no_record(monkeypatch):
    app_module, client = blind_api_client()
    store = MagicMock()
    monkeypatch.setattr(storage_module, 'storage', store)
    stub_api_dispatch(monkeypatch, app_module, blind_api_result(), disposal_agent_result())

    bad_start = client.post('/api/dispatch', json=dispatch_payload(start='UNKNOWN'))
    assert bad_start.status_code == 400
    assert bad_start.json() == {'detail': '未知巡检出发点'}

    monkeypatch.setattr(app_module, 'diagnose',
                        Mock(side_effect=ValueError('未知监测节点或无效压差')))
    bad_diagnosis = client.post('/api/dispatch', json=dispatch_payload())
    assert bad_diagnosis.status_code == 400
    assert bad_diagnosis.json() == {'detail': '未知监测节点或无效压差'}
    store.save_disposal.assert_not_called()


def test_api_dispatch_rds_failure_preserves_response_and_skips_redis(monkeypatch, caplog):
    app_module, client = blind_api_client()
    env = rds_env()
    env['AGX_REDIS_HOST'] = 'redis-placeholder'
    env['AGX_REDIS_PASSWORD'] = 'redis-password-placeholder'
    mysql_connect = Mock(side_effect=ConnectionError(env['AGX_RDS_PASSWORD']))
    redis_factory = Mock()
    store = Storage(environ=env, mysql_connect=mysql_connect, redis_factory=redis_factory)
    result = blind_api_result()
    agent_out = disposal_agent_result()
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    monkeypatch.setattr(storage_module, 'storage', store)
    stub_api_dispatch(monkeypatch, app_module, result, agent_out)
    payload = dispatch_payload()

    with caplog.at_level(logging.WARNING):
        response = client.post('/api/dispatch', json=payload)

    assert response.status_code == 200
    assert response.json() == {
        'fusion': result['fusion'],
        'physics_candidates': result['candidates'][:3],
        'agent': agent_out,
    }
    mysql_connect.assert_called_once_with(store._rds_config)
    redis_factory.assert_not_called()
    assert 'RDS INSERT failed: ConnectionError' in caplog.text
    assert 'Redis' not in caplog.text
    assert env['AGX_RDS_PASSWORD'] not in caplog.text
    assert env['AGX_REDIS_PASSWORD'] not in caplog.text


@pytest.mark.parametrize('mode,fallback_reason,expected_model', DISPATCH_MODES)
def test_agent_dispatch_mode_saves_agent_dispatch_record(monkeypatch, mode,
                                                         fallback_reason, expected_model):
    from disposal_tools import DEFAULT_START
    app_module, client = blind_api_client()
    store = MagicMock()
    monkeypatch.setattr(storage_module, 'storage', store)
    result = blind_api_result()
    out = disposal_agent_result(mode, fallback_reason)
    sample = stub_agent_dispatch(monkeypatch, result, out)

    response = client.post('/api/agent', json=agent_dispatch_request())

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {'engine', 'model', 'fallback_reason', 'answer', 'trace',
                         'source', 'preview'}
    assert body['engine'] == out['engine']
    assert body['model'] == expected_model
    assert body['fallback_reason'] == fallback_reason
    assert body['answer'] == out['report']
    assert body['trace'] == expected_agent_trace(out)
    assert body['preview']['closed'] == ['P01', 'P02']
    store.save_disposal.assert_called_once_with(
        'agent_dispatch', 60.0, DISPATCH_DELTAS, result['fusion']['candidates'][:3], 'high',
        DEFAULT_START, out['engine'], expected_model, out['report'],
        expected_agent_trace(out), fallback_reason)
    sample.assert_called_once_with('P07', 23.5, 60.0, 6, 42)
    record = store.save_disposal.call_args.args
    assert len(record) == 11
    assert set(record[2]) == set(DISPATCH_DELTAS)
    assert 'fault' not in record[2] and 'leak_lps' not in record[2]
    assert record[3] == result['fusion']['candidates'][:3]
    store.get_diagnosis.assert_not_called()
    store.set_diagnosis.assert_not_called()
    store.save_diagnosis.assert_not_called()


def test_agent_question_text_auto_dispatch_saves_agent_dispatch_record(monkeypatch):
    from disposal_tools import DEFAULT_START
    app_module, client = blind_api_client()
    store = MagicMock()
    monkeypatch.setattr(storage_module, 'storage', store)
    out = disposal_agent_result()
    sample = stub_agent_dispatch(monkeypatch, blind_api_result(), out)

    response = client.post('/api/agent', json={
        'question': '现在怎么办，请生成处置单', 'mode': 'ask', 'scenario': DISPATCH_SCENARIO})

    assert response.status_code == 200
    assert response.json()['answer'] == out['report']
    store.save_disposal.assert_called_once()
    record = store.save_disposal.call_args.args
    assert record[0] == 'agent_dispatch'
    assert record[1] == 60.0
    assert record[2] == DISPATCH_DELTAS
    assert record[5] == DEFAULT_START
    assert record[8] == out['report']
    sample.assert_called_once_with('P07', 23.5, 60.0, 6, 42)
    store.get_diagnosis.assert_not_called()
    store.set_diagnosis.assert_not_called()


def test_agent_dispatch_rds_failure_preserves_response_and_skips_redis(monkeypatch, caplog):
    app_module, client = blind_api_client()
    env = rds_env()
    env['AGX_REDIS_HOST'] = 'redis-placeholder'
    env['AGX_REDIS_PASSWORD'] = 'redis-password-placeholder'
    mysql_connect = Mock(side_effect=ConnectionError(env['AGX_RDS_PASSWORD']))
    redis_factory = Mock()
    store = Storage(environ=env, mysql_connect=mysql_connect, redis_factory=redis_factory)
    out = disposal_agent_result('offline', 'TimeoutError: handshake')
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    monkeypatch.setattr(storage_module, 'storage', store)
    stub_agent_dispatch(monkeypatch, blind_api_result(), out)

    with caplog.at_level(logging.WARNING):
        response = client.post('/api/agent', json=agent_dispatch_request())

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {'engine', 'model', 'fallback_reason', 'answer', 'trace',
                         'source', 'preview'}
    assert body['answer'] == out['report']
    assert body['fallback_reason'] == 'TimeoutError: handshake'
    assert body['trace'] == expected_agent_trace(out)
    mysql_connect.assert_called_once_with(store._rds_config)
    redis_factory.assert_not_called()
    assert 'RDS INSERT failed: ConnectionError' in caplog.text
    assert 'Redis' not in caplog.text
    assert env['AGX_RDS_PASSWORD'] not in caplog.text
    assert env['AGX_REDIS_PASSWORD'] not in caplog.text


def test_dispatch_unconfigured_storage_preserves_responses_without_driver_import(monkeypatch):
    app_module, client = blind_api_client()
    store = Storage(environ={})
    load = Mock()
    monkeypatch.setattr(storage_module, 'storage', store)
    monkeypatch.setattr(storage_module.importlib, 'import_module', load)
    result = blind_api_result()
    agent_out = disposal_agent_result()
    stub_api_dispatch(monkeypatch, app_module, result, agent_out)
    out = disposal_agent_result()
    stub_agent_dispatch(monkeypatch, result, out)

    api_response = client.post('/api/dispatch', json=dispatch_payload())
    agent_response = client.post('/api/agent', json=agent_dispatch_request())

    assert api_response.status_code == 200
    assert api_response.json() == {
        'fusion': result['fusion'],
        'physics_candidates': result['candidates'][:3],
        'agent': agent_out,
    }
    assert agent_response.status_code == 200
    assert agent_response.json()['answer'] == out['report']
    load.assert_not_called()


def test_agent_dispatch_serialization_failure_preserves_response(monkeypatch, caplog):
    app_module, client = blind_api_client()
    mysql_connect = Mock()
    store = Storage(environ=rds_env(), mysql_connect=mysql_connect)
    out = disposal_agent_result()
    monkeypatch.setattr(storage_module, 'model_version', lambda: '1')
    monkeypatch.setattr(storage_module, 'storage', store)
    deltas = dict(DISPATCH_DELTAS, A=float('nan'))
    stub_agent_dispatch(monkeypatch, blind_api_result(), out, deltas=deltas)

    with caplog.at_level(logging.WARNING):
        response = client.post('/api/agent', json=agent_dispatch_request())

    assert response.status_code == 200
    assert response.json()['answer'] == out['report']
    mysql_connect.assert_not_called()
    assert 'Disposal record serialization failed: ValueError' in caplog.text