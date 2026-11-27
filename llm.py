"""华为云 MaaS 大模型的统一配置。

处置 Agent（disposal.py）和 AI 调度助手（agent.py）共用这一份配置，
只需要在一个地方填 Key。读取顺序（后者覆盖前者）：

1. 内置默认值；
2. 项目根目录的 ai_config.json（复制 ai_config.example.json 得到，已加入 .gitignore）；
3. 环境变量 MAAS_API_KEY / MAAS_BASE_URL / MAAS_MODEL
   （兼容旧名 AGX_LLM_API_KEY / AGX_LLM_BASE_URL / AGX_LLM_MODEL）。

api_key 为空即为离线模式：两个 Agent 都走离线规则模板，页面照常演示。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).parent
PROVIDER = '华为云 ModelArts Studio（MaaS）'
BASE_URL_DEFAULT = 'https://api.modelarts-maas.com/openai/v1'
# 需选择支持工具调用（Function Calling）的模型，名称以 MaaS 控制台“模型部署/在线推理”页为准。
MODEL_DEFAULT = 'glm-5.2'

_ENV = {
    'api_key': ('MAAS_API_KEY', 'AGX_LLM_API_KEY'),
    'base_url': ('MAAS_BASE_URL', 'AGX_LLM_BASE_URL'),
    'model': ('MAAS_MODEL', 'AGX_LLM_MODEL'),
}


def load_config() -> dict:
    cfg = {'provider': PROVIDER, 'base_url': BASE_URL_DEFAULT, 'model': MODEL_DEFAULT,
           'api_key': '', 'timeout': 40}
    f = ROOT / 'ai_config.json'
    if f.exists():
        try:
            data = json.loads(f.read_text(encoding='utf-8'))
            cfg.update({k: v for k, v in data.items() if k in cfg and v not in (None, '')})
        except Exception:
            pass
    for key, names in _ENV.items():
        for name in names:
            if os.environ.get(name):
                cfg[key] = os.environ[name]
                break
    return cfg


def public_status() -> dict:
    """给页面和 /health 用的状态，绝不返回 Key 本身。"""
    cfg = load_config()
    on = bool(cfg['api_key'])
    return {'configured': on, 'provider': PROVIDER, 'model': cfg['model'],
            'base_url': cfg['base_url'], 'mode': 'maas' if on else 'offline'}
