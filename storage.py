from __future__ import annotations

import hashlib
import importlib
import json
import logging
import math
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODEL_PATH = ROOT / 'models' / 'fusion.json'
LOG = logging.getLogger(__name__)
RDS_REQUIRED = ('AGX_RDS_HOST', 'AGX_RDS_USER', 'AGX_RDS_PASSWORD', 'AGX_RDS_DATABASE')
DISPOSAL_SOURCES = {'api_dispatch', 'agent_dispatch'}


def _warn(operation, exc):
    LOG.warning('%s: %s', operation, type(exc).__name__)


def _json_dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _source_head_text(source_head):
    value = float(source_head)
    if not math.isfinite(value):
        raise ValueError('source_head must be finite')
    return format(value, '.17g')


def diagnosis_cache_key(source_head, deltas):
    canonical = _json_dumps(deltas)
    digest = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
    return f'agx:diagnose:v1:{_source_head_text(source_head)}:{digest}'


def diagnosis_request_hash(source_head, deltas):
    canonical = _json_dumps({'source_head': _source_head_text(source_head), 'deltas': deltas})
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def model_version():
    try:
        model = json.loads(MODEL_PATH.read_text(encoding='utf-8'))
        version = model.get('version')
        return str(version) if version is not None else None
    except Exception as exc:
        _warn('Fusion model version read failed', exc)
        return None


def _positive_int(env, name, default):
    raw = env.get(name)
    if raw is None or raw == '':
        return default
    value = int(raw)
    if value <= 0:
        raise ValueError(name)
    return value


def _positive_float(env, name, default):
    raw = env.get(name)
    if raw is None or raw == '':
        return default
    value = float(raw)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(name)
    return value


def _mysql_connect(config):
    pymysql = importlib.import_module('pymysql')
    return pymysql.connect(**config)


def _redis_factory(config):
    redis = importlib.import_module('redis')
    return redis.Redis(**config)


def _cached_model_version(result):
    if not isinstance(result, dict):
        return None
    fusion = result.get('fusion')
    if not isinstance(fusion, dict):
        return None
    model = fusion.get('model')
    if not isinstance(model, dict):
        return None
    version = model.get('version')
    return str(version) if version is not None else None


class Storage:
    def __init__(self, environ=None, mysql_connect=None, redis_factory=None):
        self._env = dict(os.environ if environ is None else environ)
        self._mysql_connect = mysql_connect or _mysql_connect
        self._redis_factory = redis_factory or _redis_factory
        self._rds_config = self._read_rds_config()
        self._redis_config = self._read_redis_config()
        self._redis_ttl = self._read_redis_ttl()
        self._redis_client = None
        self._redis_lock = threading.Lock()

    def _read_rds_config(self):
        values = {name: self._env.get(name, '').strip() for name in RDS_REQUIRED}
        if not any(values.values()):
            return None
        try:
            if not all(values.values()):
                raise ValueError('Incomplete RDS configuration')
            return {
                'host': values['AGX_RDS_HOST'],
                'port': _positive_int(self._env, 'AGX_RDS_PORT', 3306),
                'user': values['AGX_RDS_USER'],
                'password': values['AGX_RDS_PASSWORD'],
                'database': values['AGX_RDS_DATABASE'],
                'charset': 'utf8mb4',
                'connect_timeout': _positive_float(self._env, 'AGX_RDS_CONNECT_TIMEOUT', 3),
                'autocommit': False,
            }
        except Exception as exc:
            _warn('RDS configuration disabled', exc)
            return None

    def _read_redis_config(self):
        host = self._env.get('AGX_REDIS_HOST', '').strip()
        if not host:
            return None
        try:
            return {
                'host': host,
                'port': _positive_int(self._env, 'AGX_REDIS_PORT', 6379),
                'db': int(self._env.get('AGX_REDIS_DB', '0') or '0'),
                'password': self._env.get('AGX_REDIS_PASSWORD') or None,
                'decode_responses': True,
                'socket_connect_timeout': _positive_float(self._env, 'AGX_REDIS_TIMEOUT', 3),
                'socket_timeout': _positive_float(self._env, 'AGX_REDIS_TIMEOUT', 3),
            }
        except Exception as exc:
            _warn('Redis configuration disabled', exc)
            return None

    def _read_redis_ttl(self):
        if not self._redis_config:
            return 3600
        try:
            return _positive_int(self._env, 'AGX_REDIS_TTL_SECONDS', 3600)
        except Exception as exc:
            _warn('Redis TTL configuration disabled', exc)
            self._redis_config = None
            return 3600

    def _execute(self, sql, params):
        if not self._rds_config:
            return False
        connection = None
        try:
            connection = self._mysql_connect(self._rds_config)
            with connection.cursor() as cursor:
                cursor.execute(sql, params)
            connection.commit()
            return True
        except Exception as exc:
            _warn('RDS INSERT failed', exc)
            if connection is not None:
                try:
                    connection.rollback()
                except Exception as rollback_exc:
                    _warn('RDS rollback failed', rollback_exc)
            return False
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception as close_exc:
                    _warn('RDS close failed', close_exc)

    def save_diagnosis(self, source_head, deltas, fusion_top3, agreement_level):
        if not self._rds_config:
            return False
        try:
            params = (
                str(uuid.uuid4()),
                datetime.now(timezone.utc).replace(tzinfo=None),
                float(source_head),
                _json_dumps(deltas),
                _json_dumps(fusion_top3),
                agreement_level,
                diagnosis_request_hash(source_head, deltas),
                model_version(),
            )
        except Exception as exc:
            _warn('Diagnosis record serialization failed', exc)
            return False
        sql = (
            'INSERT INTO agx_diagnosis_records '
            '(id, created_at, source_head, deltas, fusion_top3, agreement_level, request_hash, model_version) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s, %s)'
        )
        return self._execute(sql, params)

    def save_disposal(self, source, source_head, deltas, fusion_top3, agreement_level, start,
                      engine, model, report, tool_trace, fallback_reason):
        if not self._rds_config:
            return False
        try:
            if source not in DISPOSAL_SOURCES:
                raise ValueError('Invalid disposal source')
            params = (
                str(uuid.uuid4()),
                datetime.now(timezone.utc).replace(tzinfo=None),
                source,
                float(source_head),
                _json_dumps(deltas),
                _json_dumps(fusion_top3),
                agreement_level,
                start,
                engine,
                model,
                report,
                _json_dumps(tool_trace),
                fallback_reason,
                diagnosis_request_hash(source_head, deltas),
                model_version(),
            )
        except Exception as exc:
            _warn('Disposal record serialization failed', exc)
            return False
        sql = (
            'INSERT INTO agx_disposal_records '
            '(id, created_at, source, source_head, deltas, fusion_top3, agreement_level, start, '
            'engine, model, report, tool_trace, fallback_reason, request_hash, model_version) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)'
        )
        return self._execute(sql, params)

    def _get_redis(self):
        if self._redis_client is None:
            with self._redis_lock:
                if self._redis_client is None:
                    self._redis_client = self._redis_factory(self._redis_config)
        return self._redis_client

    def _delete_cache(self, key):
        try:
            self._get_redis().delete(key)
        except Exception as exc:
            _warn('Redis DEL failed', exc)

    def get_diagnosis(self, source_head, deltas):
        if not self._redis_config:
            return None
        version = model_version()
        if version is None:
            return None
        try:
            key = diagnosis_cache_key(source_head, deltas)
            raw = self._get_redis().get(key)
        except Exception as exc:
            _warn('Redis GET failed', exc)
            return None
        if raw is None:
            return None
        try:
            result = json.loads(raw)
        except Exception as exc:
            _warn('Redis cached JSON decode failed', exc)
            self._delete_cache(key)
            return None
        if _cached_model_version(result) != version:
            self._delete_cache(key)
            return None
        return result

    def set_diagnosis(self, source_head, deltas, result):
        if not self._redis_config:
            return False
        version = model_version()
        if version is None or _cached_model_version(result) != version:
            return False
        try:
            key = diagnosis_cache_key(source_head, deltas)
            serialized = _json_dumps(result)
            self._get_redis().setex(key, self._redis_ttl, serialized)
            return True
        except Exception as exc:
            _warn('Redis SETEX failed', exc)
            return False


storage = Storage()